# OpenArm launchers and fragments

An OpenArm is one fragment: [fragments/openarm.json5](fragments/openarm.json5)
drives the physical robot over CAN and
[fragments/openarm_sim.json5](fragments/openarm_sim.json5) joins a
simulation that stands its limbs. Each deploys the robot's backbone and
`transform_server` (`transforms_inst`), which keeps the robot's tree of
frames, the fixed joints' transforms the initializer publishes and the
measured joints' transforms the backbone publishes, and answers lookups in
it for the nodes that hold no tree, and declares the robot's own axes: its
model, `openarm_v1` or `openarm_v2`, which a copy of the physical robot
names and a simulated copy stands as `openarm_v2` unless its `with` or
`--with openarm_v1` says otherwise, the robot commander, the recorder, the
camera rig, the brain and the motion planner. The backbone holds the tree
too, from the initializer's transforms on its `other_transforms` link and
the transforms it publishes, and places each command's pose by it. `model`
is an option written in place: each deploys the initializer,
`robot_initializer`, which every robot runs, naming its model; the
physical file deploys the four CAN drivers on a v2's interfaces and sets a
v1's interfaces on them, and the simulated one joins the initializer to the
simulation. A fragment writes
only the instances it deploys, so the robot's connections to the stack, its
commander's sockets and tuning, the headset's slots, its recorder's rig and
dataset and its listing on the MCP endpoint, are written in each launcher
under the option that selects the robot.
The backbone names its downstream links after the limbs, `left_arm`,
`right_arm`, `left_gripper` and `right_gripper`: on hardware each pairs
with its driver, in a simulation with the simulation's `arms` or `grippers`
slot. The repository's launchers compose the fragments:
[physical.json5](../physical.json5) is the physical robots, each joined by
name and placed on its machine, with the workflow director and the
workflows' MCP endpoint deployed,
[openarm_simulation.json5](openarm_simulation.json5) runs one simulation
and simulated robots as copies, `alpha` listed, another named at launch
with `--join OPTION:NAME` or joined later,
[../so101_simulation.json5](../so101_simulation.json5) is the
same launcher with the simulated SO-101 first and the simulated OpenArm as
an option, and [../mcp/simulation_mcp.json5](../mcp/simulation_mcp.json5) is
`openarm_simulation` with every robot driven over MCP and from the stack's
headset and no robot listed, each one named at launch with `--join
OPTION:NAME` or joined later. `simulation_mcp` deploys the robots' MCP
endpoint and the headset, the other launchers serve them with `--with
robot_control` and `--with xr_commander`, and every robot is listed on the
endpoint. A copy's ids
carry its name: `alpha_backbone_inst`. See
the [repository README](../Readme.md) for the option table, limits, and
configuration ownership.

## Real hardware

Bring up the CAN interfaces before launching a robot. The v1 fragment uses
`can0` and `can1`. The v2 fragment uses the `left_arm` and `right_arm`
names assigned by the host's `80-openarm-can.rules`:

```sh
sudo ip link set left_arm up type can bitrate 1000000 dbitrate 5000000 fd on
sudo ip link set right_arm up type can bitrate 1000000 dbitrate 5000000 fd on
```

For v1, use `can0` and `can1` in those commands. Check the actual adapters
and the model before enabling the buses.

```sh
peppy repo refresh
peppy stack launch physical
peppy stack join openarm:alpha --with openarm_v2                 # a v2 with the browser panel, on this machine
peppy stack join openarm:alpha@jetson-1 --with openarm_v2        # a v2 on the machine jetson-1
peppy stack join openarm:bravo@jetson-2 --with openarm_v1        # a v1 on the machine jetson-2
peppy stack list
peppy stack remove alpha
peppy stack reset --federated
```

The browser panel is served on port 8765 by default; the launch prints its
URLs under `Web pages:`, one per address of the host running it, and
`peppy stack list` shows them again under `Instance endpoints`. Launch returns
after startup. `stack remove alpha` stops every instance owned by alpha;
`stack reset --federated` tears down the stack.

## Selecting the model

`model` is the OpenArm's own axis: the robot's model id, the one
robot_identity answers. On hardware it has no default: a join names
`openarm_v1` or `openarm_v2`, and a join naming neither is refused with both
spellings. The simulated OpenArm stands an `openarm_v2` unless a word says
otherwise. The axis selects the initializer's `model` and the drivers' CAN
interfaces, and the initializer hands the model to every other node of the
robot: to the arm and gripper drivers with `component_ready`'s `set_model`, and to
the backbone, the browser panel and the KER over the `robot_identity` link
each has to `init_inst`. The bare word works because no other axis in reach
names `openarm_v1` or `openarm_v2`; `model=openarm_v1` is the explicit
spelling.

