#!/usr/bin/env python3
"""End-to-end verification of `.workflow` bundle execution through `peppy node call`.

Builds `.workflow` zip archives in the exact flat layout that Peppy Platform
Studio exports (`bundle.json5`, staged `workflow.json5`, and
`files/<world>.<revision>.json5`, with RFC 8785 canonical JSON SHA-256 digests),
launches `so101_simulation --with mujoco,workflow_control`, and verifies three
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


def attended_confirm_workflow(
    name: str = "e2e_confirm",
    revision: int = 1,
    assumption_name: str = "cell_clear",
) -> dict[str, Any]:
    """Build a staged `workflow/v1` document that pauses for operator confirmation."""
    return {
        "workflow_schema": "workflow/v1",
        "manifest": {"name": name, "revision": revision},
        "task": {"objective": "Verify attended confirmation and gripper actuation on SO-101"},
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
        "assumptions": {
            assumption_name: {
                "says": "The simulated work cell is clear before moving the gripper",
            },
        },
        "success": "size(names.gripper_names) == 1",
        "safe_state": {
            "arm": [
                {
                    "id": "open_gripper_safe",
                    "timeout_s": 10,
                    "call": {
                        "member": "motion.move_gripper",
                        "args": {
                            "gripper_name": "gripper",
                            "opening": 1,
                            "max_effort": 0,
                            "settle_timeout_s": 5,
                        },
                    },
                },
            ],
        },
        "stages": [
            {
                "id": "actuate",
                "label": "Actuate the simulated SO-101 gripper",
                "actions": {
                    "arm": {
                        "tree": {
                            "id": "move_gripper",
                            "timeout_s": 30,
                            "call": {
                                "member": "motion.move_gripper",
                                "args": {
                                    "gripper_name": "gripper",
                                    "opening": 0.8,
                                    "max_effort": 0,
                                    "settle_timeout_s": 5,
                                },
                                "as": "moved",
                            },
                        },
                    },
                },
            },
        ],
    }


def abort_mid_run_workflow(
    name: str = "e2e_abort",
    revision: int = 1,
) -> dict[str, Any]:
    """Build a staged `workflow/v1` document that holds deterministically mid-run."""
    return {
        "workflow_schema": "workflow/v1",
        "manifest": {"name": name, "revision": revision},
        "task": {"objective": "Verify clean SIGINT abort and safe_state execution on SO-101"},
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
        "assumptions": {
            "has_gripper": {
                "says": "The robot reports one gripper",
                "check": "size(names.gripper_names) == 1",
            },
        },
        "success": "size(names.gripper_names) == 1",
        "safe_state": {
            "arm": [
                {
                    "id": "open_gripper_safe",
                    "timeout_s": 10,
                    "call": {
                        "member": "motion.move_gripper",
                        "args": {
                            "gripper_name": "gripper",
                            "opening": 1,
                            "max_effort": 0,
                            "settle_timeout_s": 5,
                        },
                    },
                },
            ],
        },
        "stages": [
            {
                "id": "hold",
                "label": "Move the gripper then wait mid-run for cancellation",
                "actions": {
                    "arm": {
                        "tree": {
                            "id": "hold_sequence",
                            "sequence": [
                                {
                                    "id": "close_gripper",
                                    "timeout_s": 30,
                                    "call": {
                                        "member": "motion.move_gripper",
                                        "args": {
                                            "gripper_name": "gripper",
                                            "opening": 0.2,
                                            "max_effort": 0,
                                            "settle_timeout_s": 5,
                                        },
                                    },
                                },
                                {
                                    "id": "hold_mid_run",
                                    "timeout_s": 120,
                                    "wait_until": "size(names.gripper_names) == 0",
                                    "poll_s": 0.5,
                                },
                            ],
                        },
                    },
                },
            },
        ],
    }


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


def fleet_leases_for(robot: str) -> list[dict[str, Any]]:
    """Return active fleet leases for `robot` from `peppy fleet list --json`."""
    proc = run_peppy(["fleet", "list", "--json"], expected_code=EXIT_COMPLETED)
    listing = json.loads(proc.stdout)
    return [lease for lease in listing.get("leases", []) if lease.get("robot") == robot]


def assert_lease_held(robot: str, run_id: str) -> None:
    """Assert that `workflow_director_inst` holds the active lease for `robot`."""
    leases = fleet_leases_for(robot)
    expected_name = f"run {run_id}"
    if len(leases) != 1:
        raise VerificationError(
            f"expected 1 lease on {robot!r} for {expected_name!r}, found {leases!r}"
        )
    lease = leases[0]
    if lease.get("holder") != DIRECTOR_INSTANCE or lease.get("name") != expected_name:
        raise VerificationError(
            f"unexpected lease on {robot!r}: {lease!r} "
            f"(expected holder={DIRECTOR_INSTANCE!r}, name={expected_name!r})"
        )


def assert_lease_released(robot: str) -> None:
    """Assert no lease remains on `robot` in fleet listing and director robots listing."""
    leases = fleet_leases_for(robot)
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


def verify_versions_refuse(bundle_path: Path) -> str:
    """Path 1: default `versions=refuse` refuses on the lock difference."""
    print(f"[e2e] Path 1: versions=refuse with {bundle_path.name}", flush=True)
    proc = run_peppy(
        ["node", "call", DIRECTOR_INSTANCE, "run", "--file", f"bundle=@{bundle_path}"],
        expected_code=EXIT_FAILED,
    )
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
    run_id = next((event.get("run", "") for event in feedback if event.get("run")), "")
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
        [
            "node",
            "call",
            DIRECTOR_INSTANCE,
            "run",
            "--file",
            f"bundle=@{bundle_path}",
            "--set",
            "versions=warn",
        ],
        on_feedback=handle_event,
        expected_code=EXIT_COMPLETED,
    )

    if not saw_differences:
        raise VerificationError(f"expected 'differences' event under versions=warn: {output.feedback!r}")
    if not confirmed:
        raise VerificationError(f"run never emitted 'to_confirm': {output.feedback!r}")
    if output.outcome.get("outcome") != "completed":
        raise VerificationError(f"expected completed outcome, got {output.outcome!r}")

    result_payload = output.outcome.get("result", {})
    run_id = result_payload.get("run", observed_run_id)
    run_result = json.loads(result_payload.get("result", "{}"))
    if run_result.get("ending") != "completed":
        raise VerificationError(f"expected RunResult ending 'completed', got {run_result!r}")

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
        [
            "node",
            "call",
            DIRECTOR_INSTANCE,
            "run",
            "--file",
            f"bundle=@{bundle_path}",
            "--set",
            "versions=warn",
        ],
        on_feedback=handle_event,
        expected_code=EXIT_CANCELLED,
    )

    if not signalled:
        raise VerificationError(
            f"run never reached step_starts for arm.hold_mid_run before ending: {output.feedback!r}"
        )
    if output.outcome.get("outcome") != "cancelled":
        raise VerificationError(f"expected cancelled outcome after SIGINT, got {output.outcome!r}")

    result_payload = output.outcome.get("result", {})
    run_id = result_payload.get("run", observed_run_id)
    run_result = json.loads(result_payload.get("result", "{}"))
    if run_result.get("ending") != "aborted":
        raise VerificationError(f"expected RunResult ending 'aborted', got {run_result!r}")

    status_response = call_service("status", ["--set", f"run={run_id}"])
    if status_response.get("state") != "aborted":
        raise VerificationError(
            f"expected director status 'aborted' for {run_id}, got {status_response!r}"
        )

    journal_response = call_service("journal", ["--set", f"run={run_id}"])
    journal_text = journal_response.get("journal", "")
    if "open_gripper_safe" not in journal_text:
        raise VerificationError(
            f"expected safe_state step 'open_gripper_safe' in journal for {run_id}:\n{journal_text}"
        )

    assert_lease_released(ROBOT_NAME)
    print(f"[e2e] Path 3 passed: run {run_id} aborted cleanly on SIGINT, ran safe_state, and released {ROBOT_NAME}", flush=True)
    return run_id


def append_summary(lines: list[str]) -> None:
    """Append verification summary lines to GITHUB_STEP_SUMMARY when set."""
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    with open(summary_path, "a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def run_e2e(*, skip_launch: bool = False) -> None:
    """Launch `so101_simulation --with mujoco,workflow_control` and run all three checks."""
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

            refused_run = verify_versions_refuse(confirm_bundle)
            completed_run = verify_attended_confirm_and_complete(confirm_bundle)
            aborted_run = verify_sigint_abort(abort_bundle)

            append_summary(
                [
                    "### Workflow bundle end-to-end verification",
                    "",
                    f"- `versions=refuse` (default): refused with `run_refused` ({refused_run or 'refused'}) and released `{ROBOT_NAME}`.",
                    f"- `versions=warn` attended confirmation: paused at `to_confirm`, confirmed from second process, completed ({completed_run}), and released `{ROBOT_NAME}`.",
                    f"- Mid-run `SIGINT`: aborted cleanly ({aborted_run}), ran `safe_state` (`open_gripper_safe`), and released `{ROBOT_NAME}`.",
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
