import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import workflow_bundle_e2e as e2e


def stack_listing(leases: list[dict]) -> str:
    return json.dumps({"core_nodes": [{"leases": None}, {"leases": leases}]})


class StackLeasesTest(unittest.TestCase):
    def test_participants_alone_cannot_confirm_release(self) -> None:
        output = json.dumps({"core_nodes": [{"leases": None}]})
        with patch.object(e2e, "run_peppy") as run:
            run.return_value.stdout = output
            with self.assertRaisesRegex(e2e.VerificationError, "no lease data"):
                e2e.assert_lease_released("alpha")


class FakeStreamingProcess:
    """Pipe-backed stand-in for `subprocess.Popen` yielding scripted JSON lines.

    Writes every initial line in one OS pipe write so tests exercise `LineReader`
    when multiple JSON lines arrive in a single chunk.
    """

    def __init__(
        self,
        lines_before_signal: list[dict],
        lines_after_signal: list[dict] | None = None,
        returncode: int = 0,
    ) -> None:
        r_fd, w_fd = os.pipe()
        self.stdout = os.fdopen(r_fd, "rb", buffering=0)
        self._w_fd: int | None = w_fd
        self._after_signal = list(lines_after_signal or [])
        self.returncode = returncode
        self.signals_received: list[int] = []
        self.killed = False

        initial = "".join(json.dumps(item) + "\n" for item in lines_before_signal).encode("utf-8")
        if initial:
            os.write(w_fd, initial)
        if not self._after_signal:
            self._close_write_end()

    def _close_write_end(self) -> None:
        if self._w_fd is not None:
            os.close(self._w_fd)
            self._w_fd = None

    def send_signal(self, sig: int) -> None:
        self.signals_received.append(sig)
        if self._w_fd is not None and self._after_signal:
            payload = "".join(
                json.dumps(item) + "\n" for item in self._after_signal
            ).encode("utf-8")
            os.write(self._w_fd, payload)
            self._after_signal.clear()
        self._close_write_end()

    def poll(self) -> int | None:
        return None if self._w_fd is not None else self.returncode

    def wait(self, timeout: float | None = None) -> int:
        self._close_write_end()
        return self.returncode

    def kill(self) -> None:
        self.killed = True
        self._close_write_end()