```sh
peppy stack launch physical
peppy stack join openarm:bravo --with openarm_v1                              # a joined copy
peppy stack join openarm:bravo --with model=openarm_v1                        # the explicit spelling
peppy stack launch openarm_simulation --with alpha.openarm_v1                 # the copy the file lists
peppy stack launch physical --join openarm:foxtrot --with foxtrot.openarm_v1  # a copy named at launch
```

In a launcher file, on an entry or a copy: `with: { model: "openarm_v1" }`.
A mismatched gripper setting has
these physical consequences:

| Rig | Incorrect setting | Consequence |
|---|---|---|
| v1 left | `openarm_v2` | drives backwards into the closed stop |
| v1 right | `openarm_v2` | drives 50% past the open stop |
| v2 left | `openarm_v1` | drives backwards into the closed stop |
| v2 right | `openarm_v1` | opens two thirds of the way and reports fully open |

The same setting selects MIT hold for v1 and POS_FORCE control for v2.
Select the option matching the physical robot.

## Commanders, recording, and cameras

These are the robot's own axes, declared by its fragments, and selected per
copy: with `with:` in the file, or `--with` on `stack join`. The headset is
the stack's, one for every robot, selected at launch:

```sh
peppy stack launch physical --with xr_commander   # the stack's headset
peppy stack join openarm:bravo --with openarm_v2,robot_commander=none,lerobot_recorder,cameras
peppy stack join openarm:charlie@jetson-2 --with openarm_v1,robot_commander=none
peppy stack join openarm:delta --with openarm_v2,web_commander,ai_brain_vla
peppy stack join openarm:echo --with openarm_v2,ker_commander
```

The default web commander streams joint setpoints. `robot_commander=none` gives the robot no commander of its own. If the stack runs its commander, the headset or, under Waldo, the Waldo commander, that commander drives the robot, streaming end-effector poses to the backbone in pose mode; otherwise only actions move it. The `robot_commander` axis declares `role: "robot_commander"`, so the fleet listing gives the option of each copy as the robot commander of that robot: the browser panel or the KER drives its robot outside the leases of the stack. While the stack is halted, the backbone holds the robot and drops what the commander streams, and it follows the commander again at once after `peppy stack clear-halt`. Neither stack commander is a robot commander. The headset drives one robot at a time: the one chosen on its page or, until one is chosen, the first robot that paired, which it keeps until that robot leaves. MCP drives the robot by name, under any commander, on the stack's `robot_control:v1` endpoint, the robots' own surface, where every call names its robot: the robot's identity, the backbone's discrete motion actions, its limb state and collision readout, where it carries its sensors and where its frames stand, where its design lets it work, on a physical robot its drivers' motor health and alerts as resources, and the cameras of the copy's rig, their latest frames and the chest's depth as resources and their stream info, exposure, gain and white balance as tools.

The endpoint is the launcher's `robot_control` axis, deployed by `simulation_mcp`
and selected with `--with robot_control` on the other launchers. Every robot beside
it is listed with its
identity, limb state, moves, collision readout, sensor mounts, frame
lookups, workspace and, on the physical robot, its drivers' motor health
and alerts under any commander, by the launcher's `add_links` on `robot_control_inst`
under the robot's option, and with its recorder, its brain, its motion
planner and its rig's cameras whenever they run, `cameras` on a physical
robot and `cameras_sim` on a simulated one; a robot without a rig is listed
with no camera. The
backbone's workspace answers judge what the chest camera sees from that
camera's geometry, a link the robot file writes vacant: `openarm` binds the
ZED Mini whenever `cameras` runs and `openarm_sim` the rendered chest camera
whenever `cameras_sim` runs; without a rig the answers check reach alone.
Only a v2's model places the cameras of a rig, so `cameras` and
`cameras_sim` on a v1 are refused.

The KER leader, on either model (physical or simulated), streams joint
setpoints from enactic's motorless leader arm.

The robots' endpoint is `http://127.0.0.1:8900/robot_control/v1/mcp`, the
stack's, the same for every robot; the launch prints every exposure's URL
under `MCP endpoints:`, labeled `<exposure>_<tag>`, and `stack list`
reports them under `Instance endpoints`. Recording starts from the record
button of the web commander or of the stack's headset, or over MCP through
`recorder.record_episode`.

