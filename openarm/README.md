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
camera rig and the motion planner. The backbone holds the tree
too, from the initializer's transforms on its `other_transforms` link and
the transforms it publishes, and places each command's pose by it. `model`
is an option written in place: each deploys the initializer,
`robot_initializer`, which every robot runs, naming its model; the
physical file deploys the four CAN drivers on a v2's interfaces and sets a
v1's interfaces on them, and the simulated one joins the initializer to the
simulation. A fragment writes
only the instances it deploys, so the robot's connections to the stack, its
commander's tuning and measured limbs, the headset's slots, its recorder's
limbs, rig and dataset and its listing on the MCP endpoint, are written in
each launcher under the option that selects the robot.
The backbone names its downstream links after the limbs, `left_arm`,
`right_arm`, `left_gripper` and `right_gripper`: on hardware each links to
its driver, in a simulation to the limb of the same name that the simulation
offers on its `arms` or `grippers` slot. The repository's launchers compose the fragments:
[physical.json5](../physical.json5) is the physical robots, each joined by
name and placed on its machine, with the workflow director and the
workflows' MCP endpoint deployed,
[openarm_simulation.json5](openarm_simulation.json5) runs one simulation
and simulated robots as copies, `alpha` listed, another named at launch
with `--join OPTION:NAME` or joined later, and
[../so101_simulation.json5](../so101_simulation.json5) is the
same launcher with the simulated SO-101 first and the simulated OpenArm as
an option. The launchers serve the robots' MCP
endpoint and the headset with `--with
robot_control` and `--with xr_commander`, and every robot is listed on the
endpoint. A copy's ids
carry its name: `alpha_backbone_inst`. See
the [repository README](../Readme.md) for the option table, limits, and
configuration ownership.

## Real hardware

Set up the CAN interfaces and the cameras once on the computer that the robot
is wired to, with the motor power off:

```sh
peppy repo refresh
peppy hardware setup openarm_v2      # or openarm_v1
peppy hardware status openarm_v2     # check the devices at any later time
```

