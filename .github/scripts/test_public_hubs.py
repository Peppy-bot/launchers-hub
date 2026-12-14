#!/usr/bin/env python3
"""What `public_hubs.py` holds a daemon of the public hubs alone to."""

import json
from pathlib import Path
import subprocess
import unittest

import launcher_combinations
import public_hubs


def listing(*nodes):
    """`peppy stack list --json` of a stack that holds `nodes`, each a
    `name:tag`."""
    stack = {"nodes": [dict(zip(("name", "tag"), node.split(":"))) for node in nodes]}
    return json.dumps({"core_nodes": [{"stack": stack}]})


def report(*unchecked):
    """The report of a resolve: the rules it checked, and the line that names
    the nodes of `unchecked`, whose manifest it does not hold."""
    lines = ["daemon scopes hold: 2 daemon target(s) checked for their scopes and machines"]
    if unchecked:
        listed = ", ".join(f"{node} (not in the nodes cache)" for node in unchecked)
        lines.append(f"link rules not checked, {len(unchecked)} manifest(s) unavailable: {listed}")
    return "".join(f"{line}\n" for line in lines)


def rejection(*nodes):
    """The rejection of a launch, with an entry for each of `nodes`, whose
    manifest the daemon does not hold."""
    return "Error: Launch failed (rejected):\n" + "".join(
        f"  - deployment {node}:\n"
        f"  - Dependencies missing from nodes cache (/home/nodes.json5): {node}. Run `peppy repo "
        "refresh` or add the missing nodes to a configured repository.\n"
        for node in nodes
    )


# The nodes whose manifest a daemon of the public hubs alone lacks, by the
# words of the launch that deploys them: the option task_director deploys the
# router brain with the task director beside it.
DIRECTOR_LAUNCH = "mujoco,alpha.cameras_sim,alpha.motion_planner,alpha.task_director"
PRIVATE = {
    "mujoco,alpha.ai_brain_vla": ["ai_brain_vla:v1"],
    "mujoco,alpha.vlm_router_brain": ["vlm_router_brain:v1"],
    DIRECTOR_LAUNCH: ["vlm_router_brain:v1", "task_director:v1"],
}


class Daemon:
    """A daemon with the faults of a case: the answers of peppy to the
    commands the checks run, and the commands it ran. `private` gives the
    nodes whose manifest it lacks, by the words of a launch."""

    def __init__(self, private=PRIVATE, **faults):
        self.private = private
        self.faults = faults
        self.nodes = ["daemon:dev"]
        self.ran = []

    def __call__(self, argv, document=False):
        self.ran.append(argv)
        command, words = argv[2], argv[-1]
        selected = self.private.get(words, [])
        if command == "list":
            return self.completed(0, stdout=listing(*self.nodes))
        if command == "resolve":
            if words in self.faults.get("unresolved", ()):
                return self.completed(1, stderr="Error: no such fragment\n")
            return self.completed(0, stdout="{}\n", stderr=report(*selected))
        if not selected or self.faults.get("launches"):
            return self.completed(0)
        if self.faults.get("builds_first"):
            self.nodes.append("sim_mujoco:v1")
        said = self.faults.get("says", rejection(*selected))
        return self.completed(4, stderr=said)

    @staticmethod
    def completed(returncode, stdout="", stderr=""):
        return subprocess.CompletedProcess([], returncode, stdout, stderr)


