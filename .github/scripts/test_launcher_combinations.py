import collections
import contextlib
from fractions import Fraction
import io
import json
from pathlib import Path
import posixpath
import os
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import launcher_combinations as combinations


def fleet_axes():
    """A simulation axis the file deploys, a scene commander it leaves off,
    and a robot axis running as copies whose fragment declares a robot
    commander and a recorder."""
    commander = combinations.Axis("robot_commander", "one", ["web_commander", "ker_commander"], deployed="web_commander")
    recorder = combinations.Axis("recorder", "zero_or_one", ["lerobot_recorder"])
    return [
        combinations.Axis("simulation", "one", ["mujoco", "isaac_sim"], deployed="mujoco"),
        combinations.Axis("scene_commander", "zero_or_one", ["web_scene_commander"]),
        combinations.Axis(
            "robot", "zero_or_more", ["openarm_v2"], nested={"openarm_v2": [commander, recorder]}
        ),
    ]


#: The description every launcher of these tests gives, as peppy requires
#: of each launcher.
LAUNCHER_DESCRIPTION = ["A launcher of the tests."]


def resolved(plan, *report):
    """The record `stack resolve --selections` prints for a selection that
    resolves to the flat launcher `plan`, with the lines of its report."""
    return {"launcher": plan, "report": list(report)}


def failed(error):
    """The record `stack resolve --selections` prints for a selection that
    does not resolve, with the message of the failure."""
    return {"error": error}


def reporting(record, *lines):
    """`record` with `lines` after the lines of its report."""
    return resolved(record["launcher"], *record["report"], *lines)


def resolved_plan(*nodes, description=LAUNCHER_DESCRIPTION):
    """The record of a launcher deploying `nodes`, each a `name:tag` running
    as the one instance `name_inst`, under the launcher's `description`."""
    deployments = [
        {"source": {"name": name, "tag": tag}, "instances": [{"instance_id": f"{name}_inst"}]}
        for name, tag in (node.split(":") for node in nodes)
    ]
    return resolved({"description": description, "deployments": deployments})


def completed(stdout="", returncode=0, stderr=""):
    return combinations.subprocess.CompletedProcess([], returncode, stdout, stderr)


def needing(answer, *variables):
    """`answer` with the report lines of `stack resolve` that say the launch
    needs each of `variables` from the shell that launches."""
    return reporting(answer, *(
        f"launch variables: the launch needs `{variable}` from the shell that launches: "
        "`brain_inst` takes it from the launch, and the launch starts it"
        for variable in variables
    ))


#: The report line of `stack resolve` for the `any_of` of the router brain of
#: simulation_mcp: the two variables of an OpenAI-compatible API, else
#: GEMINI_API_KEY.
BRAIN_ANY_OF_NEED = (
    "launch variables: the launch needs one set of `OPENAI_COMPATIBLE_API_BASE` and "
    "`OPENAI_COMPATIBLE_API_KEY`, or of `GEMINI_API_KEY`, from the shell that launches: "
    "`brain_inst` of option `openarm_sim` takes the first complete set from the launch, and "
    "stack.join through `framework_controls_inst` can add a copy of `openarm_sim`"
)

#: The sets of that `any_of`, as a resolution holds them.
BRAIN_ANY_OF = (("OPENAI_COMPATIBLE_API_BASE", "OPENAI_COMPATIBLE_API_KEY"), ("GEMINI_API_KEY",))


def simulation_axis(*simulations):
    return {"name": "simulation", "options": {simulation: {} for simulation in simulations}}


def simulation_launcher(*simulations):
    """A launcher whose one axis picks a simulation, deploying the first."""
    return {
        "peppy_schema": "launcher/v1",
        "description": LAUNCHER_DESCRIPTION,
        "components": [simulation_axis(*simulations)],
        "deployments": [{"simulation": simulations[0]}],
    }


def fleet_launcher(file_copy=None, at_launch=False):
    """A MuJoCo simulation a robot joins as a copy, with or without a
    recorder, the file deploying the copy `file_copy` where one is named, or
    listing the robot without a copy, for `--join` to name at launch."""
    robot = {"components": [
        {"name": "recorder", "cardinality": "zero_or_one", "options": {"lerobot_recorder": {}}},
    ]}
    deployments = [{"simulation": "mujoco"}]
    if file_copy:
        deployments.append({"robot": "openarm_v2", "instances": [{"instance_id": file_copy}]})
    if at_launch:
        deployments.append({"robot": "openarm_v2"})
    return {
        "peppy_schema": "launcher/v1",
        "description": LAUNCHER_DESCRIPTION,
        "components": [
            simulation_axis("mujoco"),
            {"name": "robot", "cardinality": "zero_or_more", "options": {"openarm_v2": robot}},
        ],
        "deployments": deployments,
    }


def write_repository(root, launchers):
    root.mkdir()
    (root / "peppy_repository.json5").write_text(json.dumps({
        "launchers": {name: {"path": f"{name}.json5"} for name in launchers},
    }))
    for name, document in launchers.items():
        text = document if isinstance(document, str) else json.dumps(document)
        (root / f"{name}.json5").write_text(text)


class FakeResolve:
    """Stands in for `peppy stack resolve --selections`: answers each
    selection of a launcher with the record of its tree's combination, from
    `(launcher path, launch words, the options it names a copy of with
    `--join`, that copy's own words)`, an empty plan where a tree names none.
    It keeps the calls it received and, for each selection, its tree, its
    launcher and the selection. A named copy's own words ride the selection
    under its name, so the words carrying that name read back as the copy's.
    A `(tree, launcher path)` of `unloadable` fails the command with its
    text and prints no record, and one of `short` gets one record too few."""

    def __init__(self, unloadable=None, short=(), **answers_by_tree):
        self.answers_by_tree = answers_by_tree
        self.unloadable = unloadable or {}
        self.short = short
        self.calls = []
        self.selections = []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        path = argv[3]
        tree = Path(kwargs["cwd"]).name
        if (tree, path) in self.unloadable:
            return completed(returncode=1, stderr=self.unloadable[tree, path])
        answers = self.answers_by_tree.get(tree, {})
        scope = f"{combinations.COPY_NAME}."
        records = []
        for line in kwargs["input"].splitlines():
            selection = json.loads(line)
            self.selections.append((tree, path, selection))
            key = (
                path,
                ",".join(word for word in selection["with"] if not word.startswith(scope)),
                ",".join(copy.split(":")[0] for copy in selection["join"]),
                ",".join(word.removeprefix(scope) for word in selection["with"] if word.startswith(scope)),
            )
            records.append(json.dumps(answers.get(key, resolved_plan())))
        if (tree, path) in self.short:
            records.pop()
        return completed("".join(record + "\n" for record in records))


EVERYTHING = combinations.Scope(combinations.ScopeKind.EVERYTHING, "a test of every combination", ())
CHANGED = combinations.Scope(combinations.ScopeKind.CHANGED, "a test of a launcher change", ("sim.json5",))


@contextlib.contextmanager
def planned(launchers, answers=None, scope=EVERYTHING, base_launchers=None, base_answers=None,
            unprovable="", **faults):
    """The launchers planned in a repository of their own, `stack resolve`
    answering `answers`, `base_answers` for the base tree a changed scope
    compares against, and `unprovable` for what the step that fills the caches
    reports about them, the fake resolve failing as `faults` say: the fake
    resolve, the labels of the planned launches, those launches and the run
    summary."""
    with planned_whole(launchers, answers, scope, base_launchers, base_answers, unprovable,
                       **faults) as (resolve, plan, summary, _outputs):
        yield resolve, [launch.label for launch in plan.launches], plan.launches, summary


@contextlib.contextmanager
def planned_whole(launchers, answers=None, scope=EVERYTHING, base_launchers=None, base_answers=None,
                  unprovable="", **faults):
    """`planned`, which yields the fake resolve, the whole plan, refused
    launches included, the run summary and the step outputs."""
    with tempfile.TemporaryDirectory() as directory:
        head = Path(directory) / "head"
        write_repository(head, launchers)
        base = None
        if base_launchers is not None:
            base = Path(directory) / "base"
            write_repository(base, base_launchers)
        scope_path = Path(directory) / "scope.json"
        combinations.write_scope(scope, scope_path)
        skips = Path(directory) / "skips.json5"
        skips.write_text('[{ node: "zed_camera", reason: "the runner has no ZED camera" }]')
        plan_path = Path(directory) / "plan.json"
        summary = Path(directory) / "summary.md"
        outputs = Path(directory) / "outputs"
        resolve = FakeResolve(head=answers or {}, base=base_answers or {}, **faults)
        with patch.object(combinations.subprocess, "run", resolve), \
                patch.dict(combinations.os.environ, {
                    "GITHUB_STEP_SUMMARY": str(summary),
                    "GITHUB_OUTPUT": str(outputs),
                    combinations.LINK_RULES_UNPROVABLE: unprovable,
                }):
            combinations.command_plan(head, scope_path, base, skips, plan_path)
        yield resolve, combinations.read_plan(plan_path), summary.read_text(), outputs.read_text()


#: The stack's one server, every robot is listed on.
SERVER = "robot_control_inst"
# The brains an OpenArm's brain axis offers, in the order its rules list them.
BRAINS = ["ai_brain_vla", "vlm_router_brain"]
#: The options of each OpenArm's brain axis that deploy the router brain: the
#: router brain alone, and on the simulated OpenArm the router brain with the
#: task director beside it, which the physical OpenArm does not offer.
ROUTER_BRAINS = {"openarm": "vlm_router_brain", "openarm_sim": ["vlm_router_brain", "task_director"]}
#: Every option of each OpenArm's brain axis, in the order its rules list them.
ALL_BRAINS = {"openarm": BRAINS, "openarm_sim": [*BRAINS, "task_director"]}
#: The task director, which the simulated OpenArm's task_director option
#: deploys beside the router brain.
TASK_DIRECTOR = "task_director_inst"

#: The launchers running robots as copies, and the robot options of each.
ROBOT_LAUNCHERS = {
    "physical.json5": ("openarm", "so101"),
    "openarm_simulation.json5": ("openarm_sim", "so101_sim"),
    "so101_simulation.json5": ("openarm_sim", "so101_sim"),
    "botshare_simulation.json5": ("botshare_sim",),
    "mcp/simulation_mcp.json5": ("openarm_sim", "so101_sim", "botshare_sim"),
}
SIMULATION_LAUNCHERS = [path for path in ROBOT_LAUNCHERS if path != "physical.json5"]

#: What every simulation launcher adjusts: the server reads the simulation's
#: clock. The MCP launcher turns rendering on as well.
SERVER_CLOCK = {"target": SERVER, "set_framework": {"clock": "simulation"}}
RENDERING_ON = {"target": "simulation_inst", "set_arguments": {"cameras_enabled": True}}
#: The stack's headset, one instance per launcher with robots.
HEADSET = "headset_inst"
#: The guard under which the headset leads a robot: the stack runs one, and
#: the robot runs no commander of its own.
HEADSET_LEADS = {"stack_commander": "xr_commander", "robot_commander": "none"}
#: The guard under which the headset leads a base: the stack runs it, and
#: the base runs no navigator.
HEADSET_LEADS_A_BASE = {"stack_commander": "xr_commander", "navigator": "none"}
#: The Waldo commander, the stack_commander axis's other option, which leads
#: from the operator's tracked hands, one instance per launcher that offers it.
WALDO_COMMANDER = "waldo_commander_inst"
#: The guard under which the Waldo commander leads an arm robot: the stack
#: runs it, and the robot runs no commander of its own.
WALDO_COMMANDER_LEADS = {"stack_commander": "waldo_commander", "robot_commander": "none"}
#: The guard under which the Waldo commander leads a base, from the stick of
#: Waldo's drive panel: the stack runs it, and the base runs no navigator.
WALDO_COMMANDER_LEADS_A_BASE = {"stack_commander": "waldo_commander", "navigator": "none"}
#: The launchers that offer the Waldo commander: they stand their robots in
#: Waldo, which tracks the hands and holds the stick.
WALDO_COMMANDER_LAUNCHERS = ["openarm_simulation.json5", "so101_simulation.json5", "botshare_simulation.json5",
                             "mcp/simulation_mcp.json5"]
#: The OpenArm's four limb drivers, the arm and gripper instances its fragment
#: runs: the initializer's limbs, and on a physical robot the drivers that
#: report per-motor health and operator alerts.
OPENARM_LIMBS = ["left_arm_inst", "right_arm_inst", "left_gripper_inst", "right_gripper_inst"]
#: The drivers of each physical robot option that report per-motor health and
#: operator alerts: the sources every reader of that telemetry binds.
TELEMETRY_SOURCES = {"openarm": OPENARM_LIMBS, "so101": ["follower_inst"]}
#: The workflow director, which the MCP and physical launchers deploy on
#: their workflow axis, and which the SO-101 launcher serves on its own with
#: `--with workflow_control`.
DIRECTOR = "workflow_director_inst"
#: The workflows' MCP endpoint, which the fragment of the director deploys
#: beside it.
WORKFLOW_ENDPOINT = "workflow_controls_inst"
#: The launchers whose director and its endpoint read the simulation's clock.
DIRECTOR_ON_THE_SIMULATION_CLOCK = ["mcp/simulation_mcp.json5", "so101_simulation.json5"]
DIRECTOR_CLOCK = {"target": [DIRECTOR, WORKFLOW_ENDPOINT], "set_framework": {"clock": "simulation"}}
#: The skills of the brain of a robot, its perception and its manipulation.
SKILL_CONTRACTS = ["item_perception:v1", "item_manipulation:v1"]
#: The contracts of the director of the workflow fragment: the skills, and the
#: task of a robot's task director.
WORKFLOW_CONTRACTS = [*SKILL_CONTRACTS, "task_director:v1"]
#: The contracts of the director of so101_simulation and of physical:
#: limb_state and limb_motion, which read and move the arm and the gripper
#: of a robot with no brain, and the skills.
SKILL_AND_LIMB_CONTRACTS = ["limb_state:v1", "limb_motion:v1", *SKILL_CONTRACTS]
#: What physical writes for the contracts of its director.
DIRECTOR_ALLOWS_THE_LIMBS = {"target": DIRECTOR, "set_arguments": {
    "allowed_contracts": ", ".join(SKILL_AND_LIMB_CONTRACTS)}}
#: The contracts of the director of so101_simulation: those of physical,
#: and the task of an OpenArm's task director, which so101_simulation wires.
SO101_CONTRACTS = [*SKILL_AND_LIMB_CONTRACTS, "task_director:v1"]
SO101_DIRECTOR_ALLOWS = {"target": DIRECTOR, "set_arguments": {
    "allowed_contracts": ", ".join(SO101_CONTRACTS)}}
#: What every simulation launcher with robots writes at its top level for
#: the headset: its clock, and Waldo's panel showing it.
HEADSET_WIRING = [
    {"target": HEADSET, "set_framework": {"clock": "simulation"}},
    {"target": "simulation_inst", "when": {"simulation": "waldo", "stack_commander": "xr_commander"},
     "add_links": {"headsets": [HEADSET]}},
    {"target": HEADSET, "when": {"simulation": "waldo", "stack_commander": "xr_commander"},
     "set_links": {"sensor_streams": "simulation_inst"}},
]
#: What every launcher that offers the Waldo commander writes at its top
#: level for it: Waldo's "Start camera" panel offers the robots it drives.
WALDO_COMMANDER_WIRING = [
    {"target": "simulation_inst", "when": {"simulation": "waldo", "stack_commander": "waldo_commander"},
     "set_links": {"waldo_commander": WALDO_COMMANDER}},
]
#: The router brain of the MCP launcher and of the physical launcher: both
#: roles on Gemini Robotics-ER, and the two ways to its models as an `any_of`
#: of launch variables of the brain. The two launchers write the same
#: adjustment, so a workflow runs on a physical OpenArm with the models and
#: the keys that it ran with in the simulation.
#: The guard of each names the options of its OpenArm that deploy the router
#: brain.
def gemini_router_brain(robot):
    return {
        "target": "brain_inst", "when": {"brain": ROUTER_BRAINS[robot]},
        "set_arguments": {"perception_model": "gemini-robotics-er-2-preview",
                          "manipulation_model": "gemini-robotics-er-2-preview"},
        "set_env_from_launch": {"any_of": [["OPENAI_COMPATIBLE_API_BASE", "OPENAI_COMPATIBLE_API_KEY"], ["GEMINI_API_KEY"]]},
    }


#: The launchers that write gemini_router_brain, and the OpenArm of each.
GEMINI_ROUTER_BRAIN_LAUNCHERS = {"mcp/simulation_mcp.json5": "openarm_sim", "physical.json5": "openarm"}
#: The adjustment that sets the models of the router brain in each launcher
#: with OpenArms. The launchers of GEMINI_ROUTER_BRAIN_LAUNCHERS write
#: gemini_router_brain; the others align the grab and the place with
#: gpt-6-astra, and the brain reads its keys from the environment of the
#: launch or the join that starts it.
ROUTER_BRAIN_MODELS = {
    path: {"target": "brain_inst", "when": {"brain": ROUTER_BRAINS["openarm_sim"]},
           "set_arguments": {"manipulation_model": "gpt-6-astra"}}
    for path in ROBOT_LAUNCHERS
} | {path: gemini_router_brain(robot) for path, robot in GEMINI_ROUTER_BRAIN_LAUNCHERS.items()}
#: The model keys of the task director of the MCP launcher: ANTHROPIC_API_KEY
#: first, for the director's default models, then the sets of the router
#: brain, so a launch with the brain's set alone is clean.
TASK_DIRECTOR_KEYS = {
    "target": TASK_DIRECTOR, "when": {"brain": "task_director"},
    "set_env_from_launch": {"any_of": [["ANTHROPIC_API_KEY"],
                                       ["OPENAI_COMPATIBLE_API_BASE", "OPENAI_COMPATIBLE_API_KEY"],
                                       ["GEMINI_API_KEY"]]},
}

#: The join that runs manipulation workflows on a physical OpenArm, as the
#: options it selects on the robot's own axes: a v2 with no commander of its
#: own, its camera rig, the router brain and the motion planner.
MANIPULATION_JOIN = {"model": "openarm_v2", "robot_commander": "none", "camera_rig": "cameras",
                     "brain": "vlm_router_brain", "motion_planner": "motion_planner"}
#: The same join, as the words that `stack join` takes.
MANIPULATION_JOIN_WORDS = combinations.render_words(list(MANIPULATION_JOIN.items()))

#: Waldo's arguments the fragment alone sets: the scene it opens, its debug
#: inspector and its plugins. No adjustment of a launcher writes them.
WALDO_PINNED_ARGUMENTS = frozenset({"scene", "debug_inspector", "plugins"})


#: The robot files: each family's physical and simulated robot, in the
#: family's directory.
ROBOT_FILES = {
    "openarm": "openarm/fragments/openarm.json5",
    "openarm_sim": "openarm/fragments/openarm_sim.json5",
    "so101": "so101/fragments/so101.json5",
    "so101_sim": "so101/fragments/so101_sim.json5",
    "botshare_sim": "botshare/fragments/botshare_sim.json5",
}

#: The family of a mobile base: no limbs and no recorder.
BASE_FAMILY = "botshare"


def family_of(option):
    """The family of the robot option `option`: the directory of its file in
    ROBOT_FILES. An option ROBOT_FILES does not list raises KeyError."""
    return Path(ROBOT_FILES[option]).parts[0]


def limbed(robots):
    """The robot options of `robots` whose robots have limbs."""
    return [robot for robot in robots if family_of(robot) != BASE_FAMILY]


def robot_option(document, option):
    """One robot option of a launcher: the files it names and the writes the
    launcher makes under it."""
    axis = next(axis for axis in document["components"] if axis["name"] == "robot")
    return axis["options"][option]


def axis_of(document, name):
    return next(axis for axis in document["components"] if axis["name"] == name)


def option_file(declaring, option_path):
    """The fragment a path-string option names, read from the declaring
    file's directory."""
    root = Path(__file__).resolve().parents[2]
    path = (root / declaring).parent / option_path
    return combinations.load_json5(path, path.relative_to(root).as_posix())


def guards_of(document):
    """Every guard of a launcher fragment: each adjustment's `when`, and each
    constraint's `when` and the maps of its `requires` and `forbids`."""
    adjustments = [entry.get("when", {}) for entry in document.get("adjustments", [])]
    constraints = [guard for rule in document.get("constraints", [])
                   for guard in [rule.get("when", {}), *rule.get("requires", []), *rule.get("forbids", [])]]
    return adjustments + constraints


def robot_file_guards(robot_path):
    """Every guard of a robot file and of the fragments its options name, as
    (file, guard) pairs."""
    root = Path(__file__).resolve().parents[2]
    robot = combinations.load_json5(root / robot_path, robot_path)
    files = [(robot_path, robot)] + [
        (posixpath.join(posixpath.dirname(robot_path), part), option_file(robot_path, part))
        for axis in robot.get("components", []) for spec in axis["options"].values()
        for part in combinations.fragment_parts(spec, robot_path) if isinstance(part, str)
    ]
    return [(where, guard) for where, document in files for guard in guards_of(document)]


def instance_of(document, instance_id):
    return next(instance for deployment in document["deployments"] if "source" in deployment
                for instance in deployment["instances"] if instance["instance_id"] == instance_id)


def pinned_waldo_arguments_written(document):
    """The arguments of WALDO_PINNED_ARGUMENTS that the adjustments of a
    launcher set, at its top level and under its robot options, sorted."""
    adjustments = list(document.get("adjustments", []))
    for option in axis_of(document, "robot")["options"].values():
        adjustments += option.get("adjustments", [])
    return sorted({argument for adjustment in adjustments
                   for argument in WALDO_PINNED_ARGUMENTS & set(adjustment.get("set_arguments", {}))})


def adjustments_anywhere(document):
    """Every adjustment a document writes, at its top level and under its
    options."""
    found = list(document.get("adjustments") or [])
    for axis in document.get("components") or []:
        for spec in (axis.get("options") or {}).values():
            if isinstance(spec, dict):
                found.extend(adjustments_anywhere(spec))
    return found


def director_contracts_set(document):
    """The contract lists that the adjustments of a launcher set on the
    workflow director, one per adjustment."""
    def targets(adjustment):
        target = adjustment["target"]
        return [target] if isinstance(target, str) else target
    return [contracts_of(adjustment["set_arguments"]) for adjustment in adjustments_anywhere(document)
            if DIRECTOR in targets(adjustment) and "allowed_contracts" in adjustment.get("set_arguments", {})]


def contracts_of(arguments):
    """The contracts that the `allowed_contracts` argument of a workflow
    director names, in its order."""
    return [contract.strip() for contract in arguments["allowed_contracts"].split(",")]


def writes_link(adjustment, slot):
    """Whether an adjustment sets, adds to or unsets the link `slot`."""
    return (slot in adjustment.get("set_links", {}) or slot in adjustment.get("add_links", {})
            or slot in adjustment.get("unset_links", []))


def guard_holds(guard, selection):
    """Whether each axis a guard names selects, in `selection`, the option
    the guard gives it, or one of the options of the list it gives it."""
    return all(selection.get(axis) in ([options] if isinstance(options, str) else options)
               for axis, options in guard.items())


def constraint_satisfied(constraint, selection):
    """Whether `selection` satisfies one constraint, as peppy judges it
    (daemon-config-internal, constraint_satisfied): its `when` does not
    hold, or the selection matches no `forbids` entry and, where the
    constraint writes `requires`, one of its entries holds."""
    if not guard_holds(constraint.get("when", {}), selection):
        return True
    if any(guard_holds(entry, selection) for entry in constraint.get("forbids", [])):
        return False
    requires = constraint.get("requires", [])
    return not requires or any(guard_holds(alternative, selection) for alternative in requires)


def broken_constraints(documents, selection):
    """The reasons of the constraints that `selection` breaks, of the
    documents in play: the launcher and the fragments of the options that
    the selection names."""
    return [constraint["reason"] for document in documents
            for constraint in document.get("constraints", [])
            if not constraint_satisfied(constraint, selection)]


def consumer_rule(robot, rig):
    """The constraint of a robot file that gives the rig `rig` a consumer:
    the one constraint on that rig beside the rule that offers the rig on a
    v2 alone."""
    rule, = [constraint for constraint in robot["constraints"]
             if constraint.get("when") == {"camera_rig": rig}
             and constraint["requires"] != [{"model": "openarm_v2"}]]
    return rule


#: The model ids the robots' initializers name.
ROBOT_MODELS = ("openarm_v1", "openarm_v2", "so101", "botshare_base")

#: The longest description of a scope's option or feature that peppy's daemon
#: takes (crates/daemon-config-internal/src/daemon_interface/robot_membership.rs,
#: MAX_DESCRIPTION_CHARS).
SCOPE_DESCRIPTION_MAX_CHARS = 200


class FragmentInventoryTests(unittest.TestCase):
    """The files each directory holds, named one by one, and the set of
    fragment directories. A file that moves, one that comes back and one that
    arrives unannounced all fail here; where a fragment may live and that
    every fragment is referenced are
    `test_fragment_paths_follow_domain_layout_and_are_all_referenced`."""

    def test_every_fragment_directory_holds_what_it_owns(self):
        root = Path(__file__).resolve().parents[2]
        for directory, expected in [
            ("openarm/fragments", {"ai_brain_vla.json5", "cameras.json5", "cameras_sim.json5",
                                   "ker_commander.json5", "lerobot_recorder.json5", "motion_planner.json5",
                                   "openarm.json5", "openarm_sim.json5", "task_director.json5",
                                   "vlm_router_brain.json5", "web_commander.json5"}),
            ("so101/fragments", {"cameras.json5", "cameras_sim.json5", "lerobot_recorder.json5",
                                 "motion_planner.json5", "so101.json5", "so101_leader.json5",
                                 "so101_sim.json5"}),
            ("botshare/fragments", {"base_navigator.json5", "cameras_sim.json5", "botshare_sim.json5",
                                    "lidar_sim.json5", "room_mapper.json5"}),
            ("teleop/fragments", {"xr_commander.json5", "waldo_commander.json5"}),
            ("simulation/fragments", {"isaac_sim.json5", "mujoco.json5", "waldo.json5",
                                      "web_scene_commander.json5"}),
            ("mcp/fragments", {"framework_controls.json5", "robot_control.json5", "workflow_control.json5",
                               "world_control.json5"}),
            ("common/fragments", {"none.json5"}),
        ]:
            with self.subTest(directory=directory):
                held = {path.name for path in (root / directory).glob("*.json5")}
                self.assertEqual(held, expected)
        self.assertEqual(
            sorted(path.relative_to(root).as_posix()
                   for path in root.glob("*/fragments") if path.is_dir()),
            ["botshare/fragments", "common/fragments", "mcp/fragments", "openarm/fragments",
             "simulation/fragments", "so101/fragments", "teleop/fragments"],
        )

    def test_a_robot_options_family_is_the_directory_of_its_file(self):
        self.assertEqual({option: family_of(option) for option in ROBOT_FILES},
                         {"openarm": "openarm", "openarm_sim": "openarm", "so101": "so101",
                          "so101_sim": "so101", "botshare_sim": BASE_FAMILY})
        # An option that no robot file holds has no family.
        with self.assertRaises(KeyError):
            family_of("unlisted_sim")


def constraints_anywhere(document):
    """Every constraint a document declares, its options' bodies included."""
    found = list(document.get("constraints") or [])
    for axis in document.get("components") or []:
        for spec in (axis.get("options") or {}).values():
            if isinstance(spec, dict):
                found.extend(constraints_anywhere(spec))
    return found


class ConstraintFormTests(unittest.TestCase):
    """Every rule in the hub is written as a requirement. `forbids` names the
    options that exist today and says nothing about one the axis gains later,
    so a rule written that way would admit a new model or a new rig
    without a word. Two options of two optional axes that cannot run together
    are the case `requires` cannot state; the first of those in this hub
    narrows this test."""

    def test_no_document_writes_forbids(self):
        root = Path(__file__).resolve().parents[2]
        for path in sorted(root.rglob("*.json5")):
            if ".git" in path.parts or ".github" in path.parts:
                continue
            relative = path.relative_to(root).as_posix()
            document = combinations.load_json5(path, relative)
            if not isinstance(document, dict):
                continue
            with self.subTest(path=relative):
                self.assertEqual(
                    [c for c in constraints_anywhere(document) if "forbids" in c], []
                )


class DatasetIdentityTests(unittest.TestCase):
    """What a recorded episode is filed under. The recorder is one fragment
    per family, shared by the physical and the simulated robot, so the
    launcher names the dataset under the robot: a physical OpenArm's by its
    model, a simulated one's by model and engine, an SO-101's by the engine
    alone."""

    ENGINES = [("mujoco", "mujoco"), ("isaac_sim", "isaac"), ("waldo", "waldo")]

    def test_every_dataset_is_named_under_the_robot_that_films_it(self):
        root = Path(__file__).resolve().parents[2]
        openarm_sim = {
            (("model", f"openarm_{gen}"), ("simulation", engine)): (f"openarm_{gen}_{label}", f"/tmp/lerobot_openarm_{label}")
            for gen in ("v1", "v2") for engine, label in self.ENGINES
        }
        so101_sim = {(("simulation", engine),): (f"so101_{label}", f"/tmp/lerobot_so101_{label}")
                     for engine, label in self.ENGINES}
        expected = {
            "openarm": {(("model", f"openarm_{gen}"),): (f"openarm_{gen}", f"/tmp/lerobot_openarm_{gen}") for gen in ("v1", "v2")},
            "so101": {(): ("so101", "/tmp/lerobot_so101")},
            "openarm_sim": openarm_sim,
            "so101_sim": so101_sim,
            # A base records nothing: it runs no recorder.
            "botshare_sim": {},
        }
        for path, robots in ROBOT_LAUNCHERS.items():
            document = combinations.load_json5(root / path, path)
            for robot in robots:
                with self.subTest(path=path, robot=robot):
                    written = {}
                    for entry in robot_option(document, robot)["adjustments"]:
                        arguments = entry.get("set_arguments", {})
                        if entry["target"] != "recorder_inst" or "robot_type" not in arguments:
                            continue
                        guard = entry.get("when", {})
                        key = tuple(sorted(guard.items())) if guard else ()
                        self.assertNotIn(key, written, f"{robot} names its dataset twice under {dict(key)}")
                        written[key] = (arguments["robot_type"], arguments["storage_root"])
                    self.assertEqual(written, expected[robot])
        # No fragment names a dataset: the family recorder carries the rate
        # and the limb links alone.
        for path in ["openarm/fragments/lerobot_recorder.json5", "so101/fragments/lerobot_recorder.json5"]:
            with self.subTest(path=path):
                recorder = combinations.load_json5(root / path, path)
                instance = instance_of(recorder, "recorder_inst")
                self.assertEqual(set(instance["arguments"]), {"fps"})
                self.assertNotIn("adjustments", recorder)


class SharedRobotBlockTests(unittest.TestCase):
    """A robot is wired into the same stack surfaces wherever it runs, so the
    launchers that offer one write the same entries under it. A fragment may
    not carry these writes, so each launcher holds its own copy; this is what
    keeps the copies in step."""

    def test_every_launcher_writes_the_same_entries_under_one_robot(self):
        root = Path(__file__).resolve().parents[2]
        blocks = collections.defaultdict(dict)
        for path in SIMULATION_LAUNCHERS:
            document = combinations.load_json5(root / path, path)
            for option in ROBOT_LAUNCHERS[path]:
                entries = robot_option(document, option).get("adjustments", [])
                # The simulation is the launcher's own instance: only the MCP
                # launcher turns its rendering on at the top level. The
                # applier of worlds is the MCP launcher's alone, and the test
                # below holds it to its link of the brain. The models of the
                # router brain are the launcher's own, and ROUTER_BRAIN_MODELS
                # holds each launcher to them; so are the task director's keys,
                # which the MCP launcher alone names.
                blocks[option][path] = [
                    entry for entry in entries
                    if entry["target"] not in ("simulation_inst", "sim_harness_inst")
                    and entry not in ROUTER_BRAIN_MODELS.values() and entry != TASK_DIRECTOR_KEYS
                ]
        for option, per_launcher in sorted(blocks.items()):
            first, *rest = sorted(per_launcher)
            for path in rest:
                with self.subTest(option=option, launcher=path):
                    self.assertEqual(per_launcher[path], per_launcher[first])
        # The applier of worlds waits for the brain of each OpenArm that runs
        # one: the MCP launcher links it under the robot, where the brain is
        # in reach, and no other launcher has an applier.
        for path in SIMULATION_LAUNCHERS:
            document = combinations.load_json5(root / path, path)
            for option in ROBOT_LAUNCHERS[path]:
                with self.subTest(option=option, launcher=path):
                    applier = [entry for entry in robot_option(document, option).get("adjustments", [])
                               if entry["target"] == "sim_harness_inst"]
                    expected = [{
                        "target": "sim_harness_inst",
                        "when": {"world_control": "world_control", "brain": ALL_BRAINS["openarm_sim"]},
                        "add_links": {"brain_model": ["brain_inst"]},
                    }] if (path, option) == ("mcp/simulation_mcp.json5", "openarm_sim") else []
                    self.assertEqual(applier, expected)
        # Rendering is asked for under the robot whose rig runs, except by
        # the MCP launcher, which turns it on for every copy at the top level.
        for path in SIMULATION_LAUNCHERS:
            document = combinations.load_json5(root / path, path)
            for option in ROBOT_LAUNCHERS[path]:
                with self.subTest(option=option, launcher=path):
                    simulation = [entry for entry in robot_option(document, option)["adjustments"]
                                  if entry["target"] == "simulation_inst"]
                    rendering = [] if path == "mcp/simulation_mcp.json5" else [
                        RENDERING_ON | {"when": {"camera_rig": "cameras_sim"}}]
                    self.assertEqual(simulation, rendering)