What exists only because the world is simulated, the scene's objects, its lighting, its daylight and weather, its materials, a view of it from any point, the preview of an asset of its catalogue, its clock and where a robot can work in it, is an endpoint of its own a model uses to set the world up, `http://127.0.0.1:8902/simulation/v1/mcp` (`simulation:v1`). It is not the robot's: the `simulation_mcp` launcher deploys it on an axis of its own, `world_control`, bound to the simulation alone, under Waldo, the one simulation implementing the object controls, lighting, daylight, materials, view, clock and workspace contracts. With the robots' endpoint, every launcher also deploys the framework's, `http://127.0.0.1:8903/framework_controls/v1/mcp` (`framework_controls:v1`), where a client halts the stack. On `simulation_mcp` a client also adds a simulated OpenArm or SO-101 to the stack there and removes it; `workspace.stand_at` on the world's endpoint then stands the robot at a work surface. The endpoints, adding a robot over MCP, the client setup and the move from simulation to the real robot are in the [MCP guide](../mcp/README.md):

```sh
peppy stack launch simulation_mcp --join openarm_sim:alpha                            # Waldo, the four endpoints, alpha over MCP
peppy stack launch openarm_simulation --with robot_control,alpha.cameras_sim
peppy stack launch physical --with robot_control
peppy stack join openarm:bravo --with openarm_v2,cameras
```