class CanonicalJsonAndArchiveTests(unittest.TestCase):
    def test_matches_documents_core_digest_vector(self) -> None:
        tree = {"b": [1, 2.5], "a": "x"}
        self.assertEqual(e2e.canonical_json(tree), '{"a":"x","b":[1,2.5]}')
        self.assertEqual(
            e2e.document_digest(tree),
            "66efddae6a97500318e4c6cdc4bc04149f340a165a7ef2d830393048b67b7a31",
        )

    def test_key_order_and_integer_float_spelling_produce_same_digest(self) -> None:
        one = e2e.document_digest({"a": 1, "b": {"d": 1.0, "c": 2}})
        other = e2e.document_digest({"b": {"c": 2, "d": 1}, "a": 1})
        self.assertEqual(one, other)
        self.assertEqual(e2e.canonical_json({"flag": True, "zero": -0.0}), '{"flag":true,"zero":0}')

    def test_rejects_non_finite_floats(self) -> None:
        for bad in (float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                e2e.canonical_json(bad)

    def test_formats_rfc8785_float_edge_cases(self) -> None:
        cases = {
            0.0: "0",
            -0.0: "0",
            1e-6: "0.000001",
            1e-7: "1e-7",
            -1.5e-7: "-1.5e-7",
            1e20: "100000000000000000000",
            1e21: "1e+21",
            123456789012345680000.0: "123456789012345680000",
            9007199254740992.0: "9007199254740992",
            5e-324: "5e-324",
            333333333.33333329: "333333333.3333333",
        }
        for value, expected in cases.items():
            self.assertEqual(e2e.canonical_json(value), expected, msg=f"value={value!r}")

    def test_writes_flat_deterministic_workflow_archive_with_valid_digests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workflow = e2e.attended_confirm_workflow()
            world = e2e.sample_world_document()

            first = e2e.write_workflow_bundle_archive(root, workflow, world)
            first_bytes = first.read_bytes()
            code = hashlib.sha256(first_bytes).hexdigest()[:8]
            self.assertEqual(first.name, f"e2e_confirm.1.{code}.workflow")

            second_dir = root / "second"
            second_dir.mkdir()
            second = e2e.write_workflow_bundle_archive(second_dir, workflow, world)
            self.assertEqual(first_bytes, second.read_bytes())

            with zipfile.ZipFile(first, "r") as archive:
                self.assertEqual(
                    archive.namelist(),
                    ["bundle.json5", "workflow.json5", "files/e2e_world.1.json5"],
                )
                for info in archive.infolist():
                    self.assertEqual(info.compress_type, zipfile.ZIP_DEFLATED)
                    self.assertEqual(info.date_time, e2e.ARCHIVE_TIMESTAMP)
                    self.assertEqual(info.external_attr >> 16, e2e.ARCHIVE_FILE_MODE)

                bundle_doc = json.loads(archive.read("bundle.json5").decode("utf-8"))
                workflow_doc = json.loads(archive.read("workflow.json5").decode("utf-8"))
                world_doc = json.loads(archive.read("files/e2e_world.1.json5").decode("utf-8"))

            self.assertEqual(bundle_doc["workflow_schema"], "workflow_bundle/v1")
            self.assertEqual(bundle_doc["workflow"]["name"], "e2e_confirm")
            self.assertEqual(bundle_doc["workflow"]["revision"], 1)
            self.assertEqual(bundle_doc["workflow"]["digest"], e2e.document_digest(workflow_doc))
            self.assertEqual(len(bundle_doc["files"]), 1)
            self.assertEqual(bundle_doc["files"][0]["path"], "files/e2e_world.1.json5")
            self.assertEqual(bundle_doc["files"][0]["digest"], e2e.document_digest(world_doc))
            self.assertEqual(bundle_doc["lock"]["peppy"], "0.0.0-e2e-lock")

    def test_workflows_use_staged_workflow_v1_and_safe_state(self) -> None:
        for builder in (
            e2e.attended_confirm_workflow,
            e2e.abort_mid_run_workflow,
            e2e.staged_jump_workflow,
        ):
            doc = builder()
            self.assertEqual(doc["workflow_schema"], "workflow/v1")
            self.assertNotIn("actions", doc)
            self.assertGreaterEqual(len(doc["stages"]), 1)
            self.assertIn("arm", doc["safe_state"])

    def test_staged_jump_workflow_has_four_stages_of_one_arm_step(self) -> None:
        doc = e2e.staged_jump_workflow()
        self.assertEqual(
            [stage["id"] for stage in doc["stages"]],
            [e2e.STAGE_PREPARE, e2e.STAGE_HOLD, e2e.STAGE_BETWEEN, e2e.STAGE_FINISH],
        )
        for stage in doc["stages"]:
            self.assertEqual(list(stage["actions"]), ["arm"])
            self.assertEqual(stage["actions"]["arm"]["tree"]["id"], e2e.STAGE_STEPS[stage["id"]])
            self.assertTrue(1 <= len(stage["label"]) <= 120)
        hold = doc["stages"][1]["actions"]["arm"]["tree"]
        self.assertEqual(hold["wait_until"], "false")
        self.assertEqual(doc["assumptions"]["has_gripper"]["check"], "size(names.gripper_names) == 1")
        self.assertEqual(doc["success"], "size(names.gripper_names) == 1")
        self.assertEqual(e2e.step_name(e2e.STAGE_HOLD), "arm.hold_for_suspend")
        # No assumption without a check, so a run needs no confirmation.
        self.assertTrue(all("check" in item for item in doc["assumptions"].values()))
        step_ids = [stage["actions"]["arm"]["tree"]["id"] for stage in doc["stages"]]
        step_ids += [step["id"] for step in doc["safe_state"]["arm"]]
        self.assertEqual(len(step_ids), len(set(step_ids)), "step ids are unique for the role")


class CallParsingTests(unittest.TestCase):
    def test_parses_feedback_and_outcome(self) -> None:
        raw = "\n".join(
            [
                json.dumps({"feedback": {"run": "r1", "event": "run_starts"}}),
                json.dumps({"outcome": "completed", "result": {"run": "r1", "result": "{}"}}),
            ]
        )
        feedback, outcome = e2e.parse_call_lines(raw)
        self.assertEqual(len(feedback), 1)
        self.assertEqual(outcome["outcome"], "completed")

    def test_rejects_missing_or_duplicate_outcome(self) -> None:
        with self.assertRaises(e2e.VerificationError):
            e2e.parse_call_lines(json.dumps({"feedback": {"event": "run_starts"}}))
        with self.assertRaises(e2e.VerificationError):
            e2e.parse_call_lines(
                json.dumps({"outcome": "completed"}) + "\n" + json.dumps({"outcome": "failed"})
            )


class VerificationPathsTests(unittest.TestCase):
    def _completed_proc(self, stdout: str, returncode: int = 0) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], returncode, stdout, "")

    def test_path1_versions_refuse(self) -> None:
        refuse_stdout = "\n".join(
            [
                json.dumps({"feedback": {"run": "r1", "event": "run_starts"}}),
                json.dumps({"feedback": {"run": "r1", "event": "differences", "details": "[]"}}),
                json.dumps(
                    {
                        "outcome": "failed",
                        "failure_kind": "run_refused",
                        "message": "1 difference from the lock",
                    }
                ),
            ]
        )
        stack_free = stack_listing([])
        robots_free = json.dumps(
            {
                "outcome": "completed",
                "response": {
                    "halted": False,
                    "robots": [{"name": "alpha", "lease_holder": "", "lease_name": ""}],
                },
            }
        )

        def fake_run(cmd, **_kwargs):
            if cmd[:4] == ["peppy", "node", "call", "workflow_director_inst"] and cmd[4] == "run":
                return self._completed_proc(refuse_stdout, returncode=e2e.EXIT_FAILED)
            if cmd == ["peppy", "stack", "list", "--json"]:
                return self._completed_proc(stack_free)
            if cmd[:5] == ["peppy", "node", "call", "workflow_director_inst", "robots"]:
                return self._completed_proc(robots_free)
            raise AssertionError(f"unexpected command: {cmd}")

        with patch.object(e2e.subprocess, "run", side_effect=fake_run):
            run_id = e2e.verify_versions_refuse(Path("/tmp/example.workflow"))
        self.assertEqual(run_id, "r1")

    def test_path2_attended_confirm_and_complete(self) -> None:
        leased = True
        confirm_calls: list[list[str]] = []

        fake_proc = FakeStreamingProcess(
            lines_before_signal=[
                {"feedback": {"run": "r2", "event": "run_starts"}},
                {"feedback": {"run": "r2", "event": "differences", "details": "[]"}},
                {
                    "feedback": {
                        "run": "r2",
                        "event": "to_confirm",
                        "message": (
                            "peppy node call workflow_director_inst confirm "
                            "--set run=r2 --set assumption=cell_clear"
                        ),
                    }
                },
                {
                    "outcome": "completed",
                    "result": {"run": "r2", "result": json.dumps({"ending": "completed"})},
                },
            ],
            returncode=e2e.EXIT_COMPLETED,
        )

        def fake_run(cmd, **_kwargs):
            nonlocal leased
            if cmd[:5] == ["peppy", "node", "call", "workflow_director_inst", "confirm"]:
                confirm_calls.append(cmd)
                leased = False
                return self._completed_proc(
                    json.dumps({"outcome": "completed", "response": {}})
                )
            if cmd == ["peppy", "stack", "list", "--json"]:
                leases = (
                    [{"robot": "alpha", "holder": "workflow_director_inst", "name": "run r2", "open": False}]
                    if leased
                    else []
                )
                return self._completed_proc(stack_listing(leases))
            if cmd[:5] == ["peppy", "node", "call", "workflow_director_inst", "robots"]:
                return self._completed_proc(
                    json.dumps(
                        {
                            "outcome": "completed",
                            "response": {
                                "robots": [{"name": "alpha", "lease_holder": "", "lease_name": ""}]
                            },
                        }
                    )
                )
            raise AssertionError(f"unexpected command: {cmd}")

        with (
            patch.object(e2e.subprocess, "Popen", return_value=fake_proc),
            patch.object(e2e.subprocess, "run", side_effect=fake_run),
        ):
            run_id = e2e.verify_attended_confirm_and_complete(Path("/tmp/example.workflow"))

        self.assertEqual(run_id, "r2")
        self.assertEqual(len(confirm_calls), 1)

    def test_path3_sigint_abort_runs_safe_state_and_releases_lease(self) -> None:
        leased = True

        fake_proc = FakeStreamingProcess(
            lines_before_signal=[
                {"feedback": {"run": "r3", "event": "run_starts"}},
                {"feedback": {"run": "r3", "event": "step_starts", "step": "arm.close_gripper"}},
                {"feedback": {"run": "r3", "event": "step_starts", "step": "arm.hold_mid_run"}},
            ],
            lines_after_signal=[
                {"feedback": {"run": "r3", "event": "run_ends"}},
                {
                    "outcome": "cancelled",
                    "reason": "cancelled",
                    "result": {"run": "r3", "result": json.dumps({"ending": "aborted"})},
                },
            ],
            returncode=e2e.EXIT_CANCELLED,
        )

        orig_send = fake_proc.send_signal

        def release_on_signal(sig: int) -> None:
            nonlocal leased
            orig_send(sig)
            leased = False

        fake_proc.send_signal = release_on_signal  # type: ignore[method-assign]

        def fake_run(cmd, **_kwargs):
            if cmd == ["peppy", "stack", "list", "--json"]:
                leases = (
                    [{"robot": "alpha", "holder": "workflow_director_inst", "name": "run r3", "open": False}]
                    if leased
                    else []
                )
                return self._completed_proc(stack_listing(leases))
            if cmd[:5] == ["peppy", "node", "call", "workflow_director_inst", "status"]:
                return self._completed_proc(
                    json.dumps({"outcome": "completed", "response": {"state": "aborted"}})
                )
            if cmd[:5] == ["peppy", "node", "call", "workflow_director_inst", "journal"]:
                return self._completed_proc(
                    json.dumps(
                        {
                            "outcome": "completed",
                            "response": {
                                "journal": '{"step":"arm.open_gripper_safe","event":"step_starts"}\n'
                            },
                        }
                    )
                )
            if cmd[:5] == ["peppy", "node", "call", "workflow_director_inst", "robots"]:
                return self._completed_proc(
                    json.dumps(
                        {
                            "outcome": "completed",
                            "response": {
                                "robots": [{"name": "alpha", "lease_holder": "", "lease_name": ""}]
                            },
                        }
                    )
                )
            raise AssertionError(f"unexpected command: {cmd}")

        with (
            patch.object(e2e.subprocess, "Popen", return_value=fake_proc),
            patch.object(e2e.subprocess, "run", side_effect=fake_run),
        ):
            run_id = e2e.verify_sigint_abort(Path("/tmp/abort.workflow"))

        self.assertEqual(run_id, "r3")
        self.assertEqual(fake_proc.signals_received, [signal.SIGINT])

    def test_line_reader_handles_batched_lines_split_utf8_and_timeout(self) -> None:
        r_fd, w_fd = os.pipe()
        with os.fdopen(r_fd, "rb", buffering=0) as stream:
            reader = e2e.LineReader(stream)
            # Two lines in one write plus a split multi-byte UTF-8 character across writes.
            euro = "€".encode("utf-8")
            os.write(w_fd, b'{"a":1}\n{"b":2}\n' + euro[:1])
            self.assertEqual(reader.read_line(5.0), '{"a":1}\n')
            self.assertEqual(reader.read_line(5.0), '{"b":2}\n')

            os.write(w_fd, euro[1:] + b"tail")
            os.close(w_fd)
            self.assertEqual(reader.read_line(5.0), "€tail")
            self.assertEqual(reader.read_line(5.0), "")

        r_idle, w_idle = os.pipe()
        try:
            with os.fdopen(r_idle, "rb", buffering=0) as idle_stream:
                idle_reader = e2e.LineReader(idle_stream)
                with patch.object(e2e.select, "select", return_value=([], [], [])):
                    with self.assertRaises(e2e.VerificationError):
                        idle_reader.read_line(5.0)
        finally:
            os.close(w_idle)

    def test_streaming_action_drains_large_stderr_and_batched_stdout(self) -> None:
        child_code = (
            "import json, os, sys; "
            "sys.stderr.write('x' * 131072); sys.stderr.flush(); "
            "os.write(1, (json.dumps({'feedback': {'event': 'step_starts', 'step': 's1'}}) + '\\n' + "
            "json.dumps({'feedback': {'event': 'step_starts', 'step': 's2'}}) + '\\n' + "
            "json.dumps({'outcome': 'completed', 'result': {}}) + '\\n').encode('utf-8'))"
        )
        real_popen = subprocess.Popen

        def spawn_python(_cmd, **kwargs):
            return real_popen([sys.executable, "-c", child_code], **kwargs)

        seen_steps: list[str] = []
        with patch.object(e2e.subprocess, "Popen", side_effect=spawn_python):
            output = e2e.run_streaming_action(
                ["unused"],
                on_feedback=lambda _proc, event: seen_steps.append(event["step"]),
                expected_code=0,
            )

        self.assertEqual(seen_steps, ["s1", "s2"])
        self.assertEqual(output.outcome["outcome"], "completed")
        self.assertEqual(len(output.stderr), 131072)

    def test_run_e2e_resets_stack_on_failure(self) -> None:
        calls: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            calls.append(cmd)
            return self._completed_proc("")

        with (
            patch.object(e2e.subprocess, "run", side_effect=fake_run),
            patch.object(e2e, "verify_versions_refuse", side_effect=e2e.VerificationError("boom")),
        ):
            with self.assertRaises(e2e.VerificationError):
                e2e.run_e2e()

        self.assertIn(
            [
                "peppy",
                "stack",
                "launch",
                "so101_simulation",
                "--with",
                "mujoco,workflow_control",
                *e2e.BUILD_IDLE_TIMEOUT,
            ],
            calls,
        )
        self.assertIn(["peppy", "stack", "reset"], calls)

    def test_run_e2e_raises_on_launch_failure_without_reset(self) -> None:
        calls: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            calls.append(cmd)
            return self._completed_proc("", returncode=1)

        with patch.object(e2e.subprocess, "run", side_effect=fake_run):
            with self.assertRaises(e2e.VerificationError):
                e2e.run_e2e()

        self.assertEqual(len(calls), 1)
        self.assertNotIn(["peppy", "stack", "reset"], calls)