class OptionShapeTests(unittest.TestCase):
    """The shapes an option takes, as `peppy` takes them: a path or an
    object. What the daemon refuses the planner refuses, so a launcher that
    would fail at resolve fails while the plan is still being read."""

    def parts(self, spec):
        return combinations.fragment_parts(spec, "l.json5 option robot.arm", 1, "robot")

    def test_a_path_string_names_one_file(self):
        self.assertEqual(self.parts("fragments/arm.json5"), ["fragments/arm.json5"])

    def test_an_object_names_its_files_then_its_body(self):
        body = {"deployments": [{"source": {"name": "arm", "tag": "v1"}, "instances": []}]}
        spec = {
            "fragments": ["fragments/a.json5", "fragments/b.json5"],
            "adjustments": [{"target": "arm_inst", "set_arguments": {"speed": 1}}],
            **body,
        }
        self.assertEqual(
            self.parts(spec), ["fragments/a.json5", "fragments/b.json5", body]
        )

    def test_an_object_of_adjustments_alone_names_no_part(self):
        spec = {"adjustments": [{"target": "arm_inst", "set_arguments": {"speed": 1}}]}
        self.assertEqual(self.parts(spec), [])

    def test_a_list_is_refused_with_the_object_to_write(self):
        with self.assertRaises(combinations.Json5Error) as refusal:
            self.parts(["fragments/a.json5", "fragments/b.json5"])
        self.assertIn("{ fragments: [", str(refusal.exception))

    def test_an_empty_fragments_list_is_refused(self):
        with self.assertRaises(combinations.Json5Error):
            self.parts({"fragments": []})

    def test_an_empty_adjustments_list_is_refused(self):
        with self.assertRaises(combinations.Json5Error):
            self.parts({"fragments": ["fragments/a.json5"], "adjustments": []})

    def test_a_shape_the_daemon_refuses_is_refused(self):
        for spec in (
            ["a.json5"],
            42,
            "",
            "   ",
            {"fragments": "a.json5"},
            {"fragments": ["a.json5", 7]},
            {"fragments": [""]},
            {"fragments": ["a.json5"], "adjustments": {}},
            {"fragments": ["a.json5"], "adjustments": "nope"},
            {"fragments": ["a.json5"], "core_nodes": "notalist"},
            {"fragments": ["a.json5"], "adjustments": [{"target": "x"}]},
            {"fragments": ["a.json5"], "adjustments": [{"target": ""}]},
            {"fragments": ["a.json5"], "adjustments": [{"target": "x", "set_arguments": {}}]},
            {"fragments": ["a.json5"], "adjustments": [{"target": "x", "unset_links": []}]},
            {"fragments": ["a.json5"], "adjustments": [{"target": "x",
                                                       "set_argumnets": {"a": 1}}]},
            {"fragments": ["a.json5"], "adjustments": [{"target": "x",
                                                       "add_links": {"s": []}}]},
            {"fragments": ["a.json5"], "adjustments": [{"target": "x",
                                                       "add_links": {"s": ["a", "a"]}}]},
            {"fragments": ["a.json5"], "adjustments": [{"target": "x",
                                                       "add_links": {"s": [""]}}]},
            {"fragments": ["a.json5"], "adjustments": [{"target": "x", "when": {},
                                                       "set_arguments": {"a": 1}}]},
            {"fragments": ["a.json5"], "adjustments": [{"target": "x",
                                                       "set_arguments": {"": 1}}]},
            {"fragments": ["a.json5"], "adjustments": [{"target": "x",
                                                       "set_links": {"": "y"}}]},
            {"fragments": ["a.json5"], "adjustments": [{"target": "x",
                                                       "unset_links": [""]}]},
            {"fragments": ["a.json5"], "adjustments": [{"target": "x", "set_daemon_scopes": {}}]},
            {"fragments": ["a.json5"], "adjustments": [{"target": "x",
                                                       "set_daemon_scopes": {"": {"max_copies": 1}}}]},
            {"fragments": ["a.json5"], "adjustments": [{"target": "x",
                                                       "when": {"robot": "arm"},
                                                       "set_arguments": {"a": 1}}]},
        ):
            with self.subTest(spec=spec):
                with self.assertRaises(combinations.Json5Error):
                    self.parts(spec)

    def test_a_daemon_scope_is_an_operation_written_by_target_name(self):
        # peppy parses the scope against the exposure's daemon target when it
        # resolves the launcher; the planner reads the operation's shape.
        spec = {"fragments": ["fragments/a.json5"], "adjustments": [
            {"target": "framework_controls_inst",
             "set_daemon_scopes": {"stack": {"max_copies": 4, "options": [
                 {"option": "arm", "description": "A simulated arm"}]}}},
        ]}
        self.assertEqual(self.parts(spec), ["fragments/a.json5"])

    def test_the_launch_variables_of_a_target_are_an_operation_an_empty_list_included(self):
        # An empty list takes every launch variable from the target, so peppy
        # counts it as an operation.
        for variables in (["GEMINI_API_KEY"], ["GEMINI_API_KEY", "OPENROUTER_API_KEY"], []):
            with self.subTest(variables=variables):
                spec = {"fragments": ["fragments/a.json5"], "adjustments": [
                    {"target": "brain_inst", "set_env_from_launch": variables}]}
                self.assertEqual(self.parts(spec), ["fragments/a.json5"])

    def test_launch_variables_are_a_list_of_distinct_names(self):
        for variables, refusal in (
            ("GEMINI_API_KEY", "writes `set_env_from_launch` as a list of variable names"),
            ([""], "writes `set_env_from_launch` as a list of variable names"),
            ([7], "writes `set_env_from_launch` as a list of variable names"),
            (["GEMINI_API_KEY", "GEMINI_API_KEY"], "names one launch variable twice"),
        ):
            with self.subTest(variables=variables):
                spec = {"fragments": ["fragments/a.json5"], "adjustments": [
                    {"target": "brain_inst", "set_env_from_launch": variables}]}
                with self.assertRaises(combinations.Json5Error) as raised:
                    self.parts(spec)
                self.assertIn(refusal, str(raised.exception))

    def test_an_any_of_of_launch_variables_is_an_operation(self):
        # As peppy reads it: an object whose one key `any_of` holds two lists
        # of names or more, each name in one list only.
        for variables in (
            {"any_of": [["OPENAI_COMPATIBLE_API_BASE", "OPENAI_COMPATIBLE_API_KEY"], ["GEMINI_API_KEY"]]},
            {"any_of": [["TOOL_KEY", "A_KEY"], ["B_KEY"], ["C_KEY", "D_KEY"]]},
        ):
            with self.subTest(variables=variables):
                spec = {"fragments": ["fragments/a.json5"], "adjustments": [
                    {"target": "brain_inst", "set_env_from_launch": variables}]}
                self.assertEqual(self.parts(spec), ["fragments/a.json5"])

    def test_an_any_of_is_two_lists_of_distinct_names_or_more(self):
        shape = "as `{ any_of: [...] }` of two lists of them or more"
        for variables, refusal in (
            ({"any_of": [["A_KEY"]]}, shape),
            ({"any_of": []}, shape),
            ({"any_of": [["A_KEY"], []]}, shape),
            ({"any_of": "A_KEY"}, shape),
            ({"any_of": [["A_KEY"], ["B_KEY"]], "all": ["C_KEY"]}, shape),
            ({}, shape),
            ({"any_of": [["A_KEY"], [""]]}, "writes `set_env_from_launch` as a list of variable names"),
            ({"any_of": [["A_KEY", "A_KEY"], ["B_KEY"]]}, "names one launch variable twice"),
            ({"any_of": [["A_KEY"], ["A_KEY"]]}, "names one launch variable in two sets"),
            ({"any_of": [["A_KEY"], ["B_KEY", "A_KEY"]]}, "names one launch variable in two sets"),
            ({"any_of": [["A_KEY", "B_KEY"], ["C_KEY", "B_KEY"]]}, "names one launch variable in two sets"),
        ):
            with self.subTest(variables=variables):
                spec = {"fragments": ["fragments/a.json5"], "adjustments": [
                    {"target": "brain_inst", "set_env_from_launch": variables}]}
                with self.assertRaises(combinations.Json5Error) as raised:
                    self.parts(spec)
                self.assertIn(refusal, str(raised.exception))

    def test_an_adjustment_target_is_one_instance_or_a_list_of_distinct_ones(self):
        # As peppy reads it: a list names each instance once, each an id.
        listed = {"fragments": ["fragments/a.json5"], "adjustments": [
            {"target": ["framework_controls_inst", "sim_harness_inst"], "set_arguments": {"a": 1}}]}
        self.assertEqual(self.parts(listed), ["fragments/a.json5"])
        for target, refusal in [([], "instance id"), (["a_inst", "a_inst"], "twice"), (["a_inst", 7], "instance id")]:
            with self.subTest(target=target):
                spec = {"fragments": ["fragments/a.json5"], "adjustments": [{"target": target, "set_arguments": {"a": 1}}]}
                with self.assertRaises(combinations.Json5Error) as refused:
                    self.parts(spec)
                self.assertIn(refusal, str(refused.exception))

    def test_an_option_inside_a_body_carries_no_adjustments(self):
        spec = {"adjustments": [{"target": "x", "set_arguments": {"a": 1}}]}
        with self.assertRaises(combinations.Json5Error) as refusal:
            combinations.fragment_parts(spec, "l.json5 option robot.arm", depth=2)
        self.assertIn("an option inside a body does not carry", str(refusal.exception))

    def test_a_misspelled_key_is_refused(self):
        for spec in (
            {"fragment": "fragments/a.json5"},
            {"fragments": ["fragments/a.json5"], "adjustment": [{"target": "arm_inst"}]},
        ):
            with self.assertRaises(combinations.Json5Error) as refusal:
                self.parts(spec)
            self.assertIn("unknown key", str(refusal.exception))


