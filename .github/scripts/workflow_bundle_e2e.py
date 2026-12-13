#!/usr/bin/env python3
"""End-to-end verification of `.workflow` bundle execution through `peppy node call`.

Builds `.workflow` zip archives in the exact flat layout that Peppy Platform
Studio exports (`bundle.json5`, staged `workflow.json5`, and
`files/<world>.<revision>.json5`, with RFC 8785 canonical JSON SHA-256 digests),
launches `so101_simulation --with mujoco,workflow_control`, and verifies five
deterministic execution paths against `workflow_director_inst`:

1. Default `versions=refuse`: refused with `run_refused` (exit code 4) on the
   lock difference and leaves no robot lease held.
2. Attended run with `--set versions=warn`: pauses at `to_confirm` while
   holding the lease on `alpha`, accepts `confirm` from a second process,
   completes with `ending == "completed"` (exit code 0), and releases the lease.
3. Mid-run `SIGINT` (`Ctrl-C`): pauses deterministically on a `wait_until` step
   after `step_starts` while holding the lease on `alpha`, handles `SIGINT`,
   aborts cleanly with `outcome == "cancelled"` (exit code 5) and
   `ending == "aborted"`, runs `safe_state`, and releases the lease.
4. `--set start_stage=between` on a four-stage bundle: resets `alpha` with
   `postures:v1.move_to_ready`, gives `stage_skipped` for the two earlier
   stages, runs the remaining stages, completes, and releases the lease.
5. `suspend` and `jump_to_stage` on the same bundle: suspends on a known
   `wait_until` step, jumps back to the first stage, suspends on that step
   again, then jumps forward over a stage to the last one. Each jump resets
   `alpha` with `postures:v1.move_to_ready` and gives `stage_ends` with
   `run_suspended` for the stage that it leaves. The run completes and
   releases the lease.

Paths 4 and 5 also read the journal of their run: each engine event has a
run clock time above zero that does not go back, the stage events, the jump
commands and the reset calls are the expected ones, and `replay` of the
journal makes the same decisions.

No wall-clock sleeps are used: every synchronization point waits directly on
JSON lines flushed by `peppy node call`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import select
import signal
import subprocess
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from launcher_combinations import BUILD_IDLE_TIMEOUT


DIRECTOR_INSTANCE = "workflow_director_inst"
ROBOT_NAME = "alpha"
LAUNCHER_NAME = "so101_simulation"
LAUNCHER_WITH = "mujoco,workflow_control"

# Exit codes emitted by `peppy node call` (`peppy/crates/peppy/src/error.rs`).
EXIT_COMPLETED = 0
EXIT_FAILED = 4
EXIT_CANCELLED = 5

# Fixed zip entry metadata matching `workflow_documents::archive::pack`.
ARCHIVE_TIMESTAMP = (1980, 1, 1, 0, 0, 0)
ARCHIVE_FILE_MODE = 0o100644

# Generous upper bounds so a broken build fails with diagnostics instead of hanging.
LAUNCH_TIMEOUT_S = 1800
CALL_TIMEOUT_S = 180
STEP_TIMEOUT_S = 120

# The stages of `staged_jump_workflow`, in their order, each with the id of
# the one step of its lane. The step of `hold` waits until the run suspends.
STAGE_PREPARE = "prepare"
STAGE_HOLD = "hold"
STAGE_BETWEEN = "between"
STAGE_FINISH = "finish"
STAGE_STEPS = {
    STAGE_PREPARE: "close_part_way",
    STAGE_HOLD: "hold_for_suspend",
    STAGE_BETWEEN: "open_half_way",
    STAGE_FINISH: "open_fully",
}

# The events of a stage: `step` names the stage, and no role.
STAGE_EVENT_KINDS = ("stage_starts", "stage_ends", "stage_skipped")
# The events that the director gives before the engine starts, at run clock 0
# in the journal (`workflow_director` README, "Journals").
PRE_ENGINE_EVENT_KINDS = frozenset({"run_starts", "differences", "uncovered"})
FAILURE_RUN_SUSPENDED = "run_suspended"


class VerificationError(RuntimeError):
    """Raised when an end-to-end assertion fails."""


def format_jcs_float(value: float) -> str:
    """Format a finite IEEE 754 float per RFC 8785 / ECMAScript `Number::toString`."""
    if not math.isfinite(value):
        raise ValueError(f"canonical JSON cannot encode non-finite float: {value!r}")
    if value == 0.0:
        return "0"
    sign = "-" if value < 0 else ""
    repr_text = repr(abs(value))
    if "e" in repr_text or "E" in repr_text:
        mantissa, exp_text = repr_text.lower().split("e")
        exp = int(exp_text)
    else:
        mantissa, exp = repr_text, 0
    if "." in mantissa:
        int_part, frac_part = mantissa.split(".")
        raw_digits = int_part + frac_part
        exp -= len(frac_part)
    else:
        raw_digits = mantissa
    leading = raw_digits.lstrip("0")
    digits = leading.rstrip("0")
    exp += len(leading) - len(digits)
    k = len(digits)
    n = exp + k
    if k <= n <= 21:
        body = digits + "0" * (n - k)
    elif 0 < n <= 21:
        body = digits[:n] + "." + digits[n:]
    elif -6 < n <= 0:
        body = "0." + "0" * (-n) + digits
    else:
        sci_exp = n - 1
        exp_sign = "+" if sci_exp >= 0 else "-"
        sci_mantissa = digits if k == 1 else f"{digits[0]}.{digits[1:]}"
        body = f"{sci_mantissa}e{exp_sign}{abs(sci_exp)}"
    return sign + body


def canonical_json(value: Any) -> str:
    """Serialize `value` as RFC 8785 canonical JSON matching `serde_jcs`."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return format_jcs_float(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(canonical_json(item) for item in value) + "]"
    if isinstance(value, dict):
        items = sorted(value.items(), key=lambda pair: pair[0].encode("utf-16-be"))
        return "{" + ",".join(
            f"{json.dumps(key, ensure_ascii=False)}:{canonical_json(val)}"
            for key, val in items
        ) + "}"
    raise TypeError(f"unsupported JSON value: {type(value).__name__}")