def completed_proc(stdout: str, returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], returncode, stdout, "")


def service_proc(response: dict) -> subprocess.CompletedProcess[str]:
    return completed_proc(json.dumps({"outcome": "completed", "response": response}))


def feedback_line(
    run: str,
    event: str,
    step: str = "",
    failure_kind: str = "",
    details: str = "",
) -> dict:
    return {
        "feedback": {
            "run": run,
            "role": "",
            "event": event,
            "step": step,
            "failure_kind": failure_kind,
            "message": "",
            "details": details,
        }
    }


def completed_outcome(run: str) -> dict:
    return {
        "outcome": "completed",
        "result": {"run": run, "result": json.dumps({"ending": "completed"})},
    }


SUSPENDED_OUTCOME = {
    "outcome": "failed",
    "failure_kind": "run_suspended",
    "message": "the run is suspended",
}

START_STAGE_EVENTS = e2e.START_STAGE_EVENTS
TO_FIRST_SUSPENSION = e2e.TO_FIRST_SUSPENSION
BACK_TO_PREPARE = e2e.BACK_TO_PREPARE
FORWARD_TO_FINISH = e2e.FORWARD_TO_FINISH
ABORT_R5 = ["peppy", "node", "call", "workflow_director_inst", "abort", "--set", "run=r5"]