class CombinationsTests(unittest.TestCase):
    def test_every_state_of_every_axis_in_reach_is_enumerated(self):
        combinations_found = combinations.launcher_selections(fleet_axes())
        # Stack: simulation (2) times scene commander (1 + unfilled) = 4, each
        # bare and with every copy: the plain join, then robot commander (2)
        # times recorder (1 + unfilled) = 4.
        self.assertEqual(len(combinations_found), 4 * (1 + 1 + 4))
        bare = [c for c in combinations_found if c.join_option is None]
        self.assertIn([("simulation", "mujoco"), ("scene_commander", None)], [c.words for c in bare])
        joined = [c for c in combinations_found if c.join_option == "openarm_v2"]
        self.assertIn(
            [("robot_commander", "ker_commander"), ("recorder", None)], [c.join_words for c in joined]
        )
        # The plain join writes no word and comes first, so where it runs the
        # same instances as a join that spells them out, it is the one launched.
        self.assertEqual(joined[0].join_words, [])
        self.assertEqual(
            combinations.render_words([("simulation", "mujoco"), ("scene_commander", None)]), "simulation=mujoco"
        )

    def test_the_plain_join_comes_first_and_is_enumerated_once(self):
        recorder = combinations.Axis("recorder", "zero_or_one", ["lerobot_recorder"])
        commander = combinations.Axis("robot_commander", "one", ["web_commander", "ker_commander"], deployed="web_commander")
        # Every selection writes a word: the plain join is one more.
        self.assertEqual(
            [combinations.render_words(selection) for selection in combinations.join_selections([commander])],
            ["", "robot_commander=web_commander", "robot_commander=ker_commander"],
        )
        # The selection leaving every axis unfilled writes no word: it is the
        # plain join, moved first and not repeated.
        self.assertEqual(
            [combinations.render_words(selection) for selection in combinations.join_selections([recorder])],
            ["", "recorder=lerobot_recorder"],
        )
        # An option with no axis of its own joins plain alone.
        self.assertEqual(combinations.join_selections([]), [[]])
        # A `one` axis without a default is named by every join: no plain join.
        model = combinations.Axis("model", "one", ["openarm_v1", "openarm_v2"])
        self.assertEqual(
            [combinations.render_words(selection) for selection in combinations.join_selections([model, recorder])],
            ["model=openarm_v1,recorder=lerobot_recorder", "model=openarm_v1",
             "model=openarm_v2,recorder=lerobot_recorder", "model=openarm_v2"],
        )

    def test_a_one_axis_with_a_single_option_is_no_choice(self):
        control = combinations.Axis("control", "one", ["shared"], deployed="shared")
        commander = combinations.Axis("robot_commander", "one", ["web_commander", "ker_commander"], deployed="web_commander")
        found = combinations.selections_of([control, commander])
        self.assertEqual(
            found,
            [[("robot_commander", "web_commander")], [("robot_commander", "ker_commander")]],
        )
        # A single option nothing deploys is a choice the launch has to
        # write out.
        undeployed = combinations.Axis("control", "one", ["shared"])
        self.assertEqual(
            combinations.selections_of([undeployed]), [[("control", "shared")]]
        )

    def test_a_one_axis_selected_by_the_file_brings_its_options_axes_in_reach(self):
        commander = combinations.Axis("robot_commander", "one", ["web_commander", "ker_commander"], deployed="web_commander")
        axes = [combinations.Axis("robot", "one", ["openarm_v2"], deployed="openarm_v2", nested={"openarm_v2": [commander]})]
        found = combinations.launcher_selections(axes)
        # The robot is the launcher's single deployed option, so the words
        # are its commander's alone.
        self.assertEqual(
            [c.words for c in found],
            [[("robot_commander", "web_commander")], [("robot_commander", "ker_commander")]],
        )

    def test_hub_inventory_covers_every_launcher_and_its_copies(self):
        root = Path(__file__).resolve().parents[2]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            combinations.command_enumerate(root)
        lines = output.getvalue().splitlines()

        def combos(launcher):
            return [line.split("\t") for line in lines if line.startswith(f"combo\t{launcher}\t")]

        # A join is plain (1) or under any selection of the robot's axes: an
        # OpenArm has two models, three commanders (`none` among
        # them), a recorder, a rig (off or on, `none` being the simulated
        # rig's off), a brain (off, ai_brain_vla or vlm_router_brain, and on
        # the simulated OpenArm task_director) and a
        # motion planner; an SO-101 two commanders, a recorder, a rig and a motion
        # planner. A selection its constraints refuse is still enumerated, and reported refused when it
        # resolves. The physical OpenArm has no plain join: its model has no
        # default, so every join names one.
        openarm, so101 = 2 * 3 * 2 * 2 * 3 * 2, 1 + 2 * 2 * 2 * 2
        openarm_sim, so101_sim = 1 + 2 * 3 * 2 * 2 * 4 * 2, 1 + 2 * 2 * 2 * 2
        # A base has four axes of its own, its rig (off or its camera), its
        # navigator (none or base_navigator), its lidar rig (off or its
        # lidar) and its mapper (off or the room mapper).
        base_sim = 1 + 2 * 2 * 2 * 2
        # The physical launcher: the endpoint and the headset each unfilled
        # or on, and the workflows on, as the file deploys them, or `none`,
        # each bare and joined by any physical robot. The workflows are a
        # `one` axis of two options, so every launch writes its word. The
        # file lists no robot, so no launch names one.
        physical = combos("physical")
        self.assertEqual(len(physical), 2 * 2 * 2 * (1 + openarm + so101))
        self.assertIn(["combo", "physical", "robot_control=robot_control,workflow_control=workflow_control", "", "", "", "-"], physical)
        self.assertIn(["combo", "physical", "workflow_control=workflow_control", "", "", "", "-"], physical)
        self.assertIn(["combo", "physical", "workflow_control=none", "", "", "", "-"], physical)
        self.assertEqual([c for c in physical if "workflow_control=" not in c[2]], [])
        self.assertIn(
            ["combo", "physical", "stack_commander=xr_commander,workflow_control=workflow_control", "", "so101", "robot_commander=none,recorder=lerobot_recorder,camera_rig=cameras", "-"],
            physical,
        )
        self.assertIn(
            ["combo", "physical", "robot_control=robot_control,stack_commander=xr_commander,workflow_control=workflow_control", "", "openarm", "model=openarm_v2,robot_commander=none,camera_rig=cameras,brain=ai_brain_vla", "-"],
            physical,
        )
        # The join of a manipulation workflow, onto the stack of the bare
        # launch: a v2 with its rig, the router brain and the motion planner.
        self.assertIn(
            ["combo", "physical", "workflow_control=workflow_control", "", "openarm", MANIPULATION_JOIN_WORDS, "-"],
            physical,
        )
        self.assertEqual([c for c in physical if c[3]], [])
        # An arm simulation launcher's stack: MuJoCo, Isaac Sim and Waldo with
        # and without their scene commander (5), the robots' endpoint unfilled
        # or on, and the stack's commander unfilled, the headset or the
        # Waldo commander; each launched with alpha under every selection of
        # its axes (the v2's, or the SO-101's) and joined by any simulated arm
        # robot.
        stacks = (1 + 2 + 2) * 2 * 3
        alpha_openarm, alpha_so101 = 2 * 3 * 2 * 2 * 4 * 2, 2 * 2 * 2 * 2
        sim = combos("openarm_simulation")
        self.assertEqual(len(sim), stacks * (alpha_openarm + openarm_sim + so101_sim))
        self.assertIn(["combo", "openarm_simulation", "simulation=mujoco,robot_control=robot_control", "", "", "", "-"], sim)
        self.assertIn(
            ["combo", "openarm_simulation", "simulation=mujoco,robot_control=robot_control,alpha.model=openarm_v2,alpha.robot_commander=none,alpha.camera_rig=cameras_sim", "", "", "", "-"],
            sim,
        )
        self.assertIn(["combo", "openarm_simulation", "simulation=waldo,robot_control=robot_control", "", "so101_sim", "", "-"], sim)
        self.assertIn(
            ["combo", "openarm_simulation", "simulation=waldo,scene_commander=web_scene_commander", "", "", "", "-"],
            sim,
        )
        self.assertIn(
            ["combo", "openarm_simulation", "simulation=mujoco,robot_control=robot_control", "", "openarm_sim", "model=openarm_v2,robot_commander=none,camera_rig=cameras_sim", "-"],
            sim,
        )
        self.assertIn(
            ["combo", "openarm_simulation", "simulation=isaac_sim,stack_commander=xr_commander", "", "openarm_sim", "model=openarm_v2,robot_commander=none,recorder=lerobot_recorder,camera_rig=cameras_sim", "-"],
            sim,
        )
        self.assertIn(
            ["combo", "openarm_simulation", "simulation=waldo,stack_commander=waldo_commander,alpha.model=openarm_v2,alpha.robot_commander=none,alpha.camera_rig=none", "", "", "", "-"],
            sim,
        )
        references = next(line for line in lines if line.startswith("launcher\topenarm_simulation\t"))
        for reference in [
            "mcp/fragments/robot_control.json5",
            "openarm/fragments/openarm_sim.json5",
            "teleop/fragments/xr_commander.json5",
            "so101/fragments/so101_sim.json5",
            "simulation/fragments/waldo.json5",
        ]:
            self.assertIn(reference, references)
        self.assertNotIn("world_control", references)
        self.assertIn("mcp/fragments/framework_controls.json5", references)
        # The so101_simulation launcher: the same selections and the
        # workflows unfilled or on, joined by any simulated robot, plain and
        # under every selection of its axes.
        so101_launcher = combos("so101_simulation")
        self.assertEqual(len(so101_launcher), 2 * stacks * (alpha_so101 + openarm_sim + so101_sim))
        self.assertIn(["combo", "so101_simulation", "simulation=waldo", "", "", "", "-"], so101_launcher)
        self.assertIn(
            ["combo", "so101_simulation", "simulation=waldo,robot_control=robot_control,alpha.robot_commander=so101_leader,alpha.recorder=lerobot_recorder", "", "", "", "-"],
            so101_launcher,
        )
        self.assertIn(["combo", "so101_simulation", "simulation=mujoco,robot_control=robot_control", "", "so101_sim", "", "-"], so101_launcher)
        self.assertIn(
            ["combo", "so101_simulation", "simulation=waldo,robot_control=robot_control", "", "so101_sim", "robot_commander=none,camera_rig=cameras_sim", "-"],
            so101_launcher,
        )
        self.assertIn(
            ["combo", "so101_simulation", "simulation=isaac_sim,robot_control=robot_control,stack_commander=xr_commander", "", "openarm_sim", "model=openarm_v2,robot_commander=none,camera_rig=none", "-"],
            so101_launcher,
        )
        # The botshare_simulation launcher: the same simulations with and
        # without their scene commander, the robots' endpoint unfilled or on,
        # and the stack's commander unfilled, the headset or the Waldo
        # commander; each launched with alpha under every selection of its
        # rig, its navigator, its lidar rig and its mapper, and joined by a
        # base, plain and under every selection of its axes.
        base_stacks, alpha_base = (1 + 2 + 2) * 2 * 3, 2 * 2 * 2 * 2
        base_launcher = combos("botshare_simulation")
        self.assertEqual(len(base_launcher), base_stacks * (alpha_base + base_sim))
        self.assertIn(["combo", "botshare_simulation", "simulation=waldo", "", "", "", "-"], base_launcher)
        self.assertIn(["combo", "botshare_simulation", "simulation=mujoco", "", "", "", "-"], base_launcher)
        self.assertIn(
            ["combo", "botshare_simulation", "simulation=waldo,robot_control=robot_control,alpha.camera_rig=cameras_sim,alpha.navigator=none,alpha.lidar_rig=none,alpha.mapper=none", "", "", "", "-"],
            base_launcher,
        )
        self.assertIn(
            ["combo", "botshare_simulation", "simulation=waldo,robot_control=robot_control,stack_commander=waldo_commander", "", "", "", "-"],
            base_launcher,
        )
        self.assertIn(
            ["combo", "botshare_simulation", "simulation=waldo,robot_control=robot_control,alpha.camera_rig=cameras_sim,alpha.navigator=base_navigator,alpha.lidar_rig=none,alpha.mapper=none", "", "", "", "-"],
            base_launcher,
        )
        self.assertIn(
            ["combo", "botshare_simulation", "simulation=waldo,scene_commander=web_scene_commander", "", "botshare_sim", "", "-"],
            base_launcher,
        )
        self.assertIn(
            ["combo", "botshare_simulation", "simulation=waldo,robot_control=robot_control", "", "botshare_sim", "camera_rig=cameras_sim,navigator=none,lidar_rig=none,mapper=none", "-"],
            base_launcher,
        )
        self.assertIn(
            ["combo", "botshare_simulation", "simulation=waldo,robot_control=robot_control", "", "botshare_sim", "camera_rig=cameras_sim,navigator=base_navigator,lidar_rig=none,mapper=none", "-"],
            base_launcher,
        )
        references = next(line for line in lines if line.startswith("launcher\tbotshare_simulation\t"))
        for reference in [
            "botshare/fragments/botshare_sim.json5",
            "botshare/fragments/cameras_sim.json5",
            "botshare/fragments/base_navigator.json5",
            "mcp/fragments/robot_control.json5",
            "mcp/fragments/framework_controls.json5",
            "simulation/fragments/waldo.json5",
            "teleop/fragments/xr_commander.json5",
            "teleop/fragments/waldo_commander.json5",
        ]:
            self.assertIn(reference, references)
        self.assertNotIn("mcp/fragments/workflow_control.json5", references)
        # The simulation_mcp launcher: the same stacks with the world's
        # endpoint on or off as well (the constraint refuses it off Waldo at
        # resolve; the framework's endpoint comes with the robots' on its
        # option, so it adds no combination, and the workflows are an axis
        # of one option, which no launch word selects, so they add none
        # either), each launched bare, with no
        # robot, naming any one robot at launch, and joined by any robot,
        # plain and under every selection of its axes. The file lists no
        # copy, so no launch word names one. The entries state no commander
        # of its own and the rendered rig for every copy of their option, so
        # the copy a launch names and the plain join of an arm robot are
        # robots the headset leads, and the planner picks all of it up from
        # the index and the fragments alone.
        robot_control = combos("simulation_mcp")
        self.assertEqual(len(robot_control), stacks * 2 * (1 + 3 + openarm_sim + so101_sim + base_sim))
        self.assertEqual([c for c in robot_control if "workflow_control" in c[2]], [])
        # The planner holds itself to peppy's own ceiling, COMBINATION_CEILING
        # of daemon-config-internal's compose/check.rs, 16384. The file's
        # selections number more than half of it, so the workflows have one
        # option and no `none`.
        self.assertEqual(combinations.COMBINATION_CEILING, 16384)
        self.assertLessEqual(len(robot_control), combinations.COMBINATION_CEILING)
        self.assertGreater(2 * len(robot_control), combinations.COMBINATION_CEILING)
        stack = "simulation=waldo,robot_control=robot_control,world_control=world_control,stack_commander=xr_commander"
        self.assertIn(["combo", "simulation_mcp", stack, "", "", "", "-"], robot_control)
        # The Waldo commander beside a joined base, whose stick leads it.
        self.assertIn(
            ["combo", "simulation_mcp",
             "simulation=waldo,robot_control=robot_control,world_control=world_control,stack_commander=waldo_commander",
             "", "botshare_sim", "", "-"],
            robot_control,
        )
        self.assertIn(["combo", "simulation_mcp", stack, "openarm_sim", "", "", "-"], robot_control)
        self.assertIn(["combo", "simulation_mcp", stack, "so101_sim", "", "", "-"], robot_control)
        self.assertIn(["combo", "simulation_mcp", stack, "botshare_sim", "", "", "-"], robot_control)
        self.assertIn(["combo", "simulation_mcp", stack, "", "openarm_sim", "", "-"], robot_control)
        self.assertEqual([c for c in robot_control if "alpha." in c[2]], [])
        self.assertIn(
            ["combo", "simulation_mcp", stack, "", "so101_sim", "robot_commander=none,camera_rig=cameras_sim", "-"],
            robot_control,
        )
        self.assertIn(
            ["combo", "simulation_mcp", stack, "", "openarm_sim", "model=openarm_v2,robot_commander=none,camera_rig=cameras_sim,brain=ai_brain_vla", "-"],
            robot_control,
        )
        self.assertIn(
            ["combo", "simulation_mcp", "simulation=waldo,scene_commander=web_scene_commander,robot_control=robot_control,world_control=world_control,stack_commander=xr_commander", "", "", "", "-"],
            robot_control,
        )
        self.assertIn(["combo", "simulation_mcp", "simulation=mujoco,robot_control=none,world_control=none,stack_commander=none", "", "", "", "-"], robot_control)
        self.assertIn(["combo", "simulation_mcp", "simulation=mujoco,robot_control=robot_control,world_control=none,stack_commander=xr_commander", "so101_sim", "", "", "-"], robot_control)
        references = next(line for line in lines if line.startswith("launcher\tsimulation_mcp\t"))
        for reference in [
            "mcp/fragments/robot_control.json5",
            "openarm/fragments/openarm_sim.json5",
            "teleop/fragments/xr_commander.json5",
            "so101/fragments/so101_sim.json5",
            "simulation/fragments/waldo.json5",
            "mcp/fragments/world_control.json5",
            "mcp/fragments/workflow_control.json5",
            "mcp/fragments/framework_controls.json5",
            "common/fragments/none.json5",
        ]:
            self.assertIn(reference, references)
    def test_fragment_files_are_named_for_their_option(self):
        root = Path(__file__).resolve().parents[2]
        for document in sorted(root.rglob("*.json5")):
            if document.name == "peppy_repository.json5" or "examples" in document.parts or ".github" in document.parts:
                continue
            for axis in combinations.load_json5(document, str(document)).get("components", []):
                for option, spec in axis["options"].items():
                    # An option naming several files ends with its own; the
                    # ones before it are shared with another option or deploy
                    # what comes with its own. An option written in place
                    # names no file.
                    files = [
                        part
                        for part in combinations.fragment_parts(spec, str(document))
                        if isinstance(part, str)
                    ]
                    if not files:
                        continue
                    self.assertEqual(Path(files[-1]).stem, option,
                                     f"{document}: {axis['name']}={option} selects {files[-1]}")

    def test_a_fragment_adjusts_only_instances_it_deploys(self):
        root = Path(__file__).resolve().parents[2]
        for path in sorted(root.rglob("*.json5")):
            if ".github" in path.parts:
                continue
            document = combinations.load_json5(path, str(path))
            if not isinstance(document, dict) or document.get("peppy_schema") != "launcher_fragment/v1":
                continue
            deployed = set()
            def walk(node):
                for entry in node.get("deployments", []) or []:
                    if "source" in entry and "instances" in entry:
                        deployed.update(instance["instance_id"] for instance in entry["instances"])
                for axis in node.get("components", []) or []:
                    for spec in axis["options"].values():
                        for part in combinations.fragment_parts(spec, path):
                            if isinstance(part, dict):
                                walk(part)
            walk(document)
            for adjustment in document.get("adjustments", []) or []:
                self.assertIn(
                    adjustment["target"], deployed,
                    f"{path.relative_to(root)} adjusts `{adjustment['target']}`, which it does not deploy; "
                    "the launcher writes what crosses out of a fragment, under the option that selects it",
                )

    def test_fragment_paths_follow_domain_layout_and_are_all_referenced(self):
        root = Path(__file__).resolve().parents[2]
        index = combinations.load_json5(root / "peppy_repository.json5", "index")
        references = set()
        for entry in index["launchers"].values():
            references.update(combinations.read_launcher(root, entry["path"]).references)
        fragments = set()
        for path in root.rglob("*.json5"):
            document = combinations.load_json5(path, str(path))
            if not isinstance(document, dict) or document.get("peppy_schema") != "launcher_fragment/v1":
                continue
            relative = path.relative_to(root)
            self.assertEqual(relative.parts[1], "fragments", str(relative))
            self.assertEqual(len(relative.parts), 3, str(relative))
            fragments.add(relative.as_posix())
        self.assertEqual(references, fragments)

    def test_both_robots_share_capabilities_and_own_their_tuning(self):
        root = Path(__file__).resolve().parents[2]
        # The headset is one instance per stack, from one fragment every
        # launcher with an arm robot shares, with one rate and one gripper
        # travel for every robot it leads; the recorder is one per family,
        # shared by the physical and the simulated robot, its rate and limb
        # links the family's, written where the family deploys it.
        for robot, launcher in [
            ("openarm", "physical.json5"),
            ("openarm_sim", "openarm_simulation.json5"),
            ("so101", "physical.json5"),
            ("so101_sim", "so101_simulation.json5"),
        ]:
            with self.subTest(robot=robot):
                references = combinations.read_launcher(root, launcher).references
                self.assertIn("teleop/fragments/xr_commander.json5", references)
                robot_file = combinations.load_json5(root / ROBOT_FILES[robot], robot)
                axes = {axis["name"]: axis for axis in robot_file["components"]}
                self.assertEqual({"robot_commander", "recorder", "camera_rig"} - set(axes), set())
                self.assertEqual(axes["recorder"]["options"], {"lerobot_recorder": "lerobot_recorder.json5"})
                document = combinations.load_json5(root / launcher, launcher)
                self.assertEqual([a for a in robot_option(document, robot)["adjustments"]
                                  if a["target"] == HEADSET and "set_arguments" in a], [])
        for path, fps in [("openarm/fragments/lerobot_recorder.json5", 15),
                          ("so101/fragments/lerobot_recorder.json5", 30)]:
            with self.subTest(path=path):
                recorder = combinations.load_json5(root / path, path)
                self.assertEqual(instance_of(recorder, "recorder_inst")["arguments"], {"fps": fps})
        document = combinations.load_json5(
            root / "teleop/fragments/xr_commander.json5", "xr_commander")
        self.assertEqual(instance_of(document, HEADSET)["arguments"],
                         {"command_rate_hz": 100, "gripper_open_fraction": 0.5})
        # The sensor streams stay empty until a launcher with Waldo binds
        # them: no other engine serves them.
        self.assertEqual(list(instance_of(document, HEADSET)["links"]), ["sensor_streams"])
        self.assertIn("vacant", instance_of(document, HEADSET)["links"]["sensor_streams"])
        # The headset follows the fleet listing and holds the lease of the
        # robot a person drives, in every launcher that deploys it.
        self.assertEqual(instance_of(document, HEADSET)["daemon_scopes"],
                         {"fleet": {"members": ["changes", "lease"]}})
        self.assertNotIn("adjustments", document)



    def test_a_deployed_copy_selects_its_own_axes_with_copy_scoped_launch_words(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "fleet.json5").write_text(json.dumps({"components": [
                {"name": "robot", "cardinality": "zero_or_more", "options": {"openarm_v2": {
                    "components": [
                        {"name": "robot_commander", "options": {"web_commander": {}, "ker_commander": {}}},
                        {"name": "recorder", "cardinality": "zero_or_one", "options": {"lerobot_recorder": {}}},
                    ],
                    "deployments": [{"robot_commander": "web_commander"}],
                }}},
            ], "deployments": [
                {"robot": "openarm_v2", "instances": [{"instance_id": "alpha"}]},
            ]}))
            launcher = combinations.read_launcher(directory, "fleet.json5")
            self.assertEqual(launcher.copies, [combinations.Copy("alpha", "robot", "openarm_v2", {})])
            found = combinations.launcher_selections(launcher.axes, launcher.copies)
            # The copy runs the web commander with no recorder, which the
            # bare launch already covers; its three other states are words.
            self.assertEqual(
                [combinations.render_words(c.words) for c in found if c.join_option is None],
                [
                    "",
                    "alpha.robot_commander=web_commander,alpha.recorder=lerobot_recorder",
                    "alpha.robot_commander=ker_commander,alpha.recorder=lerobot_recorder",
                    "alpha.robot_commander=ker_commander",
                ],
            )

    def test_a_copys_with_names_the_selection_the_bare_launch_covers(self):
        commander = combinations.Axis(
            "robot_commander", "one", ["web_commander", "ker_commander"], deployed="web_commander")
        axes = [combinations.Axis(
            "robot", "zero_or_more", ["openarm_v2"], nested={"openarm_v2": [commander]})]
        copy = combinations.Copy("alpha", "robot", "openarm_v2", {"robot_commander": "ker_commander"})
        self.assertEqual(
            [combinations.render_words(words) for words in combinations.copy_selections(axes, copy)],
            ["alpha.robot_commander=web_commander"],
        )


    def test_a_one_or_more_axis_the_file_fills_enumerates_as_zero_or_more_does(self):
        commander = combinations.Axis("robot_commander", "one", ["web_commander", "ker_commander"], deployed="web_commander")
        alpha = combinations.Copy("alpha", "robot", "openarm_v2")
        found = {
            cardinality: combinations.launcher_selections(
                [combinations.Axis("robot", cardinality, ["openarm_v2"], deployed="openarm_v2",
                                   nested={"openarm_v2": [commander]})],
                [alpha],
            )
            for cardinality in ("zero_or_more", "one_or_more")
        }
        self.assertEqual(found["one_or_more"], found["zero_or_more"])
        # The copy the file deploys meets the floor, so the launch comes bare.
        self.assertEqual(found["one_or_more"][0], combinations.Combination([]))

    def test_a_one_or_more_axis_the_file_leaves_empty_is_filled_at_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "fleet.json5").write_text(json.dumps({"components": [
                {"name": "simulation", "cardinality": "zero_or_one", "options": {"waldo": {}}},
                {"name": "robot", "cardinality": "one_or_more", "options": {"openarm_v1": {}, "openarm_v2": {}}},
                {"name": "cameras", "cardinality": "zero_or_more", "options": {"wrist": {}}},
            ], "deployments": [{"robot": "openarm_v2"}, {"cameras": "wrist"}]}))
            launcher = combinations.read_launcher(directory, "fleet.json5")
        self.assertEqual(launcher.copies, [])
        self.assertEqual(launcher.unlisted, ("openarm_v2", "wrist"))
        found = combinations.launcher_selections(launcher.axes, launcher.copies, launcher.unlisted)
        # No launch comes bare and none joins onto a running stack: every one
        # names a robot with `--join`, each option in turn, under every
        # selection of the stack, alone and with the unlisted camera beside it.
        self.assertEqual(
            [(c.words, c.launch_joins, c.join_option) for c in found],
            [
                ([("simulation", "waldo")], ("openarm_v1",), None),
                ([("simulation", "waldo")], ("openarm_v1", "wrist"), None),
                ([("simulation", "waldo")], ("openarm_v2",), None),
                ([("simulation", "waldo")], ("openarm_v2", "wrist"), None),
                ([("simulation", None)], ("openarm_v1",), None),
                ([("simulation", None)], ("openarm_v1", "wrist"), None),
                ([("simulation", None)], ("openarm_v2",), None),
                ([("simulation", None)], ("openarm_v2", "wrist"), None),
            ],
        )
        # An axis the file has no entry for is named at launch all the same.
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "fleet.json5").write_text(json.dumps({"components": [
                {"name": "robot", "cardinality": "one_or_more", "options": {"openarm_v2": {}}},
            ]}))
            launcher = combinations.read_launcher(directory, "fleet.json5")
        found = combinations.launcher_selections(launcher.axes, launcher.copies, launcher.unlisted)
        self.assertEqual([(c.words, c.launch_joins) for c in found], [([], ("openarm_v2",))])

    def test_an_entry_listing_no_copy_is_an_option_a_launch_names_with_join(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "fleet.json5").write_text(json.dumps({"components": [
                {"name": "robot", "cardinality": "zero_or_more", "options": {"openarm_v2": {}}},
            ], "deployments": [{"robot": "openarm_v2"}]}))
            launcher = combinations.read_launcher(directory, "fleet.json5")
        self.assertEqual(launcher.copies, [])
        self.assertEqual(launcher.unlisted, ("openarm_v2",))
        # The launch comes bare and with the robot named, ahead of the joins.
        found = combinations.launcher_selections(launcher.axes, launcher.copies, launcher.unlisted)
        self.assertEqual(
            [(c.words, c.launch_joins, c.join_option) for c in found],
            [([], (), None), ([], ("openarm_v2",), None), ([], (), "openarm_v2")])

    def test_waldo_runs_the_debug_inspector_whatever_the_launch_selects(self):
        # The 3D viewer and the scene services are the debug inspector's, so
        # the fragment runs it from the first launch of every launcher
        # deploying Waldo; no adjustment of the fragment or of a launcher
        # touches `debug_inspector` or `plugins`. Every robot joins Waldo
        # bringing its own model, so the scene it opens, `default`, is the
        # fragment's too, and no launcher sets one.
        root = Path(__file__).resolve().parents[2]
        for launcher in ROBOT_LAUNCHERS:
            document = combinations.load_json5(root / launcher, launcher)
            self.assertEqual(pinned_waldo_arguments_written(document), [], launcher)
        waldo = combinations.load_json5(root / "simulation/fragments/waldo.json5", "waldo")
        arguments = instance_of(waldo, "simulation_inst")["arguments"]
        self.assertEqual((arguments["scene"], arguments["debug_inspector"]), ("default", True))
        self.assertIn("hand_teleop", arguments["plugins"].split(","))
        self.assertNotIn("adjustments", waldo)

    def test_waldos_fragment_leaves_the_drive_panel_out_of_its_plugins(self):
        # Waldo's page shows no drive panel: drive_controls is out of the
        # fragment's plugins, and listing it there shows the stick's panel.
        root = Path(__file__).resolve().parents[2]
        waldo = combinations.load_json5(root / "simulation/fragments/waldo.json5", "waldo")
        plugins = instance_of(waldo, "simulation_inst")["arguments"]["plugins"].split(",")
        self.assertNotIn("drive_controls", plugins)

    def test_a_launcher_that_sets_a_pinned_waldo_argument_is_caught(self):
        # The guard reads a launcher's top level and its robot options alike,
        # for each argument the Waldo fragment pins.
        for argument in ["debug_inspector", "plugins", "scene"]:
            with self.subTest(argument=argument):
                sets = {"target": "simulation_inst", "set_arguments": {argument: "other"}}
                launcher = fleet_launcher()
                launcher["adjustments"] = [sets]
                self.assertEqual(pinned_waldo_arguments_written(launcher), [argument])
                launcher = fleet_launcher()
                robot_option(launcher, "openarm_v2")["adjustments"] = [sets]
                self.assertEqual(pinned_waldo_arguments_written(launcher), [argument])

    def test_the_scene_commander_edits_and_observes_the_simulation_that_declares_it(self):
        root = Path(__file__).resolve().parents[2]
        # Each simulation that declares the commander offers the one panel
        # file, beside simulation_inst, the instance its scene_manipulation
        # and object_state links both name.
        for simulation in ["waldo", "isaac_sim"]:
            with self.subTest(simulation=simulation):
                path = f"simulation/fragments/{simulation}.json5"
                fragment = combinations.load_json5(root / path, path)
                commander = axis_of(fragment, "scene_commander")
                self.assertEqual(commander["options"], {"web_scene_commander": "web_scene_commander.json5"})
                self.assertEqual(fragment["deployments"][0]["instances"][0]["instance_id"], "simulation_inst")
                self.assertNotIn("adjustments", fragment)
        panel = combinations.load_json5(
            root / "simulation/fragments/web_scene_commander.json5", "web_scene_commander")
        instance = instance_of(panel, "scene_commander_inst")
        self.assertEqual(instance["links"]["simulation"], "simulation_inst")
        self.assertEqual(instance["links"]["objects"], "simulation_inst")
        self.assertEqual(instance["framework"], {"clock": "simulation"})

    def test_the_scene_commander_binds_lighting_daylight_materials_and_cameras_on_waldo_alone(self):
        root = Path(__file__).resolve().parents[2]
        # The page carries a panel for every contract the simulation serves:
        # the four slots are written vacant, and the panel's own adjustment
        # binds them to the simulation that implements them, Waldo.
        panel = combinations.load_json5(
            root / "simulation/fragments/web_scene_commander.json5", "web_scene_commander")
        instance = instance_of(panel, "scene_commander_inst")
        self.assertEqual(
            set(instance["links"]), {"simulation", "objects", "lighting", "daylight", "materials", "cameras"})
        for slot in ["lighting", "daylight", "materials", "cameras"]:
            self.assertEqual(set(instance["links"][slot]), {"vacant"})
            self.assertTrue(instance["links"][slot]["vacant"].strip())
        self.assertEqual(panel["adjustments"], [{
            "target": "scene_commander_inst", "when": {"simulation": "waldo"},
            "set_links": {
                "lighting": "simulation_inst", "daylight": "simulation_inst", "materials": "simulation_inst",
                "cameras": "simulation_inst",
            },
        }])
        for other in ["mujoco"]:
            with self.subTest(simulation=other):
                fragment = combinations.load_json5(root / f"simulation/fragments/{other}.json5", other)
                self.assertNotIn("scene_commander", [axis["name"] for axis in fragment.get("components", [])])


    def test_the_launcher_lists_each_robot_on_the_stacks_server(self):
        root = Path(__file__).resolve().parents[2]
        # Every target of the server is a set the robots fill, and the
        # server is the launcher's: the launcher lists a robot with its
        # identity, its guide, how it stands, the moves a model drives it by and the
        # robot-wide stop that ends them, the
        # cameras under the rig, and the brain and the recorder whenever they
        # run. None of it is guarded on the server: an entry naming an
        # instance the launch does not run is skipped. Every robot's
        # initializer says where it carries its sensors and its transform
        # server where its frames stand; the backbone of every arm robot
        # answers where its design lets it work, and only the OpenArm's says
        # how close its arms stand. Only a real driver reports per-motor
        # health and operator alerts, so the physical launcher alone lists
        # them, a report and an alert set per driver.
        readouts_of_every_robot = {
            "identity": ["init_inst"], "guide": ["init_inst"], "limb_state": ["backbone_inst"],
            "sensor_mounts": ["init_inst"], "transform_lookup": ["transforms_inst"], "workspace": ["backbone_inst"],
            "postures": ["backbone_inst"], "limb_motion": ["backbone_inst"], "robot_stop": ["backbone_inst"]}
        readouts = {
            "openarm": {**readouts_of_every_robot, "collision": ["backbone_inst"]},
            "so101": readouts_of_every_robot,
            # A mobile base's initializer says where it carries its sensors
            # and its transform server where its frames stand; its backbone
            # answers what the base is, its odometry, its moves and the
            # robot-wide stop.
            BASE_FAMILY: {"identity": ["init_inst"], "guide": ["init_inst"], "sensor_mounts": ["init_inst"],
                          "transform_lookup": ["transforms_inst"], "base_state": ["backbone_inst"],
                          "base_motion": ["backbone_inst"], "robot_stop": ["backbone_inst"]},
        }
        for path, robots in ROBOT_LAUNCHERS.items():
            document = combinations.load_json5(root / path, path)
            for robot in robots:
                with self.subTest(path=path, robot=robot):
                    entries = robot_option(document, robot)["adjustments"]
                    listing, = [a for a in entries if a["target"] == SERVER and "when" not in a]
                    telemetry = {"motor_health": TELEMETRY_SOURCES[family_of(robot)],
                                 "alerts": TELEMETRY_SOURCES[family_of(robot)]} if path == "physical.json5" else {}
                    self.assertEqual(listing, {"target": SERVER, "add_links": {**readouts[family_of(robot)], **telemetry}})
                    if family_of(robot) == BASE_FAMILY:
                        self.assertEqual([a for a in entries if "recorder" in a.get("when", {})], [])
                        continue
                    episodes, = [a for a in entries
                                 if a["target"] == SERVER and a.get("when") == {"recorder": "lerobot_recorder"}]
                    self.assertEqual(episodes["add_links"], {"recorder": ["recorder_inst"]})
                    self.assertFalse(any("robot_commander" in a.get("when", {})
                                         for a in entries if a["target"] == SERVER))

    def test_every_robot_with_no_commander_of_its_own_pairs_into_the_stacks_headset(self):
        root = Path(__file__).resolve().parents[2]
        # The robot's own fragment declares the pairs, by side, under the
        # headset and robot_commander=none, a base's under navigator=none as
        # well; the headset leads an arm in pose mode, and a base on
        # drive_link.
        pairs = {
            "openarm": {"leader_left_arm_pose": "headset_inst/left_arm",
                        "leader_right_arm_pose": "headset_inst/right_arm",
                        "leader_left_gripper": "headset_inst/left_gripper",
                        "leader_right_gripper": "headset_inst/right_gripper"},
            "so101": {"leader_pose": "headset_inst/right_arm",
                      "leader_gripper": "headset_inst/right_gripper"},
            BASE_FAMILY: {"leader_base": "headset_inst/base"},
        }
        for robot in ROBOT_FILES:
            with self.subTest(robot=robot):
                path = ROBOT_FILES[robot]
                document = combinations.load_json5(root / path, path)
                leads = HEADSET_LEADS_A_BASE if family_of(robot) == BASE_FAMILY else HEADSET_LEADS
                led, = [a for a in document["adjustments"] if a.get("when") == leads]
                pose_mode = {"set_arguments": {"upstream_mode": "pose"}} if family_of(robot) != BASE_FAMILY else {}
                self.assertEqual(led, {"target": "backbone_inst", "when": leads, **pose_mode,
                                       "set_links": pairs[family_of(robot)]})
        # The launcher binds the robot's postures, robot_stop and recorder
        # into the headset under the same guard, so its buttons reach the
        # robot it drives and a squeeze stops the moves in flight on it; a
        # base binds its robot_stop.
        for path, robots in ROBOT_LAUNCHERS.items():
            document = combinations.load_json5(root / path, path)
            for robot in robots:
                if family_of(robot) == BASE_FAMILY:
                    with self.subTest(path=path, robot=robot):
                        self.assertIn({"target": HEADSET, "when": HEADSET_LEADS_A_BASE,
                                       "add_links": {"robot_stop": ["backbone_inst"]}},
                                      robot_option(document, robot)["adjustments"])
                    continue
                with self.subTest(path=path, robot=robot):
                    entries = robot_option(document, robot)["adjustments"]
                    self.assertIn({"target": HEADSET, "when": HEADSET_LEADS,
                                   "add_links": {"postures": ["backbone_inst"],
                                                 "robot_stop": ["backbone_inst"]}}, entries)
                    self.assertIn({"target": HEADSET, "when": {**HEADSET_LEADS, "recorder": "lerobot_recorder"},
                                   "add_links": {"recorder": ["recorder_inst"]}}, entries)

    def test_the_waldo_commander_leads_an_arm_robot_with_no_commander_of_its_own_and_a_base_with_no_navigator(self):
        root = Path(__file__).resolve().parents[2]
        # One Waldo commander per stack, on the simulation's clock, reading
        # the targets of Waldo's "Start camera" panel; it follows the fleet
        # listing and holds the leases of the robots it drives, as the
        # headset does.
        # Waldo alone tracks hands, so the fragment refuses every other
        # simulation, saying what to type instead.
        commander = combinations.load_json5(root / "teleop/fragments/waldo_commander.json5", "waldo_commander")
        self.assertEqual([(d["source"], [i["instance_id"] for i in d["instances"]]) for d in commander["deployments"]],
                         [({"name": "waldo_commander", "tag": "v1"}, [WALDO_COMMANDER])])
        headset = combinations.load_json5(root / "teleop/fragments/xr_commander.json5", "xr_commander")
        self.assertEqual(instance_of(commander, WALDO_COMMANDER), {
            "instance_id": WALDO_COMMANDER, "framework": {"clock": "simulation"},
            "links": {"hand_targets": ["simulation_inst"], "drive_targets": ["simulation_inst"]},
            "daemon_scopes": instance_of(headset, HEADSET)["daemon_scopes"]})
        self.assertNotIn("adjustments", commander)
        waldo_alone, = commander["constraints"]
        self.assertEqual((waldo_alone["when"], waldo_alone["requires"]),
                         ({"stack_commander": "waldo_commander"}, [{"simulation": "waldo"}]))
        self.assertIn("launch with waldo, or with xr_commander", waldo_alone["reason"])
        # Waldo's "Start camera" panel reads the robots the commander drives
        # from its waldo_commander slot, vacant until a launcher that runs
        # the commander binds it (WALDO_COMMANDER_WIRING).
        # The fragment stands in every Waldo launcher, so the reason names the
        # launchers that offer the commander, and the word that runs it.
        waldo = combinations.load_json5(root / "simulation/fragments/waldo.json5", "waldo")
        vacancy = instance_of(waldo, "simulation_inst")["links"]["waldo_commander"]
        self.assertEqual(set(vacancy), {"vacant"})
        self.assertIn("--with waldo_commander", vacancy["vacant"])
        offering = {Path(path).stem for path in WALDO_COMMANDER_LAUNCHERS}
        named = set(re.findall(r"\b\w+_simulation\b|\bsimulation_mcp\b", vacancy["vacant"]))
        self.assertEqual(named, offering)
        # The robot's own fragment pairs its pose and gripper sockets into
        # the Waldo commander's slots in pose mode, under the commander and
        # robot_commander=none, the slots the headset's entry pairs into.
        for robot in ["openarm_sim", "so101_sim"]:
            with self.subTest(robot=robot):
                document = combinations.load_json5(root / ROBOT_FILES[robot], robot)
                by_headset, = [a for a in document["adjustments"] if a.get("when") == HEADSET_LEADS]
                by_commander, = [a for a in document["adjustments"] if a.get("when") == WALDO_COMMANDER_LEADS]
                self.assertEqual(by_commander, {
                    **by_headset, "when": WALDO_COMMANDER_LEADS,
                    "set_links": {socket: slot.replace(f"{HEADSET}/", f"{WALDO_COMMANDER}/")
                                  for socket, slot in by_headset["set_links"].items()}})
        # Each launcher that offers the Waldo commander binds the robot_stop
        # of each robot it leads into it under the same guard, the one
        # service it calls on a robot: an arm robot's under
        # robot_commander=none, a base's under navigator=none.
        for path in WALDO_COMMANDER_LAUNCHERS:
            document = combinations.load_json5(root / path, path)
            for robot in ROBOT_LAUNCHERS[path]:
                with self.subTest(path=path, robot=robot):
                    to_commander = [a for a in robot_option(document, robot)["adjustments"] if a["target"] == WALDO_COMMANDER]
                    leads = WALDO_COMMANDER_LEADS_A_BASE if family_of(robot) == BASE_FAMILY else WALDO_COMMANDER_LEADS
                    self.assertEqual(to_commander, [
                        {"target": WALDO_COMMANDER, "when": leads, "add_links": {"robot_stop": ["backbone_inst"]}}])

    def test_the_brains_tools_are_listed(self):
        root = Path(__file__).resolve().parents[2]
        for option in BRAINS:
            brain = combinations.load_json5(root / f"openarm/fragments/{option}.json5", option)
            self.assertNotIn("adjustments", brain)
        for path in ROBOT_LAUNCHERS:
            document = combinations.load_json5(root / path, path)
            for robot in ROBOT_LAUNCHERS[path]:
                if family_of(robot) != "openarm":
                    continue
                with self.subTest(path=path, robot=robot):
                    entries = robot_option(document, robot)["adjustments"]
                    thinking, = [a for a in entries
                                 if a["target"] == SERVER and a.get("when") == {"brain": ALL_BRAINS[robot]}]
                    self.assertEqual(thinking["add_links"], {
                        "item_perception": ["brain_inst"], "item_manipulation": ["brain_inst"], "brain_model": ["brain_inst"]})

    def test_the_motion_planner_is_listed_and_maps_its_rigs_chest_camera(self):
        root = Path(__file__).resolve().parents[2]
        # Every launcher lists the planner's tools whenever it runs and gives
        # it the chest camera of the rig the copy selects; the planner takes
        # the robot's model from the copy's initializer, so no model of
        # OpenArm refuses it.
        planner = combinations.load_json5(root / "openarm/fragments/motion_planner.json5", "motion_planner")
        self.assertNotIn("adjustments", planner)
        [[instance]] = [d["instances"] for d in planner["deployments"]]
        self.assertEqual(instance["links"]["identity"], "init_inst")
        for path in ["openarm/fragments/openarm.json5", "openarm/fragments/openarm_sim.json5"]:
            with self.subTest(path=path):
                document = combinations.load_json5(root / path, path)
                self.assertFalse([c for c in document["constraints"]
                                  if c["when"] == {"motion_planner": "motion_planner"}])
        for path, robots in ROBOT_LAUNCHERS.items():
            document = combinations.load_json5(root / path, path)
            for robot in robots:
                if family_of(robot) != "openarm":
                    continue
                with self.subTest(path=path, robot=robot):
                    rig = "cameras_sim" if robot == "openarm_sim" else "cameras"
                    entries = robot_option(document, robot)["adjustments"]
                    self.assertIn({"target": SERVER, "when": {"motion_planner": "motion_planner"},
                                   "add_links": {"planner": ["planner_inst"]}}, entries)
                    self.assertEqual([a for a in entries if a["target"] == "planner_inst" and "set_framework" not in a], [
                        {"target": "planner_inst", "when": {"motion_planner": "motion_planner", "camera_rig": rig},
                         "set_links": {"camera": "chest", "geometry": "chest"}}])

    def test_both_brains_stand_in_the_same_place_with_the_same_arguments(self):
        root = Path(__file__).resolve().parents[2]
        # Either brain is brain_inst on the same links with the same limbs
        # and camera, so every rule that names brain_inst holds for both;
        # each starts on its node's default perception model. The router
        # brain alone has the motion planner's slot, written vacant: a
        # launcher binds it when the copy selects the planner.
        local, router = (
            combinations.load_json5(root / f"openarm/fragments/{option}.json5", option)["deployments"] for option in BRAINS
        )
        [[local_instance]], [[router_instance]] = [d["instances"] for d in local], [d["instances"] for d in router]
        self.assertEqual([d["source"] for d in local + router], [{"name": "ai_brain_vla", "tag": "v1"}, {"name": "vlm_router_brain", "tag": "v1"}])
        self.assertEqual(local_instance["instance_id"], router_instance["instance_id"])
        router_links = dict(router_instance["links"])
        self.assertIn("vacant", router_links.pop("motion_planning"))
        self.assertEqual(local_instance["links"], router_links)
        self.assertEqual(local_instance["arguments"], {"limbs": "left_arm:left_gripper,right_arm:right_gripper", "camera_name": "chest",
                                                       "lookup_timeout_s": 0.1})
        self.assertEqual(router_instance["arguments"], local_instance["arguments"])

    def test_the_brain_sees_through_its_rigs_chest_camera_and_names_by_words(self):
        root = Path(__file__).resolve().parents[2]
        # Every launcher gives either brain the chest camera its rig binds,
        # colour and depth with the intrinsics the camera serves: the
        # rendered relay in a simulation, the ZED on hardware. A simulation under
        # Waldo also enrols the catalogue's table objects, the prototypes
        # ai_brain_vla ships, so a rendered mesh whose look the words miss
        # keeps the catalogue's name; that is a condition of the simulation,
        # and the robot's brain names by words alone, with no gallery. The
        # router brain also gets the rig's two wrist cameras, through which
        # its aligning model looks before a grasp, starts on the models its
        # launcher sets (ROUTER_BRAIN_MODELS), and plans its transits with the
        # copy's motion planner when the copy selects one.
        def sees(path, robot, rig, enrols):
            writes = []
            if enrols:
                writes.append({"target": "brain_inst", "when": {"brain": "ai_brain_vla", "simulation": "waldo"},
                               "set_arguments": {"perception_gallery": "waldo_catalogue"}})
            writes.append({"target": "brain_inst", "when": {"brain": ALL_BRAINS[robot], "camera_rig": rig},
                           "set_links": {"camera": "chest", "geometry": "chest"}})
            writes.append({"target": "brain_inst", "when": {"brain": ROUTER_BRAINS[robot], "camera_rig": rig},
                           "add_links": {"wrist_cameras": ["wrist_left", "wrist_right"]}})
            writes.append(ROUTER_BRAIN_MODELS[path])
            writes.append({"target": "brain_inst", "when": {"brain": ROUTER_BRAINS[robot], "motion_planner": "motion_planner"},
                           "set_links": {"motion_planning": "planner_inst"}})
            return writes

        for path, robots in ROBOT_LAUNCHERS.items():
            document = combinations.load_json5(root / path, path)
            for robot in robots:
                if family_of(robot) != "openarm":
                    continue
                with self.subTest(path=path, robot=robot):
                    writes = [a for a in robot_option(document, robot)["adjustments"]
                              if a["target"] == "brain_inst" and "set_framework" not in a]
                    expected = (sees(path, robot, "cameras_sim", enrols=True) if robot == "openarm_sim"
                                else sees(path, robot, "cameras", enrols=False))
                    self.assertEqual(writes, expected)
                    for write in writes:
                        self.assertNotIn("perception_gallery", write.get("set_arguments", {}) if robot != "openarm_sim" else {},
                                         "a physical brain enrols nothing")

    def test_the_task_director_stands_beside_the_router_brain(self):
        root = Path(__file__).resolve().parents[2]
        # The simulated OpenArm's task_director option deploys the router
        # brain and the task director together; the physical OpenArm does
        # not offer it.
        axes = {axis["name"]: axis for axis in
                combinations.load_json5(root / ROBOT_FILES["openarm_sim"], "openarm_sim")["components"]}
        self.assertEqual(axes["brain"]["options"]["task_director"],
                         {"fragments": ["vlm_router_brain.json5", "task_director.json5"]})
        axes = {axis["name"]: axis for axis in
                combinations.load_json5(root / ROBOT_FILES["openarm"], "openarm")["components"]}
        self.assertEqual(list(axes["brain"]["options"]), BRAINS)
        # The director reaches the robot through its own instances alone:
        # the backbone, the initializer, the tree of frames and the router
        # brain. Its motion planner's slot is vacant until a launcher binds it.
        fragment = combinations.load_json5(root / "openarm/fragments/task_director.json5", "task_director")
        self.assertNotIn("adjustments", fragment)
        [deployment] = fragment["deployments"]
        self.assertEqual(deployment["source"], {"name": "task_director", "tag": "v1"})
        [instance] = deployment["instances"]
        self.assertEqual(instance["instance_id"], TASK_DIRECTOR)
        self.assertEqual(instance["arguments"], {"runs_root": "/var/tmp/peppy_task_director"})
        links = dict(instance["links"])
        self.assertEqual(set(links.pop("motion_planning")), {"vacant"})
        self.assertEqual(links, {
            **dict.fromkeys(["limb_motion", "limb_state", "postures", "robot_stop", "workspace", "collision_status"],
                            "backbone_inst"),
            **dict.fromkeys(["robot_identity", "robot_guide", "sensor_mounts"], "init_inst"),
            "transform_lookup": "transforms_inst",
            **dict.fromkeys(["item_perception", "item_manipulation", "brain_model"], "brain_inst"),
        })
        # Every launcher lists the director under the robot and gives it the
        # rig's cameras and the copy's planner; the MCP launcher alone names
        # its model keys, after which a launch with GEMINI_API_KEY alone is
        # clean.
        for path in SIMULATION_LAUNCHERS:
            if "openarm_sim" not in ROBOT_LAUNCHERS[path]:
                continue
            with self.subTest(path=path):
                document = combinations.load_json5(root / path, path)
                writes = [a for a in robot_option(document, "openarm_sim")["adjustments"]
                          if (a["target"] == TASK_DIRECTOR and "set_framework" not in a)
                          or a.get("when") == {"brain": "task_director"}]
                keys = [TASK_DIRECTOR_KEYS] if path == "mcp/simulation_mcp.json5" else []
                self.assertEqual(writes, [
                    {"target": SERVER, "when": {"brain": "task_director"},
                     "add_links": {"task_director": [TASK_DIRECTOR]}},
                    *keys,
                    {"target": TASK_DIRECTOR, "when": {"brain": "task_director", "camera_rig": "cameras_sim"},
                     "add_links": {"color_cameras": ["wrist_left", "wrist_right"], "rgbd_cameras": ["chest"],
                                   "camera_geometry": ["wrist_left", "wrist_right", "chest"]}},
                    {"target": TASK_DIRECTOR, "when": {"brain": "task_director", "motion_planner": "motion_planner"},
                     "set_links": {"motion_planning": "planner_inst"}},
                ])

    def test_the_backbone_reads_the_geometry_of_its_rigs_chest_camera(self):
        root = Path(__file__).resolve().parents[2]
        # The workspace answers judge what the camera the robot finds items
        # with sees from that camera's geometry, a slot the robot file writes
        # vacant: a robot without a rig has no chest camera to read. Each
        # robot binds its rig's chest camera whenever the rig runs, whatever
        # its brain: the ZED Mini on hardware, the rendered relay in a
        # simulation. The robot file deploys the backbone and declares the
        # rig, so it writes the binding, and no launcher writes the slot.
        # Neither robot file offers its rig on a v1.
        for robot, when, rig_file, chest_node in [
            ("openarm", {"camera_rig": "cameras"}, "cameras.json5", "zed_camera"),
            ("openarm_sim", {"camera_rig": "cameras_sim"}, "cameras_sim.json5", "sim_rgbd_camera"),
        ]:
            with self.subTest(robot=robot):
                document = combinations.load_json5(root / ROBOT_FILES[robot], robot)
                vacancy = instance_of(document, "backbone_inst")["links"]["perception_geometry"]
                self.assertEqual(set(vacancy), {"vacant"})
                self.assertTrue(vacancy["vacant"].strip())
                self.assertEqual(
                    [a for a in document["adjustments"] if writes_link(a, "perception_geometry")],
                    [{"target": "backbone_inst", "when": when,
                      "set_links": {"perception_geometry": "chest"}}])
                # The camera the binding names is the rig's RGB-D node, which
                # serves camera_geometry.
                rig = option_file(ROBOT_FILES[robot], rig_file)
                chest, = [deployment["source"] for deployment in rig["deployments"]
                          for instance in deployment["instances"] if instance["instance_id"] == "chest"]
                self.assertEqual(chest, {"name": chest_node, "tag": "v1"})
        for path, robots in ROBOT_LAUNCHERS.items():
            document = combinations.load_json5(root / path, path)
            for robot in robots:
                with self.subTest(path=path, robot=robot):
                    self.assertEqual([a for a in robot_option(document, robot)["adjustments"]
                                      if writes_link(a, "perception_geometry")], [])

    def test_each_physical_camera_reads_its_frame_from_the_initializer(self):
        root = Path(__file__).resolve().parents[2]
        # Each camera of a physical rig names in every picture the frame the
        # initializer's sensor_mounts gives for its instance id, by the rig's
        # own write. The test of the robot's tree holds that no launcher
        # writes the slot.
        for robot, cameras in [("openarm", ["wrist_left", "wrist_right", "chest"]), ("so101", ["wrist"])]:
            with self.subTest(robot=robot):
                rig = option_file(ROBOT_FILES[robot], "cameras.json5")
                written = {instance["instance_id"]: instance["links"]["sensor_mounts"]
                           for deployment in rig["deployments"] for instance in deployment["instances"]}
                self.assertEqual(written, dict.fromkeys(cameras, "init_inst"))
                self.assertEqual([a for a in rig.get("adjustments", []) if writes_link(a, "sensor_mounts")], [])

    def test_the_record_button_binds_on_the_commander_that_carries_one(self):
        root = Path(__file__).resolve().parents[2]
        # The panel binds the recorder on its own instance, and the launcher
        # binds a robot's recorder on the stack's headset; the KER and the
        # SO-101 leader carry no button and record over the endpoint alone.
        button = {"target": "commander_inst", "when": {"recorder": "lerobot_recorder"},
                  "add_links": {"recorder": ["recorder_inst"]}}
        for path, carries in [("openarm/fragments/web_commander.json5", True),
                              ("openarm/fragments/ker_commander.json5", False),
                              ("so101/fragments/so101_leader.json5", False)]:
            with self.subTest(path=path):
                leader = combinations.load_json5(root / path, path)
                buttons = [a for a in leader.get("adjustments", []) if "recorder" in a.get("add_links", {})]
                self.assertEqual(buttons, [button] if carries else [])
        for path, robots in ROBOT_LAUNCHERS.items():
            document = combinations.load_json5(root / path, path)
            for robot in robots:
                with self.subTest(path=path, robot=robot):
                    self.assertEqual([a for a in robot_option(document, robot)["adjustments"]
                                      if a["target"] == "commander_inst" and "recorder" in a.get("add_links", {})], [])

    def test_a_simulated_robot_reads_the_simulations_clock_everywhere(self):
        root = Path(__file__).resolve().parents[2]
        # A robot writes nothing onto the server, and a simulated one declares
        # the simulation's clock on the instances it deploys where it deploys
        # them, its transform server among them; the commander, the recorder,
        # an OpenArm's brain and its motion planner are shared with the
        # physical robot, so the launcher binds those, and the task director
        # beside the brain too.
        for robot, path in ROBOT_FILES.items():
            with self.subTest(path=path):
                document = combinations.load_json5(root / path, path)
                adjustments = document.get("adjustments", [])
                self.assertEqual([a for a in adjustments if a["target"] == SERVER], [])
                self.assertEqual([a for a in adjustments if "set_framework" in a], [])
                simulated = robot.endswith("_sim")
                # An OpenArm's initializer is its model option's; the
                # initializer test holds those to the same clock.
                own = {"openarm": ["backbone_inst"], "so101": ["backbone_inst", "init_inst"],
                       BASE_FAMILY: ["backbone_inst", "init_inst"]}[family_of(robot)] + ["transforms_inst"]
                for instance_id in own:
                    self.assertEqual(
                        instance_of(document, instance_id).get("framework"),
                        {"clock": "simulation"} if simulated else None, instance_id)
        for path in SIMULATION_LAUNCHERS:
            document = combinations.load_json5(root / path, path)
            for robot in ROBOT_LAUNCHERS[path]:
                with self.subTest(path=path, robot=robot):
                    clocked = [a for a in robot_option(document, robot)["adjustments"] if "set_framework" in a]
                    # A base shares no instance with a physical robot.
                    expected = {"openarm": ["commander_inst", "recorder_inst", "brain_inst", "planner_inst", TASK_DIRECTOR],
                                "so101": ["commander_inst", "recorder_inst", "planner_inst"],
                                BASE_FAMILY: []}[family_of(robot)]
                    self.assertCountEqual(
                        clocked, [{"target": target, "set_framework": {"clock": "simulation"}} for target in expected])

    def test_the_base_pairs_its_one_leader(self):
        root = Path(__file__).resolve().parents[2]
        base = combinations.load_json5(root / ROBOT_FILES["botshare_sim"], "botshare_sim")
        # drive_link takes one leader per base: the stack's commander, the
        # headset or the Waldo commander, while the base runs no navigator,
        # else its navigator. The base has no commander axis of its own.
        self.assertFalse(any(axis["name"] == "robot_commander" for axis in base["components"]))
        self.assertNotIn({"robot_commander": "none"}, base["deployments"])
        # Each guard pairs the backbone's leader_base into one leader, and no
        # other adjustment touches it.
        leaders = [(a["when"], a["set_links"]["leader_base"]) for a in base["adjustments"]
                   if "leader_base" in a.get("set_links", {})]
        self.assertEqual(leaders, [(HEADSET_LEADS_A_BASE, "headset_inst/base"),
                                   (WALDO_COMMANDER_LEADS_A_BASE, "waldo_commander_inst/base"),
                                   ({"navigator": "base_navigator"}, "navigator_inst/base")])
        self.assertFalse(any("leader_base" in a.get("unset_links", []) for a in base["adjustments"]))
        # No commander leads a base whose navigator runs: beside either
        # commander, the navigator's guard alone holds.
        for commander in ["xr_commander", "waldo_commander"]:
            with self.subTest(commander=commander):
                beside = {"stack_commander": commander, "navigator": "base_navigator"}
                self.assertEqual([leader for when, leader in leaders if guard_holds(when, beside)],
                                 ["navigator_inst/base"])

    def test_the_bases_mapper_maps_from_its_lidar_and_publishes_on_its_tree(self):
        root = Path(__file__).resolve().parents[2]
        base = combinations.load_json5(root / ROBOT_FILES["botshare_sim"], "botshare_sim")
        # The lidar rig sweeps the lidar and the mapper maps from it, each its
        # own axis; the base starts with neither.
        self.assertEqual(axis_of(base, "lidar_rig")["options"],
                         {"none": "../../common/fragments/none.json5", "lidar_sim": "lidar_sim.json5"})
        self.assertEqual(axis_of(base, "mapper")["options"],
                         {"none": "../../common/fragments/none.json5", "room_mapper": "room_mapper.json5"})
        self.assertIn({"lidar_rig": "none"}, base["deployments"])
        self.assertIn({"mapper": "none"}, base["deployments"])
        # The lidar needs a consumer, the mapper or the navigator, and the mapper
        # needs the lidar: each refusal says what to select.
        unread, = [c for c in base["constraints"] if c.get("when") == {"lidar_rig": "lidar_sim"}]
        self.assertEqual(unread["requires"], [{"mapper": "room_mapper"}, {"navigator": "base_navigator"}])
        self.assertIn("select mapper=room_mapper", unread["reason"])
        self.assertIn("lidar_rig=none", unread["reason"])
        # The lidar's relay, named as the lidar of the model's description,
        # pairs into the simulation's lidars slot and reads its frame from the
        # initializer.
        relays = [instance for deployment in option_file(ROBOT_FILES["botshare_sim"], "lidar_sim.json5")["deployments"]
                  for instance in deployment["instances"]]
        self.assertEqual([(relay["instance_id"], relay["links"]) for relay in relays],
                         [("lidar", {"simulation": "simulation_inst/lidars", "sensor_mounts": "init_inst"})])
        mappers = [instance for deployment in option_file(ROBOT_FILES["botshare_sim"], "room_mapper.json5")["deployments"]
                   for instance in deployment["instances"]]
        self.assertEqual([(mapper["instance_id"], mapper["links"]) for mapper in mappers],
                         [("mapper_inst", {"lidar": "lidar", "base": "backbone_inst", "sensor_mounts": "init_inst",
                                           "transform_lookup": "transforms_inst"})])
        self.assertEqual({mapper["framework"]["clock"] for mapper in [*relays, *mappers]}, {"simulation"})
        # The mapper publishes map to odom: the transform server takes it
        # among the tree's publishers while it maps.
        publishers = [a for a in base["adjustments"] if a["target"] == "transforms_inst"]
        self.assertEqual(publishers, [{"target": "transforms_inst", "when": {"mapper": "room_mapper"},
                                       "add_links": {"transforms": ["mapper_inst"]}}])
        # The mapper needs the lidar and a caller: without either the launch
        # is refused, its reason saying what to select.
        blind, caller = [c for c in base["constraints"] if c.get("when") == {"mapper": "room_mapper"}]
        self.assertEqual(blind["requires"], [{"lidar_rig": "lidar_sim"}])
        self.assertIn("select lidar_rig=lidar_sim", blind["reason"])
        self.assertEqual(caller["requires"], [{"robot_control": "robot_control"}])
        self.assertIn("launch with robot_control", caller["reason"])
        for refusal in (blind, caller):
            self.assertIn("mapper=none", refusal["reason"])
        # Each launcher that offers the base lists the mapper's room_map on
        # the robots' endpoint while the copy maps.
        for path in ["botshare_simulation.json5", "mcp/simulation_mcp.json5"]:
            with self.subTest(path=path):
                document = combinations.load_json5(root / path, path)
                listed = [a for a in robot_option(document, "botshare_sim")["adjustments"]
                          if a.get("when") == {"mapper": "room_mapper"}]
                self.assertEqual(listed, [{"target": "robot_control_inst", "when": {"mapper": "room_mapper"},
                                           "add_links": {"room_map": ["mapper_inst"]}}])

    def test_the_bases_rig_renders_its_camera(self):
        root = Path(__file__).resolve().parents[2]
        base = combinations.load_json5(root / ROBOT_FILES["botshare_sim"], "botshare_sim")
        self.assertEqual(axis_of(base, "camera_rig")["options"],
                         {"none": "../../common/fragments/none.json5", "cameras_sim": "cameras_sim.json5"})
        # The rig renders one depth camera, the relay named as the camera of
        # the model's description, in the simulation's rgbd_cameras slot.
        # Its links and its control under each simulation are
        # test_the_rendered_rig_binds_camera_control_per_simulation's.
        relays = [instance for deployment in option_file(ROBOT_FILES["botshare_sim"], "cameras_sim.json5")["deployments"]
                  for instance in deployment["instances"]]
        self.assertEqual([relay["instance_id"] for relay in relays], ["base_camera"])
        # The backbone takes its wheels and its outline from the URDF of the
        # model it asks the initializer for: its arguments copy neither, and
        # the robot adjusts nothing of it per rig. Its adjustments are its
        # leaders, test_the_base_pairs_its_one_leader's, the mapper among the
        # tree's publishers,
        # test_the_bases_mapper_maps_from_its_lidar_and_publishes_on_its_tree's,
        # and the odometry window under Isaac Sim,
        # test_the_bases_odometry_window_spans_a_tenth_of_a_second_in_every_simulation's.
        arguments = instance_of(base, "backbone_inst")["arguments"]
        self.assertEqual(set(arguments), {"linear_limits", "angular_limits", "smoothing_frequency_hz", "velocity_rolling_window_size",
                                          "rotate_to_heading_min_angle_rad", "min_turn_rate_rad_s", "min_forward_speed_m_s",
                                          "min_backward_speed_m_s", "stop_answer_timeout_s", "lookup_timeout_s"})
        # Until the stack's commander or its navigator pairs a leader, the
        # base's leader_base slot stands vacant, its reason naming all three.
        leader = instance_of(base, "backbone_inst")["links"]["leader_base"]
        self.assertEqual(set(leader), {"vacant"})
        self.assertIn("waldo_commander", leader["vacant"])
        self.assertIn("navigator=base_navigator", leader["vacant"])
        self.assertIn("xr_commander", leader["vacant"])
        self.assertEqual([adjustment["when"] for adjustment in base["adjustments"]],
                         [HEADSET_LEADS_A_BASE, WALDO_COMMANDER_LEADS_A_BASE,
                          {"navigator": "base_navigator"}, {"mapper": "room_mapper"}, {"simulation": "isaac_sim"}])
        # Every launcher lists the camera the rig renders on the MCP endpoint.
        for path, robots in ROBOT_LAUNCHERS.items():
            if "botshare_sim" not in robots:
                continue
            with self.subTest(path=path):
                entries = robot_option(combinations.load_json5(root / path, path), "botshare_sim")["adjustments"]
                self.assertIn({"target": SERVER, "when": {"camera_rig": "cameras_sim"},
                               "add_links": {"depth_camera": ["base_camera"], "camera_profile": ["base_camera"],
                                             "camera_geometry": ["base_camera"]}}, entries)

    def test_the_bases_odometry_window_spans_a_tenth_of_a_second_in_every_simulation(self):
        root = Path(__file__).resolve().parents[2]
        # The odometry's velocity is the mean of the wheel states of 0.1 s,
        # ros2_controllers' window of 10 at 100 Hz: under each simulation the
        # backbone's window holds that span at the simulation's state rate.
        base = combinations.load_json5(root / ROBOT_FILES["botshare_sim"], "botshare_sim")
        default_window = instance_of(base, "backbone_inst")["arguments"]["velocity_rolling_window_size"]
        launcher = combinations.load_json5(root / "botshare_simulation.json5", "botshare_simulation")
        spans = {}
        for engine, path in axis_of(launcher, "simulation")["options"].items():
            rate = instance_of(combinations.load_json5(root / path, path), "simulation_inst")["arguments"]["state_rate_hz"]
            window = next((adjustment["set_arguments"]["velocity_rolling_window_size"] for adjustment in base["adjustments"]
                           if adjustment["when"] == {"simulation": engine}), default_window)
            spans[engine] = Fraction(window, rate)
        self.assertEqual(spans, dict.fromkeys(spans, Fraction(1, 10)))

    def test_the_bases_navigator_leads_it_around_what_its_camera_and_its_lidar_see(self):
        root = Path(__file__).resolve().parents[2]
        base = combinations.load_json5(root / ROBOT_FILES["botshare_sim"], "botshare_sim")
        # An axis of the robot's own, `one`, deployed as `none`: a copy runs
        # the navigator only when its words select it.
        navigator_axis = axis_of(base, "navigator")
        self.assertEqual(navigator_axis["options"],
                         {"none": "../../common/fragments/none.json5", "base_navigator": "base_navigator.json5"})
        self.assertIsNone(navigator_axis.get("cardinality"))
        self.assertIn({"navigator": "none"}, base["deployments"])
        # One navigator on the simulation's clock. It reads what the base is
        # from the backbone, the sensors the base carries from the
        # initializer and odom's tree from the publishers the transform
        # server's own links name, the initializer and the backbone; it
        # places map by the room mapper's map_poses. Its own adjustments bind
        # the rig's relays, the lidar's relay and the room mapper of the axes
        # that run them, and its map link stays vacant, saying what to select,
        # while no room mapper runs.
        fragment = option_file(ROBOT_FILES["botshare_sim"], "base_navigator.json5")
        deployment, = fragment["deployments"]
        self.assertEqual(deployment["source"], {"name": "base_navigator", "tag": "v1"})
        navigator, = deployment["instances"]
        self.assertEqual(navigator["instance_id"], "navigator_inst")
        self.assertEqual(navigator["framework"], {"clock": "simulation"})
        relays = [instance["instance_id"]
                  for rig in option_file(ROBOT_FILES["botshare_sim"], "cameras_sim.json5")["deployments"]
                  for instance in rig["instances"]]
        lidars = [instance["instance_id"]
                  for rig in option_file(ROBOT_FILES["botshare_sim"], "lidar_sim.json5")["deployments"]
                  for instance in rig["instances"]]
        mappers = [instance["instance_id"]
                   for deployment in option_file(ROBOT_FILES["botshare_sim"], "room_mapper.json5")["deployments"]
                   for instance in deployment["instances"]]
        links = dict(navigator["links"])
        unmapped = links.pop("room_map")
        self.assertEqual(links, {
            "base_state": "backbone_inst",
            "sensor_mounts": "init_inst",
            "transforms": instance_of(base, "transforms_inst")["links"]["transforms"],
        })
        self.assertEqual(set(unmapped), {"vacant"})
        self.assertIn("select mapper=room_mapper", unmapped["vacant"])
        self.assertEqual(fragment["adjustments"], [
            {"target": "navigator_inst", "when": {"camera_rig": "cameras_sim"},
             "add_links": {"cameras": relays, "geometry": relays}},
            {"target": "navigator_inst", "when": {"lidar_rig": "lidar_sim"}, "add_links": {"lidars": lidars}},
            {"target": "navigator_inst", "when": {"mapper": "room_mapper"},
             "set_links": {"room_map": mappers[0]}},
        ])
        self.assertEqual(len(mappers), 1)
        # The navigator leads the base: the backbone pairs into its base slot.
        self.assertIn({"target": "backbone_inst", "when": {"navigator": "base_navigator"},
                       "set_links": {"leader_base": "navigator_inst/base"}}, base["adjustments"])
        # The navigator reads the rig's camera or the lidar, so it requires
        # one of them and is a consumer of each, each rule saying what to
        # select.
        rule, = [c for c in base["constraints"] if c.get("when") == {"navigator": "base_navigator"}]
        self.assertEqual(rule["requires"], [{"camera_rig": "cameras_sim"}, {"lidar_rig": "lidar_sim"}])
        self.assertIn("select camera_rig=cameras_sim or lidar_rig=lidar_sim, or navigator=none", rule["reason"])
        lidar_consumer, = [c for c in base["constraints"] if c.get("when") == {"lidar_rig": "lidar_sim"}]
        self.assertIn({"navigator": "base_navigator"}, lidar_consumer["requires"])
        self.assertIn("base_navigator (its grid reads them)", lidar_consumer["reason"])
        consumer, = [c for c in base["constraints"] if c.get("when") == {"camera_rig": "cameras_sim"}]
        self.assertEqual(consumer["requires"],
                         [{"robot_control": "robot_control"}, HEADSET_LEADS_A_BASE, {"navigator": "base_navigator"}])
        self.assertIn("select navigator=base_navigator", consumer["reason"])
        # Every launcher of the base lists the navigator's tools on the MCP
        # endpoint whenever the navigator runs.
        for path, robots in ROBOT_LAUNCHERS.items():
            if "botshare_sim" not in robots:
                continue
            with self.subTest(path=path):
                entries = robot_option(combinations.load_json5(root / path, path), "botshare_sim")["adjustments"]
                self.assertIn({"target": SERVER, "when": {"navigator": "base_navigator"},
                               "add_links": {"navigator": ["navigator_inst"]}}, entries)

    def test_the_launcher_binds_the_leaders_telemetry_and_the_simulated_panels_cap(self):
        root = Path(__file__).resolve().parents[2]
        # Real drivers report per-motor health and operator alerts, and the
        # stack's server, the panel and the stack's headset show them; a
        # simulated robot has no motors, and its panel streams the cap the
        # simulated backbone starts on.
        physical = combinations.load_json5(root / "physical.json5", "physical")
        for robot, readers in [
            ("openarm", [(SERVER, None), ("commander_inst", {"robot_commander": "web_commander"}), (HEADSET, HEADSET_LEADS)]),
            ("so101", [(SERVER, None), (HEADSET, HEADSET_LEADS)]),
        ]:
            with self.subTest(robot=robot):
                sources = TELEMETRY_SOURCES[robot]
                telemetry = [a for a in robot_option(physical, robot)["adjustments"]
                             if "motor_health" in a.get("add_links", {})]
                self.assertEqual([(a["target"], a.get("when")) for a in telemetry], readers)
                for entry in telemetry:
                    links = entry["add_links"]
                    self.assertEqual((links["motor_health"], links["alerts"]), (sources, sources))
                    if entry["target"] != SERVER:
                        self.assertEqual(set(entry), {"target", "when", "add_links"})
                        self.assertEqual(set(links), {"motor_health", "alerts"})
        cap = instance_of(combinations.load_json5(root / ROBOT_FILES["openarm_sim"], "openarm_sim"),
                          "backbone_inst")["arguments"]["max_stream_ee_velocity_m_s"]
        for path in SIMULATION_LAUNCHERS:
            document = combinations.load_json5(root / path, path)
            for robot in ROBOT_LAUNCHERS[path]:
                with self.subTest(path=path, robot=robot):
                    entries = robot_option(document, robot)["adjustments"]
                    self.assertEqual([a for a in entries if "motor_health" in a.get("add_links", {})], [])
                    caps = [a for a in entries if "max_stream_ee_velocity_m_s" in a.get("set_arguments", {})]
                    self.assertEqual(caps, [{
                        "target": "commander_inst", "when": {"robot_commander": "web_commander"},
                        "set_arguments": {"max_stream_ee_velocity_m_s": cap}}] if family_of(robot) == "openarm" else [])

    def test_the_rig_reaches_the_recorder_in_its_declared_order(self):
        root = Path(__file__).resolve().parents[2]
        # Binding order fixes the dataset's feature order, so the recorder's
        # camera links follow the rig axis's `provides`, the color cameras
        # first and the one carrying depth last. A base runs no recorder.
        for path, robots in ROBOT_LAUNCHERS.items():
            document = combinations.load_json5(root / path, path)
            for robot in limbed(robots):
                with self.subTest(path=path, robot=robot):
                    rig = "cameras" if path == "physical.json5" else "cameras_sim"
                    relays = [instance["instance_id"] for deployment in option_file(ROBOT_FILES[robot], f"{rig}.json5")["deployments"]
                              for instance in deployment["instances"]]
                    filmed, = [a for a in robot_option(document, robot)["adjustments"]
                               if a["target"] == "recorder_inst" and a.get("when") == {"camera_rig": rig}]
                    color = relays[:-1] if family_of(robot) == "openarm" else relays
                    expected = {"color_cameras": color} | ({"rgbd_cameras": relays[-1:]} if family_of(robot) == "openarm" else {})
                    self.assertEqual(filmed["add_links"], expected)

    def test_the_server_is_one_per_stack_and_takes_no_links_of_its_own(self):
        root = Path(__file__).resolve().parents[2]
        fragment = combinations.load_json5(root / "mcp/fragments/robot_control.json5", "robot_control")
        deployment, = fragment["deployments"]
        self.assertEqual(deployment["source"], {"exposures": ["robot_control:v1"]})
        # Every target is a set the robots fill, so the server takes no link
        # of its own.
        self.assertEqual(deployment["instances"], [{"instance_id": SERVER, "arguments": {"port": 8900}}])
        self.assertNotIn("adjustments", fragment)
        # Every launcher with robots declares the endpoint, with the
        # framework's endpoint beside it: simulation_mcp as a `one` axis it
        # deploys, with `none` to switch both off, the others as a
        # `zero_or_one` axis `--with robot_control` turns on.
        for path, robots in ROBOT_LAUNCHERS.items():
            with self.subTest(path=path):
                document = combinations.load_json5(root / path, path)
                axes = {axis["name"]: axis for axis in document["components"]}
                prefix = "../" * (len(Path(path).parts) - 1)
                deployed = path == "mcp/simulation_mcp.json5"
                self.assertNotIn("provides", axes["robot_control"])
                self.assertEqual(axes["robot_control"]["cardinality"], "one" if deployed else "zero_or_one")
                own = "fragments/" if deployed else "mcp/fragments/"
                options = {"robot_control": {"fragments": [f"{own}framework_controls.json5", f"{own}robot_control.json5"]}}
                if deployed:
                    options["none"] = f"{prefix}common/fragments/none.json5"
                self.assertEqual(axes["robot_control"]["options"], options)
                self.assertEqual(combinations.option_entries(document, path).get("robot_control"), "robot_control" if deployed else None)
                self.assertEqual(axes["robot"]["cardinality"], "zero_or_more")
                self.assertEqual(set(axes["robot"]["options"]), set(robots))
                # A robot option names the file the robot is written in and
                # carries the launcher's writes onto the stack beside it.
                for robot in robots:
                    family = family_of(robot)
                    own = Path(path).parent.name == family
                    option = axes["robot"]["options"][robot]
                    self.assertEqual(
                        option["fragments"],
                        [f"fragments/{robot}.json5" if own else f"{prefix}{family}/fragments/{robot}.json5"])
                # The stack's headset beside the robots it leads, in every
                # launcher with robots: deployed by simulation_mcp, with
                # `none` to switch it off, and `--with xr_commander` on the
                # others. The Waldo commander is its other option where the
                # arm robots stand in Waldo.
                self.assertEqual(axes["stack_commander"]["cardinality"], "one" if deployed else "zero_or_one")
                commanders = {"xr_commander": f"{prefix}teleop/fragments/xr_commander.json5"}
                if path in WALDO_COMMANDER_LAUNCHERS:
                    commanders["waldo_commander"] = f"{prefix}teleop/fragments/waldo_commander.json5"
                if deployed:
                    commanders["none"] = f"{prefix}common/fragments/none.json5"
                self.assertEqual(axes["stack_commander"]["options"], commanders)
                self.assertEqual(combinations.option_entries(document, path).get("stack_commander"),
                                 "xr_commander" if deployed else None)
        # The server and the headset read one clock: a simulation launcher
        # binds the server to the simulation's, each simulated robot binding
        # the instances it deploys, and where it runs the headset, binds the
        # headset to the same clock, binds it into Waldo's panel, and binds
        # Waldo's sensor streams to it, which holds the cameras of the robot
        # it drives at their own rate; the
        # physical launcher's robots read wall time and it writes nothing at
        # the top level but the scope of its framework's endpoint and the
        # contracts of its director. The MCP
        # launcher turns rendering on itself, so a robot joined onto it gets
        # its cameras. Each launcher scopes its framework's endpoint, which
        # `test_every_robot_launcher_serves_the_halt_of_its_stack` and
        # `test_the_framework_endpoint_adds_the_mcp_launchers_robots` hold.
        for path in SIMULATION_LAUNCHERS:
            with self.subTest(path=path):
                document = combinations.load_json5(root / path, path)
                expected = (
                    ([RENDERING_ON] if path == "mcp/simulation_mcp.json5" else [])
                    + [SERVER_CLOCK]
                    + ([DIRECTOR_CLOCK] if path in DIRECTOR_ON_THE_SIMULATION_CLOCK else [])
                    + ([SO101_DIRECTOR_ALLOWS] if path == "so101_simulation.json5" else [])
                    + HEADSET_WIRING
                    + (WALDO_COMMANDER_WIRING if path in WALDO_COMMANDER_LAUNCHERS else [])
                )
                self.assertEqual(
                    [a for a in document["adjustments"] if "set_daemon_scopes" not in a], expected)
        physical = combinations.load_json5(root / "physical.json5", "physical")
        # Beside that scope, the physical launcher writes at its top level
        # the contracts of its director and nothing else;
        # test_the_workflow_axis_deploys_the_director_and_its_endpoint says
        # why these contracts.
        self.assertEqual(
            [a for a in physical["adjustments"] if "set_daemon_scopes" not in a], [DIRECTOR_ALLOWS_THE_LIMBS])
        # It lists no robot, and deploys the workflows.
        self.assertEqual(physical["deployments"], [{"workflow_control": "workflow_control"}])
        # Every rig is listed: color and depth on hardware, where neither
        # node describes a profile and the launcher lists no geometry, and
        # all four targets in simulation.
        for path, robot, links in [
            ("physical.json5", "openarm", {
                "camera": ["wrist_left", "wrist_right"], "depth_camera": ["chest"]}),
            ("openarm_simulation.json5", "openarm_sim", {
                "camera": ["wrist_left", "wrist_right"], "depth_camera": ["chest"],
                "camera_profile": ["wrist_left", "wrist_right", "chest"],
                "camera_geometry": ["wrist_left", "wrist_right", "chest"]}),
            ("physical.json5", "so101", {"camera": ["wrist"]}),
            ("so101_simulation.json5", "so101_sim", {
                "camera": ["wrist"], "camera_profile": ["wrist"], "camera_geometry": ["wrist"]}),
        ]:
            with self.subTest(path=path, robot=robot):
                document = combinations.load_json5(root / path, path)
                rig = "cameras" if path == "physical.json5" else "cameras_sim"
                listing, = [a for a in robot_option(document, robot)["adjustments"]
                            if a["target"] == SERVER and a.get("when") == {"camera_rig": rig}]
                self.assertEqual(listing["add_links"], links)


    def test_the_workflow_axis_deploys_the_director_and_its_endpoint(self):
        root = Path(__file__).resolve().parents[2]
        fragment = combinations.load_json5(root / "mcp/fragments/workflow_control.json5", "workflow_control")
        director, endpoint = fragment["deployments"]
        self.assertEqual(director["source"], {"name": "workflow_director", "tag": "v1"})
        instance, = director["instances"]
        self.assertEqual(instance["instance_id"], DIRECTOR)
        # The director finds its robots in the fleet listing, reads their
        # contracts, leases them and asks the move check: no link to a robot,
        # and no core_node, so it runs on the coordinator.
        self.assertEqual(instance["daemon_scopes"], {"fleet": {"members": ["list", "contract", "changes", "lease", "check_move"]}})
        self.assertNotIn("links", instance)
        self.assertNotIn("core_node", instance)
        # A run in a simulation commands the skills of the brain of a robot
        # and the task of its task director, and no arm or gripper move of
        # limb_motion.
        self.assertEqual(contracts_of(instance["arguments"]), WORKFLOW_CONTRACTS)
        self.assertNotIn("adjustments", fragment)
        # The MCP launcher does not set the contracts of its director, which
        # allows those of the fragment: the robots that a chat adds there
        # work through their skills.
        mcp_launcher = combinations.load_json5(root / "mcp/simulation_mcp.json5", "mcp/simulation_mcp.json5")
        self.assertEqual(director_contracts_set(mcp_launcher), [])
        # The SO-101 of so101_simulation has no brain: its director allows
        # limb_state and limb_motion, the one way a workflow reads and moves
        # that arm and that gripper, beside the skills that an OpenArm with
        # a brain answers, and the task of an OpenArm's task director. It
        # allows neither postures nor workspace.
        so101_launcher = combinations.load_json5(root / "so101_simulation.json5", "so101_simulation.json5")
        self.assertEqual(director_contracts_set(so101_launcher), [SO101_CONTRACTS])
        # A physical OpenArm v2 that joins with its rig and a brain answers
        # the skills, so a workflow picks up, places and drops items there
        # through the manipulation of the brain. An SO-101 has no brain, and
        # an OpenArm joins without one unless its join selects it: the
        # director of physical allows limb_state and limb_motion too, the
        # one way a workflow reads and moves the arm and the gripper of such
        # a robot.
        physical = combinations.load_json5(root / "physical.json5", "physical.json5")
        self.assertEqual(director_contracts_set(physical), [SKILL_AND_LIMB_CONTRACTS])
        self.assertEqual(endpoint["source"], {"exposures": ["workflow_controls:v1"]})
        server, = endpoint["instances"]
        self.assertEqual((server["instance_id"], server["arguments"], server["links"]),
                         (WORKFLOW_ENDPOINT, {"port": 8904}, {"director": DIRECTOR}))
        # Three launchers carry the axis, each its own way. simulation_mcp
        # deploys it with one option and no `none`: every launch runs the
        # workflows, and no launch word names the axis. physical deploys it
        # with a `none` option that switches the workflows off. In
        # so101_simulation `--with workflow_control` turns it on.
        # openarm_simulation does not carry it, and runs workflows through
        # simulation_mcp. Nor does botshare_simulation: a base answers none
        # of the director's contracts.
        for path, cardinality, options, deployed, fixed in [
            ("mcp/simulation_mcp.json5", "one",
             {"workflow_control": "fragments/workflow_control.json5"}, "workflow_control", True),
            ("physical.json5", "one",
             {"workflow_control": "mcp/fragments/workflow_control.json5", "none": "common/fragments/none.json5"},
             "workflow_control", False),
            ("so101_simulation.json5", "zero_or_one",
             {"workflow_control": "mcp/fragments/workflow_control.json5"}, None, False),
        ]:
            with self.subTest(path=path):
                document = combinations.load_json5(root / path, path)
                self.assertEqual(axis_of(document, "workflow_control"), {
                    "name": "workflow_control", "cardinality": cardinality, "options": options})
                self.assertEqual(combinations.option_entries(document, path).get("workflow_control"), deployed)
                axis, = [axis for axis in combinations.read_launcher(root, path).axes
                         if axis.name == "workflow_control"]
                self.assertEqual(combinations.is_fixed(axis), fixed)
        for path in ["openarm_simulation.json5", "botshare_simulation.json5"]:
            with self.subTest(path=path):
                document = combinations.load_json5(root / path, path)
                self.assertNotIn("workflow_control", [axis["name"] for axis in document["components"]])

    def test_physical_runs_the_workflows_unless_a_launch_selects_none(self):
        # The bare launch of physical runs the director and its endpoint and
        # no other instance; `--with workflow_control=none` runs neither.
        self.assertEqual(stack_instance_ids("physical.json5"), [DIRECTOR, WORKFLOW_ENDPOINT])
        self.assertEqual(stack_instance_ids("physical.json5", workflow_control="none"), [])
        self.assertEqual(stack_refusals("physical.json5"), [])
        self.assertEqual(stack_refusals("physical.json5", workflow_control="none"), [])
        # The robots' endpoint and the headset come beside the workflows, and
        # take nothing from them.
        self.assertEqual(
            stack_instance_ids("physical.json5", robot_control="robot_control", stack_commander="xr_commander"),
            ["framework_controls_inst", SERVER, HEADSET, DIRECTOR, WORKFLOW_ENDPOINT])
        self.assertEqual(
            stack_instance_ids("physical.json5", robot_control="robot_control", stack_commander="xr_commander",
                               workflow_control="none"),
            ["framework_controls_inst", SERVER, HEADSET])

    def test_the_mcp_launcher_runs_the_workflows_under_every_engine_and_without_the_world_endpoint(self):
        # The director does not depend on Waldo: without the world's
        # endpoint, which Waldo alone serves, every engine runs it with its
        # endpoint.
        for engine in ["mujoco", "isaac_sim", "waldo"]:
            with self.subTest(engine=engine):
                self.assertEqual(
                    stack_refusals("mcp/simulation_mcp.json5", simulation=engine, world_control="none"), [])
                running = stack_instance_ids("mcp/simulation_mcp.json5", simulation=engine, world_control="none")
                self.assertIn(DIRECTOR, running)
                self.assertIn(WORKFLOW_ENDPOINT, running)
                self.assertNotIn("world_control_inst", running)
                self.assertNotIn("sim_harness_inst", running)
        # With no endpoint of the robots, no world's endpoint and no headset,
        # a launch runs the simulation and the workflows alone.
        self.assertEqual(
            stack_instance_ids("mcp/simulation_mcp.json5", simulation="mujoco", robot_control="none",
                               world_control="none", stack_commander="none"),
            ["simulation_inst", DIRECTOR, WORKFLOW_ENDPOINT])
        # The applier of worlds binds the director, which every launch with
        # the world's endpoint thus runs.
        self.assertEqual(stack_refusals("mcp/simulation_mcp.json5"), [])
        running = stack_instance_ids("mcp/simulation_mcp.json5")
        self.assertIn("sim_harness_inst", running)
        self.assertIn(DIRECTOR, running)
        # The world's endpoint is what another engine refuses, not the
        # workflows.
        refusal, = stack_refusals("mcp/simulation_mcp.json5", simulation="mujoco")
        self.assertIn("world_control=none", refusal)

    def test_a_physical_v2_with_its_rig_and_a_brain_joins_with_no_other_consumer(self):
        root = Path(__file__).resolve().parents[2]
        robot = combinations.load_json5(root / ROBOT_FILES["openarm"], "openarm")
        physical = combinations.load_json5(root / "physical.json5", "physical.json5")
        # The stack of the bare launch, as the file deploys it: the
        # workflows, with no robots' endpoint and no headset.
        stack = stack_selection(physical, "physical.json5")
        self.assertEqual(stack, {"workflow_control": "workflow_control"})

        def refusals(join):
            """The reasons for which the launcher, the robot's file and the
            fragments of the options that `join` selects refuse the join onto
            that stack."""
            in_play = [physical, robot, *selected_parts(ROBOT_FILES["openarm"], robot, join)]
            return broken_constraints(in_play, {**stack, **join})

        # The join of a manipulation workflow runs no recorder either, so its
        # brain is the one consumer of its rig, and nothing refuses it.
        self.assertEqual(refusals(MANIPULATION_JOIN), [])
        self.assertEqual(refusals({**MANIPULATION_JOIN, "brain": "ai_brain_vla"}), [])
        # Without a brain, nothing reads the rig on that stack, and the
        # consumer rule refuses the join.
        no_brain = {axis: option for axis, option in MANIPULATION_JOIN.items() if axis != "brain"}
        self.assertEqual(refusals(no_brain), [consumer_rule(robot, "cameras")["reason"]])
        # The launcher gives the brain of that join the chest camera of its
        # rig with its geometry, the two wrist cameras, and the motion
        # planner of the copy.
        links = {}
        for write in robot_option(physical, "openarm")["adjustments"]:
            if write["target"] == "brain_inst" and guard_holds(write.get("when", {}), {**stack, **MANIPULATION_JOIN}):
                links |= write.get("set_links", {}) | write.get("add_links", {})
        self.assertEqual(links, {"camera": "chest", "geometry": "chest",
                                 "wrist_cameras": ["wrist_left", "wrist_right"],
                                 "motion_planning": "planner_inst"})
        # `none` on the commander axis is the empty option: the join runs no
        # robot commander.
        self.assertEqual(axis_of(robot, "robot_commander")["options"][MANIPULATION_JOIN["robot_commander"]],
                         "../../common/fragments/none.json5")

    def test_the_world_endpoint_is_the_mcp_launchers_axis(self):
        root = Path(__file__).resolve().parents[2]
        fragment = combinations.load_json5(root / "mcp/fragments/world_control.json5", "world_control")
        deployment, harness = fragment["deployments"]
        self.assertEqual(deployment["source"], {"exposures": ["simulation:v1"]})
        instance, = deployment["instances"]
        # An id and a port of its own: it runs beside the robots' endpoint
        # (robot_control_inst, 8900) and the browser scene panel
        # (scene_commander_inst).
        self.assertEqual(instance["instance_id"], "world_control_inst")
        self.assertEqual(instance["arguments"], {"port": 8902})
        self.assertEqual(instance["links"], {
            "scene": "simulation_inst", "controls": "simulation_inst",
            "lighting": "simulation_inst", "daylight": "simulation_inst", "materials": "simulation_inst",
            "view": "simulation_inst", "clock": "simulation_inst",
            "workspace": "simulation_inst", "sensor_streams": "simulation_inst",
            "world": "sim_harness_inst", "sweep": "sim_harness_inst"})
        self.assertEqual(instance["framework"], {"clock": "simulation"})
        # The applier of worlds serves the world and sweep targets: it drives
        # Waldo and the director by its links and the fleet within its scope,
        # on the coordinator, on the simulation's clock that every instance it
        # binds reads, and keeps its sweeps in a directory that outlives each
        # launch.
        self.assertEqual(harness["source"], {"name": "sim_harness", "tag": "v1"})
        applier, = harness["instances"]
        self.assertEqual(applier["instance_id"], "sim_harness_inst")
        self.assertEqual(applier["arguments"], {"sweep_root": "/var/tmp/peppy_sim_harness"})
        self.assertEqual(applier["links"], {
            "world": "simulation_inst", "scene": "simulation_inst", "workspace": "simulation_inst",
            "sim_clock": "simulation_inst", "sensor_streams": "simulation_inst",
            "director": "workflow_director_inst"})
        self.assertEqual(applier["daemon_scopes"], {"fleet": {"members": ["list", "changes", "lease", "check_move"]}})
        self.assertNotIn("core_node", applier)
        self.assertEqual(applier["framework"], {"clock": "simulation"})
        # The fragment adjusts nothing: the option of the launcher links the
        # applier to the backbone of each robot.
        self.assertNotIn("adjustments", fragment)
        self.assertNotIn("components", fragment)
        # The axis is the MCP launcher's, deployed by the file with `none`
        # to switch it off, and Waldo alone implements the object controls,
        # lighting, daylight, materials, view, clock, workspace, sensor streams
        # and simulation world contracts it binds, so the launcher requires
        # Waldo beside it. No fragment declares the axis. Its option names
        # the fragment of the world's endpoint alone: the director that the
        # applier binds is the workflow axis's, which every launch runs.
        path = "mcp/simulation_mcp.json5"
        document = combinations.load_json5(root / path, path)
        axes = {axis["name"]: axis for axis in document["components"]}
        self.assertEqual(axes["world_control"], {
            "name": "world_control", "cardinality": "one",
            "options": {
                "world_control": {
                    "fragments": ["fragments/world_control.json5"],
                    # Each simulated robot's backbone fills the applier's
                    # set slots, so the applier homes it.
                    "adjustments": [{
                        "target": "sim_harness_inst", "when": {"robot": ["openarm_sim", "so101_sim"]},
                        "add_links": {"limb_state": ["backbone_inst"], "limb_motion": ["backbone_inst"],
                                      "postures": ["backbone_inst"]},
                    }],
                },
                "none": "../common/fragments/none.json5",
            },
        })
        self.assertEqual(combinations.option_entries(document, path)["world_control"], "world_control")
        rule, = document["constraints"]
        self.assertEqual((rule["when"], rule["requires"]), ({"world_control": "world_control"}, [{"simulation": "waldo"}]))
        self.assertIn("world_control=none", rule["reason"])
        for contract in ["object_controls", "scene_lighting", "scene_daylight", "scene_materials", "scene_view",
                         "simulation_clock", "scene_workspace", "sim_sensor_streams", "simulation_world"]:
            self.assertIn(contract, rule["reason"])
        for engine in ["waldo", "mujoco", "isaac_sim"]:
            fragment = combinations.load_json5(root / f"simulation/fragments/{engine}.json5", engine)
            self.assertNotIn("world_control", [axis["name"] for axis in fragment.get("components", [])])
        for other in ROBOT_LAUNCHERS:
            if other != path:
                document = combinations.load_json5(root / other, other)
                self.assertNotIn("world_control", [axis["name"] for axis in document["components"]])
        # `none` is the empty option that switches an axis off.
        self.assertEqual(
            combinations.load_json5(root / "common/fragments/none.json5", "none"),
            {"peppy_schema": "launcher_fragment/v1"})

    def test_every_robot_launcher_serves_the_halt_of_its_stack(self):
        root = Path(__file__).resolve().parents[2]
        fragment = combinations.load_json5(root / "mcp/fragments/framework_controls.json5", "framework_controls")
        deployment, = fragment["deployments"]
        self.assertEqual(deployment["source"], {"exposures": ["framework_controls:v1"]})
        # A port of its own beside the robots' endpoint (8900) and the
        # world's (8902). Its two targets are daemon targets, so it takes no
        # link; it declares no core_node, since an instance whose daemon
        # target changes the stack runs on the coordinator, and no clock,
        # since it waits on the daemon and not on the simulation. The
        # fragment scopes the fleet target to the fleet listing and the halt:
        # an MCP client clears no halt, the command line does.
        self.assertEqual(deployment["instances"], [
            {"instance_id": "framework_controls_inst", "arguments": {"port": 8903},
             "daemon_scopes": {"fleet": {"members": ["list", "halt"]}}}])
        self.assertNotIn("adjustments", fragment)
        self.assertNotIn("components", fragment)
        # Every launcher with robots composes it on the option of the
        # robots' endpoint, so a client of every stack with robots can halt
        # it.
        for path in ROBOT_LAUNCHERS:
            with self.subTest(path=path):
                references = combinations.read_launcher(root, path).references
                self.assertIn("mcp/fragments/framework_controls.json5", references)
        # Each launcher gives the stack target its scope with one top-level
        # write: a copy's composition writes no scope (set_daemon_scopes and
        # copy entries are refused), so no robot option of any launcher
        # writes this one. The
        # launchers whose robots join from the command line alone leave the
        # target vacant, with the reason, so their endpoint serves no stack
        # tool.
        for path, robots in ROBOT_LAUNCHERS.items():
            document = combinations.load_json5(root / path, path)
            with self.subTest(path=path):
                scopes = [a for a in document["adjustments"] if "set_daemon_scopes" in a]
                for adjustment in scopes:
                    self.assertEqual(list(adjustment["set_daemon_scopes"]), ["stack"])
                if path == "mcp/simulation_mcp.json5":
                    # The MCP launcher's applier of worlds adds and removes
                    # the same robots beside the robots' endpoint, under the
                    # same scope, and without that endpoint leaves its stack
                    # target vacant: a robot that joins there has no
                    # consumer of its cameras.
                    shared, applier = scopes
                    self.assertEqual(shared["target"], ["framework_controls_inst", "sim_harness_inst"])
                    self.assertEqual(shared["when"], {"robot_control": "robot_control"})
                    self.assertNotIn("vacant", shared["set_daemon_scopes"]["stack"])
                    self.assertEqual(applier["target"], "sim_harness_inst")
                    self.assertEqual(applier["when"], {"robot_control": "none"})
                    vacant = applier["set_daemon_scopes"]["stack"]
                    self.assertEqual(list(vacant), ["vacant"])
                    self.assertIn("launch with robot_control", vacant["vacant"])
                else:
                    adjustment, = scopes
                    self.assertEqual(adjustment["target"], "framework_controls_inst")
                    self.assertNotIn("when", adjustment)
                    stack = adjustment["set_daemon_scopes"]["stack"]
                    self.assertEqual(list(stack), ["vacant"])
                    self.assertTrue(stack["vacant"].strip())
                    self.assertIn("command line", stack["vacant"])
            for robot in robots:
                with self.subTest(path=path, robot=robot):
                    self.assertEqual([a for a in robot_option(document, robot)["adjustments"]
                                      if "set_daemon_scopes" in a], [])

    def test_the_framework_endpoint_adds_the_mcp_launchers_robots(self):
        root = Path(__file__).resolve().parents[2]
        path = "mcp/simulation_mcp.json5"
        document = combinations.load_json5(root / path, path)
        adjustment, = [a for a in document["adjustments"]
                       if "set_daemon_scopes" in a and "framework_controls_inst" in a["target"]]
        # The hub's policy alone: peppy's parse and launch checks hold the
        # shape of the scope and of its descriptions, and every feature's
        # axis and option, in the `peppy stack resolve` step of the same CI.
        # The scope offers each robot option of the file, in the axis's
        # order, up to four robots on the stack.
        scope = adjustment["set_daemon_scopes"]["stack"]
        self.assertEqual(scope["max_copies"], 4)
        self.assertEqual([entry["option"] for entry in scope["options"]],
                         list(axis_of(document, "robot")["options"]))
        # Each option names the model its robot initializer names, which a
        # client shows before it adds the robot; the plan holds it to the
        # robot a plain join of the option adds.
        self.assertEqual({entry["option"]: entry["model"] for entry in scope["options"]},
                         {"openarm_sim": "openarm_v2", "so101_sim": "so101",
                          "botshare_sim": "botshare_base"})
        # Every OpenArm has the brain its entry selects, which the line of
        # its option says; its one feature keeps the router brain alone
        # (test_an_mcp_client_joins_an_openarm_with_public_nodes_alone). The
        # SO-101 and the base have no brain axis, and offer no feature.
        self.assertEqual({entry["option"]: [feature["feature"] for feature in entry.get("features", [])]
                          for entry in scope["options"]},
                         {"openarm_sim": ["router_brain"], "so101_sim": [], "botshare_sim": []})
        self.assertIn("a brain on a hosted model", scope["options"][0]["description"])
        entries = {entry["robot"]: entry for entry in document["deployments"] if "robot" in entry}
        for entry in scope["options"]:
            with self.subTest(option=entry["option"]):
                # No description names a model id: the option's model does.
                descriptions = [entry["description"]] + [
                    feature["description"] for feature in entry.get("features", [])]
                self.assertEqual([(model, description) for description in descriptions
                                  for model in ROBOT_MODELS
                                  if re.search(rf"\b{model}\b", description, re.IGNORECASE)], [])
                # Each description is one peppy takes.
                self.assertEqual([description for description in descriptions
                                  if len(description) > SCOPE_DESCRIPTION_MAX_CHARS], [])
                # Every robot it adds is led by the stack's commander, and
                # the endpoint lists its moves: an arm robot runs no
                # commander of its own, and a base, which has no commander
                # axis, no navigator.
                setup = entries[entry["option"]]["with"]
                if family_of(entry["option"]) == BASE_FAMILY:
                    self.assertEqual(setup["navigator"], "none")
                    self.assertNotIn("robot_commander", setup)
                else:
                    self.assertEqual(setup["robot_commander"], "none")

    def test_every_robot_offers_none_and_a_rig_with_a_consumer_rule(self):
        root = Path(__file__).resolve().parents[2]
        none = "../../common/fragments/none.json5"
        for path, commanders, rig, rigs in [
            ("openarm/fragments/openarm.json5",
             ["web_commander", "ker_commander", "none"], "cameras", ["cameras"]),
            ("openarm/fragments/openarm_sim.json5",
             ["web_commander", "ker_commander", "none"], "cameras_sim", ["none", "cameras_sim"]),
            ("so101/fragments/so101.json5", ["so101_leader", "none"], "cameras", ["cameras"]),
            ("so101/fragments/so101_sim.json5", ["so101_leader", "none"], "cameras_sim", ["cameras_sim"]),
        ]:
            with self.subTest(path=path):
                robot = combinations.load_json5(root / path, path)
                axes = {axis["name"]: axis for axis in robot["components"]}
                self.assertCountEqual(axes["robot_commander"]["options"], commanders)
                self.assertEqual(axes["robot_commander"]["options"]["none"], none)
                # `one`: the headset's guard names `none`, and an unfilled
                # axis matches no guard.
                self.assertIsNone(axes["robot_commander"].get("cardinality"))
                # The axis of the robot commander, which drives the robot
                # outside the leases, carries the role, so the fleet listing
                # names it; no other axis carries a role.
                self.assertEqual(
                    {name: axis["role"] for name, axis in axes.items() if "role" in axis},
                    {"robot_commander": "robot_commander"})
                self.assertCountEqual(axes["camera_rig"]["options"], rigs)
                # The rig's streams need a consumer: the recorder of a robot
                # that runs one, the robots' endpoint, or the stack's headset
                # leading the robot.
                consumer = consumer_rule(robot, rig)
                requires = [{"recorder": "lerobot_recorder"}, {"robot_control": "robot_control"}, HEADSET_LEADS]
                if path.startswith("openarm/"):
                    # An OpenArm's rig, physical or rendered, also feeds the
                    # brain's camera slot, so there the brain is a consumer
                    # too.
                    requires.append({"brain": ALL_BRAINS[Path(path).stem]})
                self.assertEqual(consumer["requires"], requires)
                self.assertIn("launch with robot_control", consumer["reason"])
                self.assertIn("robot_commander=none and launch with xr_commander", consumer["reason"])
                if Path(path).stem == "openarm":
                    self.assertIn("ai_brain_vla or vlm_router_brain", consumer["reason"])
                if Path(path).stem == "openarm_sim":
                    self.assertIn("ai_brain_vla, vlm_router_brain or task_director", consumer["reason"])
        # The base has no commander axis of its own and no role: the stack's
        # commander or its navigator leads it. Its rendered rig's consumers
        # are the robots' endpoint, the headset leading it, and its
        # navigator, whose grid reads the rig.
        path = "botshare/fragments/botshare_sim.json5"
        base = combinations.load_json5(root / path, path)
        axes = {axis["name"]: axis for axis in base["components"]}
        self.assertNotIn("robot_commander", axes)
        self.assertEqual({name: axis["role"] for name, axis in axes.items() if "role" in axis}, {})
        self.assertCountEqual(axes["camera_rig"]["options"], ["none", "cameras_sim"])
        consumer = consumer_rule(base, "cameras_sim")
        self.assertEqual(consumer["requires"],
                         [{"robot_control": "robot_control"}, HEADSET_LEADS_A_BASE, {"navigator": "base_navigator"}])
        self.assertIn("launch with robot_control", consumer["reason"])
        self.assertIn("launch with xr_commander", consumer["reason"])

    def test_the_rig_is_refused_on_a_v1_first(self):
        root = Path(__file__).resolve().parents[2]
        # Only a v2's model places the cameras of a rig, so a v1 is refused
        # the rig, physical or rendered, written as a requirement so a model
        # the axis gains later is refused until its model places them. The
        # physical axis has no `none` option: a copy leaves its rig out.
        for path, rig, remedy in [
            ("openarm/fragments/openarm.json5", "cameras", "select openarm_v2, or leave out cameras"),
            ("openarm/fragments/openarm_sim.json5", "cameras_sim", "select openarm_v2, or camera_rig=none"),
        ]:
            with self.subTest(path=path):
                robot = combinations.load_json5(root / path, path)
                rule, = [constraint for constraint in robot["constraints"]
                         if constraint["when"] == {"camera_rig": rig}
                         and constraint["requires"] == [{"model": "openarm_v2"}]]
                # First in the file, so a v1 asking for the rig reads this
                # refusal before the consumer rule's.
                self.assertIs(robot["constraints"][0], rule)
                self.assertIn(remedy, rule["reason"])

    def test_the_task_director_needs_the_planner_and_the_rendered_rig(self):
        root = Path(__file__).resolve().parents[2]
        # The director reads the arms from the motion planner and looks
        # through the rendered rig, so a copy that selects it without either
        # is refused at launch.
        robot = combinations.load_json5(root / "openarm/fragments/openarm_sim.json5", "openarm_sim")
        rule, = [c for c in robot["constraints"] if c.get("when") == {"brain": "task_director"}]
        whole = {"model": "openarm_v2", "brain": "task_director", "motion_planner": "motion_planner",
                 "camera_rig": "cameras_sim"}
        self.assertEqual(broken_constraints([robot], whole), [])
        # No planner (the axis left unselected), or the rig off.
        no_planner = {axis: option for axis, option in whole.items() if axis != "motion_planner"}
        for selection in [no_planner, {**whole, "camera_rig": "none"}]:
            with self.subTest(selection=selection):
                self.assertEqual(broken_constraints([robot], selection), [rule["reason"]])
        self.assertIn("or another brain", rule["reason"])

    def test_the_documented_v1_join_of_simulation_mcp_is_not_refused(self):
        root = Path(__file__).resolve().parents[2]
        # simulation_mcp's OpenArm entry selects the rendered rig and the
        # task director. A v1 can have no rendered rig, so its documented
        # join names the router brain too. A word wins on its own axis, and
        # the entry's other axes stay selected.
        document = combinations.load_json5(root / "mcp/simulation_mcp.json5", "simulation_mcp")
        entry, = [e for e in document["deployments"] if e.get("robot") == "openarm_sim"]
        robot = combinations.load_json5(root / "openarm/fragments/openarm_sim.json5", "openarm_sim")
        words = "openarm_v1,camera_rig=none,vlm_router_brain"
        self.assertIn(f"`--with {words}`", " ".join(document["description"]))
        axes = {option: axis["name"] for axis in robot["components"] for option in axis["options"]}

        def joined(words):
            selection = dict(entry["with"])
            for word in words.split(","):
                axis, _, option = word.rpartition("=")
                selection[axis or axes[option]] = option
            return selection

        self.assertEqual(broken_constraints([robot], joined(words)), [])
        # Without the router brain the director's rule refuses the join.
        rule, = [c for c in robot["constraints"] if c.get("when") == {"brain": "task_director"}]
        self.assertEqual(broken_constraints([robot], joined("openarm_v1,camera_rig=none")), [rule["reason"]])

    def test_an_mcp_client_joins_an_openarm_with_public_nodes_alone(self):
        root = Path(__file__).resolve().parents[2]
        # simulation_mcp's OpenArm entry selects the task director, whose
        # node is in the private node repository. The scope's feature
        # router_brain selects the router brain in its place, so a client of
        # a launch under a public engine adds an OpenArm that runs no node of
        # that repository, and the joined copy breaks no rule of the robot.
        document = combinations.load_json5(root / "mcp/simulation_mcp.json5", "simulation_mcp")
        adjustment, = [a for a in document["adjustments"]
                       if "set_daemon_scopes" in a and "framework_controls_inst" in a["target"]]
        openarm, = [o for o in adjustment["set_daemon_scopes"]["stack"]["options"]
                    if o["option"] == "openarm_sim"]
        feature, = openarm["features"]
        self.assertEqual((feature["feature"], feature["axis"], feature["option"]),
                         ("router_brain", "brain", "vlm_router_brain"))
        self.assertIn("without the private node repository", feature["description"])
        entry, = [e for e in document["deployments"] if e.get("robot") == "openarm_sim"]
        self.assertEqual(entry["with"]["brain"], "task_director")
        robot = combinations.load_json5(root / "openarm/fragments/openarm_sim.json5", "openarm_sim")
        joined = {**entry["with"], "model": "openarm_v2", feature["axis"]: feature["option"]}
        self.assertEqual(broken_constraints([robot], joined), [])
        # The brain option the feature selects deploys the router brain's
        # fragment alone, and no fragment of it deploys the director's node.
        brain, = [axis for axis in robot["components"] if axis["name"] == "brain"]
        self.assertEqual(brain["options"][feature["option"]], "vlm_router_brain.json5")
        fragment = combinations.load_json5(root / "openarm/fragments/vlm_router_brain.json5", "vlm_router_brain")
        self.assertEqual([d for d in fragment["deployments"]
                          if d.get("source", {}).get("name") == "task_director"], [])
        # The command line's word is documented for the same join.
        description = " ".join(document["description"])
        self.assertIn("`stack join openarm_sim:bravo --with vlm_router_brain`", description)
        self.assertIn("alpha.vlm_router_brain --join openarm_sim:alpha", description)

    def test_the_ker_is_offered_on_a_v2_alone(self):
        root = Path(__file__).resolve().parents[2]
        for path in ["openarm/fragments/openarm.json5", "openarm/fragments/openarm_sim.json5"]:
            with self.subTest(path=path):
                robot = combinations.load_json5(root / path, path)
                rule, = [c for c in robot["constraints"] if c.get("when") == {"robot_commander": "ker_commander"}]
                self.assertEqual(rule["requires"], [{"model": "openarm_v2"}])
                self.assertIn("select openarm_v2, or another commander", rule["reason"])

    def test_every_node_of_the_robot_takes_the_model_from_the_initializer(self):
        root = Path(__file__).resolve().parents[2]
        # The backbones, the browser panel and the KER read the robot's model
        # from the initializer over robot_identity, so no file writes a model
        # on them: their instance carries none, no adjustment sets one, and
        # each links robot_identity to the initializer.
        for path, instance_id in [(ROBOT_FILES["openarm"], "backbone_inst"),
                                  (ROBOT_FILES["openarm_sim"], "backbone_inst"),
                                  (ROBOT_FILES["botshare_sim"], "backbone_inst"),
                                  ("openarm/fragments/web_commander.json5", "commander_inst"),
                                  ("openarm/fragments/ker_commander.json5", "commander_inst")]:
            with self.subTest(path=path):
                document = combinations.load_json5(root / path, path)
                instance = instance_of(document, instance_id)
                self.assertNotIn("model", instance["arguments"])
                self.assertEqual(instance["links"]["robot_identity"], "init_inst")
                self.assertEqual([a for a in document.get("adjustments", [])
                                  if a["target"] == instance_id
                                  and "model" in a.get("set_arguments", {})], [])
        # The arm and gripper drivers take the model from the initializer's
        # readiness calls, so the robot file writes no model on them either.
        document = combinations.load_json5(root / ROBOT_FILES["openarm"], "openarm")
        for instance_id in ["left_arm_inst", "right_arm_inst", "left_gripper_inst", "right_gripper_inst"]:
            with self.subTest(driver=instance_id):
                self.assertNotIn("model", instance_of(document, instance_id)["arguments"])
                self.assertEqual([a for a in document["adjustments"]
                                  if a["target"] == instance_id
                                  and "model" in a.get("set_arguments", {})], [])
        for launcher, robot in [("physical.json5", "openarm"),
                                ("openarm_simulation.json5", "openarm_sim"),
                                ("so101_simulation.json5", "openarm_sim"),
                                ("mcp/simulation_mcp.json5", "openarm_sim")]:
            with self.subTest(launcher=launcher):
                document = combinations.load_json5(root / launcher, launcher)
                self.assertEqual([a for a in robot_option(document, robot)["adjustments"]
                                  if "model" in a.get("set_arguments", {})], [])

    def test_isaac_slows_the_simulated_backbones_state_rate(self):
        root = Path(__file__).resolve().parents[2]
        # Isaac publishes measured state once per rendered frame, so the
        # rate follows the camera rig, whose renders set how fast Isaac
        # steps: one rule for each engine and rig, so one rule at most
        # writes the rate of a launch.
        document = combinations.load_json5(root / ROBOT_FILES["openarm_sim"], "openarm_sim")
        rates = [(entry["when"], entry["set_arguments"]["follower_state_rate_hz"])
                 for entry in document["adjustments"]
                 if entry["target"] == "backbone_inst"
                 and "follower_state_rate_hz" in entry.get("set_arguments", {})]
        self.assertEqual(rates, [
            ({"simulation": "isaac_sim", "camera_rig": "none"}, 60),
            ({"simulation": "isaac_sim", "camera_rig": "cameras_sim"}, 15),
            ({"simulation": "waldo"}, 8),
        ])

    def test_the_so101_runs_on_actions_alone_under_none(self):
        root = Path(__file__).resolve().parents[2]
        # Both SO-101s run actions-only under the empty option, which the
        # simulated one deploys, and the stack's headset leads either there.
        for path, name, deployed in [("so101/fragments/so101.json5", "so101", "so101_leader"),
                                     ("so101/fragments/so101_sim.json5", "so101_sim", "none")]:
            with self.subTest(path=path):
                document = combinations.load_json5(root / path, name)
                self.assertEqual(
                    {axis["name"]: axis for axis in document["components"]}["robot_commander"]["options"]["none"],
                    "../../common/fragments/none.json5")
                self.assertEqual(combinations.option_entries(document, name)["robot_commander"], deployed)

    def test_an_episode_needs_a_trigger(self):
        root = Path(__file__).resolve().parents[2]
        # The KER and SO-101 leaders lack one: the record button of the panel
        # or the stack's headset, or the endpoint's recorder tool, which the
        # launcher lists whenever the endpoint runs.
        for path, buttons in [
            ("openarm/fragments/openarm.json5", [{"robot_commander": "web_commander"}, HEADSET_LEADS]),
            ("openarm/fragments/openarm_sim.json5", [{"robot_commander": "web_commander"}, HEADSET_LEADS]),
            ("so101/fragments/so101.json5", [HEADSET_LEADS]),
            ("so101/fragments/so101_sim.json5", [HEADSET_LEADS]),
        ]:
            with self.subTest(path=path):
                document = combinations.load_json5(root / path, path)
                trigger, = [c for c in document["constraints"] if c.get("when") == {"recorder": "lerobot_recorder"}]
                self.assertEqual(trigger["requires"], buttons + [{"robot_control": "robot_control"}])
                self.assertIn("launch with robot_control", trigger["reason"])

    def test_the_robot_file_releases_the_sockets_the_selected_leader_drives(self):
        root = Path(__file__).resolve().parents[2]
        # No leader streams by default: the backbone comes up with every
        # upstream socket vacant, and the robot releases the sockets the
        # selected leader drives, the panel and the KER the joint and gripper
        # sockets, and the panel supplies the operator's governor toggle. The
        # stack's headset leads a robot with no commander of its own, whose
        # backbone pairs its pose and gripper sockets into it in pose mode
        # (`test_every_robot_with_no_commander_of_its_own_pairs_into_the_stacks_headset`).
        openarm_sockets = ["leader_left_arm", "leader_right_arm", "leader_left_gripper", "leader_right_gripper"]
        for path, vacant, releases in [
            ("openarm/fragments/openarm.json5",
             openarm_sockets + ["collision_ctrl", "leader_left_arm_pose", "leader_right_arm_pose"],
             {"web_commander": openarm_sockets, "ker_commander": openarm_sockets}),
            ("openarm/fragments/openarm_sim.json5",
             openarm_sockets + ["collision_ctrl", "leader_left_arm_pose", "leader_right_arm_pose"],
             {"web_commander": openarm_sockets, "ker_commander": openarm_sockets}),
            ("so101/fragments/so101.json5", ["leader_arm", "leader_gripper", "leader_pose"],
             {"so101_leader": ["leader_arm", "leader_gripper"]}),
            ("so101/fragments/so101_sim.json5", ["leader_arm", "leader_gripper", "leader_pose"],
             {"so101_leader": ["leader_arm", "leader_gripper"]}),
        ]:
            with self.subTest(path=path):
                document = combinations.load_json5(root / path, path)
                backbone = instance_of(document, "backbone_inst")
                self.assertEqual(backbone["arguments"]["upstream_mode"], "joints")
                for slot in vacant:
                    self.assertEqual(set(backbone["links"][slot]), {"vacant"}, slot)
                for leader, sockets in releases.items():
                    released, = [a for a in document["adjustments"]
                                 if a["target"] == "backbone_inst"
                                 and a.get("when") == {"robot_commander": leader}]
                    self.assertEqual(released["unset_links"], sockets)
                    self.assertEqual(released.get("set_links"),
                                     {"collision_ctrl": "commander_inst"} if leader == "web_commander" else None)
        # A leader deploys its own commander and writes nothing outside it.
        for path in ["openarm/fragments/web_commander.json5", "openarm/fragments/ker_commander.json5",
                     "so101/fragments/so101_leader.json5"]:
            with self.subTest(path=path):
                leader = combinations.load_json5(root / path, path)
                self.assertEqual({a["target"] for a in leader.get("adjustments", [])} - {"commander_inst"}, set())

    def test_every_guard_names_an_option_its_axis_declares(self):
        # A guard naming an option its axis lacks is refused when the
        # launcher loads, so every guard here names a declared option: the
        # launcher's under each robot option, and the robot file's and its
        # option fragments' in every launcher that selects the robot.
        root = Path(__file__).resolve().parents[2]
        for path, robots in ROBOT_LAUNCHERS.items():
            launcher = combinations.read_launcher(root, path)
            stack = {axis.name: set(axis.options) for axis in launcher.axes}
            robot_axis = next(axis for axis in launcher.axes if axis.name == "robot")
            document = combinations.load_json5(root / path, path)
            for robot in robots:
                declared = {**stack, **{axis.name: set(axis.options) for axis in robot_axis.nested[robot]}}
                for where, guard in [(path, entry.get("when", {})) for entry in robot_option(document, robot)["adjustments"]] \
                        + robot_file_guards(ROBOT_FILES[robot]):
                    for axis, options in guard.items():
                        with self.subTest(path=path, robot=robot, where=where, axis=axis):
                            self.assertIn(axis, declared)
                            named = {options} if isinstance(options, str) else set(options)
                            self.assertLessEqual(named, declared[axis])

    def test_the_rendered_rig_binds_camera_control_per_simulation(self):
        root = Path(__file__).resolve().parents[2]
        for path, cameras in [
            ("openarm/fragments/openarm_sim.json5",
             {"wrist_left": "rgb_cameras", "wrist_right": "rgb_cameras", "chest": "rgbd_cameras"}),
            ("so101/fragments/so101_sim.json5", {"wrist": "rgb_cameras"}),
            ("botshare/fragments/botshare_sim.json5", {"base_camera": "rgbd_cameras"}),
        ]:
            with self.subTest(path=path):
                robot = combinations.load_json5(root / path, path)
                rig_axis = axis_of(robot, "camera_rig")
                self.assertEqual(rig_axis["options"]["cameras_sim"], "cameras_sim.json5")
                rig = option_file(path, "cameras_sim.json5")
                relays = [instance for deployment in rig["deployments"] for instance in deployment["instances"]]
                self.assertEqual([relay["instance_id"] for relay in relays], list(cameras))
                # Each relay pairs into the simulation's slot for its kind
                # of camera, which holds every robot's pairs and knows the
                # camera by the relay's id, reads its camera's frame from the
                # initializer's sensor_mounts by that id, and writes its
                # control slot vacant; Waldo, the one simulation with a camera
                # response model, binds it, by the rig's own write on its
                # relays.
                for relay in relays:
                    self.assertEqual(relay["links"]["simulation"], f"simulation_inst/{cameras[relay['instance_id']]}")
                    self.assertEqual(relay["links"]["sensor_mounts"], "init_inst")
                    self.assertEqual(set(relay["links"]["control"]), {"vacant"})
                    self.assertTrue(relay["links"]["control"]["vacant"].strip())
                    self.assertEqual(relay["framework"], {"clock": "simulation"})
                self.assertEqual(rig["adjustments"], [
                    {"target": target, "when": {"simulation": "waldo"}, "set_links": {"control": "simulation_inst"}}
                    for target in cameras
                ])
                # The browser scene commander's camera panel reads the
                # cameras from the simulation, so the rig links nothing into
                # the stack and a copy with a rig joins and leaves beside a
                # running panel.
                self.assertNotIn("scene_commander_inst", [a["target"] for a in robot.get("adjustments", [])])
        # Rendering is what a rig costs the simulation, so the launcher asks
        # for it under the robot whose rig runs.
        for launcher in ["openarm_simulation.json5", "so101_simulation.json5", "botshare_simulation.json5"]:
            with self.subTest(launcher=launcher):
                document = combinations.load_json5(root / launcher, launcher)
                for option in next(
                        axis for axis in document["components"] if axis["name"] == "robot")["options"].values():
                    self.assertIn(RENDERING_ON | {"when": {"camera_rig": "cameras_sim"}}, option["adjustments"])


    def test_every_robot_runs_the_one_initializer_under_its_model(self):
        root = Path(__file__).resolve().parents[2]
        vacancy = "vacant"
        # Every robot deploys the one initializer where its model is known:
        # an OpenArm's model options each deploy theirs in place, and
        # the axis provides the node; every SO-101 is the one model, named
        # in the robot file. On hardware the simulation slot is vacant and
        # the robot's drivers answer for its limbs; in a simulation the
        # simulation answers for them, and the limbs slot, `zero_or_more`, is
        # left out.
        def generation_body(path, option):
            return axis_of(combinations.load_json5(root / path, path), "model")["options"][option]
        for path, model, links, clock in [
            ("openarm/fragments/openarm.json5:openarm_v1", "openarm_v1", {"simulation": vacancy, "limbs": OPENARM_LIMBS}, None),
            ("openarm/fragments/openarm.json5:openarm_v2", "openarm_v2", {"simulation": vacancy, "limbs": OPENARM_LIMBS}, None),
            ("openarm/fragments/openarm_sim.json5:openarm_v1", "openarm_v1", {"simulation": "simulation_inst"}, {"clock": "simulation"}),
            ("openarm/fragments/openarm_sim.json5:openarm_v2", "openarm_v2", {"simulation": "simulation_inst"}, {"clock": "simulation"}),
            ("so101/fragments/so101.json5", "so101", {"simulation": vacancy, "limbs": ["follower_inst"]}, None),
            ("so101/fragments/so101_sim.json5", "so101", {"simulation": "simulation_inst"}, {"clock": "simulation"}),
            ("botshare/fragments/botshare_sim.json5", "botshare_base", {"simulation": "simulation_inst"},
             {"clock": "simulation"}),
        ]:
            with self.subTest(path=path):
                file, _, option = path.partition(":")
                document = generation_body(file, option) if option else combinations.load_json5(root / file, file)
                initializer = next(deployment for deployment in document["deployments"]
                                   if deployment.get("source") == {"name": "robot_initializer", "tag": "v1"})
                instance, = initializer["instances"]
                self.assertEqual(instance["instance_id"], "init_inst")
                self.assertEqual(instance["arguments"], {"model": model})
                self.assertEqual(set(instance["links"]), set(links))
                for slot, target in links.items():
                    if target == vacancy:
                        self.assertEqual(set(instance["links"][slot]), {"vacant"})
                        self.assertTrue(instance["links"][slot]["vacant"].strip())
                    else:
                        self.assertEqual(instance["links"][slot], target)
                self.assertEqual(instance.get("framework"), clock)
        for path in ["openarm/fragments/openarm.json5", "openarm/fragments/openarm_sim.json5"]:
            with self.subTest(path=path):
                robot = combinations.load_json5(root / path, path)
                model = axis_of(robot, "model")
                self.assertEqual(list(model["options"]), ["openarm_v1", "openarm_v2"])
                self.assertEqual(model["provides"], ["init_inst"])
                # A simulated OpenArm stands a v2 unless a word says otherwise;
                # a physical one has no default, so a copy names its model.
                entries = combinations.option_entries(robot, path)
                if path.endswith("openarm_sim.json5"):
                    self.assertEqual(entries["model"], "openarm_v2")
                else:
                    self.assertNotIn("model", entries)
        # The backbones of an OpenArm and of the base wait for the
        # initializer's robot_ready and ask it for the robot's model.
        for path in ["openarm/fragments/openarm.json5", "openarm/fragments/openarm_sim.json5",
                     ROBOT_FILES["botshare_sim"]]:
            with self.subTest(path=path):
                links = instance_of(combinations.load_json5(root / path, path), "backbone_inst")["links"]
                self.assertEqual((links["robot_init"], links["robot_identity"]), ("init_inst", "init_inst"))

    def test_every_robot_serves_its_tree_of_frames_to_the_nodes_that_read_it(self):
        root = Path(__file__).resolve().parents[2]
        # Every robot file deploys one transform server beside its
        # initializer and its backbone, bound to both: the initializer
        # publishes the fixed joints' transforms and the backbone the joints
        # it measures. The server reads the clock of the robot's other
        # instances.
        publishers = ["init_inst", "backbone_inst"]
        for robot, path in ROBOT_FILES.items():
            with self.subTest(robot=robot):
                document = combinations.load_json5(root / path, path)
                servers = [deployment for deployment in document["deployments"]
                           if deployment.get("source") == {"name": "transform_server", "tag": "v1"}]
                [[instance]] = [server["instances"] for server in servers]
                self.assertEqual(instance["instance_id"], "transforms_inst")
                self.assertNotIn("arguments", instance)
                self.assertEqual(instance["links"], {"transforms": publishers})
                self.assertEqual(instance.get("framework"),
                                 {"clock": "simulation"} if robot.endswith("_sim") else None)
        # Either brain places its camera by the initializer's sensor_mounts
        # and a lookup of the transform server.
        for option in BRAINS:
            with self.subTest(brain=option):
                brain = combinations.load_json5(root / f"openarm/fragments/{option}.json5", option)
                links = instance_of(brain, "brain_inst")["links"]
                self.assertEqual((links["sensor_mounts"], links["transform_lookup"]), ("init_inst", "transforms_inst"))
        # Each planner holds its own tree, which places each goal, request
        # and object, bound to every publisher of it.
        openarm = instance_of(combinations.load_json5(root / "openarm/fragments/motion_planner.json5", "motion_planner"),
                              "planner_inst")
        so101 = instance_of(combinations.load_json5(root / "so101/fragments/motion_planner.json5", "motion_planner"),
                            "planner_inst")
        self.assertEqual((openarm["links"]["transforms"], so101["links"]["transforms"]), (publishers, publishers))
        # Each backbone places each command's pose by the robot's tree: an
        # OpenArm's and the base's hold their own, bound to the tree's other
        # publisher, the initializer, and an SO-101's asks the transform
        # server.
        for robot, path in ROBOT_FILES.items():
            with self.subTest(robot=robot):
                links = instance_of(combinations.load_json5(root / path, path), "backbone_inst")["links"]
                if family_of(robot) == "so101":
                    self.assertEqual(links["transform_lookup"], "transforms_inst")
                else:
                    self.assertEqual(links["other_transforms"], ["init_inst"])
        # The robot files and the fragments bind the tree; a launcher lists
        # the robot's sensor mounts and lookups on the stack's server alone.
        tree_slots = ["other_transforms", "transforms", "sensor_mounts", "transform_lookup"]
        for path, robots in ROBOT_LAUNCHERS.items():
            document = combinations.load_json5(root / path, path)
            for robot in robots:
                with self.subTest(path=path, robot=robot):
                    self.assertEqual([a for a in robot_option(document, robot)["adjustments"]
                                      if a["target"] != SERVER and any(writes_link(a, slot) for slot in tree_slots)], [])

    def test_a_backbone_names_its_downstream_links_after_its_limbs(self):
        root = Path(__file__).resolve().parents[2]
        openarm = ["left_arm", "right_arm", "left_gripper", "right_gripper"]
        # On hardware each limb link pairs with its driver, which the robot
        # file deploys on a v2's interfaces and sets to a v1's.
        for path, links in [
            ("openarm/fragments/openarm.json5", {limb: f"{limb}_inst" for limb in openarm}),
            ("so101/fragments/so101.json5", {"arm": "follower_inst", "gripper": "follower_inst"}),
        ]:
            with self.subTest(path=path):
                robot = combinations.load_json5(root / path, path)
                backbone = instance_of(robot, "backbone_inst")
                self.assertEqual({limb: backbone["links"][limb] for limb in links}, links)
        physical = combinations.load_json5(root / ROBOT_FILES["openarm"], "openarm")
        interfaces = {"left_arm_inst": "left_arm", "right_arm_inst": "right_arm",
                      "left_gripper_inst": "left_arm", "right_gripper_inst": "right_arm"}
        v1_interfaces = {"left_arm_inst": "can0", "right_arm_inst": "can1",
                         "left_gripper_inst": "can0", "right_gripper_inst": "can1"}
        for driver, interface in interfaces.items():
            with self.subTest(driver=driver):
                arguments = instance_of(physical, driver)["arguments"]
                self.assertEqual(arguments["can_interface"], interface)
                self.assertIn({"target": driver, "when": {"model": "openarm_v1"},
                               "set_arguments": {"can_interface": v1_interfaces[driver]}},
                              physical["adjustments"])
        # A simulation holds one slot per kind of limb, any number of pairs
        # on each: it tells a pair's robot by its copy and its limb by the
        # backbone link the pair comes from.
        slots = {"left_arm": "arms", "right_arm": "arms", "arm": "arms",
                 "left_gripper": "grippers", "right_gripper": "grippers", "gripper": "grippers"}
        for path, limbs in [
            ("openarm/fragments/openarm_sim.json5", openarm),
            ("so101/fragments/so101_sim.json5", ["arm", "gripper"]),
        ]:
            with self.subTest(path=path):
                robot = combinations.load_json5(root / path, path)
                backbone = instance_of(robot, "backbone_inst")
                self.assertEqual(
                    {limb: backbone["links"][limb] for limb in limbs},
                    {limb: f"simulation_inst/{slots[limb]}" for limb in limbs})
        # What is observed of a robot is named by the backbone's end of each
        # pair, the same on hardware and in a simulation, so one recorder
        # file per family links the limbs.
        for path, arms, grippers in [
            ("openarm/fragments/lerobot_recorder.json5",
             ["backbone_inst/left_arm", "backbone_inst/right_arm"],
             ["backbone_inst/left_gripper", "backbone_inst/right_gripper"]),
            ("so101/fragments/lerobot_recorder.json5", ["backbone_inst/arm"], ["backbone_inst/gripper"]),
        ]:
            with self.subTest(path=path):
                recorder = combinations.load_json5(root / path, path)
                self.assertEqual(instance_of(recorder, "recorder_inst")["links"], {
                    "observed_joints": arms, "observed_grippers": grippers,
                    "commanded_joints": arms, "commanded_grippers": grippers,
                })
        panel = combinations.load_json5(root / "openarm/fragments/web_commander.json5", "web_commander")
        links = panel["deployments"][0]["instances"][0]["links"]
        self.assertEqual(
            {slot: target for slot, target in links.items() if slot.startswith("observed_")},
            {f"observed_{limb}": f"backbone_inst/{limb}" for limb in openarm})

    def test_the_real_and_the_simulated_so101_run_the_same_control(self):
        root = Path(__file__).resolve().parents[2]
        real = combinations.load_json5(root / "so101/fragments/so101.json5", "so101")
        simulated = combinations.load_json5(root / "so101/fragments/so101_sim.json5", "so101_sim")
        # Each robot deploys the control it runs, so the backbone reads the
        # same way wherever its limbs are.
        for robot, name in [(real, "so101"), (simulated, "so101_sim")]:
            with self.subTest(robot=name):
                backbone = next(d for d in robot["deployments"]
                                if d.get("source") == {"name": "so101_backbone", "tag": "v1"})
                instance, = backbone["instances"]
                self.assertEqual(instance["instance_id"], "backbone_inst")
                self.assertEqual(instance["arguments"]["upstream_mode"], "joints")
                self.assertEqual(set(instance["links"]),
                                 {"robot_identity", "transform_lookup", "arm", "gripper", "leader_arm", "leader_gripper",
                                  "leader_pose"})
                self.assertEqual(instance["links"]["robot_identity"], "init_inst")
        self.assertEqual(instance_of(simulated, "backbone_inst")["arguments"],
                         instance_of(real, "backbone_inst")["arguments"])
        # The follower is the real robot's alone: the engine plays the
        # follower role toward a simulated robot's backbone.
        self.assertCountEqual(
            [d["source"]["name"] for d in real["deployments"] if "source" in d],
            ["so101_follower", "robot_initializer", "so101_backbone", "transform_server"])
        self.assertCountEqual(
            [d["source"]["name"] for d in simulated["deployments"] if "source" in d],
            ["robot_initializer", "so101_backbone", "transform_server"])
        # The leader arm leads the real robot; the simulated one comes up
        # with no commander of its own, so it needs no SO-101 hardware.
        self.assertEqual(combinations.option_entries(real, "so101")["robot_commander"], "so101_leader")
        self.assertEqual(combinations.option_entries(simulated, "so101_sim")["robot_commander"], "none")
        # Per-motor health and alerts come from a real driver, so the
        # launcher binds the headset's only where the robot is physical.
        telemetry = {"motor_health": ["follower_inst"], "alerts": ["follower_inst"]}
        physical = combinations.load_json5(root / "physical.json5", "physical")
        option = next(axis for axis in physical["components"] if axis["name"] == "robot")["options"]["so101"]
        self.assertIn({"target": HEADSET, "when": HEADSET_LEADS, "add_links": telemetry}, option["adjustments"])
        for launcher in ["openarm_simulation.json5", "so101_simulation.json5",
                         "mcp/simulation_mcp.json5"]:
            document = combinations.load_json5(root / launcher, launcher)
            simulated_option = next(
                axis for axis in document["components"] if axis["name"] == "robot")["options"]["so101_sim"]
            for adjustment in simulated_option["adjustments"]:
                for verb in ["set_links", "add_links"]:
                    self.assertFalse(set(telemetry) & set(adjustment.get(verb, {})), launcher)

    def test_the_launchers_offer_their_robots_and_list_their_copies(self):
        root = Path(__file__).resolve().parents[2]
        for path, robots in ROBOT_LAUNCHERS.items():
            with self.subTest(path=path):
                document = combinations.load_json5(root / path, path)
                robot = next(axis for axis in document["components"] if axis["name"] == "robot")
                self.assertEqual(set(robot["options"]), set(robots))
                simulation = [axis for axis in document["components"] if axis["name"] == "simulation"]
                if path == "physical.json5":
                    self.assertEqual(simulation, [])
                else:
                    self.assertEqual(set(simulation[0]["options"]), {"mujoco", "isaac_sim", "waldo"})
                    self.assertEqual(combinations.option_entries(document, path)["simulation"], "waldo")
                # Every other simulation launcher lists one copy, alpha, of
                # its own family's robot. The MCP launcher lists none: its
                # entries set every copy of their option up, and a launch
                # starts no robot. The physical launcher lists none either:
                # every robot is joined by name.
                launcher = combinations.read_launcher(root, path)
                if path == "physical.json5":
                    self.assertEqual(launcher.copies, [])
                    self.assertEqual(launcher.unlisted, ())
                elif path == "mcp/simulation_mcp.json5":
                    self.assertEqual(launcher.copies, [])
                    self.assertEqual(launcher.unlisted, ("openarm_sim", "so101_sim", "botshare_sim"))
                else:
                    first = {"openarm_simulation.json5": "openarm_sim", "so101_simulation.json5": "so101_sim",
                             "botshare_simulation.json5": "botshare_sim"}
                    self.assertEqual([(copy.name, copy.option) for copy in launcher.copies], [("alpha", first[path])])
                    self.assertEqual(launcher.unlisted, ())
        index = combinations.load_json5(root / "peppy_repository.json5", "index")
        self.assertEqual(index["launchers"]["physical"], {"path": "physical.json5"})
        self.assertEqual(index["launchers"]["so101_simulation"], {"path": "so101_simulation.json5"})
        self.assertEqual(index["launchers"]["botshare_simulation"], {"path": "botshare_simulation.json5"})
        self.assertEqual(index["launchers"]["simulation_mcp"], {"path": "mcp/simulation_mcp.json5"})


    def test_the_mcp_launcher_deploys_waldo_and_the_endpoints_with_no_robot(self):
        root = Path(__file__).resolve().parents[2]
        path = "mcp/simulation_mcp.json5"
        document = combinations.load_json5(root / path, path)
        axes = {axis["name"]: axis for axis in document["components"]}
        # The robots' guards name MuJoCo and Isaac Sim, and a guard naming an
        # option the axis does not declare is refused when the launcher
        # loads, so the axis carries all three; the file deploys Waldo, and
        # the robots' endpoint runs under the other two as well.
        self.assertEqual(axes["simulation"]["cardinality"], "one")
        self.assertEqual(list(axes["simulation"]["options"]), ["mujoco", "isaac_sim", "waldo"])
        # The order is the planner's: it renders launch words axis by axis.
        self.assertEqual(list(axes), ["simulation", "robot_control", "workflow_control", "world_control", "stack_commander", "robot"])
        self.assertEqual(axes["stack_commander"]["cardinality"], "one")
        self.assertEqual(list(axes["stack_commander"]["options"]), ["xr_commander", "waldo_commander", "none"])
        entries = combinations.option_entries(document, path)
        self.assertEqual(
            {axis: option for axis, option in entries.items() if axis != "robot"},
            {"simulation": "waldo", "robot_control": "robot_control", "workflow_control": "workflow_control",
             "world_control": "world_control", "stack_commander": "xr_commander"})
        # Each robot's entry states, for every copy of the option, no
        # commander of its own and the rendered rig, for the base no
        # navigator, and for the OpenArm the
        # router brain and the motion planner: the ones `--join OPTION:NAME`
        # starts with the launch and the ones joined later without it, a v1
        # being one the simulations render no rig for and the planner plans
        # for no v1. No entry lists a copy, so the bare
        # launch is the simulation, the four endpoints and the headset with
        # no robot.
        self.assertEqual([entry for entry in document["deployments"] if "robot" in entry], [
            {"robot": "openarm_sim",
             "with": {"robot_commander": "none", "camera_rig": "cameras_sim", "brain": "task_director",
                      "motion_planner": "motion_planner"}},
            {"robot": "so101_sim", "with": {"robot_commander": "none", "camera_rig": "cameras_sim",
                                            "motion_planner": "motion_planner"}},
            {"robot": "botshare_sim", "with": {"camera_rig": "cameras_sim", "navigator": "none",
                                               "lidar_rig": "lidar_sim", "mapper": "room_mapper"}},
        ])
        launcher = combinations.read_launcher(root, path)
        self.assertEqual(launcher.copies, [])
        self.assertEqual(launcher.unlisted, ("openarm_sim", "so101_sim", "botshare_sim"))
        # Every launch under Waldo: bare or with either robot named at
        # launch, with and without the scene commander, the robots' and the
        # world's endpoints each on or off. The workflows run in each, and
        # no word names them.
        found = combinations.launcher_selections(launcher.axes, launcher.copies, launcher.unlisted)
        waldo = [c for c in found if c.join_option is None and c.words[0] == ("simulation", "waldo")]
        launched = [(combinations.render_words(c.words), c.launch_joins) for c in waldo]
        for stack in ["simulation=waldo,robot_control=robot_control,world_control=world_control,stack_commander=xr_commander",
                      "simulation=waldo,robot_control=none,world_control=none,stack_commander=none"]:
            with self.subTest(stack=stack):
                self.assertIn((stack, ()), launched)
                self.assertIn((stack, ("openarm_sim",)), launched)
                self.assertIn((stack, ("so101_sim",)), launched)
                self.assertIn((stack, ("botshare_sim",)), launched)


    def test_an_option_entry_may_carry_settings_shared_by_its_copies(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "fleet.json5").write_text(json.dumps({"components": [
                {"name": "robot", "cardinality": "zero_or_more", "options": {"openarm_v2": {
                    "components": [{"name": "robot_commander", "options": {"web_commander": {}, "ker_commander": {}}}],
                    "deployments": [{"robot_commander": "web_commander"}],
                }}},
            ], "deployments": [
                {"robot": "openarm_v2", "with": {"robot_commander": "ker_commander"},
                 "arguments": {"commander_inst": {"https_port": 4444}},
                 "adjustments": [{"target": "commander_inst", "set_arguments": {"command_rate_hz": 60}}],
                 "instances": [
                     {"instance_id": "alpha"},
                     {"instance_id": "bravo", "adjustments": [{"target": "commander_inst", "set_arguments": {"command_rate_hz": 100}}]},
                 ]},
            ]}))
            launcher = combinations.read_launcher(directory, "fleet.json5")
            self.assertEqual([axis.name for axis in launcher.axes], ["robot"])
            # Both copies run the entry's selection.
            self.assertEqual(
                launcher.copies,
                [combinations.Copy(name, "robot", "openarm_v2", {"robot_commander": "ker_commander"})
                 for name in ["alpha", "bravo"]],
            )

    def test_refused_keys_and_cardinalities_are_rejected(self):
        for extra in [{"optional": True}, {"cardinality": "many"},
                      {"default": "openarm_v2"}, {"components": []}]:
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as directory:
                Path(directory, "fleet.json5").write_text(json.dumps({"components": [
                    {"name": "robot", "options": {"openarm_v2": {}}, **extra},
                ]}))
                with self.assertRaises(combinations.Json5Error):
                    combinations.read_launcher(directory, "fleet.json5")
        for cardinality in combinations.COPY_CARDINALITIES:
            with self.subTest(cardinality=cardinality), tempfile.TemporaryDirectory() as directory:
                Path(directory, "fleet.json5").write_text(json.dumps({"components": [
                    {"name": "robot", "options": {"openarm_v2": {
                        "components": [{"name": "cameras", "cardinality": cardinality, "options": {"a": {}}}],
                    }}},
                ]}))
                with self.assertRaisesRegex(combinations.Json5Error, f"{cardinality} inside a fragment"):
                    combinations.read_launcher(directory, "fleet.json5")
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "fleet.json5").write_text(json.dumps({"components": [
                {"name": "robot", "options": {"openarm_v2": {
                    "components": [{"name": "robot_commander", "options": {"web_commander": {
                        "components": [{"name": "deep", "options": {"a": {}}}],
                    }}}],
                }}},
            ]}))
            with self.assertRaises(combinations.Json5Error):
                combinations.read_launcher(directory, "fleet.json5")


