import hashlib
import io
import json
import signal
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import workflow_bundle_e2e as e2e


class FakeStreamingProcess:
    """In-memory stand-in for `subprocess.Popen` yielding scripted JSON lines."""

    def __init__(
        self,
        lines_before_signal: list[dict],
        lines_after_signal: list[dict] | None = None,
        returncode: int = 0,
        stderr: str = "",
    ) -> None:
        self._lines = list(lines_before_signal)
        self._after_signal = list(lines_after_signal or [])
        self.returncode = returncode
        self.signals_received: list[int] = []
        self.killed = False
        self.stdout = self
        self.stderr = io.StringIO(stderr)

    def readline(self) -> str:
        if self._lines:
            return json.dumps(self._lines.pop(0)) + "\n"
        return ""

    def close(self) -> None:
        return None

    def send_signal(self, sig: int) -> None:
        self.signals_received.append(sig)
        self._lines.extend(self._after_signal)
        self._after_signal.clear()

    def poll(self) -> int | None:
        return None if self._lines else self.returncode

    def wait(self, timeout: float | None = None) -> int:
        return self.returncode

    def kill(self) -> None:
        self.killed = True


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
        for builder in (e2e.attended_confirm_workflow, e2e.abort_mid_run_workflow):
            doc = builder()
            self.assertEqual(doc["workflow_schema"], "workflow/v1")
            self.assertNotIn("actions", doc)
            self.assertGreaterEqual(len(doc["stages"]), 1)
            self.assertIn("arm", doc["safe_state"])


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
        fleet_free = json.dumps({"leases": []})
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
            if cmd[:3] == ["peppy", "fleet", "list"]:
                return self._completed_proc(fleet_free)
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
            if cmd[:3] == ["peppy", "fleet", "list"]:
                leases = (
                    [{"robot": "alpha", "holder": "workflow_director_inst", "name": "run r2"}]
                    if leased
                    else []
                )
                return self._completed_proc(json.dumps({"leases": leases}))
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
            patch.object(e2e, "read_line_with_timeout", side_effect=lambda s, _t: s.readline()),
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
            if cmd[:3] == ["peppy", "fleet", "list"]:
                leases = (
                    [{"robot": "alpha", "holder": "workflow_director_inst", "name": "run r3"}]
                    if leased
                    else []
                )
                return self._completed_proc(json.dumps({"leases": leases}))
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
            patch.object(e2e, "read_line_with_timeout", side_effect=lambda s, _t: s.readline()),
        ):
            run_id = e2e.verify_sigint_abort(Path("/tmp/abort.workflow"))

        self.assertEqual(run_id, "r3")
        self.assertEqual(fake_proc.signals_received, [signal.SIGINT])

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

        self.assertIn(["peppy", "stack", "launch", "so101_simulation", "--with", "mujoco,workflow_control"], calls)
        self.assertIn(["peppy", "stack", "reset"], calls)


if __name__ == "__main__":
    unittest.main()