JUMP_COMMANDS = [
    "suspend",
    f"jump_to_stage {e2e.STAGE_PREPARE}",
    "suspend",
    f"jump_to_stage {e2e.STAGE_FINISH}",
]


class JournalText:
    """Builds the JSON Lines text of a journal, as `workflow_director` writes it.

    A record with no `run_ns` comes 1 ms after the record before it on the run clock.
    """

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.run_ns = 5_000_000_000

    def add(self, kind: str, body: dict, *, run_ns: int | None = None) -> "JournalText":
        if run_ns is None:
            self.run_ns += 1_000_000
            run_ns = self.run_ns
        record = {"seq": len(self.lines), "run_ns": run_ns, "wall_ns": 1, "type": kind, "body": body}
        self.lines.append(json.dumps(record))
        return self

    def event(
        self,
        kind: str,
        step: str = "",
        failure_kind: str = "",
        *,
        run_ns: int | None = None,
    ) -> "JournalText":
        body = {
            "role": "",
            "event": kind,
            "step": step,
            "failure_kind": failure_kind,
            "message": "",
            "details": {},
        }
        return self.add("event", body, run_ns=run_ns)

    def stages(self, events: list[tuple[str, str, str]]) -> "JournalText":
        for kind, stage, failure_kind in events:
            self.event(kind, stage, failure_kind)
        return self

    def command(self, command: str, **fields: str) -> "JournalText":
        return self.add("command", {"queued": False, "command": command, **fields})

    def reset(
        self,
        *,
        end: object = None,
        request: dict | None = None,
        role: str = "arm",
    ) -> "JournalText":
        body = {
            "index": 0,
            "role": role,
            "contract": "postures:v1",
            "member": "move_to_ready",
            "instance": "alpha_backbone_inst",
            "request": {"duration_s": 0.0} if request is None else request,
            "end": {"completed": {}} if end is None else end,
        }
        return self.add("call", body)

    def pre_engine(self) -> "JournalText":
        self.add("opened", {"request": {}}, run_ns=0)
        self.event("run_starts", run_ns=0)
        self.event("differences", run_ns=0)
        return self.add("planned", {"run_ns": self.run_ns})

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def start_stage_journal() -> JournalText:
    journal = JournalText().pre_engine().reset().event("actions_start")
    return journal.stages(START_STAGE_EVENTS).event("run_ends")