def document_digest(document: dict[str, Any]) -> str:
    """Return the 64-character lowercase SHA-256 hex digest of `document`."""
    encoded = canonical_json(document).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def sample_world_document(name: str = "e2e_world", revision: int = 1) -> dict[str, Any]:
    """Build a minimal world JSON5 document stored under `files/` in the bundle."""
    return {
        "simulation_schema": "world/v1",
        "manifest": {"name": name, "revision": revision},
        "catalogue": "local",
    }


def move_gripper_step(
    step_id: str,
    opening: float,
    *,
    timeout_s: int = 30,
    result_name: str | None = None,
) -> dict[str, Any]:
    """Build a call step of `motion.move_gripper` that moves the SO-101 gripper to `opening`."""
    call: dict[str, Any] = {
        "member": "motion.move_gripper",
        "args": {
            "gripper_name": "gripper",
            "opening": opening,
            "max_effort": 0,
            "settle_timeout_s": 5,
        },
    }
    if result_name is not None:
        call["as"] = result_name
    return {"id": step_id, "timeout_s": timeout_s, "call": call}


def hold_step(step_id: str) -> dict[str, Any]:
    """Hold the lane while a second CLI process checks the lease and interrupts it.

    The assumption checks the gripper. Polling a service here would make the
    journal's call count depend on when the interrupt reaches the director.
    """
    return {
        "id": step_id,
        "timeout_s": 120,
        "wait_until": "false",
    }


def arm_stage(stage_id: str, label: str, tree: dict[str, Any]) -> dict[str, Any]:
    """Build a stage with one lane, of the role `arm`."""
    return {"id": stage_id, "label": label, "actions": {"arm": {"tree": tree}}}


