"""Exercise physical control rates through the local CLI without starting a robot."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from launcher_combinations import load_json5


ROOT = Path(__file__).resolve().parents[2]


def resolve(root):
    selection = {"join": ["openarm:alpha", "so101:bravo"], "with": ["alpha.openarm_v2", "workflow_control=none"]}
    output = subprocess.check_output(
        ["peppy", "stack", "resolve", "./physical.json5", "--selections", "-"],
        input=json.dumps(selection) + "\n", text=True, cwd=root,
    )
    record = json.loads(output)
    if "error" in record:
        raise AssertionError(record["error"])
    return record["launcher"]


class PhysicalControlRates(unittest.TestCase):
    def test_changing_one_rate_reaches_only_its_robot_and_only_its_control_loops(self):
        for robot, consumers in [
            ("openarm", {"alpha_backbone_inst", "alpha_left_arm_inst", "alpha_right_arm_inst",
                         "alpha_left_gripper_inst", "alpha_right_gripper_inst"}),
            ("so101", {"bravo_backbone_inst", "bravo_follower_inst"}),
        ]:
            with self.subTest(robot=robot), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                for source in ROOT.rglob("*.json5"):
                    target = root / source.relative_to(ROOT)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(source.read_bytes())
                expected = resolve(root)
                fragment = root / robot / "fragments" / f"{robot}.json5"
                document = load_json5(fragment, fragment.name)
                rate = document["variables"]["control_rate_hz"]
                self.assertIs(type(rate), int)
                document["variables"]["control_rate_hz"] = rate + 1
                fragment.write_text(json.dumps(document), encoding="utf-8")

                instances = {i["instance_id"]: i for d in expected["deployments"] for i in d["instances"]}
                for name in consumers:
                    arguments = instances[name]["arguments"]
                    self.assertIs(type(arguments["control_rate_hz"]), int)
                    self.assertEqual(arguments["control_rate_hz"], rate)
                    arguments["control_rate_hz"] = rate + 1
                self.assertEqual(resolve(root), expected)


if __name__ == "__main__":
    unittest.main()