def jump_journal() -> JournalText:
    journal = JournalText().pre_engine().event("actions_start").stages(TO_FIRST_SUSPENSION)
    journal.command("suspend").event("lane_suspends").event("run_suspends")
    journal.command("jump_to_stage", stage=e2e.STAGE_PREPARE).reset().stages(BACK_TO_PREPARE)
    journal.command("suspend").event("lane_suspends").event("run_suspends")
    journal.command("jump_to_stage", stage=e2e.STAGE_FINISH).reset().stages(FORWARD_TO_FINISH)
    return journal.event("run_ends")


class FakeDirector:
    """Answers the `peppy` commands a path runs besides its streaming goal.

    `lease` is the lease of `alpha` for the run: `None` with no lease, else whether it
    is open for a take-over. A `suspend` opens it, as a suspension of the run does, and
    an `abort` releases it.
    """

    def __init__(self, run_id: str, *, journal: str = "", replay: dict | None = None) -> None:
        self.run_id = run_id
        self.journal = journal
        self.replay = replay or {"same": True, "decisions": 17, "difference": ""}
        self.lease: bool | None = None
        self.suspend_calls: list[list[str]] = []
        self.abort_calls: list[list[str]] = []

    def run(self, cmd: list[str], **_kwargs) -> subprocess.CompletedProcess[str]:
        if cmd == ["peppy", "stack", "list", "--json"]:
            leases = (
                []
                if self.lease is None
                else [
                    {
                        "robot": "alpha",
                        "holder": "workflow_director_inst",
                        "name": f"run {self.run_id}",
                        "open": self.lease,
                    }
                ]
            )
            return completed_proc(stack_listing(leases))
        if cmd[:4] != ["peppy", "node", "call", "workflow_director_inst"]:
            raise AssertionError(f"unexpected command: {cmd}")
        member = cmd[4]
        if member == "robots":
            return service_proc({"robots": [{"name": "alpha", "lease_holder": "", "lease_name": ""}]})
        if member == "status":
            return service_proc({"state": "completed", "details": "{}"})
        if member == "journal":
            return service_proc({"journal": self.journal})
        if member == "replay":
            return service_proc(self.replay)
        if member == "suspend":
            self.suspend_calls.append(cmd)
            self.lease = True
            return service_proc({})
        if member == "abort":
            self.abort_calls.append(cmd)
            self.lease = None
            return completed_proc(json.dumps({"outcome": "cancelled", "reason": "aborted"}), 5)
        raise AssertionError(f"unexpected command: {cmd}")