REFUSAL = failed(
    "camera_rig=cameras_sim requires recorder=lerobot_recorder, "
    "which this selection (camera_rig=cameras_sim) does not satisfy"
)
JOIN_REFUSAL = failed("joining bravo would change simulation_inst, which already runs")
#: A resolve that flattened its launcher and checked no link rule over it.
UNCHECKED = reporting(
    resolved_plan("waldo:v1"),
    "link rules not checked, 1 manifest(s) unavailable: waldo:v1 (not in the nodes cache)",
)
#: What a resolve reports of a node whose manifest the caches do not hold:
#: it checked neither the daemon scopes of that deployment nor a link rule.
MANIFEST_UNAVAILABLE = reporting(
    resolved_plan("vlm_router_brain:v1"),
    "daemon scopes not checked for 1 node deployment(s) whose manifest this machine's "
    "caches do not hold: vlm_router_brain:v1 (not in the nodes cache)",
    "link rules not checked, 1 manifest(s) unavailable: vlm_router_brain:v1 "
    "(not in the nodes cache)",
)
#: A resolve that flattened its launcher and checked no daemon scope over it.
SCOPES_UNCHECKED = reporting(
    resolved_plan("waldo:v1"),
    "daemon scopes not checked for 1 exposure deployment(s) this machine's caches do not "
    "hold: framework_controls:v1 (not in the exposure cache)",
)
#: A resolve that refused the flat launcher's daemon scopes: a feature set of
#: the scope that one of the launcher's constraints refuses as a join, its
#: refusal quoted under the scope refusal.
SCOPE_REFUSAL = failed(
    "the flat launcher breaks daemon scope rules a launch would reject:\n"
    "  - option `openarm_v2` with the features `recorder`: " + REFUSAL["error"]
)