def so101_workflow(
    *,
    name: str,
    revision: int,
    objective: str,
    assumptions: dict[str, Any],
    stages: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build a staged `workflow/v1` document for one SO-101 in the role `arm`.

    The role reads the names of its limbs, and its safe state opens the gripper.
    """
    return {
        "workflow_schema": "workflow/v1",
        "manifest": {"name": name, "revision": revision},
        "task": {"objective": objective},
        "contracts": {
            "limbs": "limb_state:v1",
            "motion": "limb_motion:v1",
        },
        "roles": {"arm": {"model": "so101"}},
        "observations": {
            "names": {
                "member": "limbs.get_limb_names",
                "role": "arm",
                "args": {},
            },
        },
        "assumptions": assumptions,
        "success": "size(names.gripper_names) == 1",
        "safe_state": {"arm": [move_gripper_step("open_gripper_safe", 1, timeout_s=10)]},
        "stages": stages,
    }


# An assumption with a check, so a run needs no confirmation of a person.
HAS_GRIPPER_ASSUMPTION = {
    "has_gripper": {
        "says": "The robot reports one gripper",
        "check": "size(names.gripper_names) == 1",
    },
}


def attended_confirm_workflow(
    name: str = "e2e_confirm",
    revision: int = 1,
    assumption_name: str = "cell_clear",
) -> dict[str, Any]:
    """Build a staged `workflow/v1` document that pauses for operator confirmation."""
    return so101_workflow(
        name=name,
        revision=revision,
        objective="Verify attended confirmation and gripper actuation on SO-101",
        assumptions={
            assumption_name: {
                "says": "The simulated work cell is clear before moving the gripper",
            },
        },
        stages=[
            arm_stage(
                "actuate",
                "Actuate the simulated SO-101 gripper",
                move_gripper_step("move_gripper", 0.8, result_name="moved"),
            ),
        ],
    )


def abort_mid_run_workflow(
    name: str = "e2e_abort",
    revision: int = 1,
) -> dict[str, Any]:
    """Build a staged `workflow/v1` document that holds deterministically mid-run."""
    return so101_workflow(
        name=name,
        revision=revision,
        objective="Verify clean SIGINT abort and safe_state execution on SO-101",
        assumptions=HAS_GRIPPER_ASSUMPTION,
        stages=[
            arm_stage(
                "hold",
                "Move the gripper then wait mid-run for cancellation",
                {
                    "id": "hold_sequence",
                    "sequence": [
                        move_gripper_step("close_gripper", 0.2),
                        hold_step("hold_mid_run"),
                    ],
                },
            ),
        ],
    )


def staged_jump_workflow(
    name: str = "e2e_stages",
    revision: int = 1,
) -> dict[str, Any]:
    """Build a four-stage `workflow/v1` document for the start stage and jump paths.

    The step of the `hold` stage waits on a condition that stays false, so its
    lane waits there until the run suspends or the step reaches its bound.
    """
    return so101_workflow(
        name=name,
        revision=revision,
        objective="Verify a start stage and jumps between stages on SO-101",
        assumptions=HAS_GRIPPER_ASSUMPTION,
        stages=[
            arm_stage(
                STAGE_PREPARE,
                "Close the gripper part way",
                move_gripper_step(STAGE_STEPS[STAGE_PREPARE], 0.6),
            ),
            arm_stage(
                STAGE_HOLD,
                "Wait until the operator suspends the run",
                hold_step(STAGE_STEPS[STAGE_HOLD]),
            ),
            arm_stage(
                STAGE_BETWEEN,
                "Open the gripper half way",
                move_gripper_step(STAGE_STEPS[STAGE_BETWEEN], 0.5),
            ),
            arm_stage(
                STAGE_FINISH,
                "Open the gripper fully",
                move_gripper_step(STAGE_STEPS[STAGE_FINISH], 1),
            ),
        ],
    )


def step_name(stage: str) -> str:
    """The name that events give the step of `stage` of `staged_jump_workflow`."""
    return f"arm.{STAGE_STEPS[stage]}"


def write_workflow_bundle_archive(
    directory: Path,
    workflow: dict[str, Any],
    world: dict[str, Any],
    locked_peppy: str = "0.0.0-e2e-lock",
) -> Path:
    """Write a `.workflow` zip archive matching Studio's flat bundle layout.

    Returns the path `<directory>/<workflow>.<revision>.<sha256[:8]>.workflow`.
    """
    workflow_manifest = workflow["manifest"]
    world_manifest = world["manifest"]
    world_relpath = f"files/{world_manifest['name']}.{world_manifest['revision']}.json5"

    bundle_doc = {
        "workflow_schema": "workflow_bundle/v1",
        "workflow": {
            "name": workflow_manifest["name"],
            "revision": workflow_manifest["revision"],
            "digest": document_digest(workflow),
        },
        "files": [
            {
                "path": world_relpath,
                "digest": document_digest(world),
            },
        ],
        "lock": {
            "contracts": {},
            "peppy": locked_peppy,
            "nodes": {},
        },
    }

    entries = [
        ("bundle.json5", json.dumps(bundle_doc, indent=2, sort_keys=True) + "\n"),
        ("workflow.json5", json.dumps(workflow, indent=2, sort_keys=True) + "\n"),
        (world_relpath, json.dumps(world, indent=2, sort_keys=True) + "\n"),
    ]

    tmp_path = directory / f".tmp-{workflow_manifest['name']}.workflow"
    with zipfile.ZipFile(tmp_path, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for entry_name, content in entries:
            info = zipfile.ZipInfo(filename=entry_name, date_time=ARCHIVE_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = ARCHIVE_FILE_MODE << 16
            archive.writestr(info, content.encode("utf-8"))

    archive_bytes = tmp_path.read_bytes()
    code = hashlib.sha256(archive_bytes).hexdigest()[:8]
    final_name = f"{workflow_manifest['name']}.{workflow_manifest['revision']}.{code}.workflow"
    final_path = directory / final_name
    tmp_path.replace(final_path)
    return final_path


@dataclass(frozen=True)
class CallOutput:
    """Parsed JSON-lines output and exit status of a `peppy node call` run."""

    returncode: int
    feedback: list[dict[str, Any]]
    outcome: dict[str, Any]
    stderr: str


def parse_call_lines(raw_stdout: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Split JSON lines from `peppy node call` into feedback events and final outcome."""
    feedback: list[dict[str, Any]] = []
    outcome: dict[str, Any] | None = None
    for line_no, raw_line in enumerate(raw_stdout.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise VerificationError(
                f"invalid JSON on stdout line {line_no}: {line!r} ({exc})"
            ) from exc
        if "feedback" in record:
            feedback.append(record["feedback"])
        elif "outcome" in record:
            if outcome is not None:
                raise VerificationError(
                    f"multiple outcome lines on stdout: {outcome!r} and {record!r}"
                )
            outcome = record
        else:
            raise VerificationError(f"unexpected stdout record on line {line_no}: {record!r}")
    if outcome is None:
        raise VerificationError(f"missing outcome line on stdout; saw {len(feedback)} feedback lines")
    return feedback, outcome


def run_peppy(
    args: list[str],
    *,
    timeout: int = CALL_TIMEOUT_S,
    expected_code: int | None = 0,
) -> subprocess.CompletedProcess[str]:
    """Run a `peppy` CLI command and optionally assert its exit code."""
    cmd = ["peppy", *args]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if expected_code is not None and result.returncode != expected_code:
        raise VerificationError(
            f"command {cmd!r} exited {result.returncode} (expected {expected_code})\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def call_service(
    member: str,
    extra_args: list[str] | None = None,
    *,
    instance: str = DIRECTOR_INSTANCE,
) -> dict[str, Any]:
    """Call a service member on `instance` and return its response object."""
    args = ["node", "call", instance, member, *(extra_args or [])]
    proc = run_peppy(args, expected_code=EXIT_COMPLETED)
    _feedback, outcome = parse_call_lines(proc.stdout)
    if outcome.get("outcome") != "completed" or "response" not in outcome:
        raise VerificationError(f"service call {args!r} returned unexpected outcome: {outcome!r}")
    return outcome["response"]


def stack_leases_for(robot: str) -> list[dict[str, Any]]:
    """Read active leases from the stack's coordinators and standalone daemons."""
    proc = run_peppy(["stack", "list", "--json"], expected_code=EXIT_COMPLETED)
    sections = json.loads(proc.stdout)["core_nodes"]
    listings = [node["leases"] for node in sections if node["leases"] is not None]
    if not listings:
        raise VerificationError("stack list returned no lease data")
    return [lease for leases in listings for lease in leases if lease["robot"] == robot]


def assert_lease_held(robot: str, run_id: str, *, open_for_take_over: bool = False) -> None:
    """Assert that `workflow_director_inst` holds the lease of `robot` for `run_id`.

    The lease is closed while the run runs, and open for a take-over while the
    run is suspended.
    """
    leases = stack_leases_for(robot)
    expected_name = f"run {run_id}"
    if len(leases) != 1:
        raise VerificationError(
            f"expected 1 lease on {robot!r} for {expected_name!r}, found {leases!r}"
        )
    lease = leases[0]
    if (
        lease.get("holder") != DIRECTOR_INSTANCE
        or lease.get("name") != expected_name
        or lease.get("open") != open_for_take_over
    ):
        raise VerificationError(
            f"unexpected lease on {robot!r}: {lease!r} "
            f"(expected holder={DIRECTOR_INSTANCE!r}, name={expected_name!r}, "
            f"open={open_for_take_over!r})"
        )


def assert_lease_released(robot: str) -> None:
    """Assert no lease remains on `robot` in the stack and director listings."""
    leases = stack_leases_for(robot)
    if leases:
        raise VerificationError(f"expected no lease on {robot!r}, found {leases!r}")

    robots_response = call_service("robots")
    matching = [entry for entry in robots_response.get("robots", []) if entry.get("name") == robot]
    if len(matching) != 1:
        raise VerificationError(
            f"expected 1 robot named {robot!r} in director listing, found {robots_response!r}"
        )
    entry = matching[0]
    if entry.get("lease_holder") or entry.get("lease_name"):
        raise VerificationError(
            f"director still reports a lease on {robot!r}: {entry!r}"
        )


class LineReader:
    """Read UTF-8 lines directly from an unbuffered file descriptor with a per-line deadline.

    Reading through `os.read` into an explicit buffer ensures lines already received
    from the OS pipe are yielded before calling `select.select` again.
    """

    def __init__(self, stream: Any) -> None:
        self._fd = stream.fileno()
        self._buf = bytearray()
        self._eof = False

    def read_line(self, timeout_s: float) -> str:
        deadline = time.monotonic() + timeout_s
        while True:
            newline = self._buf.find(b"\n")
            if newline != -1:
                raw = bytes(self._buf[: newline + 1])
                del self._buf[: newline + 1]
                return raw.decode("utf-8")
            if self._eof:
                if not self._buf:
                    return ""
                raw = bytes(self._buf)
                self._buf.clear()
                return raw.decode("utf-8")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise VerificationError(
                    f"timed out after {timeout_s}s waiting for JSON line on stdout"
                )
            ready, _, _ = select.select([self._fd], [], [], remaining)
            if not ready:
                raise VerificationError(
                    f"timed out after {timeout_s}s waiting for JSON line on stdout"
                )
            chunk = os.read(self._fd, 4096)
            if not chunk:
                self._eof = True
            else:
                self._buf.extend(chunk)


def run_streaming_action(
    args: list[str],
    *,
    on_feedback: Callable[[subprocess.Popen[bytes], dict[str, Any]], None],
    expected_code: int,
    step_timeout_s: float = STEP_TIMEOUT_S,
) -> CallOutput:
    """Start `peppy node call`, dispatch each feedback event, and collect the outcome."""
    cmd = ["peppy", *args]
    feedback: list[dict[str, Any]] = []
    outcome: dict[str, Any] | None = None

    # Redirect stderr to an unlinked temporary file so verbose logs or traces
    # cannot fill the OS pipe buffer and block stdout.
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as stderr_file:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=stderr_file,
            bufsize=0,
        )
        assert proc.stdout is not None
        reader = LineReader(proc.stdout)
        try:
            while True:
                raw_line = reader.read_line(step_timeout_s)
                if raw_line == "":
                    break
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise VerificationError(
                        f"invalid JSON from {cmd!r}: {line!r} ({exc})"
                    ) from exc
                if "feedback" in record:
                    event = record["feedback"]
                    feedback.append(event)
                    on_feedback(proc, event)
                elif "outcome" in record:
                    if outcome is not None:
                        raise VerificationError(f"multiple outcome lines from {cmd!r}: {record!r}")
                    outcome = record
                else:
                    raise VerificationError(f"unexpected stdout record from {cmd!r}: {record!r}")

            returncode = proc.wait(timeout=step_timeout_s)
        except Exception as exc:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
            stderr_file.seek(0)
            stderr_preview = stderr_file.read().strip()
            if stderr_preview and isinstance(exc, VerificationError):
                raise VerificationError(f"{exc}\nstderr:\n{stderr_preview}") from exc
            raise
        finally:
            proc.stdout.close()

        stderr_file.seek(0)
        stderr = stderr_file.read()

    if returncode != expected_code:
        raise VerificationError(
            f"command {cmd!r} exited {returncode} (expected {expected_code})\n"
            f"feedback={feedback!r}\noutcome={outcome!r}\nstderr:\n{stderr}"
        )
    if outcome is None:
        raise VerificationError(
            f"command {cmd!r} produced no outcome line\nfeedback={feedback!r}\nstderr:\n{stderr}"
        )
    return CallOutput(returncode=returncode, feedback=feedback, outcome=outcome, stderr=stderr)


def run_args(bundle_path: Path, *settings: str) -> list[str]:
    """Return the `peppy` arguments that run the bundle with each `name=value` setting."""
    args = ["node", "call", DIRECTOR_INSTANCE, "run", "--file", f"bundle=@{bundle_path}"]
    for setting in settings:
        args += ["--set", setting]
    return args


def jump_args(run_id: str, stage: str) -> list[str]:
    """Return the `peppy` arguments that take the suspended run `run_id` to `stage`."""
    return [
        "node",
        "call",
        DIRECTOR_INSTANCE,
        "jump_to_stage",
        "--set",
        f"run={run_id}",
        "--set",
        f"stage={stage}",
    ]


def ignore_feedback(_proc: subprocess.Popen[bytes], _event: dict[str, Any]) -> None:
    """Feedback handler for a goal whose events are checked after it ends."""


def first_run_id(feedback: list[dict[str, Any]]) -> str:
    """Return the run id that the first feedback event with a run names, or ``""``."""
    return next((event["run"] for event in feedback if event.get("run")), "")


def ended_run(output: CallOutput, observed_run_id: str) -> tuple[str, dict[str, Any]]:
    """Return the run id and the run result that the outcome of a run goal gives."""
    result_payload = output.outcome.get("result", {})
    run_id = result_payload.get("run", observed_run_id)
    return run_id, json.loads(result_payload.get("result", "{}"))


def completed_run(output: CallOutput, observed_run_id: str) -> str:
    """Assert that a run goal completed with the ending `completed`, and return the run id."""
    if output.outcome.get("outcome") != "completed":
        raise VerificationError(f"expected completed outcome, got {output.outcome!r}")
    run_id, run_result = ended_run(output, observed_run_id)
    if run_result.get("ending") != "completed":
        raise VerificationError(f"expected RunResult ending 'completed', got {run_result!r}")
    return run_id


def assert_run_state(run_id: str, state: str) -> None:
    """Assert that the director gives `state` as the status of `run_id`."""
    status_response = call_service("status", ["--set", f"run={run_id}"])
    if status_response.get("state") != state:
        raise VerificationError(
            f"expected director status {state!r} for {run_id}, got {status_response!r}"
        )


def run_settings(feedback: list[dict[str, Any]]) -> dict[str, Any]:
    """Return the settings of the run that its `run_starts` event gives."""
    for event in feedback:
        if event.get("event") == "run_starts":
            return json.loads(event.get("details") or "{}")
    raise VerificationError(f"no run_starts event in the feedback: {feedback!r}")


def stage_events(events: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """Return each stage event of `events` as `(event, stage, failure_kind)`, in order."""
    return [
        (event["event"], event.get("step", ""), event.get("failure_kind", ""))
        for event in events
        if event.get("event") in STAGE_EVENT_KINDS
    ]


def assert_stage_events(
    events: list[dict[str, Any]],
    expected: list[tuple[str, str, str]],
    context: str,
) -> None:
    """Assert that the stage events of `events` are `expected`, in order."""
    observed = stage_events(events)
    if observed != expected:
        raise VerificationError(
            f"{context}: expected stage events {expected!r}, got {observed!r}"
        )


def started_steps(feedback: list[dict[str, Any]]) -> list[str]:
    """Return the step of each `step_starts` event of `feedback`, in order."""
    return [event.get("step", "") for event in feedback if event.get("event") == "step_starts"]


def assert_steps_started(
    feedback: list[dict[str, Any]],
    *,
    ran: list[str],
    skipped: list[str],
    context: str,
) -> None:
    """Assert that the step of each stage of `ran` starts, and that of each stage of `skipped` does not."""
    started = started_steps(feedback)
    missing = [step_name(stage) for stage in ran if step_name(stage) not in started]
    unexpected = [step_name(stage) for stage in skipped if step_name(stage) in started]
    if missing or unexpected:
        raise VerificationError(
            f"{context}: steps that did not start {missing!r}, steps of skipped stages "
            f"that started {unexpected!r}, in {started!r}"
        )


class SuspendAtStep:
    """Feedback handler that suspends the run once the step `step` starts.

    The lane waits in the step, so `suspend`, which a second process asks while
    the director holds the closed lease of the robot, suspends it there.
    """

    def __init__(self, step: str) -> None:
        self.step = step
        self.run_id = ""

    def __call__(self, _proc: subprocess.Popen[bytes], event: dict[str, Any]) -> None:
        if self.run_id or event.get("event") != "step_starts" or event.get("step") != self.step:
            return
        run_id = event.get("run", "")
        if not run_id:
            raise VerificationError(f"step_starts missing run id: {event!r}")
        assert_lease_held(ROBOT_NAME, run_id)
        call_service("suspend", ["--set", f"run={run_id}"])
        self.run_id = run_id


def follow_to_suspension(args: list[str], suspender: SuspendAtStep, context: str) -> CallOutput:
    """Run a goal whose run `suspender` suspends, and return the output of the goal.

    The goal fails with `run_suspended` after `run_suspends`, and the lease of
    the robot stays with the run, open for a take-over.
    """
    output = run_streaming_action(args, on_feedback=suspender, expected_code=EXIT_FAILED)
    if not suspender.run_id:
        raise VerificationError(
            f"{context}: the run never reached step_starts for {suspender.step!r}: "
            f"{output.feedback!r}"
        )
    if (
        output.outcome.get("outcome") != "failed"
        or output.outcome.get("failure_kind") != FAILURE_RUN_SUSPENDED
    ):
        raise VerificationError(
            f"{context}: expected a failed outcome with {FAILURE_RUN_SUSPENDED!r}, "
            f"got {output.outcome!r}"
        )
    if not any(event.get("event") == "run_suspends" for event in output.feedback):
        raise VerificationError(f"{context}: no run_suspends event: {output.feedback!r}")
    assert_lease_held(ROBOT_NAME, suspender.run_id, open_for_take_over=True)
    return output


def abort_quietly(run_id: str) -> None:
    """Ask the director to abort `run_id`, best effort, after a check failed.

    A suspended run keeps the lease of its robot, so a stack that a later
    `--skip-launch` run reuses would refuse each new run. The abort of a run
    that has ended completes at once.
    """
    print(f"[e2e] Aborting {run_id} after the failure", flush=True)
    try:
        proc = run_peppy(
            ["node", "call", DIRECTOR_INSTANCE, "abort", "--set", f"run={run_id}"],
            expected_code=None,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"[e2e] The abort of {run_id} did not run: {exc}", flush=True)
        return
    print(f"[e2e] The abort of {run_id} exited {proc.returncode}", flush=True)


def read_journal(run_id: str) -> list[dict[str, Any]]:
    """Return the records of the journal of `run_id`, in their order."""
    journal_text = call_service("journal", ["--set", f"run={run_id}"]).get("journal", "")
    records = []
    for line_no, line in enumerate(journal_text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise VerificationError(
                f"invalid JSON on line {line_no} of the journal of {run_id}: {line!r} ({exc})"
            ) from exc
    return records


def journal_events(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the body of each event record of a journal, in order."""
    return [record["body"] for record in records if record.get("type") == "event"]


def assert_engine_event_times(records: list[dict[str, Any]], run_id: str) -> None:
    """Assert that each engine event of the journal has a run clock time above zero
    that is not before that of the engine event before it."""
    previous_ns = 0
    for record in records:
        if record.get("type") != "event" or record["body"].get("event") in PRE_ENGINE_EVENT_KINDS:
            continue
        run_ns = record.get("run_ns")
        if not isinstance(run_ns, int) or run_ns <= 0 or run_ns < previous_ns:
            raise VerificationError(
                f"the engine event at seq {record.get('seq')} of the journal of {run_id} has "
                f"run_ns {run_ns!r} after {previous_ns}: {record!r}"
            )
        previous_ns = run_ns


# The commands of a person to a run, as the journal keeps them.
PERSON_COMMANDS = frozenset({"confirm", "suspend", "resume", "jump_to_stage", "abort"})


def person_commands(records: list[dict[str, Any]]) -> list[str]:
    """Return each command of a person in the journal, in order, as `suspend` or
    `jump_to_stage <stage>`."""
    commands = []
    for record in records:
        body = record.get("body", {})
        if record.get("type") != "command" or body.get("command") not in PERSON_COMMANDS:
            continue
        stage = body.get("stage")
        commands.append(f"{body['command']} {stage}" if stage else body["command"])
    return commands


def reset_moves(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the body of each `postures:v1.move_to_ready` call record of a journal."""
    return [
        record["body"]
        for record in records
        if record.get("type") == "call"
        and record["body"].get("contract") == "postures:v1"
        and record["body"].get("member") == "move_to_ready"
    ]


def verify_journal(
    run_id: str,
    *,
    expected_stage_events: list[tuple[str, str, str]],
    expected_commands: list[str],
    expected_resets: int,
) -> None:
    """Verify the journal of `run_id`: the times of its engine events, its stage
    events, the commands of a person, and each reset of the robot, a completed
    `move_to_ready` of the role `arm` as fast as the robot can."""
    records = read_journal(run_id)
    assert_engine_event_times(records, run_id)
    assert_stage_events(journal_events(records), expected_stage_events, f"journal of {run_id}")
    commands = person_commands(records)
    if commands != expected_commands:
        raise VerificationError(
            f"journal of {run_id}: expected commands {expected_commands!r}, got {commands!r}"
        )
    moves = reset_moves(records)
    if len(moves) != expected_resets:
        raise VerificationError(
            f"journal of {run_id}: expected {expected_resets} move_to_ready reset calls, "
            f"got {moves!r}"
        )
    for move in moves:
        completed = isinstance(move.get("end"), dict) and "completed" in move["end"]
        if move.get("role") != "arm" or move.get("request") != {"duration_s": 0} or not completed:
            raise VerificationError(
                f"journal of {run_id}: expected a completed move_to_ready of `arm` with "
                f"duration_s 0, got {move!r}"
            )


def verify_replay(run_id: str) -> int:
    """Assert that `replay` of the journal of `run_id` makes the decisions of the run,
    and return how many decisions it compared."""
    response = call_service("replay", ["--set", f"run={run_id}"])
    decisions = response.get("decisions")
    if response.get("same") is not True or not isinstance(decisions, int) or decisions <= 0:
        raise VerificationError(f"replay of {run_id} differs from the run: {response!r}")
    return decisions


def verify_versions_refuse(bundle_path: Path) -> str:
    """Path 1: default `versions=refuse` refuses on the lock difference."""
    print(f"[e2e] Path 1: versions=refuse with {bundle_path.name}", flush=True)
    proc = run_peppy(run_args(bundle_path), expected_code=EXIT_FAILED)
    feedback, outcome = parse_call_lines(proc.stdout)
    if outcome.get("outcome") != "failed":
        raise VerificationError(f"expected failed outcome on versions=refuse, got {outcome!r}")
    if outcome.get("failure_kind") != "run_refused":
        raise VerificationError(
            f"expected failure_kind 'run_refused', got {outcome.get('failure_kind')!r} ({outcome!r})"
        )
    diff_events = [event for event in feedback if event.get("event") == "differences"]
    if not diff_events:
        raise VerificationError(
            f"expected a 'differences' feedback event on versions=refuse, got {feedback!r}"
        )
    assert_lease_released(ROBOT_NAME)
    run_id = first_run_id(feedback)
    print(f"[e2e] Path 1 passed: run {run_id or '?'} refused with run_refused", flush=True)
    return run_id


def verify_attended_confirm_and_complete(
    bundle_path: Path,
    assumption_name: str = "cell_clear",
) -> str:
    """Path 2: `--set versions=warn`, pause at `to_confirm`, confirm from 2nd process, complete."""
    print(f"[e2e] Path 2: attended confirm and complete with {bundle_path.name}", flush=True)
    confirmed = False
    observed_run_id = ""
    saw_differences = False

    def handle_event(_proc: subprocess.Popen[bytes], event: dict[str, Any]) -> None:
        nonlocal confirmed, observed_run_id, saw_differences
        if event.get("run") and not observed_run_id:
            observed_run_id = event["run"]
        if event.get("event") == "differences":
            saw_differences = True
        if event.get("event") == "to_confirm" and not confirmed:
            run_id = event.get("run", "")
            if not run_id:
                raise VerificationError(f"to_confirm event missing run id: {event!r}")
            observed_run_id = run_id
            message = event.get("message", "")
            expected_cmd = (
                f"peppy node call {DIRECTOR_INSTANCE} confirm "
                f"--set run={run_id} --set assumption={assumption_name}"
            )
            if expected_cmd not in message:
                raise VerificationError(
                    f"to_confirm message did not print expected confirm command {expected_cmd!r}: "
                    f"{message!r}"
                )
            assert_lease_held(ROBOT_NAME, run_id)
            call_service(
                "confirm",
                ["--set", f"run={run_id}", "--set", f"assumption={assumption_name}"],
            )
            confirmed = True

    output = run_streaming_action(
        run_args(bundle_path, "versions=warn"),
        on_feedback=handle_event,
        expected_code=EXIT_COMPLETED,
    )

    if not saw_differences:
        raise VerificationError(f"expected 'differences' event under versions=warn: {output.feedback!r}")
    if not confirmed:
        raise VerificationError(f"run never emitted 'to_confirm': {output.feedback!r}")
    run_id = completed_run(output, observed_run_id)

    assert_lease_released(ROBOT_NAME)
    print(f"[e2e] Path 2 passed: run {run_id} confirmed, completed, and released {ROBOT_NAME}", flush=True)
    return run_id


def verify_sigint_abort(bundle_path: Path) -> str:
    """Path 3: send `SIGINT` mid-run after `arm.hold_mid_run` starts and verify clean abort."""
    print(f"[e2e] Path 3: mid-run SIGINT abort with {bundle_path.name}", flush=True)
    signalled = False
    observed_run_id = ""

    def handle_event(proc: subprocess.Popen[bytes], event: dict[str, Any]) -> None:
        nonlocal signalled, observed_run_id
        if event.get("run") and not observed_run_id:
            observed_run_id = event["run"]
        if (
            not signalled
            and event.get("event") == "step_starts"
            and event.get("step") == "arm.hold_mid_run"
        ):
            run_id = event.get("run", observed_run_id)
            if not run_id:
                raise VerificationError(f"step_starts missing run id: {event!r}")
            observed_run_id = run_id
            assert_lease_held(ROBOT_NAME, run_id)
            proc.send_signal(signal.SIGINT)
            signalled = True

    output = run_streaming_action(
        run_args(bundle_path, "versions=warn"),
        on_feedback=handle_event,
        expected_code=EXIT_CANCELLED,
    )

    if not signalled:
        raise VerificationError(
            f"run never reached step_starts for arm.hold_mid_run before ending: {output.feedback!r}"
        )
    if output.outcome.get("outcome") != "cancelled":
        raise VerificationError(f"expected cancelled outcome after SIGINT, got {output.outcome!r}")

    run_id, run_result = ended_run(output, observed_run_id)
    if run_result.get("ending") != "aborted":
        raise VerificationError(f"expected RunResult ending 'aborted', got {run_result!r}")

    assert_run_state(run_id, "aborted")

    journal_response = call_service("journal", ["--set", f"run={run_id}"])
    journal_text = journal_response.get("journal", "")
    if "open_gripper_safe" not in journal_text:
        raise VerificationError(
            f"expected safe_state step 'open_gripper_safe' in journal for {run_id}:\n{journal_text}"
        )

    assert_lease_released(ROBOT_NAME)
    print(f"[e2e] Path 3 passed: run {run_id} aborted cleanly on SIGINT, ran safe_state, and released {ROBOT_NAME}", flush=True)
    return run_id


# The stage events of path 4, which starts at `between`.
START_STAGE_EVENTS = [
    ("stage_skipped", STAGE_PREPARE, ""),
    ("stage_skipped", STAGE_HOLD, ""),
    ("stage_starts", STAGE_BETWEEN, ""),
    ("stage_ends", STAGE_BETWEEN, ""),
    ("stage_starts", STAGE_FINISH, ""),
    ("stage_ends", STAGE_FINISH, ""),
]


def verify_start_stage(bundle_path: Path) -> str:
    """Path 4: `--set start_stage=between` resets the robot, skips the earlier stages, and completes."""
    print(f"[e2e] Path 4: start_stage={STAGE_BETWEEN} with {bundle_path.name}", flush=True)
    output = run_streaming_action(
        run_args(bundle_path, "versions=warn", f"start_stage={STAGE_BETWEEN}"),
        on_feedback=ignore_feedback,
        expected_code=EXIT_COMPLETED,
    )

    settings = run_settings(output.feedback)
    if settings.get("start_stage") != STAGE_BETWEEN:
        raise VerificationError(
            f"expected start_stage {STAGE_BETWEEN!r} in the settings of run_starts, got {settings!r}"
        )
    assert_stage_events(output.feedback, START_STAGE_EVENTS, "start_stage run")
    assert_steps_started(
        output.feedback,
        ran=[STAGE_BETWEEN, STAGE_FINISH],
        skipped=[STAGE_PREPARE, STAGE_HOLD],
        context="start_stage run",
    )
    run_id = completed_run(output, first_run_id(output.feedback))
    assert_run_state(run_id, "completed")

    verify_journal(
        run_id,
        expected_stage_events=START_STAGE_EVENTS,
        expected_commands=[],
        expected_resets=1,
    )
    decisions = verify_replay(run_id)

    assert_lease_released(ROBOT_NAME)
    print(
        f"[e2e] Path 4 passed: run {run_id} reset {ROBOT_NAME}, skipped "
        f"{STAGE_PREPARE} and {STAGE_HOLD}, completed, replayed the same "
        f"({decisions} decisions), and released {ROBOT_NAME}",
        flush=True,
    )
    return run_id


# The stage events of path 5: up to the first suspension, of the jump back to
# `prepare` up to the second suspension, and of the jump forward to `finish`.
TO_FIRST_SUSPENSION = [
    ("stage_starts", STAGE_PREPARE, ""),
    ("stage_ends", STAGE_PREPARE, ""),
    ("stage_starts", STAGE_HOLD, ""),
]
BACK_TO_PREPARE = [
    ("stage_ends", STAGE_HOLD, FAILURE_RUN_SUSPENDED),
    ("stage_starts", STAGE_PREPARE, ""),
    ("stage_ends", STAGE_PREPARE, ""),
    ("stage_starts", STAGE_HOLD, ""),
]
FORWARD_TO_FINISH = [
    ("stage_ends", STAGE_HOLD, FAILURE_RUN_SUSPENDED),
    ("stage_skipped", STAGE_BETWEEN, ""),
    ("stage_starts", STAGE_FINISH, ""),
    ("stage_ends", STAGE_FINISH, ""),
]


def verify_suspend_and_jumps(bundle_path: Path) -> str:
    """Path 5: suspend in `hold`, jump back to `prepare`, suspend in `hold` again,
    then jump forward over `between` to `finish`, and verify the run completes.

    A failure once the run is known aborts the run, so it does not stay
    suspended with the lease of the robot.
    """
    print(f"[e2e] Path 5: suspend and jump_to_stage with {bundle_path.name}", flush=True)
    first = SuspendAtStep(step_name(STAGE_HOLD))
    try:
        started = follow_to_suspension(run_args(bundle_path, "versions=warn"), first, "run")
        decisions = verify_jumps_of_suspended_run(first.run_id, started)
    except Exception:
        if first.run_id:
            abort_quietly(first.run_id)
        raise

    run_id = first.run_id
    assert_lease_released(ROBOT_NAME)
    print(
        f"[e2e] Path 5 passed: run {run_id} suspended twice, jumped back to "
        f"{STAGE_PREPARE} and forward to {STAGE_FINISH}, reset {ROBOT_NAME} at each "
        f"jump, completed, replayed the same ({decisions} decisions), and released "
        f"{ROBOT_NAME}",
        flush=True,
    )
    return run_id


def verify_jumps_of_suspended_run(run_id: str, started: CallOutput) -> int:
    """Verify path 5 from the first suspension of `run_id` on, and return how many
    decisions its replay compared."""
    assert_stage_events(started.feedback, TO_FIRST_SUSPENSION, f"run {run_id} to its suspension")

    again = SuspendAtStep(step_name(STAGE_HOLD))
    back = follow_to_suspension(jump_args(run_id, STAGE_PREPARE), again, "jump back")
    if again.run_id != run_id:
        raise VerificationError(f"the jump back of {run_id} gave the events of {again.run_id}")
    assert_stage_events(back.feedback, BACK_TO_PREPARE, f"jump of {run_id} back to {STAGE_PREPARE}")

    forward = run_streaming_action(
        jump_args(run_id, STAGE_FINISH),
        on_feedback=ignore_feedback,
        expected_code=EXIT_COMPLETED,
    )
    assert_stage_events(
        forward.feedback, FORWARD_TO_FINISH, f"jump of {run_id} forward to {STAGE_FINISH}"
    )
    assert_steps_started(
        forward.feedback,
        ran=[STAGE_FINISH],
        skipped=[STAGE_BETWEEN],
        context=f"jump of {run_id} forward to {STAGE_FINISH}",
    )
    completed = completed_run(forward, run_id)
    if completed != run_id:
        raise VerificationError(f"the jump forward of {run_id} completed the run {completed}")
    assert_run_state(run_id, "completed")

    verify_journal(
        run_id,
        expected_stage_events=TO_FIRST_SUSPENSION + BACK_TO_PREPARE + FORWARD_TO_FINISH,
        expected_commands=[
            "suspend",
            f"jump_to_stage {STAGE_PREPARE}",
            "suspend",
            f"jump_to_stage {STAGE_FINISH}",
        ],
        expected_resets=2,
    )
    return verify_replay(run_id)


def append_summary(lines: list[str]) -> None:
    """Append verification summary lines to GITHUB_STEP_SUMMARY when set."""
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    with open(summary_path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def run_e2e(*, skip_launch: bool = False) -> None:
    """Launch `so101_simulation --with mujoco,workflow_control` and run all five checks."""
    launched = False
    try:
        if not skip_launch:
            print(f"[e2e] Launching {LAUNCHER_NAME} --with {LAUNCHER_WITH}", flush=True)
            # Stream directly to the job log so cold build progress stays visible and
            # diagnostics are preserved if the launch hits LAUNCH_TIMEOUT_S.
            launch = subprocess.run(
                [
                    "peppy",
                    "stack",
                    "launch",
                    LAUNCHER_NAME,
                    "--with",
                    LAUNCHER_WITH,
                    *BUILD_IDLE_TIMEOUT,
                ],
                timeout=LAUNCH_TIMEOUT_S,
                check=False,
            )
            if launch.returncode != EXIT_COMPLETED:
                raise VerificationError(
                    f"peppy stack launch exited {launch.returncode} (expected {EXIT_COMPLETED}); "
                    "its output is in the log above"
                )
            launched = True

        with tempfile.TemporaryDirectory(prefix="workflow-bundle-e2e-") as tmp:
            work_dir = Path(tmp)
            world = sample_world_document()
            confirm_bundle = write_workflow_bundle_archive(
                work_dir, attended_confirm_workflow(), world
            )
            abort_bundle = write_workflow_bundle_archive(
                work_dir, abort_mid_run_workflow(), world
            )
            stages_bundle = write_workflow_bundle_archive(
                work_dir, staged_jump_workflow(), world
            )

            refused_run = verify_versions_refuse(confirm_bundle)
            confirmed_run = verify_attended_confirm_and_complete(confirm_bundle)
            aborted_run = verify_sigint_abort(abort_bundle)
            start_stage_run = verify_start_stage(stages_bundle)
            jumped_run = verify_suspend_and_jumps(stages_bundle)

            append_summary(
                [
                    "### Workflow bundle end-to-end verification",
                    "",
                    f"- `versions=refuse` (default): refused with `run_refused` ({refused_run or 'refused'}) and released `{ROBOT_NAME}`.",
                    f"- `versions=warn` attended confirmation: paused at `to_confirm`, confirmed from second process, completed ({confirmed_run}), and released `{ROBOT_NAME}`.",
                    f"- Mid-run `SIGINT`: aborted cleanly ({aborted_run}), ran `safe_state` (`open_gripper_safe`), and released `{ROBOT_NAME}`.",
                    f"- `start_stage={STAGE_BETWEEN}`: reset `{ROBOT_NAME}` with `postures:v1.move_to_ready`, skipped `{STAGE_PREPARE}` and `{STAGE_HOLD}`, completed ({start_stage_run}), replayed the same, and released `{ROBOT_NAME}`.",
                    f"- `suspend` and `jump_to_stage`: suspended in `{STAGE_HOLD}`, jumped back to `{STAGE_PREPARE}`, suspended again, jumped forward over `{STAGE_BETWEEN}` to `{STAGE_FINISH}`, reset `{ROBOT_NAME}` at each jump, completed ({jumped_run}), replayed the same, and released `{ROBOT_NAME}`.",
                ]
            )
    finally:
        if launched:
            print("[e2e] Resetting stack", flush=True)
            subprocess.run(["peppy", "stack", "reset"], check=False, timeout=CALL_TIMEOUT_S)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify .workflow bundle execution through peppy node call workflow_director_inst."
    )
    parser.add_argument(
        "--skip-launch",
        action="store_true",
        help="Use an already-launched stack instead of launching and resetting so101_simulation.",
    )
    args = parser.parse_args(argv)
    run_e2e(skip_launch=args.skip_launch)
    return 0


if __name__ == "__main__":
    sys.exit(main())