The setup asks you to connect each arm's CAN adapter and each camera, and
gives them the names that the launchers open: `left_arm` and `right_arm`, up
at each connection with CAN FD at 1 Mbit/s and data at 5 Mbit/s, and
`left_wrist_cam`, `right_wrist_cam` and `chest_cam` under `/dev/openarm/`. The
devices are in [hardware/openarm_v2.json5](hardware/openarm_v2.json5) and
[hardware/openarm_v1.json5](hardware/openarm_v1.json5). Run the setup again
after you move a plug to another socket: the two wrist cameras report one
serial number, so each keeps its name by its socket. The
[hardware setup guide](https://docs.peppy.bot/advanced_guides/hardware_setup/)
explains each step.

The v1 drivers open `can0` and `can1` by default. For a v1 that you set up,
add these arguments to the launch or the join, which the setup shows too:

```sh
peppy stack join openarm:bravo --with openarm_v1 \
  --set-arguments 'left_arm_inst.can_interface="left_arm"' \
  --set-arguments 'left_gripper_inst.can_interface="left_arm"' \
  --set-arguments 'right_arm_inst.can_interface="right_arm"' \
  --set-arguments 'right_gripper_inst.can_interface="right_arm"'
```

```sh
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
peppy stack join openarm:delta --with openarm_v2,web_commander
peppy stack join openarm:echo --with openarm_v2,ker_commander
```

The default web commander streams joint setpoints. `robot_commander=none` gives the robot no commander of its own. If the stack runs its headset, the headset drives the robot, streaming end-effector poses to the backbone in pose mode; otherwise only actions move it. The `robot_commander` axis declares `role: "robot_commander"`, so the fleet listing gives the option of each copy as the robot commander of that robot: the browser panel or the KER drives its robot outside the leases of the stack. While the stack is halted, the backbone holds the robot and drops what the commander streams, and it follows the commander again at once after `peppy stack clear-halt`. The headset is not a robot commander. It drives one robot at a time: the one chosen on its page or, until one is chosen, the first robot linked to it, which it keeps until that robot leaves. MCP drives the robot by name, under any commander, on the stack's `robot_control:v1` endpoint, the robots' own surface, where every call names its robot: the robot's identity, the backbone's discrete motion actions, its limb state and collision readout, where it carries its sensors and where its frames stand, where its design lets it work, on a physical robot its drivers' motor health and alerts as resources, and the cameras of the copy's rig, their latest frames and the chest's depth as resources and their stream info, exposure, gain and white balance as tools.

The endpoint is the launcher's `robot_control` axis,
selected with `--with robot_control`. Every robot beside
it is listed with its
identity, limb state, moves, collision readout, sensor mounts, frame
lookups, workspace and, on the physical robot, its drivers' motor health
and alerts under any commander, by the launcher's `add_links` on `robot_control_inst`
under the robot's option, and with its recorder, its motion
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

With the robots' endpoint, every launcher also deploys the framework's, `http://127.0.0.1:8903/framework_controls/v1/mcp` (`framework_controls:v1`), where a client halts the stack. The endpoints, the client setup and the move from simulation to the real robot are in the [MCP guide](../mcp/README.md):

```sh
peppy stack launch openarm_simulation --with robot_control,alpha.cameras_sim
peppy stack launch physical --with robot_control
peppy stack join openarm:bravo --with openarm_v2,cameras
```

A v2 copy's `motion_planner` axis adds the motion planner, the node
`motion_planner`, which takes the robot's model from its initializer's identity,
serving `motion_planning`: arm paths planned around what the chest camera sees
and the objects of its planning scene, which a caller runs with the backbone's
`execute_joint_path`. A v1 copy that selects it is refused. Each launcher binds
the rig's chest camera to it whenever the copy selects `cameras` or
`cameras_sim`; without a rig its map stays empty, and a plan keeps clear of the
robot's own body and the planning scene's objects alone. Its clearance,
`min_clearance_m`, stands at the backbone's `d_safe_m`, so the backbone's guard
does not slow an arm on a planned path. The fragment states where each of its
values comes from.
The planner's tools are listed under the robot's name on the `robot_control`
endpoint with the prefix `planner.`:

```sh
peppy stack join openarm:foxtrot@jetson-1 --with openarm_v2,cameras,motion_planner
peppy stack launch openarm_simulation --with robot_control,alpha.cameras_sim,alpha.motion_planner
```

The motion planner pads the robot by `padding_offset_m`, 0.06 m on an
OpenArm v2: a depth point that the chest camera reads within that shell of
the arm's collision meshes counts as the robot and marks nothing. OpenArm
runs cables outside its arm shells, the wrist cameras' among them, and the
chest camera reads them up to about 7 cm off the arm's collision model,
measured on the physical arm. The padding covers cables tied along the arm
with short loops at the joints, routed along the back side of the arm as
Enactic's [arm wiring guide](https://docs.openarm.dev/1.0/hardware/wiring-and-casing-guide/arm-wiring)
(1.0 Wiring and Casing Guide) routes them. The cost: an obstacle the camera
reads within 6 cm of the arm is not mapped, and one it reads through that band,
up to `shadow_threshold_m` (0.1 m) behind the padded arm, has its cube cleared.
The planning scene's objects are still avoided at `min_clearance_m`.

Set up the cameras with `peppy hardware setup`, as [Real hardware](#real-hardware)
shows, before selecting `cameras`. That option brings up both wrist cameras
and the chest camera, attaches them to the recorder or the stack's headset,
gives the chest camera to the motion planner,
and lists them on the endpoint. The rig needs
a consumer: the recorder, the robots' endpoint or the stack's headset leading
the robot. Each camera names in every picture its
frame, which the initializer's `sensor_mounts` gives for the camera's
instance id.

In the headset's browser, open one of the HTTPS URLs the launch prints under
`Web pages:`, accept the self-signed certificate and press **Start** (or
**Start Passthrough** to see the room). Over USB, enable developer mode and run
`adb reverse tcp:4443 tcp:4443`, then open `https://localhost:4443`.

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
goal on that arm, including MCP moves, so the KER keeps the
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

For two robots on one host, copy [hardware/openarm_v2.json5](hardware/openarm_v2.json5)
to `bravo.json5`, give each device in it a name of its own, such as
`bravo_left`, and run `peppy hardware setup ./bravo.json5`. Then assign the
second copy's CAN interfaces, commander port, and dataset directory:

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

## Workflows on a physical OpenArm

A workflow reads the arms and the grippers of a robot through `limb_state`
and moves them through `limb_motion`. `physical` runs such a workflow on an
OpenArm that joins with `robot_commander=none`:

```sh
peppy stack launch physical                # no robot: the workflow director and the workflows' endpoint
peppy stack join openarm:alpha --with openarm_v2,robot_commander=none
```

The launch starts the workflow director, `workflow_director_inst`, and the
workflows' MCP endpoint, `http://127.0.0.1:8904/workflow_controls/v1/mcp`,
where a client checks a workflow and runs it on the robots of the stack
([MCP guide](../mcp/README.md)). `--with workflow_control=none` switches
both off. The director of `physical` allows `limb_state:v1` and
`limb_motion:v1`. The
join needs no robots' endpoint, no recorder and no headset.
`robot_commander=none` gives the robot no commander of its own, so actions
alone drive the arms. A run binds no robot that has a robot commander: the
browser panel and the KER move the robot outside the leases. An OpenArm v1
and an SO-101 join the same way.

The launch above serves no framework's endpoint, where a client halts the
stack: `--with robot_control` adds it, with `fleet.halt`, beside the
robots' endpoint. With or without it, the operator halts the stack with
`peppy stack halt`, which ends every lease, the lease of a run among them.

## Who leads, and in which space

The backbone follows exactly one kind of upstream arm command, named by its required `upstream_mode` argument, and subscribes only that kind of arm slot (gripper and posture slots are read under either mode):

- `"joints"` - `openarm_web_commander` (the browser panel) streams joint setpoints on `joint_link`. The commander every robot fragment deploys. `openarm_ker` (the KER leader) streams them the same way.
- `"pose"` - the stack's headset, `xr_commander`, streams an end-effector pose per hand on `pose_link`, and the backbone solves it. When the stack runs the headset and the copy's `robot_commander` is `none`, the robot file selects the mode and the launcher links the headset to the backbone's pose and gripper slots by side.
- Nobody streams - `robot_commander=none` with no headset in the stack: discrete actions alone drive the backbone, the whole-robot posture moves and the per-limb arm and gripper moves the `robot_control` endpoint exposes as tools. `upstream_mode` stays `"joints"`, no leader is linked, and the governor keeps its launch-time band, enable, and EE-speed cap for the whole session, as under the headset.

The backbone serves its leader slots from the start, with or without a leader: the panel and the KER link to its joint and gripper slots, and the panel supplies `governor_control` too.

One or the other, never both: a backbone reading two command authorities for one arm is not a state the mode can express. An arm slot of the kind the mode does *not* name would never be read, so the backbone refuses a writer on it, giving the mode it follows as the reason.

A copy the stack's commander leads and a `ker_commander` copy run without `openarm_web_commander` entirely. `governor_control` is an optional backbone feature, since not every leader can produce it (`xr_commander` is robot-agnostic and the KER produces only motion, so neither ever will): with no producer bound, the governor runs on the backbone's launch-time band, enable, and EE-speed cap for the whole session. To retune, edit the backbone arguments and relaunch, or use the panel.

Recording adds `lerobot_recorder` (see the recorder's README in nodes-hub for the dataset workflow). The `cameras` option adds the three cameras, whose device paths come from `peppy hardware setup` (see [Real hardware](#real-hardware)); the stack's headset retunes the chest camera's depth for in-headset panels when it leads the copy.

## Simulation

`openarm_simulation.json5` runs the simulation as the stack and the robot
as a copy. The file deploys MuJoCo and `alpha`, a v2 with the browser
commander; `--join OPTION:NAME` names another robot at launch,
`--with robot_control` serves the robots' MCP endpoint and `--with
xr_commander` runs the stack's headset:

```sh
peppy stack launch openarm_simulation                                   # MuJoCo and alpha
peppy stack launch openarm_simulation --with isaac_sim                  # the same copy in Isaac Sim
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
names, from its own image. For rendered wrist/chest streams and recording, the launch
words select them on the copy it names:

```sh
peppy stack launch openarm_simulation --with xr_commander,alpha.robot_commander=none,alpha.lerobot_recorder,alpha.cameras_sim
```

Rendered cameras require v2: `openarm_sim` declares the rig,
[fragments/cameras_sim.json5](fragments/cameras_sim.json5), off unless a
copy selects it, and refuses it on a v1; the camera
geometry lives in the simulation's OpenArm configuration and matches the v2
link layout. Real camera devices remain configured in
[fragments/cameras.json5](fragments/cameras.json5).

What a copy may change on the running simulation, and how a robot reaches
a simulation, are in the
[repository README](../Readme.md#what-a-copy-can-change).

Isaac Sim declares a scene commander, selected at launch with
`--with web_scene_commander`. It drives the simulation's `scene_manipulation`
contract and reads its `object_state` for the list of spawned objects.
MuJoCo and Isaac Sim model no camera response,
so its page carries no camera panel and every camera control refuses.

## Inspection and builds

```sh
peppy stack resolve openarm_simulation --with mujoco
peppy stack resolve physical --join openarm:bravo --with xr_commander,bravo.openarm_v1,bravo.robot_commander=none
peppy stack resolve openarm_simulation --with isaac_sim,web_scene_commander,xr_commander --join openarm_sim:bravo --with bravo.robot_commander=none
peppy node add /path/to/ws/nodes-hub/robot_initializer -sb
```

Use `--node-build-idle-timeout-secs 18000` on launch or join for long first
builds. `stack list` reports health; join failures include the node's log
paths and machine names. See the [repository README](../Readme.md) for release
requirements and the full option table.

## Troubleshooting

**`deployment <id>: Dependencies missing from nodes cache (...): <name>:<tag>`**
The repo providing that node isn't registered with the daemon. Run `peppy repo add /path/to/<repo>` and `peppy repo refresh`, then launch again.

**The launch stalls on the simulation's build**
The first build pulls the sim base image and can outlive the daemon's idle timeout. Build it once beforehand with a longer timeout, then launch:

```sh
peppy node add /path/to/ws/nodes-hub/sim_isaac -sb --idle-timeout 18000
```

**Everything launches but the arms don't respond**
The simulation keeps loading after `Launch complete`, and Isaac can take a minute. Check instance health with `peppy stack list` and watch its log with `peppy node info sim_mujoco:v1` or `sim_isaac:v1`.

**The Isaac stream is a black screen**
Stop the stack, clear the shader cache with `rm -rf ~/.cache/isaac-sim`, and launch again.

**The headset shows the page but "Start" and "Start Passthrough" are missing**
WebXR needs a secure context, so the node self-generates a per-machine TLS certificate and always serves HTTPS; click through the browser's self-signed warning once. Over the network, open one of the https URLs the launch printed under `Web pages:` (`peppy stack list` shows them again). Over USB, `adb reverse tcp:4443 tcp:4443` and open `https://localhost:4443`.

**The KER is plugged in but neither arm moves**
Squeeze a trigger down to a fifth open, near shut: engagement is per arm, and the node publishes nothing for an arm that has never been squeezed, so the arms hold. Watch the node's log. "KER connected: fw .. hw .." means the link is up; if no "KER left arm engaged, tracking the leader" line follows a squeeze, the squeeze never reached `engage_trigger_opening`. A "KER connection lost (open: ...)" line names the cause, and repeats when the cause changes or after the link streams again: an attached-but-unopenable device needs the udev rule, and on a host reached over SSH its group matchers as well, since uaccess grants only a local seat; and no device at all means the KER is unplugged, switched off, or running a firmware that streams over its serial device; `lsusb -d 303a:` shows `303a:1001` for the last and nothing for the first two. A trigger held from before the node started, or across a stall or reconnect, stays disengaged by design: release it and squeeze again.

**A plan is refused with "the start keeps openarm_right_link4 0.0176 m from the map, inside the clearance 0.0200 m"**
Something the chest camera reads next to the arm is mapped as an obstacle, most often a cable hanging off the arm. Tie the cables along the arm with short loops at the joints, clear the planner's map with `peppy node call alpha_planner_inst clear_occupancy_map` (the copy's name in place of `alpha`), and plan again. Raising `padding_offset_m` in [the planner's fragment](fragments/motion_planner.json5) covers cables farther off the arm, and leaves every obstacle within that distance of the arm unmapped.

**The headset is connected but neither arm moves** Hold a grip button: it is
the deadman, per hand, and with it released the node publishes nothing at
all so the arms hold. If holding it does nothing, check the backbone's
startup log line for which upstream mode it is following: a `"joints"`
backbone reads only the panel's joint slots and a `"pose"` backbone only the
headset's pose slots. The backbone refuses a leader linked to the off-mode
slots, so what remains is a leader that is publishing nothing: check the
headset link and the grip in the node's status panel, which `physical.json5`
turns on. The headset drives one robot at a time: a linked robot moves only
while it is the robot chosen on the headset's page (or, until one is chosen,
the first robot linked to it, which it keeps until that robot leaves).