class ResolveTests(unittest.TestCase):
    def test_plan_previews_the_launch_and_its_join_and_launches_the_same(self):
        answers = {
            ("fleet.json5", "", "openarm_v2", "recorder=lerobot_recorder"):
                resolved_plan("sim_mujoco:v1", "lerobot_recorder:v1"),
        }
        with planned({"fleet": fleet_launcher()}, answers) as (resolve, labels, plan, _):
            # One process previews every combination of the launcher.
            self.assertEqual(
                [argv for argv, _ in resolve.calls],
                [["peppy", "stack", "resolve", "fleet.json5", "--selections", "-"]])
            self.assertIn(("head", "fleet.json5", {
                "with": [f"{combinations.COPY_NAME}.recorder=lerobot_recorder"],
                "join": [f"openarm_v2:{combinations.COPY_NAME}"],
            }), resolve.selections)
            # A command that fails prints its cause alone, so peppy logs
            # errors only.
            self.assertTrue(all(kwargs["env"]["RUST_LOG"] == "error" for _, kwargs in resolve.calls))
            # The plain join is a launch of its own beside the one with words.
            self.assertEqual(labels, [
                "fleet + join openarm_v2",
                "fleet + join openarm_v2 (recorder=lerobot_recorder)",
            ])
            _, launch = plan
            self.assertEqual(launch.words, "")
            self.assertEqual(launch.join_option, "openarm_v2")
            self.assertEqual(launch.join_name, combinations.COPY_NAME)
            self.assertEqual(launch.join_words, "recorder=lerobot_recorder")
            self.assertFalse(launch.local)

    def test_one_process_previews_the_combinations_of_each_launcher_in_their_order(self):
        launchers = {"fleet": fleet_launcher(), "sim": simulation_launcher("mujoco", "waldo")}
        with planned(launchers) as (resolve, _labels, _plan, _summary):
            self.assertEqual([argv for argv, _ in resolve.calls], [
                ["peppy", "stack", "resolve", "fleet.json5", "--selections", "-"],
                ["peppy", "stack", "resolve", "sim.json5", "--selections", "-"],
            ])
            # The records answer the selections by position, so each launcher
            # gets its combinations in the order the inventory lists them.
            inventory = combinations.read_inventory(Path(resolve.calls[0][1]["cwd"]))
            self.assertEqual(resolve.selections, [
                ("head", launcher.path, combinations.resolve_selection(
                    candidate.words, candidate.join_option, candidate.join_words,
                    candidate.launch_joins))
                for launcher in inventory
                for candidate in launcher.candidates
            ])
            self.assertEqual(len(resolve.selections), 5)

    def test_a_selection_writes_one_word_and_one_copy_in_each_string(self):
        self.assertEqual(combinations.resolve_selection("", "", ""), {"with": [], "join": []})
        self.assertEqual(
            combinations.resolve_selection(
                "simulation=waldo,stack_commander=xr_commander", "openarm_v2",
                "recorder=lerobot_recorder,brain=ai_brain_vla", ("so101",)),
            {
                "with": [
                    "simulation=waldo", "stack_commander=xr_commander",
                    f"{combinations.COPY_NAME}.recorder=lerobot_recorder",
                    f"{combinations.COPY_NAME}.brain=ai_brain_vla",
                ],
                # The copies the launch names come before the one that joins.
                "join": [f"so101:{combinations.COPY_NAME}", f"openarm_v2:{combinations.COPY_NAME}"],
            })

    def test_a_launcher_peppy_does_not_load_breaks_each_of_its_combinations(self):
        refusal = "Error: launcher file sim.json5: expected peppy_schema 'launcher/v1'"
        launchers = {"sim": simulation_launcher("mujoco", "waldo")}
        with self.assertRaises(SystemExit) as failure, \
                contextlib.redirect_stderr(io.StringIO()) as printed:
            with planned(launchers, unloadable={("head", "sim.json5"): refusal}):
                pass
        self.assertIn("sim (simulation=mujoco) does not resolve", str(failure.exception))
        self.assertIn(refusal, printed.getvalue())
        # The base tree is a reference: a launcher of it that peppy does not
        # load gives its combinations no plan, so each one counts as changed.
        with planned(launchers, {}, CHANGED, launchers,
                     unloadable={("base", "sim.json5"): refusal}) as (_, labels, _plan, _summary):
            self.assertEqual(labels, ["sim (simulation=mujoco)"])

    def test_a_count_of_records_that_is_not_the_count_of_selections_fails_the_plan(self):
        launchers = {"sim": simulation_launcher("mujoco", "waldo")}
        with self.assertRaises(SystemExit) as failure:
            with planned(launchers, short=[("head", "sim.json5")]):
                pass
        self.assertEqual(
            str(failure.exception),
            "sim.json5: `peppy stack resolve --selections` printed 1 records for 2 selections")

    def test_plan_previews_a_launch_naming_its_copy_and_launches_the_same(self):
        started = resolved({"deployments": [
            {"source": {"name": "sim_mujoco", "tag": "v1"}, "instances": [{"instance_id": "simulation_inst"}]},
            {"source": {"name": "openarm_backbone", "tag": "v1"},
             "instances": [{"instance_id": "bravo_backbone_inst", "core_node": "bravo"}]},
        ]})
        answers = {("fleet.json5", "", "openarm_v2", ""): started}
        with planned({"fleet": fleet_launcher(at_launch=True)}, answers) as (resolve, labels, plan, _):
            self.assertIn(
                ("head", "fleet.json5", {"with": [], "join": ["openarm_v2:bravo"]}),
                resolve.selections)
            self.assertIn("fleet --join openarm_v2:bravo", labels)
            launch, = [launch for launch in plan if launch.launch_joins]
            self.assertEqual(launch.launch_joins, ["openarm_v2"])
            self.assertEqual(launch.join_option, "")
            self.assertEqual(launch.join_instances, ["bravo_backbone_inst"])

    def test_plan_previews_a_deployed_copys_launch_words_without_a_join(self):
        words = "alpha.recorder=lerobot_recorder"
        answers = {
            ("fleet.json5", words, "", ""): resolved_plan("sim_mujoco:v1", "lerobot_recorder:v1"),
        }
        with planned({"fleet": fleet_launcher(file_copy="alpha")}, answers) as (resolve, labels, plan, _):
            self.assertIn(
                ("head", "fleet.json5", {"with": [words], "join": []}), resolve.selections)
            self.assertEqual(labels, [f"fleet ({words})", "fleet + join openarm_v2"])
            launch, _ = plan
            self.assertEqual(launch.words, words)
            self.assertEqual(launch.join_option, "")
            self.assertEqual(launch.join_name, "")

    def test_the_plan_names_the_robots_each_command_stands_in_a_simulation(self):
        def initializer(copy, model):
            return {"instance_id": f"{copy}_init_inst", "core_node": copy,
                    "arguments": {"model": model}, "links": {"simulation": "simulation_inst"}}

        def plan_of(*initializers):
            return resolved({"deployments": [
                {"source": {"name": "waldo", "tag": "v1"}, "instances": [{"instance_id": "simulation_inst"}]},
                {"source": {"name": "robot_initializer", "tag": "v1"}, "instances": list(initializers)},
            ]})

        # The launch stands the file's copy, and the join the copy it adds.
        both = plan_of(initializer("alpha", "openarm_v2"), initializer("bravo", "openarm_v1"))
        answers = {
            ("fleet.json5", "", "", ""): plan_of(initializer("alpha", "openarm_v2")),
            ("fleet.json5", "", "openarm_v2", ""): both,
            ("fleet.json5", "", "openarm_v2", "recorder=lerobot_recorder"): both,
        }
        with planned({"fleet": fleet_launcher(file_copy="alpha")}, answers) as (_, labels, plan, _summary):
            self.assertEqual(labels, ["fleet + join openarm_v2"])
            launch, = plan
            self.assertEqual(launch.launch_stands, [combinations.Stand("waldo", "openarm_v2")])
            self.assertEqual(launch.join_stands, [combinations.Stand("waldo", "openarm_v1")])
        # The launch stands the copy it names with `--join`.
        answers = {("fleet.json5", "", "openarm_v2", ""): plan_of(initializer("bravo", "openarm_v2"))}
        with planned({"fleet": fleet_launcher(at_launch=True)}, answers) as (_, _labels, plan, _summary):
            launch, = [launch for launch in plan if launch.launch_joins]
            self.assertEqual(launch.launch_stands, [combinations.Stand("waldo", "openarm_v2")])
            self.assertEqual(launch.join_stands, [])

    def test_a_launcher_declaring_core_nodes_launches_locally(self):
        launcher = {**simulation_launcher("mujoco"), "core_nodes": ["robot_onboard"]}
        with planned({"split": launcher}) as (_, labels, plan, _summary):
            self.assertEqual(labels, ["split [--local]"])
            self.assertTrue(plan[0].local)

    def test_a_selection_the_launchers_constraints_refuse_is_reported_not_launched(self):
        answers = {("sim.json5", "simulation=waldo", "", ""): REFUSAL}
        with planned({"sim": simulation_launcher("mujoco", "waldo")}, answers) as (_, labels, _plan, summary):
            self.assertEqual(labels, ["sim (simulation=mujoco)"])
            self.assertIn("Refused by the launcher's own constraints (1)", summary)
            self.assertIn("| sim (simulation=waldo) | camera_rig=cameras_sim requires", summary)

    def test_a_combination_deploying_a_node_the_runner_cannot_run_is_skipped(self):
        answers = {("sim.json5", "simulation=waldo", "", ""): resolved_plan("waldo:v1", "zed_camera:v1")}
        with planned({"sim": simulation_launcher("mujoco", "waldo")}, answers) as (_, labels, _plan, summary):
            self.assertEqual(labels, ["sim (simulation=mujoco)"])
            self.assertIn("Skipped: hardware or rollout dependencies (1)", summary)
            self.assertIn("| sim (simulation=waldo) | deploys zed_camera: the runner has no ZED camera |", summary)

    def test_a_copy_refused_for_changing_what_runs_runs_from_the_file_alone(self):
        answers = {("fleet.json5", "", "openarm_v2", ""): JOIN_REFUSAL}
        with planned({"fleet": fleet_launcher()}, answers) as (_, labels, _plan, summary):
            self.assertNotIn("fleet + join openarm_v2", labels)
            self.assertIn("Copies only the launcher's file deploys (1)", summary)
            self.assertIn("| fleet + join openarm_v2 | joining bravo would change simulation_inst", summary)

    def test_a_join_comes_up_beside_the_files_copy(self):
        def plan_of(*copies):
            return resolved({"deployments": [
                {"source": {"name": "waldo", "tag": "v1"}, "instances": [{"instance_id": "simulation_inst"}]},
                {"source": {"name": "scene_commander", "tag": "v1"},
                 "instances": [{"instance_id": "scene_commander_inst", "links": {"cameras": ["alpha_chest"]}}]},
                {"source": {"name": "sim_rgb_camera", "tag": "v1"},
                 "instances": [{"instance_id": f"{copy}_chest", "core_node": copy} for copy in copies]},
            ]})

        answers = {
            ("fleet.json5", "", "", ""): plan_of("alpha"),
            ("fleet.json5", "", "openarm_v2", ""): plan_of("alpha", "bravo"),
            ("fleet.json5", "", "openarm_v2", "recorder=lerobot_recorder"): plan_of("alpha", "bravo"),
        }
        with planned({"fleet": fleet_launcher(file_copy="alpha")}, answers) as (_, labels, plan, summary):
            # Every simulation stands the joined copy beside the file's.
            self.assertEqual(labels, ["fleet + join openarm_v2"])
            launch, = plan
            self.assertEqual(launch.join_instances, ["bravo_chest"])

    def test_a_run_reaching_only_refused_combinations_launches_nothing(self):
        refusal_with_a_pipe = failed(REFUSAL["error"] + " (a|b)")
        answers = {("sim.json5", "", "", ""): refusal_with_a_pipe}
        with planned({"sim": simulation_launcher("mujoco")}, answers) as (_, labels, _plan, summary):
            self.assertEqual(labels, [])
            self.assertIn("Launching nothing: every combination this change reaches is refused or skipped", summary)
            # The refusal lands in a table cell, its pipe escaped once.
            self.assertIn("does not satisfy (a\\|b) |", summary)

    def test_a_combination_nothing_refuses_and_nothing_resolves_fails_the_plan(self):
        answers = {("sim.json5", "simulation=waldo", "", ""): failed("no such fragment")}
        with self.assertRaises(SystemExit) as failure, contextlib.redirect_stderr(io.StringIO()):
            with planned({"sim": simulation_launcher("mujoco", "waldo")}, answers):
                pass
        self.assertIn("sim (simulation=waldo) does not resolve", str(failure.exception))

    def test_a_resolve_that_checked_no_link_rule_fails_the_plan(self):
        """With the caches filled, a resolve that reports the link rules
        unchecked names a manifest the run should have had, so peppy's report
        line stops it."""
        answers = {("sim.json5", "simulation=waldo", "", ""): UNCHECKED}
        with self.assertRaises(SystemExit) as failure:
            with planned({"sim": simulation_launcher("mujoco", "waldo")}, answers):
                pass
        self.assertIn("sim (simulation=waldo): link rules not checked", str(failure.exception))
        self.assertIn("run `peppy repo refresh` before planning", str(failure.exception))
        self.assertIn("waldo:v1", str(failure.exception))

    def test_a_resolve_the_caches_could_not_prove_passes_and_says_what_went_unchecked(self):
        """A fork's pull request is given no deploy key for the private hub,
        so the step that fills the caches reports them short and the run
        carries on, naming the combinations it left unproven."""
        answers = {("sim.json5", "simulation=waldo", "", ""): UNCHECKED}
        reason = "the private hub is not registered"
        with planned({"sim": simulation_launcher("mujoco", "waldo")}, answers,
                     unprovable=reason) as (_, labels, _plan, summary):
            self.assertEqual(labels, ["sim (simulation=mujoco)"])
            self.assertIn("### 🔓 Link rules not checked (1)", summary)
            self.assertIn(f"checked no link rule over these plans: {reason}.", summary)
            self.assertIn("- sim (simulation=waldo)", summary)

    def test_a_node_of_the_unregistered_private_hub_passes_with_its_scopes_unchecked(self):
        """peppy reports the manifest it lacks twice: it checked no link rule,
        and no daemon scope of that node's deployment. The reason the caches
        are short explains both, so a run without the private hub stays
        green over each combination that deploys one of its nodes."""
        answers = {("sim.json5", "simulation=waldo", "", ""): MANIFEST_UNAVAILABLE}
        reason = "the private hub is not registered"
        with planned({"sim": simulation_launcher("mujoco", "waldo")}, answers,
                     unprovable=reason) as (_, labels, _plan, summary):
            self.assertEqual(labels, ["sim (simulation=mujoco)"])
            self.assertIn("### 🔓 Link rules not checked (1)", summary)
            self.assertIn("it checked no daemon scope either", summary)
            self.assertIn("- sim (simulation=waldo)", summary)

    def test_a_node_whose_manifest_the_caches_lack_fails_the_plan_with_no_reason(self):
        answers = {("sim.json5", "simulation=waldo", "", ""): MANIFEST_UNAVAILABLE}
        with self.assertRaises(SystemExit) as failure:
            with planned({"sim": simulation_launcher("mujoco", "waldo")}, answers):
                pass
        self.assertIn("vlm_router_brain:v1", str(failure.exception))
        self.assertIn("run `peppy repo refresh` before planning", str(failure.exception))

    def test_a_brain_of_the_private_hub_is_resolved_and_not_launched(self):
        """The image of a brain holds its source, and the log of the launch
        job and the disk its launches build on are open to a reader of this
        public repository: the skip file keeps each brain out of the plan."""
        skips = combinations.read_node_reasons(ROOT / ".github/unlaunchable-nodes.json5")
        candidate = combinations.Candidate(
            "openarm_simulation", "openarm_simulation.json5", "simulation=mujoco", "", "", local=False)
        for brain in ("ai_brain_vla", "vlm_router_brain"):
            with self.subTest(brain=brain):
                answer = resolved_plan("sim_mujoco:v1", f"{brain}:v1")
                resolution = combinations.resolution_of(candidate, answer, skips)
                self.assertIs(resolution.verdict, combinations.Verdict.SKIPPED)
                self.assertIn(f"deploys {brain}: a node of the private hub", resolution.detail)

    def test_a_daemon_scope_refusal_quoting_a_constraint_is_a_broken_launcher(self):
        """The scope is the launcher author's, so a launch refusing it is
        a launcher to fix, never a selection its constraints refuse by
        design, whatever constraint text the refusal quotes."""
        self.assertIn(combinations.CONSTRAINT_REFUSAL_MARK, SCOPE_REFUSAL["error"])
        answers = {("sim.json5", "simulation=waldo", "", ""): SCOPE_REFUSAL}
        with self.assertRaises(SystemExit) as failure, contextlib.redirect_stderr(io.StringIO()) as printed:
            with planned({"sim": simulation_launcher("mujoco", "waldo")}, answers):
                pass
        self.assertIn("sim (simulation=waldo) does not resolve", str(failure.exception))
        self.assertIn("option `openarm_v2` with the features `recorder`", printed.getvalue())
        # A scope refusal quoting a join that would change what runs, in a
        # combination that names a copy, is the launcher's too, not a copy
        # that runs from the file alone.
        quoting_a_join_change = failed(
            "the flat launcher breaks daemon scope rules a launch would reject:\n"
            "  - option `openarm_v2` with the features `recorder`: " + JOIN_REFUSAL["error"]
        )
        candidate = combinations.Candidate("fleet", "fleet.json5", "", "openarm_v2", "", local=False)
        self.assertTrue(candidate.names_a_copy)
        for answer in (SCOPE_REFUSAL, quoting_a_join_change):
            with self.subTest(answer=answer):
                resolution = combinations.resolution_of(candidate, answer, {})
                self.assertIs(resolution.verdict, combinations.Verdict.BROKEN)

    def test_a_resolve_that_checked_no_daemon_scope_is_unchecked_and_fails_the_plan(self):
        """With the caches filled, a resolve that reports the daemon scopes
        unchecked names an exposure document the run should have had."""
        candidate = combinations.Candidate("sim", "sim.json5", "simulation=waldo", "", "", local=False)
        resolution = combinations.resolution_of(candidate, SCOPES_UNCHECKED, {})
        self.assertIs(resolution.verdict, combinations.Verdict.UNCHECKED)
        self.assertIn("framework_controls:v1", resolution.detail)
        answers = {("sim.json5", "simulation=waldo", "", ""): SCOPES_UNCHECKED}
        with self.assertRaises(SystemExit) as failure:
            with planned({"sim": simulation_launcher("mujoco", "waldo")}, answers):
                pass
        self.assertIn("sim (simulation=waldo): daemon scopes not checked", str(failure.exception))
        self.assertIn("run `peppy repo refresh` before planning", str(failure.exception))

    def test_the_reason_the_link_rules_went_unchecked_does_not_excuse_an_exposure(self):
        """Every exposure document comes from the MCP hub, which every run
        registers, so a short private hub explains no unchecked scope of an
        exposure deployment, also beside a node whose manifest it does
        explain."""
        both = reporting(UNCHECKED, *SCOPES_UNCHECKED["report"])
        beside_a_node = reporting(MANIFEST_UNAVAILABLE, *SCOPES_UNCHECKED["report"])
        for answer in (SCOPES_UNCHECKED, both, beside_a_node):
            with self.subTest(answer=answer):
                answers = {("sim.json5", "simulation=waldo", "", ""): answer}
                with self.assertRaises(SystemExit) as failure:
                    with planned({"sim": simulation_launcher("mujoco", "waldo")}, answers,
                                 unprovable="the private hub is not registered"):
                        pass
                self.assertIn("daemon scopes not checked", str(failure.exception))

    def test_a_refusal_naming_no_copy_is_not_mistaken_for_a_file_only_one(self):
        answers = {("sim.json5", "simulation=waldo", "", ""): JOIN_REFUSAL}
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            with planned({"sim": simulation_launcher("mujoco", "waldo")}, answers):
                pass