class PublicHubs(unittest.TestCase):
    def test_a_daemon_of_the_public_hubs_alone_holds_every_check(self):
        daemon = Daemon()
        self.assertEqual(public_hubs.faults(daemon), [])
        launched = [argv[3:] for argv in daemon.ran if argv[2] == "launch"]
        self.assertEqual(
            launched,
            [
                ["openarm_simulation", "--with", "mujoco,alpha.ai_brain_vla"],
                ["openarm_simulation", "--with", "mujoco,alpha.vlm_router_brain"],
                ["openarm_simulation", "--with", DIRECTOR_LAUNCH],
            ],
        )

    def test_a_public_launch_that_deploys_a_node_of_no_public_hub_is_named(self):
        """A launcher whose OpenArm takes a brain with no word of the reader
        deploys a node the public hubs do not publish."""
        daemon = Daemon(private={**PRIVATE, "mujoco": ["vlm_router_brain:v1"]})
        self.assertEqual(
            public_hubs.faults(daemon),
            [
                "`peppy stack resolve openarm_simulation --with mujoco` deploys a node that no "
                "public hub publishes: link rules not checked, 1 manifest(s) unavailable: "
                "vlm_router_brain:v1 (not in the nodes cache)"
            ],
        )

    def test_a_public_launch_that_does_not_resolve_is_named(self):
        self.assertEqual(
            public_hubs.faults(Daemon(unresolved=("mujoco",))),
            [
                "`peppy stack resolve openarm_simulation --with mujoco` does not resolve with "
                "the public hubs alone"
            ],
        )

    def test_a_registry_that_holds_a_brain_is_named_and_launches_nothing(self):
        """With the private hub registered, the launch would build the stack."""
        daemon = Daemon(private={})
        found = public_hubs.faults(daemon)
        self.assertEqual(len(found), 3)
        self.assertIn("reads the manifest of ai_brain_vla:v1", found[0])
        self.assertIn("reads the manifest of vlm_router_brain:v1", found[1])
        self.assertIn("reads the manifest of task_director:v1", found[2])
        self.assertEqual([argv for argv in daemon.ran if argv[2] == "launch"], [])

    def test_a_launch_of_a_brain_that_is_not_rejected_is_named(self):
        found = public_hubs.faults(Daemon(launches=True))
        self.assertEqual(len(found), 3)
        self.assertIn("was not rejected, with no repository that publishes ai_brain_vla:v1", found[0])

    def test_a_rejection_that_names_neither_the_node_nor_the_remedy_is_named(self):
        found = public_hubs.faults(Daemon(says="Error: Launch failed (rejected)\n"))
        self.assertEqual(len(found), 3)
        self.assertIn(
            "does not say `ai_brain_vla:v1` and `add the missing nodes to a configured repository`",
            found[0],
        )

    def test_a_rejection_of_the_director_that_names_the_router_brain_alone_is_named(self):
        """The launch of the option task_director lacks both nodes, and the
        check holds its rejection to naming the director's."""
        found = public_hubs.faults(Daemon(says=rejection("vlm_router_brain:v1")))
        self.assertEqual(len(found), 2)
        self.assertIn("does not say `ai_brain_vla:v1`", found[0])
        self.assertIn(f"`peppy stack launch openarm_simulation --with {DIRECTOR_LAUNCH}`", found[1])
        self.assertIn("does not say `task_director:v1`", found[1])

    def test_a_rejection_after_a_build_is_named(self):
        found = public_hubs.faults(Daemon(builds_first=True))
        self.assertIn(
            "was rejected after it changed the nodes of the stack, from daemon:dev to "
            "daemon:dev, sim_mujoco:v1",
            found[0],
        )

    def test_the_brains_are_the_options_of_the_brain_axis_of_the_openarm(self):
        """A brain the fragment adds is a brain this check must cover."""
        path = "openarm/fragments/openarm_sim.json5"
        root = Path(__file__).resolve().parents[2]
        fragment = launcher_combinations.load_json5(root / path, path)
        (axis,) = [axis for axis in fragment["components"] if axis["name"] == "brain"]
        self.assertEqual(sorted(axis["options"]), sorted(public_hubs.PRIVATE_BRAINS))

    def test_the_launch_of_each_brain_selects_what_its_option_requires(self):
        """A launch that a constraint of the brain refuses is never rejected
        for the node this check is about."""
        path = "openarm/fragments/openarm_sim.json5"
        root = Path(__file__).resolve().parents[2]
        fragment = launcher_combinations.load_json5(root / path, path)
        axes = {option: axis["name"] for axis in fragment["components"] for option in axis["options"]}
        for brain, parts in public_hubs.PRIVATE_BRAINS.items():
            selection = {axes[part]: part for part in (*parts, brain)}
            rules = [rule for rule in fragment["constraints"] if rule["when"] == {"brain": brain}]
            for rule in rules:
                with self.subTest(brain=brain):
                    met = any(
                        all(selection.get(axis) == option for axis, option in alternative.items())
                        for alternative in rule["requires"]
                    )
                    self.assertTrue(met, rule["reason"])


if __name__ == "__main__":
    unittest.main()