class JournalAndReplayTests(unittest.TestCase):
    def verify(self, journal: JournalText, **expected) -> None:
        with patch.object(e2e, "call_service", return_value={"journal": journal.text()}):
            e2e.verify_journal("r5", **expected)

    def verify_jump_journal(self, journal: JournalText) -> None:
        self.verify(
            journal,
            expected_stage_events=TO_FIRST_SUSPENSION + BACK_TO_PREPARE + FORWARD_TO_FINISH,
            expected_commands=JUMP_COMMANDS,
            expected_resets=2,
        )

    def test_accepts_the_journals_of_the_start_stage_and_jump_runs(self) -> None:
        self.verify(
            start_stage_journal(),
            expected_stage_events=START_STAGE_EVENTS,
            expected_commands=[],
            expected_resets=1,
        )
        self.verify_jump_journal(jump_journal())

    def test_engine_events_at_the_same_instant_are_accepted(self) -> None:
        journal = JournalText().pre_engine()
        journal.event("actions_start", run_ns=journal.run_ns)
        journal.stages(START_STAGE_EVENTS[:2])
        journal.event("stage_starts", e2e.STAGE_BETWEEN, run_ns=journal.run_ns)
        e2e.assert_engine_event_times([json.loads(line) for line in journal.lines], "r5")

    def test_rejects_an_engine_event_at_zero_or_back_in_time(self) -> None:
        at_zero = JournalText().pre_engine().event("actions_start", run_ns=0)
        back = JournalText().pre_engine().event("actions_start").event("stage_starts", run_ns=1)
        for journal in (at_zero, back):
            with self.assertRaises(e2e.VerificationError):
                e2e.assert_engine_event_times([json.loads(line) for line in journal.lines], "r5")

    def test_rejects_a_journal_whose_stage_events_differ(self) -> None:
        journal = JournalText().pre_engine().event("actions_start").stages(TO_FIRST_SUSPENSION)
        journal.command("suspend").command("jump_to_stage", stage=e2e.STAGE_PREPARE).reset()
        journal.stages(BACK_TO_PREPARE[1:])
        with self.assertRaisesRegex(e2e.VerificationError, "expected stage events"):
            self.verify(
                journal,
                expected_stage_events=TO_FIRST_SUSPENSION + BACK_TO_PREPARE,
                expected_commands=JUMP_COMMANDS[:2],
                expected_resets=1,
            )

    def test_rejects_a_journal_with_other_commands(self) -> None:
        journal = jump_journal().command("resume")
        with self.assertRaisesRegex(e2e.VerificationError, "expected commands"):
            self.verify_jump_journal(journal)

    def test_commands_of_the_director_are_not_commands_of_a_person(self) -> None:
        journal = jump_journal().command("fault", role="arm")
        self.verify_jump_journal(journal)

    def test_rejects_a_missing_failed_or_slow_reset(self) -> None:
        missing = JournalText().pre_engine().event("actions_start").stages(START_STAGE_EVENTS)
        failed = JournalText().pre_engine().reset(end={"failed": {"kind": "timeout"}})
        slow = JournalText().pre_engine().reset(request={"duration_s": 2.0})
        other_role = JournalText().pre_engine().reset(role="gripper")
        for journal in (missing, failed, slow, other_role):
            for kind, stage, failure_kind in START_STAGE_EVENTS:
                if journal is not missing:
                    journal.event(kind, stage, failure_kind)
            with self.assertRaisesRegex(e2e.VerificationError, "move_to_ready"):
                self.verify(
                    journal,
                    expected_stage_events=START_STAGE_EVENTS,
                    expected_commands=[],
                    expected_resets=1,
                )

    def test_rejects_invalid_journal_json(self) -> None:
        with patch.object(e2e, "call_service", return_value={"journal": "{\n"}):
            with self.assertRaisesRegex(e2e.VerificationError, "line 1 of the journal of r5"):
                e2e.read_journal("r5")

    def test_replay_returns_its_decisions_and_rejects_a_difference(self) -> None:
        with patch.object(
            e2e, "call_service", return_value={"same": True, "decisions": 17, "difference": ""}
        ) as call:
            self.assertEqual(e2e.verify_replay("r5"), 17)
        call.assert_called_once_with("replay", ["--set", "run=r5"])

        for response in (
            {"same": False, "decisions": 9, "difference": '{"journal":"a","replay":"b"}'},
            {"same": True, "decisions": 0, "difference": ""},
        ):
            with patch.object(e2e, "call_service", return_value=response):
                with self.assertRaisesRegex(e2e.VerificationError, "replay of r5 differs"):
                    e2e.verify_replay("r5")


class StageEventHelperTests(unittest.TestCase):
    def test_stage_events_keep_their_order_and_failure_kind(self) -> None:
        events = [
            feedback_line("r5", "stage_starts", e2e.STAGE_PREPARE)["feedback"],
            feedback_line("r5", "step_starts", "arm.close_part_way")["feedback"],
            feedback_line("r5", "stage_ends", e2e.STAGE_HOLD, "run_suspended")["feedback"],
            feedback_line("r5", "stage_skipped", e2e.STAGE_BETWEEN)["feedback"],
        ]
        self.assertEqual(
            e2e.stage_events(events),
            [
                ("stage_starts", e2e.STAGE_PREPARE, ""),
                ("stage_ends", e2e.STAGE_HOLD, "run_suspended"),
                ("stage_skipped", e2e.STAGE_BETWEEN, ""),
            ],
        )

    def test_rejects_a_step_of_a_skipped_stage_that_starts(self) -> None:
        feedback = [
            feedback_line("r4", "step_starts", e2e.step_name(e2e.STAGE_BETWEEN))["feedback"],
            feedback_line("r4", "step_starts", e2e.step_name(e2e.STAGE_FINISH))["feedback"],
        ]
        e2e.assert_steps_started(
            feedback, ran=[e2e.STAGE_FINISH], skipped=[e2e.STAGE_PREPARE], context="ok"
        )
        with self.assertRaisesRegex(e2e.VerificationError, "arm.open_half_way"):
            e2e.assert_steps_started(
                feedback, ran=[e2e.STAGE_FINISH], skipped=[e2e.STAGE_BETWEEN], context="skip"
            )
        with self.assertRaisesRegex(e2e.VerificationError, "arm.close_part_way"):
            e2e.assert_steps_started(
                feedback, ran=[e2e.STAGE_PREPARE], skipped=[], context="missing"
            )

    def test_lease_held_checks_whether_it_is_open(self) -> None:
        director = FakeDirector("r5")
        director.lease = True
        with patch.object(e2e.subprocess, "run", side_effect=director.run):
            e2e.assert_lease_held("alpha", "r5", open_for_take_over=True)
            with self.assertRaisesRegex(e2e.VerificationError, "open=False"):
                e2e.assert_lease_held("alpha", "r5")