class RobotStandTests(unittest.TestCase):
    """The robots a command stands in a simulation, read off its plan."""

    SIMULATION = {"source": {"name": "sim_mujoco", "tag": "v1"}, "instances": [{"instance_id": "simulation_inst"}]}

    def test_a_copys_initializer_joined_to_a_simulation_stands_its_model_there(self):
        plan = {"deployments": [
            self.SIMULATION,
            {"source": {"name": "robot_initializer", "tag": "v1"}, "instances": [
                {"instance_id": "alpha_init_inst", "core_node": "alpha", "arguments": {"model": "so101"},
                 "links": {"simulation": "simulation_inst"}},
                {"instance_id": "bravo_init_inst", "core_node": "bravo", "arguments": {"model": "openarm_v2"},
                 "links": {"simulation": {"vacant": "this robot drives its own limbs"},
                           "limbs": ["bravo_left_arm_inst"]}},
                {"instance_id": "charlie_init_inst", "core_node": "charlie", "arguments": {"model": "openarm_v1"},
                 "links": {"simulation": "simulation_inst"}},
            ]},
            {"source": {"name": "so101_backbone", "tag": "v1"}, "instances": [
                {"instance_id": "alpha_backbone_inst", "core_node": "alpha",
                 "links": {"simulation": "simulation_inst"}}]},
        ]}
        # alpha stands in MuJoCo; bravo drives its own hardware and stands
        # nowhere; charlie is not a copy of the command; a backbone is no
        # initializer.
        self.assertEqual(combinations.robot_stands(plan, ("alpha", "bravo")),
                         [combinations.Stand("sim_mujoco", "so101")])
        self.assertEqual(combinations.robot_stands(plan, ()), [])

    def test_an_initializer_joined_to_an_instance_the_plan_lacks_stops_the_plan(self):
        plan = {"deployments": [
            {"source": {"name": "robot_initializer", "tag": "v1"}, "instances": [
                {"instance_id": "bravo_init_inst", "core_node": "bravo", "arguments": {"model": "so101"},
                 "links": {"simulation": "simulation_inst"}}]},
        ]}
        with self.assertRaises(SystemExit) as failure:
            combinations.robot_stands(plan, ("bravo",))
        self.assertIn("bravo_init_inst joins the simulation `simulation_inst`", str(failure.exception))


class ScopeModelTests(unittest.TestCase):
    """The model a daemon scope gives a robot option is the model of the
    robot a plain join of that option adds, read off its plan."""

    @staticmethod
    def plan(scope_options, *initializers):
        """A flattened launcher whose framework endpoint holds a scope of
        `scope_options`, beside the robot initializers `(copy, model)`."""
        return {"deployments": [
            {"source": {"exposures": ["framework_controls:v1"]}, "instances": [
                {"instance_id": "framework_controls_inst", "arguments": {"port": 8903},
                 "daemon_scopes": {"stack": {"max_copies": 4, "options": [
                     {"option": option, "model": model, "description": "A robot."}
                     for option, model in scope_options]}}}]},
            {"source": {"name": "robot_initializer", "tag": "v1"}, "instances": [
                {"instance_id": f"{copy}_init_inst", "core_node": copy, "arguments": {"model": model}}
                for copy, model in initializers]},
        ]}

    @staticmethod
    def candidate(join_option="", join_words="", launch_joins=()):
        return combinations.Candidate("fleet", "fleet.json5", "", join_option, join_words,
                                      local=False, launch_joins=launch_joins)

    def test_a_fleet_scope_and_a_vacant_scope_give_no_model(self):
        plan = {"deployments": [
            {"source": {"exposures": ["framework_controls:v1"]}, "instances": [
                {"instance_id": "framework_controls_inst", "arguments": {"port": 8903},
                 "daemon_scopes": {"fleet": {"members": ["list", "halt"]},
                                   "stack": {"vacant": "robots join from the command line"}}}]},
        ]}
        self.assertEqual(combinations.scoped_models(plan), {})
        self.assertIsNone(combinations.scope_model_drift(plan, self.candidate("arm_sim")))

    def test_a_plain_join_adds_the_model_the_scope_gives_its_option(self):
        plan = self.plan([("arm_sim", "arm_v2")], (combinations.COPY_NAME, "arm_v2"), ("alpha", "other"))
        self.assertIsNone(combinations.scope_model_drift(plan, self.candidate("arm_sim")))
        self.assertIsNone(combinations.scope_model_drift(plan, self.candidate(launch_joins=("arm_sim",))))

    def test_a_plain_join_of_another_model_names_both_models(self):
        plan = self.plan([("arm_sim", "arm_v2")], (combinations.COPY_NAME, "arm_v1"))
        for candidate in (self.candidate("arm_sim"), self.candidate(launch_joins=("arm_sim",))):
            with self.subTest(candidate=candidate.label):
                self.assertEqual(
                    combinations.scope_model_drift(plan, candidate),
                    "the daemon scope gives option `arm_sim` the model `arm_v2`, and the "
                    "robot_initializer of its copy names `arm_v1`; write the model that the "
                    "option's robot runs in the scope")
        bare = self.plan([("arm_sim", "arm_v2")])
        self.assertIn("names no model", combinations.scope_model_drift(bare, self.candidate("arm_sim")))

    def test_only_a_plain_join_of_a_scoped_option_is_held_to_the_scope(self):
        plan = self.plan([("arm_sim", "arm_v2")], (combinations.COPY_NAME, "arm_v1"))
        # A join with words of its own adds another robot than a client
        # adds; an option the scope does not list, and a combination that
        # joins nothing, have no model to compare.
        for candidate in (self.candidate("arm_sim", "model=openarm_v1"),
                          self.candidate("other_sim"),
                          self.candidate()):
            with self.subTest(candidate=candidate.label):
                self.assertIsNone(combinations.scope_model_drift(plan, candidate))
        unscoped = {"deployments": self.plan([], (combinations.COPY_NAME, "arm_v1"))["deployments"][1:]}
        self.assertIsNone(combinations.scope_model_drift(unscoped, self.candidate("arm_sim")))

    def test_a_scope_naming_another_model_than_the_join_adds_fails_the_plan(self):
        drifted = resolved(self.plan([("openarm_v2", "openarm_v1")],
                                                 (combinations.COPY_NAME, "openarm_v2")))
        answers = {("fleet.json5", "", "openarm_v2", ""): drifted}
        with self.assertRaises(SystemExit) as failure:
            with planned({"fleet": fleet_launcher()}, answers):
                pass
        self.assertIn("fleet + join openarm_v2: the daemon scope gives option `openarm_v2` the model "
                      "`openarm_v1`", str(failure.exception))


ROOT = Path(__file__).resolve().parents[2]
SO101_SIM = "so101/fragments/so101_sim.json5"
#: so101_simulation's bare stack under Waldo, and the same with the robots'
#: endpoint selected.
WALDO = "simulation=waldo"
WALDO_MCP = "simulation=waldo,robot_control=robot_control"
WALDO_HEADSET = "simulation=waldo,stack_commander=xr_commander"
WALDO_WALDO_COMMANDER = "simulation=waldo,stack_commander=waldo_commander"
#: The stack's commanders, as their fragments deploy them.
HEADSET_FRAGMENT = "teleop/fragments/xr_commander.json5"
WALDO_COMMANDER_FRAGMENT = "teleop/fragments/waldo_commander.json5"


def fragment_deployments(path, copy=None):
    """The nodes one of the repository's fragments deploys, as `stack
    resolve` flattens them: ids as written for the stack's own instances,
    minted under the name of `copy` for a copy's, and given that copy as
    their core node."""
    return body_deployments(combinations.load_json5(ROOT / path, path), copy)


def body_deployments(body, copy=None):
    """The nodes one fragment body deploys, a file's or an option's written
    in place, flattened the same way."""
    def minted(instance):
        if copy is None:
            return {"instance_id": instance["instance_id"]}
        return {"instance_id": f"{copy}_{instance['instance_id']}", "core_node": copy}

    return [
        {"source": deployment["source"],
         "instances": [minted(instance) for instance in deployment["instances"]]}
        for deployment in body.get("deployments", [])
        if "source" in deployment
    ]


def selected_parts(declaring, document, selection):
    """The fragment bodies of the options of `selection`, axis to option, on
    the axes that `document` declares, in the order of its axes: each part
    of an option read from its file, relative to the declaring file, or the
    body written in place."""
    parts = []
    for axis in document["components"]:
        if axis["name"] not in selection:
            continue
        for part in combinations.fragment_parts(axis["options"][selection[axis["name"]]], axis["name"]):
            if isinstance(part, dict):
                parts.append(part)
                continue
            path = posixpath.normpath(posixpath.join(posixpath.dirname(declaring), part))
            parts.append(combinations.load_json5(ROOT / path, path))
    return parts


def selected_deployments(declaring, document, selection, copy=None):
    """The nodes that the options of `selection` deploy, flattened as
    `body_deployments` flattens them."""
    return [deployment for part in selected_parts(declaring, document, selection)
            for deployment in body_deployments(part, copy)]


def so101_copy(name, **selected):
    """One so101_sim copy flattened: what its fragment deploys, and the
    options it selects on its own axes, `selected` over them."""
    robot = combinations.load_json5(ROOT / SO101_SIM, SO101_SIM)
    selection = {**combinations.option_entries(robot, SO101_SIM), **selected}
    return body_deployments(robot, name) + selected_deployments(SO101_SIM, robot, selection, name)


def stack_selection(launcher, path, **selected):
    """The options of a launch on the stack's own axes of a launcher: the
    ones the file deploys, and `selected` over them. The robots are copies,
    which a launch names and a join adds, so their axis is left out."""
    return {axis: option for axis, option in
            {**combinations.option_entries(launcher, path), **selected}.items() if axis != "robot"}


def stack_instance_ids(path, **selected):
    """The ids of the instances that the options of `stack_selection`
    deploy for the launcher at `path`, in the order of its axes. It judges
    no constraint: `stack_refusals` says whether the launcher admits the
    selection."""
    launcher = combinations.load_json5(ROOT / path, path)
    selection = stack_selection(launcher, path, **selected)
    return [instance["instance_id"]
            for deployment in selected_deployments(path, launcher, selection)
            for instance in deployment["instances"]]


def stack_refusals(path, **selected):
    """The reasons for which the launcher at `path` and the fragments of
    the options of `stack_selection` refuse that selection: none where a
    launch admits it."""
    launcher = combinations.load_json5(ROOT / path, path)
    selection = stack_selection(launcher, path, **selected)
    return broken_constraints([launcher, *selected_parts(path, launcher, selection)], selection)


def so101_stack(simulation, *copies):
    """What `stack resolve` prints for so101_simulation under `simulation`
    with `copies` in it, under the launcher's own description."""
    launcher = combinations.load_json5(ROOT / "so101_simulation.json5", "so101_simulation.json5")
    deployments = fragment_deployments(f"simulation/fragments/{simulation}.json5")
    return resolved({
        "description": launcher["description"],
        "deployments": deployments + [d for copy in copies for d in copy],
    })


class SimulatedSo101Tests(unittest.TestCase):
    """so101_simulation as the planner sees it. The launcher, its fragments
    and the skip file are the repository's own, and `stack resolve` is
    answered with the nodes those fragments deploy."""

    @classmethod
    def setUpClass(cls):
        cls.inventory = combinations.read_launcher_inventory(
            ROOT, "so101_simulation", "so101_simulation.json5")
        cls.skips = combinations.read_node_reasons(ROOT / ".github/unlaunchable-nodes.json5")

    def resolved(self, answer, words, join_option="", join_words="", launch_joins=()):
        """The combination as the planner enumerates it, and its verdict
        where `stack resolve` prints `answer`."""
        candidate, = [c for c in self.inventory.candidates
                      if (c.words, c.launch_joins, c.join_option, c.join_words)
                      == (words, launch_joins, join_option, join_words)]
        return candidate, combinations.resolution_of(candidate, answer, self.skips)


    def test_a_launch_of_the_mcp_stack_names_the_so101_it_starts(self):
        # simulation_mcp sets every robot up with no copy, with no commander
        # of its own and its rendered rig, so a launch names the one it
        # starts and nothing stands beside it.
        inventory = combinations.read_launcher_inventory(
            ROOT, "simulation_mcp", "mcp/simulation_mcp.json5")
        self.assertEqual(inventory.candidates[0].file_copies, ())
        stack = "simulation=waldo,robot_control=robot_control,world_control=world_control,stack_commander=xr_commander"
        candidate, = [c for c in inventory.candidates
                      if (c.words, c.launch_joins, c.join_option) == (stack, ("so101_sim",), "")]
        led = so101_copy("bravo", robot_commander="none", camera_rig="cameras_sim")
        answer = so101_stack("waldo", fragment_deployments(HEADSET_FRAGMENT), led)
        resolution = combinations.resolution_of(candidate, answer, self.skips)
        self.assertIs(resolution.verdict, combinations.Verdict.LAUNCH)
        launch = combinations.Launch.of(candidate, resolution, ())
        self.assertEqual(launch.launch_joins, ["so101_sim"])
        self.assertEqual(launch.join_instances, ["bravo_backbone_inst", "bravo_init_inst", "bravo_transforms_inst", "bravo_wrist"])
        self.assertEqual(
            combinations.launch_command(launch)[:8],
            ["peppy", "stack", "launch", "simulation_mcp", "--with", stack, "--join", "so101_sim:bravo"])
    def test_a_so101_joins_the_bare_simulation(self):
        # The file lists alpha, so the join is a second robot in the
        # simulation, under Waldo and MuJoCo alike.
        self.assertEqual(self.inventory.candidates[0].file_copies, ("alpha",))
        for simulation, words in [("waldo", WALDO), ("mujoco", "simulation=mujoco,robot_control=robot_control")]:
            with self.subTest(simulation=simulation):
                answer = so101_stack(simulation, so101_copy("alpha"), so101_copy("bravo"))
                candidate, resolution = self.resolved(answer, words, "so101_sim")
                self.assertIs(resolution.verdict, combinations.Verdict.LAUNCH)
                launch = combinations.Launch.of(candidate, resolution, ())
                self.assertEqual(launch.join_instances, ["bravo_backbone_inst", "bravo_init_inst", "bravo_transforms_inst"])

    def test_a_leader_arm_is_skipped_as_hardware_the_runner_lacks_and_each_stack_commander_launches(self):
        answer = so101_stack("waldo", so101_copy("bravo", robot_commander="so101_leader"))
        _, resolution = self.resolved(answer, WALDO, "so101_sim", "robot_commander=so101_leader")
        self.assertIs(resolution.verdict, combinations.Verdict.SKIPPED)
        self.assertEqual(resolution.detail, f"deploys so101_leader: {self.skips['so101_leader']}")
        # The stack's headset serves its page and streams nothing until a
        # headset holds a grip, and the Waldo commander streams nothing until
        # Waldo's panel tracks a hand, so the runner launches each like any
        # node.
        for fragment, stack in [(HEADSET_FRAGMENT, WALDO_HEADSET),
                                (WALDO_COMMANDER_FRAGMENT, WALDO_WALDO_COMMANDER)]:
            with self.subTest(fragment=fragment):
                answer = so101_stack("waldo", fragment_deployments(fragment), so101_copy("bravo"))
                _, resolution = self.resolved(answer, stack, "so101_sim")
                self.assertIs(resolution.verdict, combinations.Verdict.LAUNCH)

    def test_the_action_only_and_the_endpoint_robots_launch(self):
        answer = so101_stack("waldo", so101_copy("bravo"))
        _, resolution = self.resolved(answer, WALDO, "so101_sim")
        self.assertIs(resolution.verdict, combinations.Verdict.LAUNCH)
        # The robot on the endpoint is the arm and the rendered relay listed
        # on the stack's server, and none of that is hardware.
        robot_control = so101_copy("bravo", camera_rig="cameras_sim")
        self.assertEqual(
            [(d["source"], d["instances"][0]["instance_id"]) for d in robot_control],
            [({"name": "robot_initializer", "tag": "v1"}, "bravo_init_inst"),
             ({"name": "so101_backbone", "tag": "v1"}, "bravo_backbone_inst"),
             ({"name": "transform_server", "tag": "v1"}, "bravo_transforms_inst"),
             ({"name": "sim_rgb_camera", "tag": "v1"}, "bravo_wrist")])
        _, resolution = self.resolved(
            so101_stack("waldo", robot_control), WALDO_MCP, "so101_sim", "robot_commander=none,camera_rig=cameras_sim")
        self.assertIs(resolution.verdict, combinations.Verdict.LAUNCH)
        self.assertEqual(
            combinations.copy_instances(resolution.plan, "bravo"),
            ["bravo_backbone_inst", "bravo_init_inst", "bravo_transforms_inst", "bravo_wrist"])
        # Its rig turns rendering on, which a join cannot: the daemon refuses
        # it as a change to the running simulation, and the planner reports
        # the copy as one only a launcher file deploys.
        _, resolution = self.resolved(
            JOIN_REFUSAL, WALDO_MCP, "so101_sim", "robot_commander=none,camera_rig=cameras_sim")
        self.assertIs(resolution.verdict, combinations.Verdict.FILE_ONLY)