A copy's `brain` axis adds a brain, the environment aware action layer
serving `item_perception`, `item_manipulation` and `brain_model` over the
backbone's `limb_motion`: `ai_brain_vla`, whose models run on the GPU of its
machine, or `vlm_router_brain`, whose models are hosted vision-language
models it reaches over the network. Both are nodes of the private node
repository, so a copy selects one only where that repository is registered,
and an OpenArm runs without a brain everywhere else
([Options that need the private node repository](../Readme.md#options-that-need-the-private-node-repository)). Either composes with the selected
commander: the operator and the brain send the same kind of goal to the
same producer, and it places the chest camera at the time of each picture
by the initializer's `sensor_mounts` and a lookup of the transform server's
`transform_lookup`. Every launcher gives either brain its rig's
chest camera. `ai_brain_vla` runs the SAM 3 and SigLIP pipeline, so it names
what it sees by words from the node's general vocabulary; under Waldo the
simulation launchers also enrol the catalogue's table objects from the
prototypes the node ships, so a rendered mesh is reported under the
catalogue's name, a condition of the simulation and not of the robot, which
enrols nothing. `vlm_router_brain` starts on Gemini Robotics-ER and needs
its key, `GEMINI_API_KEY`, exported in the shell that launches, or
`OPENAI_COMPATIBLE_API_BASE` and `OPENAI_COMPATIBLE_API_KEY`, the base address
and the key of an OpenAI-compatible API that it then calls every model
through; it needs no GPU. The brain's tools are listed under the robot's name on the
`robot_control` endpoint, beside the direct moves and the recorder's
episodes. The brain runs on the copy's machine, or on the machine its word
names: `--with
ai_brain_vla@cn-gpu-box` runs it on `cn-gpu-box`, a machine with an NVIDIA
GPU for its perception models, and the rest of the robot on its own
machine. `simulation_mcp` gives every `openarm_sim` copy `task_director`
from its entry, the router brain with the task director beside it. It and
`physical` run the router brain on Gemini
Robotics-ER for perception and manipulation, and name an `any_of` of launch
variables of the brain, the two variables of an OpenAI-compatible API or
`GEMINI_API_KEY`: the brain takes the first set
that the shell that launches holds complete, the daemon gives that set to
the brain of each OpenArm that a later join starts, unless the shell of a
`peppy stack join` holds a set complete, which the brain of that join takes,
and a brain with launch variables runs on the coordinator.
`openarm_simulation` and `so101_simulation` name no launch variable and
align the grab and the place with `gpt-6-astra`: there the brain reads its
keys from the environment of the shell that starts it, `OPENROUTER_API_KEY`
for that model. `--with ai_brain_vla` on a join of `simulation_mcp`
replaces the router brain and the task director.

The simulated OpenArm's `brain` axis also offers `task_director`, which
deploys `vlm_router_brain` and, beside it, the node `task_director`: it runs a
task given in words on the robot in a closed loop, through the router
brain's skills and the robot's own contracts, the backbone's, the
initializer's, the transform server's, the rig's cameras and the motion
planner, which a copy with `task_director` must select. Its `task_director` contract is listed
under the robot's name on the `robot_control` endpoint, and a workflow step
calls it through `workflow_director`. It calls its models with
`ANTHROPIC_API_KEY`, or through an OpenAI-compatible API with
`OPENAI_COMPATIBLE_API_BASE` and `OPENAI_COMPATIBLE_API_KEY`, and never with
`GEMINI_API_KEY`: without such a key it runs and refuses each task. A
`peppy stack join` gives it the set that the join's own shell holds
complete, also when the launch kept `ANTHROPIC_API_KEY`: a join from a
shell with `GEMINI_API_KEY` alone starts it with no model, unless that shell
exports `ANTHROPIC_API_KEY` (or the API's pair) too. The
node `task_director` is in the private node repository, as Waldo is: a
launch that selects it needs access to that repository, and every other
selection needs none of it. `simulation_mcp` selects it by default, so
there a copy without that repository, under MuJoCo or Isaac Sim, joins with
`--with vlm_router_brain` (`NAME.vlm_router_brain` at launch), or from an
MCP client with the `stack.join` feature `router_brain`, and the launch adds
`--no-prebuild`, which otherwise builds the director for later joins.
`simulation_mcp` names the `any_of` `ANTHROPIC_API_KEY`, the API's two
variables, `GEMINI_API_KEY` for it, so a launch with the brain's set alone is
clean; `openarm_simulation` and `so101_simulation` give it the environment of
the shell that starts it. The physical OpenArm does not offer it.

A v2 copy's `motion_planner` axis adds the motion planner, the node
`motion_planner`, which takes the robot's model from its initializer's identity,
serving `motion_planning`: arm paths planned around what the chest camera sees
and the objects of its planning scene, which a caller runs with the backbone's
`execute_joint_path`. A v1 copy that selects it is refused. `simulation_mcp`
gives every `openarm_sim` copy the planner from its entry. Each launcher binds
the rig's chest camera to it whenever the copy selects `cameras` or
`cameras_sim`; without a rig its map stays empty, and a plan keeps clear of the
robot's own body and the planning scene's objects alone. Its clearance,
`min_clearance_m`, stands at the backbone's `d_safe_m`, so the backbone's guard
does not slow an arm on a planned path. The fragment states where each of its
values comes from.
When the copy also runs `vlm_router_brain` or `task_director`, each launcher
binds the planner to the brain's `motion_planning` slot, and the director's,
and the brain plans the arm's transit to the
point above an item and above the spot of a place with it; the brain's fragment
writes that slot vacant otherwise, and the brain moves by the backbone's lines.
The planner's tools are listed under the robot's name on the `robot_control`
endpoint with the prefix `planner.`:

```sh
peppy stack join openarm:foxtrot@jetson-1 --with openarm_v2,cameras,motion_planner
peppy stack launch openarm_simulation --with robot_control,alpha.cameras_sim,alpha.motion_planner
```

Install [the camera udev rules](rules/99-openarm-cameras.rules), following their
header, before selecting `cameras`. That option brings up both wrist cameras
and the chest camera, attaches them to the recorder or the stack's headset,
gives the chest camera to the brain and the motion planner and the wrist
cameras to the router brain, and lists them on the endpoint. The rig needs
a consumer: the recorder, the robots' endpoint, the stack's headset leading
the robot, or a brain. Each camera names in every picture its
frame, which the initializer's `sensor_mounts` gives for the camera's
instance id.

In the headset's browser, open one of the HTTPS URLs the launch prints under
`Web pages:`, accept the self-signed certificate and press **Start** (or
**Start Passthrough** to see the room). Over USB, enable developer mode and run
`adb reverse tcp:4443 tcp:4443`, then open `https://localhost:4443`. Under
Waldo, **Send to headset** in its headset panel sends the page to the
headset over Meta's Web Launch.

Hold a grip button to move the matching arm; release it to hold position.
The trigger controls that hand's gripper while grip is held. A moves home,
B moves ready, and either grip cancels a posture move. With recording selected,
X starts or saves an episode; holding Y for one second finishes the session.
Set the demonstration task at `https://<host>:4443/task` before recording.

For the KER, install [the KER udev rule](rules/60-openarm-ker.rules) on the
machine the commander runs on, the copy's machine unless
`ker_commander@CORE_NODE` names another, following its header, and zero the
KER on its calibration jig first (the `openarm_ker` README has that
procedure). Plug the KER into that machine, since the commander reads it
there. Squeeze an arm's trigger down to a fifth open, near shut, to engage
that arm; from then on the arm and its gripper track the KER. Engagement
latches: releasing the trigger opens that gripper and the arm keeps
tracking. The same lever drives both, so a released trigger holds its
gripper half open, a full squeeze closes it, and an arm engages with its
gripper near shut. While an arm tracks the KER, its backbone refuses every
goal on that arm, including MCP moves and the brain's, so the KER keeps the
arm until it is unplugged or its node is stopped. Unplugging the KER pauses
it, holding both arms where they are and still energized; `peppy stack
remove echo` ends the session and the arms disable, going limp where they
are, so bring them low first. After a pause, plug the KER back in, then
release a trigger and squeeze it again to re-engage. The node reads the
hardware 2.x channel layout, so any 2.x unit runs on the arguments in the
fragment.

The KER replaces the browser panel, so a KER session has no panel readout
of alerts or motor health and no record button; with the endpoint on,
`recorder.record_episode` records a KER session and the endpoint serves the
drivers' motor health and alerts. The governor keeps the
backbone's launch-time band and caps.

For two robots on one host, assign the second copy's CAN interfaces,
commander port, and dataset directory:

```sh
peppy stack join openarm:bravo --with openarm_v2,lerobot_recorder \
  --set-arguments 'left_arm_inst.can_interface="bravo_left"' \
  --set-arguments 'left_gripper_inst.can_interface="bravo_left"' \
  --set-arguments 'right_arm_inst.can_interface="bravo_right"' \
  --set-arguments 'right_gripper_inst.can_interface="bravo_right"' \
  --set-arguments 'commander_inst.http_port=8767' \
  --set-arguments 'recorder_inst.storage_root="/tmp/lerobot_bravo"'
```

Arguments name the instance as the fragment writes it, such as
`left_arm_inst.can_interface`; the copy's name prefixes the running instance.

## Manipulation workflows on a physical OpenArm v2

A workflow picks up, places and drops an item through `item_manipulation`,
which the brain of a robot serves. `physical` runs such a workflow on an
OpenArm v2 that joins with its camera rig and a brain, with the models that
the workflow ran with in `simulation_mcp`:

```sh
export GEMINI_API_KEY=...                  # the key of the router brain, or:
export OPENAI_COMPATIBLE_API_BASE=... OPENAI_COMPATIBLE_API_KEY=...   # the API that the router brain calls
peppy stack launch physical                # no robot: the workflow director and the workflows' endpoint
peppy stack join openarm:alpha --with openarm_v2,robot_commander=none,cameras,vlm_router_brain,motion_planner
```

The launch starts the workflow director, `workflow_director_inst`, and the
workflows' MCP endpoint, `http://127.0.0.1:8904/workflow_controls/v1/mcp`,
where a client checks a workflow and runs it on the robots of the stack
([MCP guide](../mcp/README.md)). `--with workflow_control=none` switches
both off. The director of `physical` allows `item_manipulation:v1` and
`limb_motion:v1`, so one stack runs a workflow of skills on a robot with a
brain and a workflow of arm and gripper moves on a robot without one. The
join needs no robots' endpoint, no recorder and no headset: each word of it
gives the workflow one thing.

| Word | What it gives |
|---|---|
| `openarm_v2` | The model. Only a v2's model places the cameras of a rig |
| `robot_commander=none` | No commander of its own, so actions alone drive the arms: the moves of the brain and of the workflow. A run binds no robot that has a robot commander: the browser panel and the KER move the robot outside the leases |
| `cameras` | The rig: the chest camera, through which the brain finds the items and the motion planner maps what stands around the robot, and the two wrist cameras, through which the router brain aligns its grab and its place. The brain is the consumer that the rig needs |
| `vlm_router_brain` | The brain, which serves `item_perception` and `item_manipulation`. `physical` sets its perception model and its manipulation model to `gemini-robotics-er-2-preview`, as `simulation_mcp` does |
| `motion_planner` | The motion planner, with which the router brain plans the transit of an arm to the point above an item and above the spot of a place |

The router brain needs one of two sets of variables, which `physical` names
as an `any_of` of launch variables of the brain, as `simulation_mcp` does:
`OPENAI_COMPATIBLE_API_BASE` and `OPENAI_COMPATIBLE_API_KEY`, the base
address and the key of an OpenAI-compatible API that the brain calls its
models through, or `GEMINI_API_KEY`, the key of Google's API.
[The brain of each OpenArm](../mcp/README.md#the-brain-of-each-openarm)
gives the rules of the two sets. On `physical`:

- The launch above starts no brain, so it needs neither set: a launch needs
  one only when it names an OpenArm with the router brain with `--join`.
  The daemon keeps a set that the shell of the launch holds, and gives it to
  the brain of each later join.
- The join takes a set that its own shell holds complete, else the set of
  the launch, and is refused, before it builds anything, when neither shell
  holds a set complete. So export one set in the shell that launches or in
  the shell that joins.
- A launch, and a join that starts a router brain, is refused when its
  shell holds one of the API's two variables without the other.
- A launch variable stays on the machine of the launch, so the router brain
  runs on the coordinator. A robot on another machine joins with its router
  brain on the coordinator, `vlm_router_brain@self`. Without `@self`, that
  join is refused, and the refusal names the brain of the robot:

  ```sh
  peppy stack join openarm:alpha@jetson-1 --with openarm_v2,robot_commander=none,cameras,vlm_router_brain@self,motion_planner
  ```

`ai_brain_vla` in place of `vlm_router_brain` serves the same two contracts
with models that run on the GPU of its machine. It takes no launch variable,
so it runs on the machine of the robot, or on the machine its word names
(`ai_brain_vla@cn-gpu-box`).

An OpenArm v1 and an SO-101 run no `item_manipulation` workflow: the camera
rig is offered on a v2 alone, so the brain of a v1 has no camera, and an
SO-101 has no brain axis. A workflow moves the arms and the grippers of
both through `limb_motion`, when they join with `robot_commander=none`.

The launch above serves no framework's endpoint, where a client halts the
stack: `--with robot_control` adds it, with `fleet.halt`, beside the
robots' endpoint. With or without it, the operator halts the stack with
`peppy stack halt`, which ends every lease, the lease of a run among them.

## Who leads, and in which space

The backbone follows exactly one kind of upstream arm command, named by its required `upstream_mode` argument, and subscribes only that kind of arm slot (gripper and posture slots are read under either mode):

- `"joints"` - `openarm_web_commander` (the browser panel) streams joint setpoints on `joint_link`. The commander every robot fragment deploys. `openarm_ker` (the KER leader) streams them the same way.
- `"pose"` - the stack's headset, `xr_commander`, streams an end-effector pose per hand on `pose_link`, and the backbone solves it. The robot file selects the mode and pairs the pose and gripper sockets into the headset's slots when the stack runs the headset and the copy's `robot_commander` is `none`. On a simulated OpenArm under Waldo, the Waldo commander, `waldo_commander`, streams the same way toward the target of each of the operator's hands that Waldo's "Start camera" panel tracks, and `openarm_sim` pairs the same sockets into its slots when the stack runs it and the copy's `robot_commander` is `none`.
- Nobody streams - `robot_commander=none` with no headset or Waldo commander in the stack: discrete actions alone drive the backbone, the whole-robot posture moves and the per-limb arm and gripper moves the `robot_control` endpoint exposes as tools and the brain sends. `upstream_mode` stays `"joints"`, all six leader sockets keep their vacancies, and the governor keeps its launch-time band, enable, and EE-speed cap for the whole session, as under the headset.

The backbone comes up with every leader socket vacant and `governor_control` unproduced; the robot file releases the sockets the selected leader drives (the panel and the KER the four joint sockets, the panel binding `governor_control` too), and under the stack's headset or Waldo commander with `robot_commander` `none` switches the backbone to pose mode and pairs the pose and gripper sockets into that commander's slots by side.

One or the other, never both: a backbone reading two command authorities for one arm is not a state the mode can express. An arm slot of the kind the mode does *not* name would never be read, so linking one refuses the launch, naming every offending slot.

A copy the stack's commander leads and a `ker_commander` copy run without `openarm_web_commander` entirely. `governor_control` is an optional backbone feature, since not every leader can produce it (`xr_commander` is robot-agnostic and the KER produces only motion, so neither ever will): with no producer bound, the governor runs on the backbone's launch-time band, enable, and EE-speed cap for the whole session. To retune, edit the backbone arguments and relaunch, or use the panel.

Recording adds `lerobot_recorder` (see the recorder's README in nodes-hub for the dataset workflow). The `cameras` option adds the three cameras, whose device paths come from `rules/99-openarm-cameras.rules` (install it per the file's header); the stack's headset retunes the chest camera's depth for in-headset panels when it leads the copy.

## Simulation

`openarm_simulation.json5` runs the simulation as the stack and the robot
as a copy. The file deploys Waldo and `alpha`, a v2 with the browser
commander; `--join OPTION:NAME` names another robot at launch,
`--with robot_control` serves the robots' MCP endpoint, `--with
xr_commander` runs the stack's headset and, under Waldo, `--with
waldo_commander` runs the Waldo commander, which leads from the operator's
hands, in its place:

```sh
peppy stack launch openarm_simulation                                   # Waldo and alpha
peppy stack launch openarm_simulation --with mujoco                     # the same copy in MuJoCo
peppy stack launch openarm_simulation --with isaac_sim
peppy stack launch openarm_simulation --join so101_sim:charlo           # alpha and an SO-101
peppy stack remove alpha                                                # the simulation keeps running
```

Every simulation stands as many robots as the machines can run, of any
model, each joined copy bringing its own, the simulation running throughout.
The `robot` axis offers the simulated arm robots, so an SO-101
([so101_sim](../so101/README.md#simulation)) joins beside the OpenArm:

```sh
peppy stack launch openarm_simulation --with isaac_sim,xr_commander   # with the stack's headset
peppy stack join openarm_sim:bravo --with robot_commander=none        # bravo, led by the headset
peppy stack launch openarm_simulation --with waldo_commander,alpha.robot_commander=none   # alpha led by the operator's hands
peppy stack join openarm_sim:charlie --with openarm_v1
peppy stack join so101_sim:charlo                                     # an SO-101 beside the OpenArm alpha
peppy stack join openarm_sim:delta --with ker_commander               # the KER against a simulated follower
peppy stack remove bravo
```

Every simulation stands any number of robots, so a join comes up beside
`alpha` whichever one runs. A copy named with `--join` is composed as a
join, as `stack join` is, and a join cannot turn rendering on, so a robot
joined to a launch whose listed copy selects no rig has no rendered camera.

Every simulation stands a v1 or a v2, the model the `model` option
names: MuJoCo and Isaac Sim from their own images, Waldo from its catalogue
(from private-nodes-hub), which carries both, so a v1 and a v2 share one
Waldo world. For rendered wrist/chest streams and recording, the launch
words select them on the copy it names:

```sh
peppy stack launch openarm_simulation --with xr_commander,alpha.robot_commander=none,alpha.lerobot_recorder,alpha.cameras_sim
```

Rendered cameras require v2: `openarm_sim` declares the rig,
[fragments/cameras_sim.json5](fragments/cameras_sim.json5), off unless a
copy selects it, and refuses it on a v1, so where a launcher's entry
selects the rig for every copy, as `simulation_mcp` does, a v1 joins with
`--with openarm_v1,camera_rig=none,vlm_router_brain` (the task director,
which that entry also selects, needs the rig); the camera
geometry lives in the simulation's OpenArm configuration and matches the v2
link layout. Real camera devices remain configured in
[fragments/cameras.json5](fragments/cameras.json5).

What a copy may change on the running simulation, and how a robot reaches
a simulation, are in the
[repository README](../Readme.md#what-a-copy-can-change).

Isaac Sim and Waldo declare a scene commander, selected at launch with
`--with web_scene_commander`. It drives the simulation's `scene_manipulation`
contract and reads its `object_state` for the list of spawned objects. On
Waldo its page also carries a lighting panel, a daylight panel and a
materials panel, bound to the engine's `scene_lighting`, `scene_daylight`
and `scene_materials`, and with rendered
rigs running (`alpha.camera_rig=cameras_sim`, which needs a consumer such as
`alpha.recorder=lerobot_recorder`) a camera panel listing every robot's
rendered cameras with their device profiles, read from Waldo's
`sim_camera_control`; the relays forward their own camera controls to
Waldo's device models too. MuJoCo and Isaac Sim model no camera response,
so their page carries no camera panel and every camera control refuses.
Waldo serves its HTTPS page on `viewer_port` (23817, at the URLs the launch
prints under `Web pages:`; accept the self-signed certificate once). The page
carries the engine's 3D viewer of the running world, served by its debug
inspector (the `debug_inspector` parameter), and around it every UI element
of the page, each a Waldo plugin the fragment's `plugins` argument runs: the
connection badge, the frame rate and its caps, the physics budget, the
robots' names, the daylight panel, the "Start camera" panel, the headset panel, the pause,
contact points and dark mode buttons, the viewer's controls, and the card of
an object or a robot (Waldo's `plugins/README.md` says which plugin shows
each, and where). With
`hand_teleop`, webcam hand tracking gives the target of each tracked hand
for the robot the panel chooses (until one is chosen, the first by name of
the robots the Waldo commander drives), and the Waldo commander, `waldo_commander_inst`, bound into the simulation's
`waldo_commander` slot when the launch runs it, leads that robot's arms and
grippers toward it, by side; the panel offers the robots the commander
drives.
With `headset_teleop`, the panel
shows the stack's headset, bound into the simulation's `headsets` slot
when the launch runs one: **Send to headset**, which sends the headset's
page to the headset over Meta's Web Launch, the page's URL and how to open
it there. The headset drives the robot chosen on its page; with nothing
chosen it drives the first robot paired until that robot leaves. With
`robot_names`, the viewer
writes `<robot>@<core node>` over every robot (`beta@cn-funky-animal` for
`peppy stack join openarm_sim:beta` on the core node
`cn-funky-animal`), which tells the robots of one world apart. With
`simulation_clock`, a toolbar button pauses and resumes the whole
simulation, as the `simulation_clock` contract does, and shows every pause
and resume, whoever asked for it. With `object_card`, a click or a tap on
an object, a riser or a robot in the viewer opens a card beside it: what it
is, its size, its weight, what it is made of and each other property it
has, in the units of the browser's language. With `physics_budget`, a panel shows how
long Waldo's physics thread works for each step against the 2 ms a step
simulates: past that budget the simulation runs slower than real time, and
the panel turns red. With `daylight`, a panel sets the date, the hour, the
clock rate and the weather of the scene's sun, moon and sky, as the
`scene_daylight` contract does, and shows where the sun and the moon stand.
Every plugin but `hand_teleop` and `headset_teleop` needs the debug
inspector. The fragment runs the debug
inspector and every plugin the node accepts whatever the launch selects,
so the viewer is on from the first launch of every launcher deploying Waldo,
and the debug inspector answers the scene commander's `scene_manipulation`
and `object_state` calls. The viewer needs a browser with WebGPU and
WebTransport (Chrome or Edge 119+) and streams over WebTransport on UDP
`viewer_port` beside the HTTPS port, so both must reach the simulation's
machine.

## Inspection and builds

```sh
peppy stack resolve openarm_simulation --with mujoco
peppy stack resolve physical --join openarm:bravo --with xr_commander,bravo.openarm_v1,bravo.robot_commander=none
peppy stack resolve openarm_simulation --with isaac_sim,web_scene_commander,xr_commander --join openarm_sim:bravo --with bravo.robot_commander=none
peppy stack resolve simulation_mcp --join openarm_sim:alpha --with web_scene_commander
peppy node add /path/to/ws/nodes-hub/robot_initializer -sb
```

Use `--node-build-idle-timeout-secs 18000` on launch or join for long first
builds. `stack list` reports health; join failures include the node's log
paths and machine names. See the [repository README](../Readme.md) for release
requirements and the full option table.

## Troubleshooting

**`deployment <id>: Dependencies missing from nodes cache (...): <name>:<tag>`**
The repo providing that node isn't registered with the daemon. Run `peppy repo add /path/to/<repo>` and `peppy repo refresh`, then launch again. For `vlm_router_brain:v1`, `ai_brain_vla:v1`, `waldo:v1` and `sim_harness:v1`, that repo is the private node repository: register it where you have access to it, or launch without the option that deploys the node ([Options that need the private node repository](../Readme.md#options-that-need-the-private-node-repository)).

**The launch stalls on the simulation's build**
The first build pulls the sim base image and can outlive the daemon's idle timeout. Build it once beforehand with a longer timeout, then launch:

```sh
peppy node add /path/to/ws/nodes-hub/sim_isaac -sb --idle-timeout 18000
```

**Everything launches but the arms don't respond**
The simulation keeps loading after `Launch complete`, and Isaac can take a minute. Check instance health with `peppy stack list` and watch its log with `peppy node info sim_mujoco:v1`, `sim_isaac:v1` or `waldo:v1`.

**The Isaac stream is a black screen**
Stop the stack, clear the shader cache with `rm -rf ~/.cache/isaac-sim`, and launch again.

**The headset shows the page but "Start" and "Start Passthrough" are missing**
WebXR needs a secure context, so the node self-generates a per-machine TLS certificate and always serves HTTPS; click through the browser's self-signed warning once. Over the network, open one of the https URLs the launch printed under `Web pages:` (`peppy stack list` shows them again). Over USB, `adb reverse tcp:4443 tcp:4443` and open `https://localhost:4443`.

**The KER is plugged in but neither arm moves**
Squeeze a trigger down to a fifth open, near shut: engagement is per arm, and the node publishes nothing for an arm that has never been squeezed, so the arms hold. Watch the node's log. "KER connected: fw .. hw .." means the link is up; if no "KER left arm engaged, tracking the leader" line follows a squeeze, the squeeze never reached `engage_trigger_opening`. A "KER connection lost (open: ...)" line names the cause, and repeats when the cause changes or after the link streams again: an attached-but-unopenable device needs the udev rule, and on a host reached over SSH its group matchers as well, since uaccess grants only a local seat; and no device at all means the KER is unplugged, switched off, or running a firmware that streams over its serial device; `lsusb -d 303a:` shows `303a:1001` for the last and nothing for the first two. A trigger held from before the node started, or across a stall or reconnect, stays disengaged by design: release it and squeeze again.

**The headset is connected but neither arm moves** Hold a grip button: it is
the deadman, per hand, and with it released the node publishes nothing at
all so the arms hold. If holding it does nothing, check the backbone's
startup log line for which upstream mode it is following: a `"joints"`
backbone reads only the panel's joint slots and a `"pose"` backbone only the
headset's pose slots. A leader wired to the off-mode slots never reaches
launch, so what remains is a leader that is publishing nothing: check the
headset link and the grip in the node's status panel, which `physical.json5`
turns on. The headset drives one robot at a time: a paired robot moves only
while it is the robot chosen on the headset's page (or, until one is chosen,
the first robot that paired, which it keeps until that robot leaves).