class StartStageAndJumpPathTests(unittest.TestCase):
    def start_stage_proc(self, events: list[tuple[str, str, str]]) -> FakeStreamingProcess:
        settings = json.dumps({"versions": "warn", "start_stage": e2e.STAGE_BETWEEN})
        lines = [
            feedback_line("r4", "run_starts", details=settings),
            feedback_line("r4", "differences", details="[]"),
            feedback_line("r4", "actions_start"),
        ]
        for kind, stage, failure_kind in events:
            lines.append(feedback_line("r4", kind, stage, failure_kind))
            if kind == "stage_starts":
                lines.append(feedback_line("r4", "step_starts", e2e.step_name(stage)))
        lines += [feedback_line("r4", "run_ends"), completed_outcome("r4")]
        return FakeStreamingProcess(lines_before_signal=lines, returncode=e2e.EXIT_COMPLETED)

    def test_path4_start_stage_resets_skips_and_completes(self) -> None:
        director = FakeDirector("r4", journal=start_stage_journal().text())
        popen_cmds: list[list[str]] = []

        def popen(cmd, **_kwargs):
            popen_cmds.append(cmd)
            return self.start_stage_proc(START_STAGE_EVENTS)

        with (
            patch.object(e2e.subprocess, "Popen", side_effect=popen),
            patch.object(e2e.subprocess, "run", side_effect=director.run),
        ):
            run_id = e2e.verify_start_stage(Path("/tmp/stages.workflow"))

        self.assertEqual(run_id, "r4")
        self.assertEqual(
            popen_cmds,
            [
                [
                    "peppy",
                    "node",
                    "call",
                    "workflow_director_inst",
                    "run",
                    "--file",
                    "bundle=@/tmp/stages.workflow",
                    "--set",
                    "versions=warn",
                    "--set",
                    "start_stage=between",
                ]
            ],
        )

    def test_path4_rejects_a_run_that_does_not_skip_the_earlier_stages(self) -> None:
        director = FakeDirector("r4", journal=start_stage_journal().text())
        events = START_STAGE_EVENTS[2:]
        with (
            patch.object(e2e.subprocess, "Popen", return_value=self.start_stage_proc(events)),
            patch.object(e2e.subprocess, "run", side_effect=director.run),
        ):
            with self.assertRaisesRegex(e2e.VerificationError, "start_stage run"):
                e2e.verify_start_stage(Path("/tmp/stages.workflow"))

    def suspending_proc(self, stage_lines: list[dict]) -> FakeStreamingProcess:
        lines = [
            *stage_lines,
            feedback_line("r5", "lane_suspends", e2e.step_name(e2e.STAGE_HOLD)),
            feedback_line("r5", "run_suspends", failure_kind="run_suspended"),
            SUSPENDED_OUTCOME,
        ]
        return FakeStreamingProcess(lines_before_signal=lines, returncode=e2e.EXIT_FAILED)

    def jump_procs(self) -> list[FakeStreamingProcess]:
        def stage_lines(events: list[tuple[str, str, str]]) -> list[dict]:
            lines = []
            for kind, stage, failure_kind in events:
                lines.append(feedback_line("r5", kind, stage, failure_kind))
                if kind == "stage_starts":
                    lines.append(feedback_line("r5", "step_starts", e2e.step_name(stage)))
            return lines

        run = self.suspending_proc(
            [feedback_line("r5", "run_starts", details="{}"), *stage_lines(TO_FIRST_SUSPENSION)]
        )
        back = self.suspending_proc(stage_lines(BACK_TO_PREPARE))
        forward = FakeStreamingProcess(
            lines_before_signal=[
                *stage_lines(FORWARD_TO_FINISH),
                feedback_line("r5", "run_ends"),
                completed_outcome("r5"),
            ],
            returncode=e2e.EXIT_COMPLETED,
        )
        return [run, back, forward]

    def run_jump_path(self, director: FakeDirector, procs: list[FakeStreamingProcess]):
        popen_cmds: list[list[str]] = []

        def popen(cmd, **_kwargs):
            popen_cmds.append(cmd)
            # A goal runs the run, whose lease is closed; the jump forward
            # completes it, and the run releases its lease before its end.
            director.lease = None if "stage=finish" in cmd else False
            return procs.pop(0)

        try:
            with (
                patch.object(e2e.subprocess, "Popen", side_effect=popen),
                patch.object(e2e.subprocess, "run", side_effect=director.run),
            ):
                run_id = e2e.verify_suspend_and_jumps(Path("/tmp/stages.workflow"))
        finally:
            # A path that fails early leaves the goals after it unread.
            for proc in procs:
                proc.stdout.close()
        return run_id, popen_cmds

    def test_path5_suspends_jumps_back_and_forward_and_completes(self) -> None:
        director = FakeDirector("r5", journal=jump_journal().text())
        run_id, popen_cmds = self.run_jump_path(director, self.jump_procs())

        self.assertEqual(run_id, "r5")
        self.assertEqual([cmd[4] for cmd in popen_cmds], ["run", "jump_to_stage", "jump_to_stage"])
        self.assertEqual(popen_cmds[0][-2:], ["--set", "versions=warn"])
        self.assertEqual(popen_cmds[1][5:], ["--set", "run=r5", "--set", "stage=prepare"])
        self.assertEqual(popen_cmds[2][5:], ["--set", "run=r5", "--set", "stage=finish"])
        self.assertEqual(
            director.suspend_calls,
            [["peppy", "node", "call", "workflow_director_inst", "suspend", "--set", "run=r5"]] * 2,
        )
        self.assertEqual(director.abort_calls, [])

    def test_path5_rejects_a_jump_forward_that_runs_the_skipped_stage(self) -> None:
        director = FakeDirector("r5", journal=jump_journal().text())
        procs = self.jump_procs()
        procs[2].stdout.close()
        procs[2] = FakeStreamingProcess(
            lines_before_signal=[
                feedback_line("r5", "stage_ends", e2e.STAGE_HOLD, "run_suspended"),
                feedback_line("r5", "stage_starts", e2e.STAGE_BETWEEN),
                feedback_line("r5", "stage_ends", e2e.STAGE_BETWEEN),
                feedback_line("r5", "stage_starts", e2e.STAGE_FINISH),
                feedback_line("r5", "stage_ends", e2e.STAGE_FINISH),
                completed_outcome("r5"),
            ],
            returncode=e2e.EXIT_COMPLETED,
        )
        with self.assertRaisesRegex(e2e.VerificationError, "forward to finish"):
            self.run_jump_path(director, procs)
        self.assertEqual(director.abort_calls, [ABORT_R5])

    def test_path5_rejects_a_replay_that_differs(self) -> None:
        director = FakeDirector(
            "r5",
            journal=jump_journal().text(),
            replay={"same": False, "decisions": 4, "difference": "{}"},
        )
        with self.assertRaisesRegex(e2e.VerificationError, "replay of r5 differs"):
            self.run_jump_path(director, self.jump_procs())
        self.assertEqual(director.abort_calls, [ABORT_R5])

    def test_path5_aborts_the_run_when_the_jump_back_fails(self) -> None:
        director = FakeDirector("r5", journal=jump_journal().text())
        procs = self.jump_procs()
        procs[1].stdout.close()
        procs[1] = FakeStreamingProcess(
            lines_before_signal=[
                feedback_line("r5", "run_suspends", failure_kind="run_suspended"),
                SUSPENDED_OUTCOME,
            ],
            returncode=e2e.EXIT_FAILED,
        )
        with self.assertRaisesRegex(e2e.VerificationError, "jump back: the run never reached"):
            self.run_jump_path(director, procs)
        self.assertEqual(director.abort_calls, [ABORT_R5])
        self.assertEqual(len(director.suspend_calls), 1)

    def test_path5_aborts_nothing_before_the_run_reaches_the_hold_step(self) -> None:
        director = FakeDirector("r5")
        ended = FakeStreamingProcess(
            lines_before_signal=[feedback_line("r5", "run_ends"), completed_outcome("r5")],
            returncode=e2e.EXIT_COMPLETED,
        )
        with self.assertRaisesRegex(e2e.VerificationError, "exited 0"):
            self.run_jump_path(director, [ended])
        self.assertEqual(director.abort_calls, [])

    def test_abort_quietly_survives_a_timeout_of_the_abort(self) -> None:
        timeout = subprocess.TimeoutExpired(cmd=["peppy"], timeout=e2e.CALL_TIMEOUT_S)
        with patch.object(e2e.subprocess, "run", side_effect=timeout) as run:
            e2e.abort_quietly("r5")
        self.assertEqual(run.call_args.args[0], ABORT_R5)

    def test_suspension_needs_the_hold_step_run_suspended_and_an_open_lease(self) -> None:
        hold_starts = feedback_line("r5", "step_starts", e2e.step_name(e2e.STAGE_HOLD))
        suspends = feedback_line("r5", "run_suspends", failure_kind="run_suspended")
        cases = [
            ("never reached step_starts", [suspends, SUSPENDED_OUTCOME], True),
            (
                "expected a failed outcome",
                [hold_starts, suspends, {**SUSPENDED_OUTCOME, "failure_kind": "run_failed"}],
                True,
            ),
            ("no run_suspends event", [hold_starts, SUSPENDED_OUTCOME], True),
            ("open=True", [hold_starts, suspends, SUSPENDED_OUTCOME], False),
        ]
        for message, lines, lease_opens in cases:
            proc = FakeStreamingProcess(lines_before_signal=lines, returncode=e2e.EXIT_FAILED)
            director = FakeDirector("r5")
            director.lease = False

            def run(cmd, director=director, lease_opens=lease_opens, **kwargs):
                answer = director.run(cmd, **kwargs)
                if not lease_opens:
                    director.lease = False
                return answer

            with (
                patch.object(e2e.subprocess, "Popen", return_value=proc),
                patch.object(e2e.subprocess, "run", side_effect=run),
            ):
                with self.assertRaisesRegex(e2e.VerificationError, message, msg=message):
                    e2e.follow_to_suspension(
                        ["node", "call"], e2e.SuspendAtStep(e2e.step_name(e2e.STAGE_HOLD)), "run"
                    )


class RunE2ETests(unittest.TestCase):
    def test_runs_the_five_paths_and_summarizes_them(self) -> None:
        paths = {
            "verify_versions_refuse": "r1",
            "verify_attended_confirm_and_complete": "r2",
            "verify_sigint_abort": "r3",
            "verify_start_stage": "r4",
            "verify_suspend_and_jumps": "r5",
        }
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            summary = Path(tmp) / "summary.md"
            stack.enter_context(patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}))
            mocks = {
                name: stack.enter_context(patch.object(e2e, name, return_value=run))
                for name, run in paths.items()
            }
            e2e.run_e2e(skip_launch=True)
            text = summary.read_text(encoding="utf-8")

        for mock in mocks.values():
            mock.assert_called_once()
        for name in ("verify_start_stage", "verify_suspend_and_jumps"):
            bundle = mocks[name].call_args.args[0]
            self.assertTrue(bundle.name.startswith("e2e_stages.1."), bundle.name)
        bullets = [line for line in text.splitlines() if line.startswith("- ")]
        self.assertEqual(len(bullets), 5)
        self.assertIn("(r4)", bullets[3])
        self.assertIn("(r5)", bullets[4])


if __name__ == "__main__":
    unittest.main()