class CoverageTests(unittest.TestCase):
    def test_a_combination_whose_instances_all_run_in_another_launch_is_not_launched(self):
        answers = {
            ("fleet.json5", "", "", ""): resolved_plan("sim_mujoco:v1"),
            ("fleet.json5", "", "openarm_v2", ""): resolved_plan("sim_mujoco:v1", "openarm_backbone:v1"),
            ("fleet.json5", "", "openarm_v2", "recorder=lerobot_recorder"):
                resolved_plan("sim_mujoco:v1", "openarm_backbone:v1", "lerobot_recorder:v1"),
        }
        with planned({"fleet": fleet_launcher()}, answers) as (_, labels, _plan, summary):
            # The bare launch runs nothing the joins do not. The plain join
            # runs nothing the join with a recorder does not either, and is
            # launched all the same: it alone has the daemon decide the copy.
            self.assertEqual(labels, [
                "fleet + join openarm_v2",
                "fleet + join openarm_v2 (recorder=lerobot_recorder)",
            ])
            self.assertIn("Launching 2 of the 3 launchable combinations in scope", summary)
            self.assertIn("| fleet | fleet + join openarm_v2 |", summary)

    def test_two_instances_are_launched_side_by_side_wherever_a_combination_runs_them_so(self):
        # Two launches would run every instance once; the third is the only
        # one running the camera beside the recorder.
        answers = {
            ("sim.json5", "simulation=a", "", ""): resolved_plan("backbone:v1", "camera:v1"),
            ("sim.json5", "simulation=b", "", ""): resolved_plan("backbone:v1", "recorder:v1"),
            ("sim.json5", "simulation=c", "", ""): resolved_plan("camera:v1", "recorder:v1"),
        }
        with planned({"sim": simulation_launcher("a", "b", "c")}, answers) as (_, labels, _plan, _summary):
            self.assertEqual(labels, ["sim (simulation=a)", "sim (simulation=b)", "sim (simulation=c)"])

    def test_the_same_node_configured_differently_is_launched_both_ways(self):
        def simulation(scene):
            return resolved({"deployments": [{
                "source": {"name": "waldo", "tag": "v1"},
                "instances": [{"instance_id": "simulation_inst", "arguments": {"scene": scene}}],
            }]})

        answers = {
            ("sim.json5", "simulation=a", "", ""): simulation("default"),
            ("sim.json5", "simulation=b", "", ""): simulation("kitchen"),
            ("sim.json5", "simulation=c", "", ""): simulation("kitchen"),
        }
        with planned({"sim": simulation_launcher("a", "b", "c")}, answers) as (_, labels, _plan, _summary):
            self.assertEqual(labels, ["sim (simulation=a)", "sim (simulation=b)"])

    def test_every_launcher_is_launched_even_where_another_deploys_the_same_instances(self):
        launchers = {"fleet": simulation_launcher("mujoco"), "openarm_simulation": simulation_launcher("mujoco")}
        with planned(launchers) as (_, labels, _plan, _summary):
            self.assertEqual(labels, ["fleet", "openarm_simulation"])

    def test_a_join_runs_beside_the_files_copy(self):
        def plan_of(*instance_ids):
            return {"deployments": [{
                "source": {"name": "node", "tag": "v1"},
                "instances": [{"instance_id": instance_id} for instance_id in instance_ids],
            }]}

        launcher = combinations.read_launcher_inventory
        with tempfile.TemporaryDirectory() as directory:
            write_repository(Path(directory) / "head", {"fleet": fleet_launcher(file_copy="alpha")})
            inventory = launcher(Path(directory) / "head", "fleet", "fleet.json5")
        bare, joined = (
            next(c for c in inventory.candidates if (c.words, c.join_option, c.join_words) == key)
            for key in (("", "", ""), ("", "openarm_v2", ""))
        )
        resolutions = {
            bare.key: combinations.Resolution(
                combinations.Verdict.LAUNCH, "-", plan_of("simulation_inst", "alpha_backbone_inst")),
            joined.key: combinations.Resolution(
                combinations.Verdict.LAUNCH, "-",
                plan_of("simulation_inst", "alpha_backbone_inst", "bravo_backbone_inst")),
        }

        def ids(state):
            return sorted(json.loads(configuration)[1]["instance_id"] for configuration in state)

        def pairs(states):
            units = combinations.coverage_units(joined, states, frozenset())
            return [unit for unit in units if unit[0] == "pair"]

        # The joined copy runs beside the file's, and the launch proves the
        # two robots side by side.
        launch_state, join_state = combinations.running_states(joined, resolutions)
        self.assertEqual(ids(launch_state), ["alpha_backbone_inst", "simulation_inst"])
        self.assertEqual(ids(join_state), ["alpha_backbone_inst", "bravo_backbone_inst", "simulation_inst"])
        self.assertEqual(len(pairs([launch_state, join_state])), 3)
        self.assertEqual(combinations.running_states(bare, resolutions), [launch_state])

    def test_a_joined_copy_is_wired_into_the_simulation_it_stands_in(self):
        """What a plain join comes up beside is read off the plan: a
        simulated robot's initializer and backbone link into the
        simulation's instance."""
        plan = {"deployments": [
            {"source": {"name": "sim_mujoco", "tag": "v1"},
             "instances": [{"instance_id": "simulation_inst"}]},
            {"source": {"name": "robot_initializer", "tag": "v1"},
             "instances": [{"instance_id": "bravo_init_inst", "core_node": "bravo",
                            "links": {"simulation": "simulation_inst"}}]},
            {"source": {"name": "openarm_backbone", "tag": "v1"},
             "instances": [{"instance_id": "bravo_backbone_inst", "core_node": "bravo",
                            "links": {"left_arm": "simulation_inst/arms",
                                      "robot_init": "bravo_init_inst"}}]},
        ]}

        self.assertEqual(combinations.joined_into(plan, "bravo"), frozenset({"sim_mujoco"}))

    def test_a_joined_copy_that_drives_hardware_is_wired_into_nothing_outside_itself(self):
        """A robot on real motors comes up beside the simulation without
        standing in it, so which simulation the stack runs says nothing about
        what its join proves."""
        plan = {"deployments": [
            {"source": {"name": "sim_mujoco", "tag": "v1"},
             "instances": [{"instance_id": "simulation_inst"}]},
            {"source": {"name": "openarm_arm", "tag": "v1"},
             "instances": [{"instance_id": "bravo_left_arm_inst", "core_node": "bravo"}]},
            {"source": {"name": "openarm_backbone", "tag": "v1"},
             "instances": [{"instance_id": "bravo_backbone_inst", "core_node": "bravo",
                            "links": {"left_arm": "bravo_left_arm_inst",
                                      "peers": ["bravo_left_arm_inst"],
                                      "simulation": {
                                          "vacant": "this robot drives its own limbs"}}}]},
        ]}

        self.assertEqual(combinations.joined_into(plan, "bravo"), frozenset())

    def test_a_link_shape_the_planner_cannot_read_stops_the_plan(self):
        """A link read as naming no instance shrinks the plan in silence, so
        a shape the reader does not know is a plan that does not run."""
        plan = {"deployments": [
            {"source": {"name": "openarm_backbone", "tag": "v1"},
             "instances": [{"instance_id": "bravo_backbone_inst", "core_node": "bravo",
                            "links": {"left_arm": {"instance": "simulation_inst"}}}]},
        ]}

        with self.assertRaisesRegex(SystemExit, r"the link `left_arm` of bravo_backbone_inst"):
            combinations.joined_into(plan, "bravo")

    def test_a_copy_wired_into_an_exposure_server_is_keyed_by_what_deploys_it(self):
        """A deployment publishing MCP exposures names no node, and a copy
        wired into one comes up beside it: each such server is a host of its
        own, so two launches standing a copy beside different servers prove
        different things."""
        def plan_of(*exposures):
            return {"deployments": [
                {"source": {"exposures": list(exposures)},
                 "instances": [{"instance_id": "world_control_inst"}]},
                {"source": {"name": "openarm_backbone", "tag": "v1"},
                 "instances": [{"instance_id": "bravo_backbone_inst", "core_node": "bravo",
                                "links": {"scene": "world_control_inst"}}]},
            ]}

        scene = combinations.joined_into(plan_of("simulation:v1"), "bravo")

        self.assertEqual(len(scene), 1)
        self.assertNotEqual(scene, combinations.joined_into(plan_of("other:v1"), "bravo"))

    def test_a_copy_placed_on_a_core_node_of_another_name_is_not_its_own(self):
        """`core_node` places an instance: a copy for a copy's instances, and
        the core node a launcher declares for the rest."""
        plan = {"deployments": [
            {"source": {"name": "sim_mujoco", "tag": "v1"},
             "instances": [
                 {"instance_id": "simulation_inst", "core_node": "robot_onboard"},
                 # An id opening with the copy's name, placed nowhere.
                 {"instance_id": "bravo_shared_log_inst"},
             ]},
            {"source": {"name": "robot_initializer", "tag": "v1"},
             "instances": [{"instance_id": "bravo_init_inst", "core_node": "bravo",
                            "links": {"simulation": "simulation_inst"}}]},
        ]}

        self.assertEqual(combinations.copy_instances(plan, "bravo"), ["bravo_init_inst"])
        self.assertEqual(combinations.joined_into(plan, "bravo"), frozenset({"sim_mujoco"}))

    def test_a_stack_instances_configuration_leaves_out_the_links_copies_add(self):
        # The server every robot is listed on is one configuration however
        # many robots fill its sets; each robot's own instances are whole.
        def plan(members):
            return {"deployments": [
                {"source": {"exposures": ["robot_control:v1"]}, "instances": [
                    {"instance_id": "robot_control_inst", "core_node": "self", "arguments": {"port": 8900},
                     "links": {"identity": members, "clock": "simulation_inst"}}]},
                {"source": {"name": "robot_initializer", "tag": "v1"}, "instances": [
                    {"instance_id": f"{copy}_init_inst", "core_node": copy, "links": {"simulation": "simulation_inst"}}
                    for copy in ("alpha", "bravo")]},
            ]}
        one = combinations.instance_configurations(plan(["alpha_init_inst"]), ("alpha", "bravo"))
        two = combinations.instance_configurations(plan(["alpha_init_inst", "bravo_init_inst"]), ("alpha", "bravo"))
        self.assertEqual(one, two)
        self.assertEqual(len(two), 3)
        server, = [c for c in two if "robot_control_inst" in c]
        self.assertIn('"links":{"clock":"simulation_inst"}', server)
        # A stack instance's own links stay part of its configuration.
        self.assertNotEqual(
            combinations.instance_configurations(plan([]), ("alpha", "bravo")),
            combinations.instance_configurations(
                {"deployments": [{"source": {"exposures": ["robot_control:v1"]}, "instances": [
                    {"instance_id": "robot_control_inst", "core_node": "self", "arguments": {"port": 8901}, "links": {}}]}]},
                ("alpha", "bravo")))

    def test_a_plain_join_is_launched_even_where_a_join_with_words_runs_the_same_instances(self):
        def plan_of(*names):
            return {"deployments": [{"source": {"name": "node", "tag": "v1"},
                                     "instances": [{"instance_id": name} for name in names]}]}

        def candidate(join_words):
            return combinations.Candidate("fleet", "fleet.json5", "", "openarm_v2", join_words, False)

        state = [combinations.instance_configurations(plan_of("simulation_inst", "bravo_backbone_inst"), ("bravo",))]
        plain = combinations.coverage_units(candidate(""), state, frozenset({"sim_mujoco"}))
        spelled = combinations.coverage_units(
            candidate("robot_commander=web_commander"), state, frozenset({"sim_mujoco"})
        )
        self.assertEqual(plain - spelled, {("plain join", "fleet", "openarm_v2", ("sim_mujoco",))})
        # A plain join proves the simulation it came up in and no other: each
        # of them stands a joined robot beside the ones standing its own way.
        elsewhere = combinations.coverage_units(candidate(""), state, frozenset({"waldo"}))
        self.assertEqual(
            elsewhere - plain, {("plain join", "fleet", "openarm_v2", ("waldo",))}
        )
        # The spelled join proves more instances, and the plain one still launches.
        units = {"spelled": spelled | {("configuration", "recorder")}, "plain": plain}
        self.assertEqual(combinations.select_launches(units), ["spelled", "plain"])

    def test_a_join_whose_own_launch_does_not_resolve_fails_the_plan(self):
        answers = {("fleet.json5", "", "", ""): REFUSAL}
        with self.assertRaises(SystemExit) as failure:
            with planned({"fleet": fleet_launcher()}, answers):
                pass
        self.assertIn("the launch it joins, fleet, does not resolve", str(failure.exception))

    def test_selection_is_greedy_and_takes_the_earliest_on_a_tie(self):
        units = {"small": {1}, "first": {1, 2}, "second": {1, 2}, "other": {3}}
        self.assertEqual(combinations.select_launches(units), ["first", "other"])
        self.assertEqual(combinations.select_launches({}), [])

    def test_a_combination_left_out_names_the_launches_that_prove_it(self):
        units = {"a": {1, 2}, "b": {3}, "c": {4}}
        self.assertEqual(combinations.covering_launches({2, 3}, ["a", "b", "c"], units), ["a", "b"])


class ScopeTests(unittest.TestCase):
    LAUNCHER_FILES = {"fleet.json5", "openarm/fragments/mujoco.json5"}

    def kind(self, changed_files):
        return combinations.classify_scope(changed_files, self.LAUNCHER_FILES).kind

    def test_a_run_without_a_diff_covers_everything(self):
        self.assertIs(self.kind(None), combinations.ScopeKind.EVERYTHING)
        self.assertIs(self.kind([]), combinations.ScopeKind.EVERYTHING)

    def test_a_change_to_launcher_files_alone_covers_what_it_changes(self):
        self.assertIs(self.kind(["openarm/fragments/mujoco.json5"]), combinations.ScopeKind.CHANGED)
        self.assertIs(self.kind(["fleet.json5", "Readme.md"]), combinations.ScopeKind.CHANGED)

    def test_a_changed_scope_keeps_the_launcher_files_the_change_reaches(self):
        scope = combinations.classify_scope(["fleet.json5", "Readme.md"], self.LAUNCHER_FILES)
        self.assertEqual(scope.changed, ("fleet.json5",))
        self.assertEqual(self.kind(["Readme.md"]), combinations.ScopeKind.NOTHING)
        self.assertEqual(combinations.classify_scope(None, self.LAUNCHER_FILES).changed, ())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scope.json"
            combinations.write_scope(scope, path)
            self.assertEqual(combinations.read_scope(path), scope)

    def test_documentation_alone_covers_nothing(self):
        self.assertIs(self.kind(["Readme.md", "openarm/README.MD"]), combinations.ScopeKind.NOTHING)

    def test_metadata_alone_covers_nothing(self):
        scope = combinations.classify_scope(
            [
                ".github/CODEOWNERS",
                ".github/workflows/open-code-review.yml",
                ".github/workflows/pr-title.yml",
                ".opencodereview/rule.json",
                ".claude/settings.json",
                "LICENSE",
                "AGENTS.md",
            ],
            self.LAUNCHER_FILES,
        )
        self.assertIs(scope.kind, combinations.ScopeKind.NOTHING)
        self.assertIn("metadata", scope.reason)

    def test_metadata_beside_a_launcher_file_covers_what_the_file_changes(self):
        scope = combinations.classify_scope([".github/CODEOWNERS", "fleet.json5"], self.LAUNCHER_FILES)
        self.assertIs(scope.kind, combinations.ScopeKind.CHANGED)
        self.assertEqual(scope.changed, ("fleet.json5",))

    def test_the_test_harness_covers_everything(self):
        for path in (
            ".github/workflows/tests.yml",
            ".github/workflows/actions.lock",
            ".github/scripts/launcher_combinations.py",
            ".github/actions/setup/action.yml",
            ".github/unlaunchable-nodes.json5",
        ):
            with self.subTest(path=path):
                scope = combinations.classify_scope([".github/CODEOWNERS", path], self.LAUNCHER_FILES)
                self.assertIs(scope.kind, combinations.ScopeKind.EVERYTHING)
                self.assertIn(f"`{path}` is outside every launcher", scope.reason)

    def test_an_unknown_file_outside_every_launcher_covers_everything(self):
        for path in ("peppy_repository.json5", ".gitignore", "openarm/fragments/old.json5"):
            with self.subTest(path=path):
                self.assertIs(self.kind(["Readme.md", path]), combinations.ScopeKind.EVERYTHING)

    def test_a_file_outside_every_launcher_covers_everything_and_is_named(self):
        scope = combinations.classify_scope(
            ["fleet.json5", ".github/workflows/tests.yml"], self.LAUNCHER_FILES)
        self.assertIs(scope.kind, combinations.ScopeKind.EVERYTHING)
        self.assertIn("`.github/workflows/tests.yml` is outside every launcher", scope.reason)

    def scoped(self, changed, launchers, base_launchers=None):
        """The scope decided for a pull request changing `changed`, and what
        the step reports to the workflow."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_repository(root / "head", launchers)
            if base_launchers is not None:
                write_repository(root / "base", base_launchers)
            output = root / "output.txt"
            with patch.dict(combinations.os.environ, {"GITHUB_OUTPUT": str(output)}), \
                    contextlib.redirect_stdout(io.StringIO()):
                combinations.command_scope(
                    root / "head", changed,
                    root / "base" if base_launchers is not None else None, root / "scope.json")
            return combinations.read_scope(root / "scope.json").kind, output.read_text()

    def test_the_step_reports_whether_anything_is_planned(self):
        launchers = {"fleet": simulation_launcher("mujoco")}
        self.assertEqual(
            self.scoped(["fleet.json5"], launchers),
            (combinations.ScopeKind.CHANGED, "any=true\nworkflow_e2e=false\n"),
        )
        self.assertEqual(
            self.scoped(["Readme.md"], launchers),
            (combinations.ScopeKind.NOTHING, "any=false\nworkflow_e2e=false\n"),
        )
        self.assertEqual(
            self.scoped(["fleet.json5", ".gitignore"], launchers),
            (combinations.ScopeKind.EVERYTHING, "any=true\nworkflow_e2e=true\n"),
        )
        self.assertEqual(
            self.scoped([".github/CODEOWNERS", "LICENSE"], launchers),
            (combinations.ScopeKind.NOTHING, "any=false\nworkflow_e2e=false\n"),
        )

    def test_workflow_e2e_scope_and_sibling_set_detection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            head = root / "head"
            write_repository(head, {"other": simulation_launcher("mujoco")})
            (head / "mcp" / "fragments").mkdir(parents=True)
            (head / "mcp" / "fragments" / "workflow_control.json5").write_text(
                json.dumps({"peppy_schema": "launcher_fragment/v1", "deployments": []})
            )
            wf_launcher = {
                "peppy_schema": "launcher/v1",
                "description": LAUNCHER_DESCRIPTION,
                "components": [
                    simulation_axis("mujoco"),
                    {
                        "name": "workflow_control",
                        "cardinality": "zero_or_one",
                        "options": {"workflow_control": "mcp/fragments/workflow_control.json5"},
                    },
                ],
                "deployments": [{"simulation": "mujoco"}],
            }
            (head / "wf.json5").write_text(json.dumps(wf_launcher))
            (head / "peppy_repository.json5").write_text(
                json.dumps(
                    {
                        "launchers": {
                            "other": {"path": "other.json5"},
                            "wf": {"path": "wf.json5"},
                        }
                    }
                )
            )
            wf_files = combinations.workflow_launcher_files(head)
            self.assertIn("wf.json5", wf_files)
            self.assertIn("mcp/fragments/workflow_control.json5", wf_files)
            self.assertNotIn("other.json5", wf_files)

            self.assertTrue(
                combinations.workflow_e2e_needed(
                    combinations.Scope(combinations.ScopeKind.CHANGED, "r", ("wf.json5",)),
                    wf_files,
                )
            )
            self.assertTrue(
                combinations.workflow_e2e_needed(
                    combinations.Scope(
                        combinations.ScopeKind.CHANGED,
                        "r",
                        ("mcp/fragments/workflow_control.json5",),
                    ),
                    wf_files,
                )
            )
            self.assertFalse(
                combinations.workflow_e2e_needed(
                    combinations.Scope(combinations.ScopeKind.CHANGED, "r", ("other.json5",)),
                    wf_files,
                )
            )
            self.assertFalse(
                combinations.workflow_e2e_needed(
                    combinations.Scope(combinations.ScopeKind.NOTHING, "r", ()),
                    wf_files,
                )
            )
            self.assertTrue(
                combinations.workflow_e2e_needed(
                    combinations.Scope(combinations.ScopeKind.EVERYTHING, "r", ()),
                    wf_files,
                )
            )

        self.assertFalse(combinations.set_touches_sibling(""))
        self.assertFalse(
            combinations.set_touches_sibling(
                json.dumps(
                    {
                        "name": "feat/x",
                        "peppy": {"ref": "dev"},
                        "hubs": {
                            "launchers-hub": {"ref": "checkout"},
                            "nodes-hub": {"ref": "main"},
                        },
                    }
                )
            )
        )
        self.assertTrue(
            combinations.set_touches_sibling(
                json.dumps(
                    {
                        "name": "feat/x",
                        "peppy": {"ref": "feat/x"},
                        "hubs": {"launchers-hub": {"ref": "checkout"}},
                    }
                )
            )
        )
        self.assertTrue(
            combinations.set_touches_sibling(
                json.dumps(
                    {
                        "name": "feat/x",
                        "peppy": {"ref": "dev"},
                        "hubs": {
                            "launchers-hub": {"ref": "checkout"},
                            "nodes-hub": {"ref": "feat/x"},
                        },
                    }
                )
            )
        )

    def test_a_launcher_the_pull_request_deletes_is_still_a_launcher_file(self):
        kind, _ = self.scoped(
            ["retired.json5"],
            {"fleet": simulation_launcher("mujoco")},
            base_launchers={"fleet": simulation_launcher("mujoco"), "retired": simulation_launcher("mujoco")},
        )
        self.assertIs(kind, combinations.ScopeKind.CHANGED)

    def test_only_the_combinations_the_change_moves_are_launched(self):
        launchers = {"sim": simulation_launcher("mujoco", "waldo")}
        answers = {("sim.json5", "simulation=waldo", "", ""): resolved_plan("waldo:v2")}
        base_answers = {("sim.json5", "simulation=waldo", "", ""): resolved_plan("waldo:v1")}
        with planned(launchers, answers, CHANGED, launchers, base_answers) as (_, labels, _plan, summary):
            self.assertEqual(labels, ["sim (simulation=waldo)"])
            self.assertIn("1 launchable combinations resolve to the plan the base tree gives them", summary)
            self.assertIn("- sim (simulation=mujoco)", summary)

    def test_the_base_tree_resolves_the_launchers_the_change_reaches_alone(self):
        # A launcher made of unchanged files resolves in the base tree as it
        # resolves here, so the base tree's resolve covers the changed
        # launcher's combinations alone and the other launcher's are left out.
        launchers = {"sim": simulation_launcher("mujoco", "waldo"), "other": simulation_launcher("isaac")}
        answers = {("sim.json5", "simulation=waldo", "", ""): resolved_plan("waldo:v2")}
        base_answers = {("sim.json5", "simulation=waldo", "", ""): resolved_plan("waldo:v1")}
        with planned(launchers, answers, CHANGED, launchers, base_answers) as (resolve, labels, _plan, _summary):
            self.assertEqual(labels, ["sim (simulation=waldo)"])
            base_calls = sorted({
                argv[3] for argv, kwargs in resolve.calls if Path(kwargs["cwd"]).name == "base"
            })
            self.assertEqual(base_calls, ["sim.json5"])

    def test_a_change_of_the_launch_variables_alone_launches_the_combination(self):
        # A launch that needs a variable it did not need is refused without
        # it, so the combination behaves otherwise even where its plan does
        # not move.
        launchers = {"sim": simulation_launcher("mujoco", "waldo")}
        answers = {("sim.json5", "simulation=waldo", "", ""): needing(resolved_plan("waldo:v1"), "GEMINI_API_KEY")}
        base_answers = {("sim.json5", "simulation=waldo", "", ""): resolved_plan("waldo:v1")}
        with planned(launchers, answers, CHANGED, launchers, base_answers) as (_, labels, _plan, _summary):
            self.assertEqual(labels, ["sim (simulation=waldo)"])

    def test_a_combination_the_base_tree_lacks_is_launched(self):
        with planned({"sim": simulation_launcher("mujoco", "isaac_sim", "waldo")}, scope=CHANGED,
                     base_launchers={"sim": simulation_launcher("mujoco", "isaac_sim")}) as (_, labels, _plan, _summary):
            self.assertEqual(labels, ["sim (simulation=waldo)"])

    def test_a_combination_the_change_makes_launchable_is_launched(self):
        launchers = {"sim": simulation_launcher("mujoco", "waldo")}
        base_answers = {("sim.json5", "simulation=waldo", "", ""): REFUSAL}
        with planned(launchers, scope=CHANGED, base_launchers=launchers,
                     base_answers=base_answers) as (_, labels, _plan, _summary):
            self.assertEqual(labels, ["sim (simulation=waldo)"])

    def test_a_base_launcher_this_reader_refuses_counts_every_combination_as_changed(self):
        with planned({"sim": simulation_launcher("mujoco")}, scope=CHANGED,
                     base_launchers={"sim": "{ components: 'not a list' }"}) as (_, labels, _plan, _summary):
            self.assertEqual(labels, ["sim"])

    def test_a_change_that_moves_no_plan_launches_nothing(self):
        launchers = {"sim": simulation_launcher("mujoco", "waldo")}
        with planned(launchers, scope=CHANGED, base_launchers=launchers) as (_, labels, _plan, summary):
            self.assertEqual(labels, [])
            self.assertIn("Launching nothing: this change moves no combination's resolved plan", summary)

    def test_a_change_to_a_launcher_description_alone_launches_nothing(self):
        # The description is prose for the people who choose the launcher:
        # no launch reads it, so the plan of each combination is the base's.
        launchers = {"sim": {**simulation_launcher("mujoco", "waldo"), "description": ["Waldo or MuJoCo."]}}
        base_launchers = {"sim": simulation_launcher("mujoco", "waldo")}
        answers = {("sim.json5", "simulation=waldo", "", ""):
                   resolved_plan("waldo:v1", description=["Waldo or MuJoCo."])}
        base_answers = {("sim.json5", "simulation=waldo", "", ""): resolved_plan("waldo:v1")}
        with planned(launchers, answers, CHANGED, base_launchers, base_answers) as (_, labels, _plan, summary):
            self.assertEqual(labels, [])
            self.assertIn("Launching nothing: this change moves no combination's resolved plan", summary)

    def test_a_changed_scope_without_a_base_tree_fails_the_plan(self):
        with self.assertRaises(SystemExit) as failure:
            with planned({"sim": simulation_launcher("mujoco")}, scope=CHANGED):
                pass
        self.assertIn("--base-root", str(failure.exception))


JOINED_INSTANCES = ["bravo_backbone_inst", "bravo_commander_inst"]


def git(*arguments, cwd):
    """Run git in `cwd` with no configuration of the host, so a signing key
    or a hook of the machine that runs the tests changes nothing."""
    environment = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "CI",
        "GIT_AUTHOR_EMAIL": "ci@example.invalid",
        "GIT_COMMITTER_NAME": "CI",
        "GIT_COMMITTER_EMAIL": "ci@example.invalid",
    }
    return subprocess.run(
        ["git", *arguments], cwd=cwd, env=environment, check=True,
        capture_output=True, text=True,
    ).stdout.strip()


class PullRequestTests(unittest.TestCase):
    """The diff of a pull request and its base tree, in a repository of its
    own."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "repository"
        self.base_root = Path(directory.name) / "base"
        self.root.mkdir()
        git("init", "--quiet", "--initial-branch=main", cwd=self.root)
        self.write("fleet.json5", "{}\n" * 20)
        self.write("openarm/fragments/mujoco.json5", "{}\n")
        self.base = self.commit("base")

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def commit(self, message):
        git("add", "--all", cwd=self.root)
        git("commit", "--quiet", "--allow-empty", "--message", message, cwd=self.root)
        return git("rev-parse", "HEAD", cwd=self.root)

    def read(self, base_sha):
        with contextlib.chdir(self.root):
            return combinations.read_pull_request(base_sha, self.base_root)

    def test_a_change_names_its_files_and_extracts_the_base_tree(self):
        self.write("fleet.json5", "{ changed: true }\n")
        self.commit("edit")
        self.assertEqual(self.read(self.base), ["fleet.json5"])
        self.assertEqual((self.base_root / "fleet.json5").read_text(), "{}\n" * 20)
        self.assertTrue((self.base_root / "openarm/fragments/mujoco.json5").is_file())

    def test_a_moved_file_counts_at_its_old_and_its_new_path(self):
        git("mv", "fleet.json5", "fleet_moved.json5", cwd=self.root)
        self.commit("move")
        self.assertEqual(sorted(self.read(self.base)), ["fleet.json5", "fleet_moved.json5"])

    def test_a_deleted_file_counts_at_its_path(self):
        git("rm", "--quiet", "openarm/fragments/mujoco.json5", cwd=self.root)
        self.commit("delete")
        self.assertEqual(self.read(self.base), ["openarm/fragments/mujoco.json5"])

    def test_an_empty_diff_names_no_file(self):
        self.commit("nothing")
        self.assertEqual(self.read(self.base), [])

    def test_no_base_is_no_pull_request(self):
        self.assertIsNone(self.read(""))
        self.assertFalse(self.base_root.exists())

    def test_a_base_that_cannot_be_read_covers_everything(self):
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertIsNone(self.read("0" * 40))
        self.assertIn("::warning::could not read the pull request's base", printed.getvalue())


class LaunchVariableTests(unittest.TestCase):
    """The launch variables a resolve names: every join of a launcher that
    needs any runs without them, and one launch of the launcher runs without
    them and must be refused."""

    def test_a_resolve_names_each_launch_variable_the_launch_needs_once(self):
        candidate = combinations.Candidate("sim", "sim.json5", "", "", "", False)
        answer = reporting(
            resolved_plan("waldo:v1"),
            "launch variables: the launch needs `OPENROUTER_API_KEY` from the shell that launches: "
            "`brain_inst` takes it from the launch, and the launch starts it",
            "launch variables: the launch needs `GEMINI_API_KEY` from the shell that launches: "
            "`brain_inst` of option `openarm_sim` takes it from the launch, and stack.join through "
            "`framework_controls_inst` can add a copy of `openarm_sim`",
            # A placement line names a variable the launch needs too, and
            # adds none.
            "launch variables: `alpha_brain_inst` takes `GEMINI_API_KEY` from the launch and a word "
            "places it on `cn-peer`, so the launch refuses it unless `cn-peer` is the coordinator",
        )
        resolution = combinations.resolution_of(candidate, answer, {})
        self.assertIs(resolution.verdict, combinations.Verdict.LAUNCH)
        self.assertEqual(resolution.launch_variables, ("GEMINI_API_KEY", "OPENROUTER_API_KEY"))

    def test_a_resolve_names_each_name_of_each_set_of_an_any_of(self):
        # The line of an `any_of` names every set; the launch needs one of them,
        # so the launch that runs without its launch variables runs without
        # every name, and its refusal names each one.
        candidate = combinations.Candidate("sim", "sim.json5", "", "", "", False)
        answer = reporting(
            resolved_plan("waldo:v1"),
            "launch variables: the launch needs one set of `OPENAI_COMPATIBLE_API_BASE` and "
            "`OPENAI_COMPATIBLE_API_KEY`, or of `GEMINI_API_KEY`, from the shell that launches: "
            "`brain_inst` of option `openarm_sim` takes the first complete set from the launch, and "
            "stack.join through `framework_controls_inst` can add a copy of `openarm_sim`",
            "launch variables: the launch needs `TOOL_KEY` from the shell that launches: "
            "`tool_inst` takes it from the launch, and the launch starts it",
            # A placement line of an `any_of` adds no name.
            "launch variables: `alpha_brain_inst` takes one set of `A_KEY`, or of `B_KEY` from the "
            "launch and a word places it on `cn-peer`, so the launch refuses it unless `cn-peer` is "
            "the coordinator",
        )
        resolution = combinations.resolution_of(candidate, answer, {})
        self.assertIs(resolution.verdict, combinations.Verdict.LAUNCH)
        self.assertEqual(
            resolution.launch_variables,
            ("GEMINI_API_KEY", "OPENAI_COMPATIBLE_API_BASE", "OPENAI_COMPATIBLE_API_KEY", "TOOL_KEY"),
        )
        # The resolution keeps the sets of the `any_of`, in order.
        self.assertEqual(resolution.any_ofs, (BRAIN_ANY_OF,))

    def test_a_launcher_with_an_any_of_plans_a_launch_through_its_first_set_and_one_holding_it_in_part(self):
        # The bare launch and the plain join need the `any_of` of the brain.
        # The first planned launch holds the first set, the API's two
        # variables, so the brain comes up through the API once; the other
        # takes the key of the job's environment. Beside the launch without
        # every variable, one launch holds the API's first variable and the
        # key, without the API's second variable, and must be refused.
        answers = {
            ("fleet.json5", "", "", ""): reporting(resolved_plan("sim_mujoco:v1"), BRAIN_ANY_OF_NEED),
            ("fleet.json5", "", "openarm_v2", ""):
                reporting(resolved_plan("sim_mujoco:v1", "brain:v1"), BRAIN_ANY_OF_NEED),
            ("fleet.json5", "", "openarm_v2", "recorder=lerobot_recorder"):
                reporting(resolved_plan("sim_mujoco:v1", "brain:v1", "lerobot_recorder:v1"), BRAIN_ANY_OF_NEED),
        }
        every_name = ["GEMINI_API_KEY", "OPENAI_COMPATIBLE_API_BASE", "OPENAI_COMPATIBLE_API_KEY"]
        with planned_whole({"fleet": fleet_launcher()}, answers) as (_, plan, summary, _outputs):
            self.assertEqual(
                [(launch.label, launch.given, launch.launch_variables) for launch in plan.launches], [
                    ("fleet + join openarm_v2",
                     ["OPENAI_COMPATIBLE_API_BASE", "OPENAI_COMPATIBLE_API_KEY"], every_name),
                    ("fleet + join openarm_v2 (recorder=lerobot_recorder)", [], every_name),
                ])
            self.assertEqual(plan.refused, [
                combinations.RefusedLaunch(
                    "fleet without " + ", ".join(every_name), "fleet", "", False, [], every_name),
                combinations.RefusedLaunch(
                    "fleet with GEMINI_API_KEY, OPENAI_COMPATIBLE_API_BASE, without "
                    "OPENAI_COMPATIBLE_API_KEY",
                    "fleet", "", False, [], ["OPENAI_COMPATIBLE_API_KEY"],
                    ["GEMINI_API_KEY", "OPENAI_COMPATIBLE_API_BASE"], True),
            ])
            self.assertIn("### 🔑 Launches without their launch variables (2)", summary)
            self.assertIn(
                "- fleet with GEMINI_API_KEY, OPENAI_COMPATIBLE_API_BASE, without "
                "OPENAI_COMPATIBLE_API_KEY\n", summary)

    def test_an_any_of_of_sets_of_one_variable_plans_no_launch_holding_a_set_in_part(self):
        candidate = combinations.Candidate("sim", "sim.json5", "", "", "", False)
        resolution = combinations.resolution_of(candidate, reporting(
            resolved_plan("waldo:v1"),
            "launch variables: the launch needs one set of `A_KEY`, or of `B_KEY`, from the shell "
            "that launches: `brain_inst` takes the first complete set from the launch, and the "
            "launch starts it",
        ), {})
        self.assertEqual(resolution.any_ofs, ((("A_KEY",), ("B_KEY",)),))
        self.assertIsNone(combinations.RefusedLaunch.holding_a_set_in_part(candidate, resolution))
        self.assertEqual(combinations.first_sets(resolution), ["A_KEY"])

    def test_every_launch_of_a_launcher_with_launch_variables_joins_without_them(self):
        # The bare launch needs the key for the robots a scope can add, and
        # the plain join's own resolve needs it for the robot it adds; the
        # join with words needs none of its own, and runs without the
        # launcher's all the same.
        answers = {
            ("fleet.json5", "", "", ""): needing(resolved_plan("sim_mujoco:v1"), "GEMINI_API_KEY"),
            ("fleet.json5", "", "openarm_v2", ""):
                needing(resolved_plan("sim_mujoco:v1", "brain:v1"), "GEMINI_API_KEY"),
            ("fleet.json5", "", "openarm_v2", "recorder=lerobot_recorder"):
                resolved_plan("sim_mujoco:v1", "lerobot_recorder:v1"),
        }
        launchers = {"fleet": fleet_launcher(), "sim": simulation_launcher("mujoco")}
        with planned_whole(launchers, answers) as (_, plan, summary, outputs):
            self.assertEqual({launch.label: launch.launch_variables for launch in plan.launches}, {
                "fleet + join openarm_v2": ["GEMINI_API_KEY"],
                "fleet + join openarm_v2 (recorder=lerobot_recorder)": ["GEMINI_API_KEY"],
                "sim": [],
            })
            # The bare launch is not planned, its instances run in the
            # launches above, and it is the launch that runs without the key.
            self.assertEqual(plan.refused, [combinations.RefusedLaunch(
                "fleet without GEMINI_API_KEY", "fleet", "", False, [], ["GEMINI_API_KEY"])])
            self.assertIn("### 🔑 Launches without their launch variables (1)", summary)
            self.assertIn("- fleet without GEMINI_API_KEY\n", summary)
            self.assertEqual(outputs, "launches=true\nshards=[0]\n")

    def test_the_refused_launch_is_the_first_launch_that_needs_the_most_launch_variables(self):
        answers = {
            ("fleet.json5", "", "", ""): needing(resolved_plan("sim_mujoco:v1"), "GEMINI_API_KEY"),
            ("fleet.json5", "", "openarm_v2", ""): needing(
                resolved_plan("sim_mujoco:v1", "brain:v1"), "GEMINI_API_KEY", "OPENROUTER_API_KEY"),
        }
        with planned_whole({"fleet": fleet_launcher(at_launch=True)}, answers) as (_, plan, _summary, _outputs):
            # The plain join needs both too, and a join's launch runs with
            # the variables; the launch that names the copy is refused.
            self.assertEqual(
                [(refused.label, refused.launch_joins, refused.variables) for refused in plan.refused],
                [("fleet --join openarm_v2:bravo without GEMINI_API_KEY, OPENROUTER_API_KEY",
                  ["openarm_v2"], ["GEMINI_API_KEY", "OPENROUTER_API_KEY"])])
            self.assertEqual(
                combinations.launch_command(plan.refused[0]),
                ["peppy", "stack", "launch", "fleet", "--join", "openarm_v2:bravo",
                 "--no-prebuild", "--node-build-idle-timeout-secs", "900"])

    def test_a_launcher_whose_skipped_joins_alone_need_launch_variables_has_no_refused_launch(self):
        # The launch of the file starts no brain and needs no variable. Each
        # join starts a brain, which needs a set, beside a camera the runner
        # lacks, so each is skipped. No combination that the runner launches
        # needs a variable, so no launch runs without them: physical is such
        # a launcher. Its one launch carries the variables of the launcher,
        # and holds none of them itself.
        every_name = ["GEMINI_API_KEY", "OPENAI_COMPATIBLE_API_BASE", "OPENAI_COMPATIBLE_API_KEY"]
        answers = {
            ("fleet.json5", "", "", ""): resolved_plan("sim_mujoco:v1"),
            ("fleet.json5", "", "openarm_v2", ""):
                reporting(resolved_plan("sim_mujoco:v1", "brain:v1", "zed_camera:v1"), BRAIN_ANY_OF_NEED),
            ("fleet.json5", "", "openarm_v2", "recorder=lerobot_recorder"):
                reporting(resolved_plan("sim_mujoco:v1", "brain:v1", "zed_camera:v1", "lerobot_recorder:v1"),
                          BRAIN_ANY_OF_NEED),
        }
        with planned_whole({"fleet": fleet_launcher()}, answers) as (_, plan, summary, outputs):
            self.assertEqual(
                [(launch.label, launch.given, launch.launch_variables) for launch in plan.launches],
                [("fleet", [], every_name)])
            self.assertEqual(plan.refused, [])
            self.assertNotIn("Launches without their launch variables", summary)
            self.assertEqual(outputs, "launches=true\nshards=[0]\n")

    def test_a_launcher_whose_combinations_need_no_launch_variable_has_no_refused_launch(self):
        with planned_whole({"sim": simulation_launcher("mujoco")}) as (_, plan, summary, outputs):
            self.assertEqual(plan.refused, [])
            self.assertEqual([launch.launch_variables for launch in plan.launches], [[]])
            self.assertNotIn("Launches without their launch variables", summary)
            self.assertEqual(outputs, "launches=true\nshards=[0]\n")

    def test_a_launcher_with_no_planned_launch_has_no_refused_launch(self):
        launchers = {"sim": simulation_launcher("mujoco")}
        answers = {("sim.json5", "", "", ""): needing(resolved_plan("sim_mujoco:v1"), "GEMINI_API_KEY")}
        with planned_whole(launchers, answers, CHANGED, launchers, answers) as (_, plan, _summary, outputs):
            self.assertEqual(plan, combinations.Plan([], []))
            self.assertEqual(outputs, "launches=false\nshards=[]\n")


#: What `peppy stack launch` of a launcher whose brain takes GEMINI_API_KEY
#: prints on stdout when the launch environment does not hold the key.
LAUNCH_REFUSAL = (
    "[ERROR] Error: Launch failed (rejected): the launch needs `GEMINI_API_KEY`, and the launch "
    "environment does not hold it: `brain_inst` of option `openarm_sim` takes it from the launch, "
    "and stack.join through `framework_controls_inst` can add a copy of `openarm_sim`\n"
)


class FakePeppy:
    """Stands in for the `peppy` commands of a launch: every command exits 0
    unless `failing` holds its first words, `stack list --json` answers
    `copies`, copy name to the instances it minted, with every instance
    running and healthy but for `states`, instance id to the state peppy
    reports, and `unhealthy`, the running instances whose health probe
    failed, on the daemon's own node. A launch run without a variable adds
    the nodes `adds` names to the stack, then prints `refusal` and exits 4,
    or comes up like any launch where `refusal` is None. The commands are
    kept in order, `without` keeps the variables each one ran without, and
    `given` the variables each one was given a value for.
    Its clock reads the seconds the commands took, each `stack` command
    taking `seconds` of its verb."""

    def __init__(self, failing=(), copies=None, states=None, unhealthy=(), seconds=None,
                 refusal=LAUNCH_REFUSAL, adds=()):
        self.failing = [list(words) for words in failing]
        self.copies = {combinations.COPY_NAME: JOINED_INSTANCES} if copies is None else copies
        self.states = states or {}
        self.unhealthy = set(unhealthy)
        self.seconds = seconds or {}
        self.refusal = refusal
        self.adds = list(adds)
        self.added = []
        self.now = 0.0
        self.commands = []
        self.without = []
        self.given = []

    def clock(self):
        return self.now

    def __call__(self, argv, capture=False, without=(), given=()):
        self.commands.append(argv)
        self.without.append(tuple(without))
        self.given.append(tuple(given))
        self.now += self.seconds.get(argv[2], 0.0)
        if argv[:3] == ["peppy", "stack", "launch"] and without:
            self.added += self.adds
            if self.refusal is not None:
                return completed(self.refusal if capture else "", returncode=4)
        failed = any(argv[: len(words)] == words for words in self.failing)
        instances = [
            {
                "instance_id": instance_id,
                "state": self.states.get(instance_id, "running"),
                "healthy": instance_id not in self.unhealthy,
            }
            for instance_ids in self.copies.values()
            for instance_id in instance_ids
            if self.states.get(instance_id) != "missing"
        ]
        listing = json.dumps({"core_nodes": [{
            "copies": [
                {"name": name, "instance_ids": instance_ids} for name, instance_ids in self.copies.items()
            ],
            "stack": {"nodes": [
                {"name": "ci-launchers", "tag": "dev", "instances": instances},
                *({"name": node, "tag": "v1", "instances": []} for node in self.added),
            ]},
        }]})
        return completed(listing if capture else "", returncode=1 if failed else 0)


def a_launch(launcher="fleet", words="", join_option="", join_words="", local=False, launch_joins=(),
             launch_stands=(), join_stands=(), launch_variables=(), given=()):
    label = combinations.combination_label(launcher, words, join_option, join_words, local, launch_joins)
    join_name = combinations.COPY_NAME if join_option else ""
    return combinations.Launch(
        label, launcher, words, join_option, join_name, join_words, local,
        JOINED_INSTANCES if join_option or launch_joins else [], list(launch_joins),
        list(launch_stands), list(join_stands), list(launch_variables), list(given),
    )


def a_refused_launch(launcher="simulation_mcp", words="", launch_joins=(), variables=("GEMINI_API_KEY",),
                     given=()):
    label = combinations.combination_label(launcher, words, "", "", False, launch_joins)
    with_given = f" with {', '.join(given)}," if given else ""
    return combinations.RefusedLaunch(
        f"{label}{with_given} without {', '.join(variables)}", launcher, words, False, list(launch_joins),
        list(variables), list(given), bool(given),
    )


def timed_launches(launches, peppy):
    """The launches run on `peppy`, timed by its clock: their outcomes, the
    job's log and the stand times."""
    stand_times = combinations.StandTimes(peppy.clock)
    with contextlib.redirect_stdout(io.StringIO()) as log:
        outcomes = combinations.launch_all(launches, peppy, stand_times)
    return outcomes, log.getvalue(), stand_times.times


def launched(launches, peppy):
    outcomes, log, _ = timed_launches(launches, peppy)
    return outcomes, log


IDLE = ["--node-build-idle-timeout-secs", "900"]
# What ends a launch: it builds the nodes it runs alone, under the idle budget.
LAUNCH_END = ["--no-prebuild", *IDLE]

WALDO_OPENARM = combinations.Stand("waldo", "openarm_v2")
MUJOCO_OPENARM = combinations.Stand("sim_mujoco", "openarm_v2")
MUJOCO_SO101 = combinations.Stand("sim_mujoco", "so101")


class LaunchTests(unittest.TestCase):
    def test_a_launch_comes_up_is_listed_and_is_reset(self):
        peppy = FakePeppy()
        outcomes, log = launched([a_launch(words="simulation=mujoco", local=True)], peppy)
        self.assertEqual(peppy.commands, [
            ["peppy", "stack", "launch", "fleet", "--with", "simulation=mujoco", "--local", *LAUNCH_END],
            ["peppy", "stack", "list"],
            ["peppy", "stack", "reset"],
        ])
        self.assertEqual([outcome.status for outcome in outcomes], [combinations.Status.PASSED])
        self.assertIn("::group::fleet (simulation=mujoco) [--local]\n", log)
        self.assertIn("::endgroup::\n", log)

    def test_a_copy_named_at_launch_is_held_to_its_preview(self):
        peppy = FakePeppy()
        outcomes, _ = launched([a_launch(launch_joins=("openarm_v2",))], peppy)
        self.assertEqual(peppy.commands, [
            ["peppy", "stack", "launch", "fleet", "--join", "openarm_v2:bravo", *LAUNCH_END],
            ["peppy", "stack", "list", "--json"],
            ["peppy", "stack", "list"],
            ["peppy", "stack", "reset"],
        ])
        self.assertEqual([outcome.status for outcome in outcomes], [combinations.Status.PASSED])
        outcomes, _ = launched([a_launch(launch_joins=("openarm_v2",))], FakePeppy(copies={"bravo": ["bravo_x"]}))
        self.assertEqual([outcome.status for outcome in outcomes], [combinations.Status.FAILED])
        self.assertIn("bravo", outcomes[0].detail)

    def test_a_flat_launcher_launches_by_name_alone(self):
        peppy = FakePeppy()
        launched([a_launch("rust_robot")], peppy)
        self.assertEqual(peppy.commands[0], ["peppy", "stack", "launch", "rust_robot", *LAUNCH_END])

    def test_a_join_comes_up_beside_the_files_copies_and_is_held_to_its_preview(self):
        peppy = FakePeppy()
        outcomes, _ = launched([a_launch(join_option="openarm_v2", join_words="recorder=lerobot_recorder")], peppy)
        self.assertEqual(peppy.commands, [
            ["peppy", "stack", "launch", "fleet", *LAUNCH_END],
            ["peppy", "stack", "join", "openarm_v2:bravo", "--with", "recorder=lerobot_recorder", *IDLE],
            ["peppy", "stack", "list", "--json"],
            ["peppy", "stack", "list"],
            ["peppy", "stack", "remove", "bravo"],
            ["peppy", "stack", "list"],
            ["peppy", "stack", "reset"],
        ])
        self.assertEqual([outcome.status for outcome in outcomes], [combinations.Status.PASSED])

    def test_a_joined_copy_running_other_instances_than_its_preview_fails_the_launch(self):
        # A plain join that comes up under the fragment's default commander,
        # where the preview gave it the launcher entry's.
        peppy = FakePeppy(copies={"alpha": ["alpha_backbone_inst"], "bravo": ["bravo_backbone_inst"]})
        outcomes, log = launched([a_launch(join_option="openarm_v2")], peppy)
        self.assertEqual([outcome.status for outcome in outcomes], [combinations.Status.FAILED])
        self.assertEqual(
            outcomes[0].detail,
            "copy `bravo` runs bravo_backbone_inst; `peppy stack resolve` previewed "
            "bravo_backbone_inst, bravo_commander_inst",
        )
        # The launch stops at the mismatch and the stack is still reset.
        self.assertEqual(peppy.commands[-2:], [
            ["peppy", "stack", "list", "--json"],
            ["peppy", "stack", "reset"],
        ])
        self.assertIn("::error title=fleet + join openarm_v2::copy `bravo` runs", log)

    def test_a_joined_copy_the_stack_does_not_list_fails_the_launch(self):
        outcomes, _ = launched([a_launch(join_option="openarm_v2")], FakePeppy(copies={}))
        self.assertIn("copy `bravo` runs no instance", outcomes[0].detail)

    def test_a_joined_copy_with_an_instance_not_running_fails_the_launch(self):
        """The engine took the robot out during the join: its initializer
        finished while the join completed."""
        for states, unhealthy, detail in [
            ({"bravo_backbone_inst": "finished"}, (), "bravo_backbone_inst is finished"),
            ({"bravo_commander_inst": "failed"}, (), "bravo_commander_inst is failed"),
            ({}, ("bravo_backbone_inst",), "bravo_backbone_inst is unhealthy"),
            ({"bravo_commander_inst": "missing"}, (), "bravo_commander_inst is missing"),
            (
                {"bravo_backbone_inst": "finished", "bravo_commander_inst": "starting"},
                (),
                "bravo_backbone_inst is finished, bravo_commander_inst is starting",
            ),
        ]:
            with self.subTest(detail=detail):
                peppy = FakePeppy(states=states, unhealthy=unhealthy)
                outcomes, log = launched([a_launch(join_option="openarm_v2")], peppy)
                self.assertEqual([outcome.status for outcome in outcomes], [combinations.Status.FAILED])
                self.assertEqual(
                    outcomes[0].detail, f"copy `bravo` is not running whole after its join: {detail}"
                )
                self.assertEqual(peppy.commands[-2:], [
                    ["peppy", "stack", "list", "--json"],
                    ["peppy", "stack", "reset"],
                ])
                self.assertIn("::error title=fleet + join openarm_v2::copy `bravo` is not running whole", log)

    def test_a_joined_copy_running_whole_passes(self):
        peppy = FakePeppy(states={"alpha_backbone_inst": "finished"}, copies={
            "alpha": ["alpha_backbone_inst"], combinations.COPY_NAME: JOINED_INSTANCES,
        })
        outcomes, _ = launched([a_launch(join_option="openarm_v2")], peppy)
        self.assertEqual([outcome.status for outcome in outcomes], [combinations.Status.PASSED])

    def test_a_join_without_words_passes_none(self):
        peppy = FakePeppy()
        launched([a_launch(join_option="openarm_v2")], peppy)
        self.assertIn(["peppy", "stack", "join", "openarm_v2:bravo", *IDLE], peppy.commands)

    def test_a_join_runs_without_the_launch_variables_of_its_launcher(self):
        # The instances the join starts take them from the values the daemon
        # kept from the launch, which runs with them.
        peppy = FakePeppy()
        outcomes, _ = launched([a_launch(join_option="openarm_v2", launch_variables=["GEMINI_API_KEY"])], peppy)
        self.assertEqual([outcome.status for outcome in outcomes], [combinations.Status.PASSED])
        self.assertEqual(
            [(argv[2], without) for argv, without in zip(peppy.commands, peppy.without) if without],
            [("join", ("GEMINI_API_KEY",))])

    def test_a_launch_without_its_launch_variables_is_refused_before_any_build(self):
        peppy = FakePeppy()
        outcomes, log = launched([a_refused_launch(launch_joins=("openarm_sim",))], peppy)
        self.assertEqual(list(zip(peppy.commands, peppy.without)), [
            (["peppy", "stack", "list", "--json"], ()),
            (["peppy", "stack", "launch", "simulation_mcp", "--join", "openarm_sim:bravo", *LAUNCH_END],
             ("GEMINI_API_KEY",)),
            (["peppy", "stack", "list", "--json"], ()),
            (["peppy", "stack", "reset"], ()),
        ])
        self.assertEqual(outcomes, [combinations.Outcome(
            "simulation_mcp --join openarm_sim:bravo without GEMINI_API_KEY", combinations.Status.REFUSED)])
        # The job's log holds what peppy said.
        self.assertIn(LAUNCH_REFUSAL, log)

    def test_a_launch_through_the_first_set_holds_it_and_its_join_takes_the_kept_values(self):
        peppy = FakePeppy()
        api = ["OPENAI_COMPATIBLE_API_BASE", "OPENAI_COMPATIBLE_API_KEY"]
        every_name = ["GEMINI_API_KEY", *api]
        outcomes, log = launched(
            [a_launch(join_option="openarm_v2", launch_variables=every_name, given=api)], peppy)
        self.assertEqual([outcome.status for outcome in outcomes], [combinations.Status.PASSED])
        self.assertEqual(
            [(argv[2], without, given) for argv, without, given in zip(peppy.commands, peppy.without, peppy.given)
             if without or given],
            [("launch", (), tuple(api)), ("join", tuple(every_name), ())])

    def test_run_peppy_gives_the_given_value_and_takes_out_the_variables_it_runs_without(self):
        seen = {}

        def run(argv, text, stdout, env):
            seen.update(env)
            return completed()

        with patch.object(combinations.subprocess, "run", run), \
                patch.dict(combinations.os.environ, {"GEMINI_API_KEY": "job-value", "KEPT": "kept"}), \
                contextlib.redirect_stdout(io.StringIO()) as log:
            combinations.run_peppy(
                ["peppy", "stack", "launch", "fleet"], without=("GEMINI_API_KEY",),
                given=("OPENAI_COMPATIBLE_API_BASE",))
        self.assertNotIn("GEMINI_API_KEY", seen)
        self.assertEqual(seen["OPENAI_COMPATIBLE_API_BASE"], combinations.GIVEN_VALUE)
        self.assertEqual(seen["KEPT"], "kept")
        self.assertIn(
            "$ peppy stack launch fleet  # with OPENAI_COMPATIBLE_API_BASE; without GEMINI_API_KEY",
            log.getvalue())

    def test_a_launch_holding_a_set_in_part_is_refused_saying_so(self):
        refusal = (
            "[ERROR] Error: Launch failed (rejected): the launch needs one set of "
            "`OPENAI_COMPATIBLE_API_BASE` and `OPENAI_COMPATIBLE_API_KEY`, or of `GEMINI_API_KEY`, and "
            "the launch environment holds the set of `OPENAI_COMPATIBLE_API_BASE` and "
            "`OPENAI_COMPATIBLE_API_KEY` in part, as it does not hold `OPENAI_COMPATIBLE_API_KEY`\n"
        )
        in_part = a_refused_launch(
            variables=("OPENAI_COMPATIBLE_API_KEY",),
            given=("GEMINI_API_KEY", "OPENAI_COMPATIBLE_API_BASE"),
        )
        peppy = FakePeppy(refusal=refusal)
        outcomes, _ = launched([in_part], peppy)
        self.assertEqual([outcome.status for outcome in outcomes], [combinations.Status.REFUSED])
        self.assertIn(
            (("OPENAI_COMPATIBLE_API_KEY",), ("GEMINI_API_KEY", "OPENAI_COMPATIBLE_API_BASE")),
            list(zip(peppy.without, peppy.given)))

        # A refusal for another reason, one that names the variable and no
        # set held in part, fails the launch.
        outcomes, _ = launched([in_part], FakePeppy(refusal=(
            "[ERROR] Error: Launch failed (rejected): the launch needs one set of "
            "`OPENAI_COMPATIBLE_API_BASE` and `OPENAI_COMPATIBLE_API_KEY`, or of `GEMINI_API_KEY`, and "
            "the launch environment holds no set complete\n")))
        self.assertEqual([outcome.status for outcome in outcomes], [combinations.Status.FAILED])
        self.assertEqual(
            outcomes[0].detail,
            f"`peppy stack launch simulation_mcp {' '.join(LAUNCH_END)}` with GEMINI_API_KEY, "
            "OPENAI_COMPATIBLE_API_BASE was refused, and its message does not say that a set is "
            "held in part")

    def test_a_launch_that_comes_up_without_its_launch_variables_fails(self):
        peppy = FakePeppy(refusal=None)
        outcomes, _ = launched([a_refused_launch()], peppy)
        self.assertEqual([outcome.status for outcome in outcomes], [combinations.Status.FAILED])
        self.assertEqual(
            outcomes[0].detail,
            f"`peppy stack launch simulation_mcp {' '.join(LAUNCH_END)}` without GEMINI_API_KEY exited 0; "
            "a launch without the launch variables it needs is refused before it builds anything")
        self.assertEqual(peppy.commands[-1], ["peppy", "stack", "reset"])

    def test_a_refusal_that_does_not_name_each_launch_variable_fails(self):
        outcomes, _ = launched([a_refused_launch(variables=("GEMINI_API_KEY", "OPENROUTER_API_KEY"))], FakePeppy())
        self.assertEqual([outcome.status for outcome in outcomes], [combinations.Status.FAILED])
        self.assertEqual(
            outcomes[0].detail,
            f"`peppy stack launch simulation_mcp {' '.join(LAUNCH_END)}` was refused, and its message does "
            "not name `OPENROUTER_API_KEY`")

    def test_a_refusal_after_the_launch_added_a_node_fails(self):
        outcomes, _ = launched([a_refused_launch()], FakePeppy(adds=["waldo"]))
        self.assertEqual([outcome.status for outcome in outcomes], [combinations.Status.FAILED])
        self.assertIn("was refused after it changed the nodes of the stack, from ci-launchers:dev to "
                      "ci-launchers:dev, waldo:v1", outcomes[0].detail)

    def test_a_failed_launch_is_named_reset_and_followed_by_the_next(self):
        peppy = FakePeppy(failing=[["peppy", "stack", "launch", "fleet"]])
        outcomes, log = launched([a_launch("fleet"), a_launch("rust_robot")], peppy)
        self.assertEqual(peppy.commands, [
            ["peppy", "stack", "launch", "fleet", *LAUNCH_END],
            ["peppy", "stack", "reset"],
            ["peppy", "stack", "launch", "rust_robot", *LAUNCH_END],
            ["peppy", "stack", "list"],
            ["peppy", "stack", "reset"],
        ])
        self.assertEqual([outcome.status for outcome in outcomes],
                         [combinations.Status.FAILED, combinations.Status.PASSED])
        self.assertIn("`peppy stack launch fleet", outcomes[0].detail)
        self.assertIn("::error title=fleet::`peppy stack launch fleet", log)

    def test_a_failed_join_stops_that_launch_at_the_join(self):
        peppy = FakePeppy(failing=[["peppy", "stack", "join"]])
        outcomes, _ = launched([a_launch(join_option="openarm_v2")], peppy)
        self.assertEqual(peppy.commands[-2:], [
            ["peppy", "stack", "join", "openarm_v2:bravo", *IDLE],
            ["peppy", "stack", "reset"],
        ])
        self.assertIn("`peppy stack join openarm_v2", outcomes[0].detail)

    def test_a_stack_that_does_not_reset_ends_the_run_and_names_what_never_launched(self):
        peppy = FakePeppy(failing=[["peppy", "stack", "reset"]])
        outcomes, _ = launched([a_launch("fleet"), a_launch("rust_robot"), a_launch("python_robot")], peppy)
        self.assertEqual(peppy.commands[-1], ["peppy", "stack", "reset"])
        self.assertNotIn(["peppy", "stack", "launch", "rust_robot", *LAUNCH_END], peppy.commands)
        self.assertEqual([outcome.status for outcome in outcomes], [
            combinations.Status.FAILED, combinations.Status.NOT_LAUNCHED, combinations.Status.NOT_LAUNCHED,
        ])
        self.assertIn("`peppy stack reset` exited 1", outcomes[0].detail)
        self.assertEqual(outcomes[1].detail, "the stack did not reset after fleet")

    def test_a_failed_launch_and_a_failed_reset_are_both_named(self):
        peppy = FakePeppy(failing=[["peppy", "stack", "launch"], ["peppy", "stack", "reset"]])
        outcomes, _ = launched([a_launch("fleet")], peppy)
        self.assertIn("`peppy stack launch fleet", outcomes[0].detail)
        self.assertIn("then `peppy stack reset` exited 1", outcomes[0].detail)

    def test_each_command_that_stands_a_robot_is_timed_cold_then_warm(self):
        peppy = FakePeppy(seconds={"launch": 100.0, "join": 40.0})
        launches = [
            a_launch(launch_joins=("openarm_v2",), launch_stands=[WALDO_OPENARM]),
            a_launch(words="simulation=waldo", join_option="openarm_v2", join_stands=[WALDO_OPENARM]),
            a_launch(words="simulation=mujoco", join_option="so101",
                     launch_stands=[MUJOCO_OPENARM], join_stands=[MUJOCO_SO101]),
            a_launch("rust_robot"),
        ]
        outcomes, log, times = timed_launches(launches, peppy)
        self.assertEqual({outcome.status for outcome in outcomes}, {combinations.Status.PASSED})
        # A command that stands no robot is not timed, and a model is cold
        # in each engine until a command tries to stand it there.
        self.assertEqual(times, [
            combinations.StandTime(launches[0].label, "launch", (WALDO_OPENARM,), True, 100.0),
            combinations.StandTime(launches[1].label, "join", (WALDO_OPENARM,), False, 40.0),
            combinations.StandTime(launches[2].label, "launch", (MUJOCO_OPENARM,), True, 100.0),
            combinations.StandTime(launches[2].label, "join", (MUJOCO_SO101,), True, 40.0),
        ])
        self.assertIn("stood openarm_v2 in waldo (cold) in 100.0 s\n", log)
        self.assertIn("stood openarm_v2 in waldo (warm) in 40.0 s\n", log)

    def test_a_failed_command_records_no_time_and_its_model_stands_warm_after_it(self):
        # The engine may have fetched the model's files before the command
        # failed, so the next stand of the model is warm.
        peppy = FakePeppy(failing=[["peppy", "stack", "launch", "fleet"]], seconds={"launch": 100.0})
        launches = [a_launch(launch_stands=[WALDO_OPENARM]),
                    a_launch("simulation_mcp", launch_stands=[WALDO_OPENARM])]
        outcomes, _, times = timed_launches(launches, peppy)
        self.assertEqual([outcome.status for outcome in outcomes],
                         [combinations.Status.FAILED, combinations.Status.PASSED])
        self.assertEqual(times, [
            combinations.StandTime(launches[1].label, "launch", (WALDO_OPENARM,), False, 100.0)])

    def test_the_summary_reads_each_stand_time_against_the_budget_and_fails_nothing(self):
        peppy = FakePeppy(seconds={"launch": 200.0, "join": 87.3})
        launches = [a_launch(launch_joins=("openarm_v2",), launch_stands=[WALDO_OPENARM]),
                    a_launch(join_option="openarm_v2", join_stands=[WALDO_OPENARM])]
        code, summary = self.run_command(peppy, launches)
        # A stand time over the budget is a report: the launches passed.
        self.assertEqual(code, 0)
        self.assertIn("### ⏱️ Stand times (2)", summary)
        self.assertIn("| combination | command | engine | robots | stand | wall time | "
                      "of the 174.5 s stand budget |", summary)
        self.assertIn("| fleet --join openarm_v2:bravo | `stack launch` | waldo | openarm_v2 | cold | "
                      "200.0 s | 115% |", summary)
        self.assertIn("| fleet + join openarm_v2 | `stack join` | waldo | openarm_v2 | warm | "
                      "87.3 s | 50% |", summary)
        self.assertIn("A stand is cold when it is the first stand of its model in its engine", summary)

    def run_command(self, peppy, launches, refused=()):
        with tempfile.TemporaryDirectory() as directory:
            plan, summary = Path(directory) / "plan.json", Path(directory) / "summary.md"
            combinations.write_plan(combinations.Plan(list(refused), launches), plan)
            with patch.object(combinations, "run_peppy", peppy), \
                    patch.dict(combinations.os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}), \
                    contextlib.redirect_stdout(io.StringIO()):
                try:
                    combinations.command_launch(plan, 0, 1, peppy.clock)
                    code = 0
                except SystemExit as exit:
                    code = exit.code
            return code, summary.read_text()

    def test_the_job_passes_when_every_launch_comes_up(self):
        code, summary = self.run_command(FakePeppy(), [a_launch("fleet"), a_launch("rust_robot")])
        self.assertEqual(code, 0)
        self.assertIn("2 of 2 launches went as planned.", summary)
        self.assertIn("| rust_robot | ✅ launched |", summary)
        # No launch stood a robot, so no stand time is reported.
        self.assertNotIn("Stand times", summary)

    def test_the_job_fails_when_any_launch_does_not(self):
        peppy = FakePeppy(failing=[["peppy", "stack", "launch", "fleet"]])
        code, summary = self.run_command(peppy, [a_launch("fleet"), a_launch("rust_robot")])
        self.assertEqual(code, 1)
        self.assertIn("1 of 2 launches went as planned.", summary)
        self.assertIn("| fleet | ❌ failed `peppy stack launch fleet", summary)

    def test_the_refused_launches_run_first_and_count_in_the_summary(self):
        peppy = FakePeppy()
        code, summary = self.run_command(peppy, [a_launch("fleet")], refused=[a_refused_launch()])
        self.assertEqual(code, 0)
        self.assertEqual(
            [argv[3] for argv in peppy.commands if argv[2] == "launch"], ["simulation_mcp", "fleet"])
        self.assertIn("2 of 2 launches went as planned.", summary)
        self.assertIn("| simulation_mcp without GEMINI_API_KEY | ✅ refused before any build |", summary)

    def test_a_command_run_without_variables_does_not_see_them(self):
        environment = {"GEMINI_API_KEY": "placeholder", "PATH": "/bin"}
        with patch.object(combinations.subprocess, "run", return_value=completed("{}")) as run, \
                patch.dict(combinations.os.environ, environment), \
                contextlib.redirect_stdout(io.StringIO()) as log:
            combinations.run_peppy(["peppy", "stack", "join", "openarm_sim:bravo"], without=("GEMINI_API_KEY",))
            self.assertNotIn("GEMINI_API_KEY", run.call_args.kwargs["env"])
            self.assertEqual(run.call_args.kwargs["env"]["PATH"], "/bin")
            self.assertNotIn("RUST_LOG", run.call_args.kwargs["env"])
            combinations.run_peppy(["peppy", "stack", "launch", "simulation_mcp"], True, ("GEMINI_API_KEY",))
            self.assertNotIn("GEMINI_API_KEY", run.call_args.kwargs["env"])
            self.assertEqual(run.call_args.kwargs["env"]["RUST_LOG"], "error")
        self.assertIn("$ peppy stack join openarm_sim:bravo  # without GEMINI_API_KEY\n", log.getvalue())

    def test_a_captured_command_holds_peppys_logging_to_errors(self):
        with patch.object(combinations.subprocess, "run", return_value=completed("{}")) as run, \
                contextlib.redirect_stdout(io.StringIO()):
            combinations.run_peppy(["peppy", "stack", "list", "--json"], capture=True)
            self.assertEqual(run.call_args.kwargs["env"]["RUST_LOG"], "error")
            self.assertEqual(run.call_args.kwargs["stdout"], combinations.subprocess.PIPE)
            combinations.run_peppy(["peppy", "stack", "list"])
            self.assertIsNone(run.call_args.kwargs["env"])
            self.assertIsNone(run.call_args.kwargs["stdout"])

    def test_a_label_can_only_ever_be_text_in_a_workflow_command(self):
        with contextlib.redirect_stdout(io.StringIO()) as log:
            combinations.workflow_command("error", "100%\n::group::x", title="a,b:c\n")
        self.assertEqual(log.getvalue(), "::error title=a%2Cb%3Ac%0A::100%25%0A::group::x\n")

    def test_the_plan_reaches_the_launch_job_whole(self):
        plan = combinations.Plan(
            [a_refused_launch(launch_joins=("openarm_sim",))],
            [a_launch(words="simulation=mujoco", join_option="openarm_v2", local=True,
                      launch_stands=[MUJOCO_OPENARM], join_stands=[MUJOCO_SO101],
                      launch_variables=["GEMINI_API_KEY"])],
        )
        with tempfile.TemporaryDirectory() as directory:
            combinations.write_plan(plan, Path(directory) / "plan.json")
            self.assertEqual(combinations.read_plan(Path(directory) / "plan.json"), plan)

    def test_the_job_launches_its_shard_alone(self):
        # Two groups of equal estimates: fleet goes to shard 0 by its key,
        # rust_robot to shard 1.
        peppy = FakePeppy()
        launches = [a_launch("fleet"), a_launch("rust_robot")]
        with tempfile.TemporaryDirectory() as directory:
            plan, summary = Path(directory) / "plan.json", Path(directory) / "summary.md"
            combinations.write_plan(combinations.Plan([], launches), plan)
            with patch.object(combinations, "run_peppy", peppy), \
                    patch.dict(combinations.os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}), \
                    contextlib.redirect_stdout(io.StringIO()):
                combinations.command_launch(plan, 1, 2, peppy.clock)
            self.assertIn("Shard 1 of the 2 shards: 1 of 1 launches went as planned.", summary.read_text())
        self.assertEqual([argv[3] for argv in peppy.commands if argv[2] == "launch"], ["rust_robot"])

    def test_a_shard_that_is_not_one_of_the_plan_stops_the_job(self):
        for shard, shards in ((2, 2), (-1, 2), (0, 0)):
            with self.subTest(shard=shard, shards=shards), tempfile.TemporaryDirectory() as directory:
                plan = Path(directory) / "plan.json"
                combinations.write_plan(combinations.Plan([], [a_launch("fleet")]), plan)
                with self.assertRaises(SystemExit) as stopped:
                    combinations.command_launch(plan, shard, shards)
                self.assertIn("is not one of the", str(stopped.exception))


def a_group(launcher, engine, count):
    """`count` launches of `launcher` under the simulation `engine`, or with
    no simulation word where `engine` is empty."""
    return [
        a_launch(launcher, ",".join(word for word in (f"simulation={engine}" if engine else "", f"robot=r{index}") if word))
        for index in range(count)
    ]


def entries(plan):
    return plan.refused + plan.launches


class ShardTests(unittest.TestCase):
    def test_a_launch_is_grouped_by_its_launcher_and_simulation_engine(self):
        self.assertEqual(combinations.shard_group(a_launch("fleet", "simulation=waldo,stack_commander=xr")),
                         ("fleet", "waldo"))
        self.assertEqual(combinations.shard_group(a_launch("fleet", "stack_commander=xr,simulation=mujoco")),
                         ("fleet", "mujoco"))
        # A copy's own axis named like the engine's is not the engine.
        self.assertEqual(combinations.shard_group(a_launch("fleet", "alpha.simulation=waldo")), ("fleet", ""))
        self.assertEqual(combinations.shard_group(a_launch("rust_robot")), ("rust_robot", ""))
        self.assertEqual(combinations.shard_group(a_refused_launch(words="simulation=waldo")),
                         ("simulation_mcp", "waldo"))

    def test_an_empty_plan_has_no_shard(self):
        empty = combinations.Plan([], [])
        self.assertEqual(combinations.shard_count(empty), 0)
        self.assertEqual(combinations.split_plan(empty, 0), [])
        self.assertEqual(combinations.split_plan(empty, 2), [empty, empty])

    def test_the_count_keeps_each_shard_near_the_target(self):
        # 6 + 0.5 * 4 = 8 minutes for each group.
        def plan_of(groups):
            return combinations.Plan([], [launch for index in range(groups) for launch in a_group(f"l{index}", "", 4)])

        self.assertEqual(combinations.shard_count(plan_of(1)), 1)
        # 3 groups, 24 minutes: one shard holds them.
        self.assertEqual(combinations.shard_count(plan_of(3)), 1)
        # 4 groups, 32 minutes: two shards.
        self.assertEqual(combinations.shard_count(plan_of(4)), 2)
        self.assertEqual(combinations.shard_count(plan_of(40)), combinations.MAX_SHARDS)
        # One group of 100 launches, 56 minutes, stays one shard.
        self.assertEqual(combinations.shard_count(combinations.Plan([], a_group("big", "waldo", 100))), 1)

    def test_each_launch_is_in_exactly_one_shard_and_each_group_whole(self):
        plan = combinations.Plan(
            [a_refused_launch(words="simulation=waldo"), a_refused_launch("fleet", words="simulation=mujoco")],
            a_group("fleet", "mujoco", 30) + a_group("fleet", "waldo", 29) + a_group("simulation_mcp", "waldo", 28)
            + a_group("botshare", "waldo", 12) + a_group("rust_robot", "", 1) + a_group("physical", "", 1),
        )
        for count in range(1, 8):
            with self.subTest(count=count):
                shards = combinations.split_plan(plan, count)
                self.assertEqual(len(shards), count)
                self.assertEqual(
                    sorted(entry.label for shard in shards for entry in entries(shard)),
                    sorted(entry.label for entry in entries(plan)),
                )
                for group in {combinations.shard_group(entry) for entry in entries(plan)}:
                    holding = [index for index, shard in enumerate(shards)
                               if any(combinations.shard_group(entry) == group for entry in entries(shard))]
                    self.assertEqual(len(holding), 1, group)

    def test_a_shard_keeps_the_order_of_the_plan_refused_launches_first(self):
        refused = a_refused_launch(words="simulation=waldo")
        launches = a_group("simulation_mcp", "waldo", 3)
        [shard] = combinations.split_plan(combinations.Plan([refused], launches), 1)
        self.assertEqual(shard, combinations.Plan([refused], launches))

    def test_the_largest_group_goes_first_to_the_least_loaded_shard(self):
        # Estimates: a 26, b 21, c 16, d 11, e 11.
        plan = combinations.Plan([], a_group("e", "", 10) + a_group("d", "", 10) + a_group("c", "", 20)
                                 + a_group("b", "", 30) + a_group("a", "", 40))
        shards = combinations.split_plan(plan, 2)
        self.assertEqual(
            [sorted({entry.launcher for entry in entries(shard)}) for shard in shards],
            # a (26) to shard 0, b (21) to 1, c (16) to 1 (21 < 26), d (11) to 0
            # (26 < 37), e (11) to 0 (37 = 37, the lower index).
            [["a", "d", "e"], ["b", "c"]],
        )

    def test_the_same_plan_always_gives_the_same_split(self):
        plan = combinations.Plan([], a_group("x", "", 4) + a_group("y", "", 4) + a_group("z", "", 4))
        first = combinations.split_plan(plan, 2)
        self.assertEqual(combinations.split_plan(plan, 2), first)
        # Groups of equal estimates go by their key, and shards of equal
        # estimates by their index: x to shard 0, y to 1, z to 0.
        self.assertEqual([sorted({entry.launcher for entry in entries(shard)}) for shard in first],
                         [["x", "z"], ["y"]])

    def test_the_summary_names_the_groups_and_the_estimate_of_each_shard(self):
        plan = combinations.Plan([], a_group("fleet", "waldo", 2) + a_group("rust_robot", "", 1))
        summary = combinations.shards_summary(combinations.split_plan(plan, 2))
        self.assertIn("### Launch shards (2)", summary)
        self.assertIn("| 0 | 2 | fleet (waldo) | 7 min |", summary)
        self.assertIn("| 1 | 1 | rust_robot | 6.5 min |", summary)

    def test_the_plan_step_outputs_one_shard_for_each_matrix_job(self):
        launchers = {"sim": simulation_launcher("mujoco", "waldo")}
        answers = {
            ("sim.json5", "simulation=mujoco", "", ""): resolved_plan("sim_mujoco:v1"),
            ("sim.json5", "simulation=waldo", "", ""): resolved_plan("waldo:v1"),
        }
        with planned_whole(launchers, answers) as (_, plan, summary, outputs):
            count = combinations.shard_count(plan)
            self.assertEqual(outputs, f"launches=true\nshards={json.dumps(list(range(count)))}\n")
            self.assertIn(f"### Launch shards ({count})", summary)


if __name__ == "__main__":
    unittest.main()
