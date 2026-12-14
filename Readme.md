# Launchers Hub

[Peppy](https://github.com/Peppy-bot/peppy) launchers for robotic systems.

## The one rule

A launcher is a `launcher/v1` file; the files an option pulls in are
fragments. A launcher's `components` declare what may run: each component
is an axis with named options and a cardinality, how many of its options
may run at once. Its `deployments` say what runs: nodes, and the option
each axis starts with. `--with` swaps an option at launch; a `zero_or_more`
axis runs as named copies, listed in the file or added with `peppy stack
join`.

| Cardinality | The file deploys it as | At launch | Later |
|---|---|---|---|
| `one` | `{ simulation: "waldo" }` | `--with mujoco` swaps it | fixed for the stack's life |
| `zero_or_one` | not deployed | `--with web_scene_commander` turns it on | fixed |
| `zero_or_more` | `{ robot: "openarm_sim", instances: [{ instance_id: "alpha" }] }`, or the entry alone, `{ robot: "openarm_sim" }`, saying how every copy of the option is set up | the listed copies start, and `--join openarm_sim:bravo` names another | `stack join openarm_sim:charlie`, `stack remove charlie` |

An option's fragment declares axes of its own. A robot's fragment declares
its robot commander, its recorder and its camera rig, and an OpenArm's its
model and its brain, selected per copy with `with:` in the file or
`--with` on `stack join`; a simulation's fragment declares its scene
commander, selected with `--with` at launch. A launcher
whose `robot` axis is `one` reaches the robot's axes with `--with` at launch
too.

A launcher cannot pre-select an axis a fragment on a `one` axis declares:
an entry on a `one` axis takes no `with`, and a launch word is what selects a nested axis.
What must serve by default and still let a launch switch off is therefore
a `one` axis of its own, deployed by the file that declares it, with a
`none` option whose fragment deploys nothing: `simulation_mcp.json5`
declares `robot_control`, the robots' MCP endpoint with the framework's
beside it, `world_control`, the simulated world's, and `stack_commander`, the
stack's commander, the headset unless a launch word selects the Waldo
commander, that way; `--with robot_control=none`,
`--with world_control=none` and `--with stack_commander=none` turn them off.
`physical.json5` declares `workflow_control`, the workflow director and
the workflows' endpoint, that way too, and `--with workflow_control=none`
turns it off. What must serve in every launch is a `one` axis with a single
option, deployed by the file: `simulation_mcp.json5` declares
`workflow_control` that way, so no launch word turns the workflows off and
the axis adds no combination to the launcher. The
other launchers declare `robot_control` and `stack_commander` as
`zero_or_one` axes, and `--with robot_control` and `--with xr_commander`,
or in the launchers whose robots stand in Waldo (`openarm_simulation`,
`so101_simulation` and `botshare_simulation`) `--with waldo_commander`, turn
them on;
`so101_simulation.json5` declares `workflow_control`
the same way, and `--with workflow_control` turns it on.
Every launcher that runs robots declares a `robot_control` axis and lists
each robot on `robot_control_inst` under the option that selects the robot;
the rig's consumer rule and the recorder's trigger rule name the axis. Each
also declares a `stack_commander` axis, one commander for the stack, the
headset or, in the launchers whose robots stand in Waldo, the Waldo
commander, which leads from the operator's tracked hands and from the stick
of Waldo's drive panel: every arm robot whose `robot_commander` is `none`
pairs its arms into it, every base whose `navigator` is `none` pairs its
base, and each hand and the stick drive one of them at a time. Waldo's
drive panel, with its stick, shows once `drive_controls` is listed in the
plugins of Waldo's fragment,
[simulation/fragments/waldo.json5](simulation/fragments/waldo.json5).

## Launchers

[simulation/simulation.json5](simulation/simulation.json5) stands a simulation and nothing else: the engine and its viewer, no robot, on the machine the launch is sent to. It declares no robot axis, so nothing joins it. Five more run robots as copies, each named, its ids minted under its name: `alpha_left_arm_inst`, `alpha_backbone_inst`, `alpha_commander_inst`. [physical.json5](physical.json5) is the physical robots: it lists no robot, every robot is named at launch with `--join OPTION:NAME` or joined by name and placed on the machine its hardware is wired to, it deploys the workflow director and the workflows' MCP endpoint, which `--with workflow_control=none` switches off, `--with robot_control` serves the robots' MCP endpoint and the framework's, where a client halts the stack, and `--with xr_commander` runs the stack's headset. [openarm_simulation.json5](openarm_simulation.json5) runs one simulation, Waldo unless a launch word selects another, and one robot, `alpha`, a simulated OpenArm v2 with the browser commander; `--join OPTION:NAME` names another at launch, `--with robot_control` serves the robots' and the framework's endpoints, `--with xr_commander` runs the headset and, under Waldo, `--with waldo_commander` runs the Waldo commander, which leads from the operator's hands, in its place. [so101_simulation.json5](so101_simulation.json5) is the same launcher with another robot first: `alpha` is a simulated SO-101 with no commander of its own, which launches on a machine with no SO-101 hardware. [botshare_simulation.json5](botshare_simulation.json5) runs one simulation, Waldo unless a launch word selects another, and one robot, `alpha`, a simulated botshare base; `--join OPTION:NAME` names another base at launch, `--with robot_control` serves the robots' and the framework's endpoints, `--with xr_commander` runs the headset and, under Waldo, `--with waldo_commander` runs the Waldo commander, which leads alpha from the stick of Waldo's drive panel once `drive_controls` is listed in the plugins of Waldo's fragment, in its place. [mcp/simulation_mcp.json5](mcp/simulation_mcp.json5) is `openarm_simulation` with the botshare base beside its robots, the MCP endpoints and the headset deployed, no robot listed and every robot driven over MCP and from the headset by default, or every arm robot from the operator's hands and every base from the stick of Waldo's drive panel, once `drive_controls` is listed in the plugins of Waldo's fragment, with `--with waldo_commander`: its bare launch is the simulation, the headset and four endpoints alone, one per family: the framework's, the workflows', the simulated world's and the robots'. Its entries for the simulated arm robots state the rendered rig and no commander of its own (`robot_commander` `none`), and the base's entry the rendered rig and no navigator, for every copy of the option, so a robot named at launch, a robot joined later and a robot added over MCP alike are listed on the robots' endpoint and paired into the headset, on the same URL when the join returns. The framework's endpoint comes with the robots' and adds and removes the file's three robots, each with the features its option offers, such as the OpenArm's brain, up to four on the stack, each robot and each feature on the machine of the federation the client names, and the simulated world's endpoint runs beside them from the file's `world_control` axis, where `workspace.stand_at` stands an added robot at a work surface. The endpoints, adding a robot over MCP, the client setup and the move to the real robots are in the [MCP guide](mcp/README.md).

The robot options are the two OpenArm fragments, `openarm` (physical) and
`openarm_sim` (simulated), each standing the model its `model` axis
selects, named by a physical copy and an `openarm_v2` for a simulated one
unless its `with` or `--with openarm_v1` says otherwise, the two SO-101
fragments, `so101` (physical) and `so101_sim` (simulated), and the botshare
base's, `botshare_sim` (simulated). A fragment writes only the
instances it deploys, so the connections between a robot and the stack are
written in the launcher under the option that selects the robot. The
stack's MCP server reads one clock, so a stack under MCP is real or
simulated: the physical robots are options of `physical.json5` and the
simulated robots of the simulation launchers: the OpenArm and the SO-101 of
`openarm_simulation.json5`, `so101_simulation.json5` and
`simulation_mcp.json5`, where an SO-101 joins beside an OpenArm in one
simulation, and the botshare base of `botshare_simulation.json5` and
`simulation_mcp.json5`. The [OpenArm guide](openarm/README.md) and the
[SO-101 guide](so101/README.md) cover the hardware and commander setup:

```sh
peppy stack launch openarm_simulation --with mujoco,xr_commander            # MuJoCo, alpha under the browser panel, the stack's headset
peppy stack remove alpha                                                    # the simulation keeps running
peppy stack join openarm_sim:bravo --with robot_commander=none              # bravo, led by the headset
peppy stack launch openarm_simulation --with waldo_commander,alpha.robot_commander=none   # alpha led by the operator's hands on Waldo's page
peppy stack list
peppy stack launch so101_simulation                                         # Waldo and one SO-101
peppy stack launch so101_simulation --with mujoco                           # the same robot, alone in MuJoCo
peppy stack launch so101_simulation --with isaac_sim
peppy stack launch openarm_simulation --join so101_sim:charlo               # alpha and an SO-101 named at launch
peppy stack join so101_sim:delta                                            # another SO-101 beside them
peppy stack launch botshare_simulation                                      # Waldo and one botshare base
peppy stack launch botshare_simulation --with waldo_commander               # the base driven from the stick of Waldo's drive panel, once Waldo's fragment lists drive_controls
peppy stack launch botshare_simulation --with isaac_sim,xr_commander        # the base in Isaac Sim, driven from the stack's headset
peppy stack launch simulation                                               # a simulation with no robot
peppy stack launch physical                                                 # a new stack with no robot: the workflow director and the workflows' endpoint
peppy stack join openarm:alpha@jetson-1 --with openarm_v2                   # alpha on the machine jetson-1
peppy stack join so101:bravo
peppy stack launch simulation_mcp                                           # Waldo and the four endpoints, no robot
peppy stack launch simulation_mcp --join openarm_sim:alpha                  # alpha, an OpenArm v2 over MCP
peppy stack launch simulation_mcp --join openarm_sim:alpha,so101_sim:charlie   # alpha and an SO-101 over MCP
peppy stack launch simulation_mcp --with waldo_commander --join openarm_sim:alpha,so101_sim:charlie   # the same, led by the operator's hands
peppy stack join openarm_sim:bravo                                          # a second OpenArm, listed on the same URL when the join returns
peppy stack join openarm_sim:echo --with ai_brain_vla@cn-gpu-box            # an OpenArm here, with ai_brain_vla on cn-gpu-box in place of its router brain
peppy stack join so101_sim:delta                                            # an SO-101, its arm and wrist camera on the same URL
```

A simulation stands a robot when it holds the robot's model in its scene and
drives that model's limbs for the robot's backbone. Every simulation stands
any number of robots at once, of any model in its catalogue, each joined
copy bringing its own, and each standing clear of the others. Waldo and
Isaac Sim place and move them through the scene contract; MuJoCo composes
its scene from the models standing in it.

These are separate sessions. **Launch replaces the current stack.** Complete
the [hardware and commander setup](openarm/README.md) before launching. Waldo,
the applier of worlds of `world_control` and both brains of an OpenArm are
nodes of the private node repository
([Options that need the private node repository](#options-that-need-the-private-node-repository));
MuJoCo and Isaac Sim are in nodes-hub. Every OpenArm of `simulation_mcp` has the router brain, which
calls its models through an OpenAI-compatible API, with
`OPENAI_COMPATIBLE_API_BASE` and `OPENAI_COMPATIBLE_API_KEY`, or at Google's
API, with `GEMINI_API_KEY`, as the shell that launches exports: a launch of it
that can start an OpenArm is refused when the shell holds neither set, or
one of the two API variables without the other
([mcp/README.md](mcp/README.md)). Beside it runs the task director, which
runs a task given in words on the robot with `ANTHROPIC_API_KEY`, or through
the same API, and refuses each task with `GEMINI_API_KEY` alone. The task
director's node is in the private node repository too, so an OpenArm of
`simulation_mcp` has it by default and joins without it, with public nodes
alone under MuJoCo or Isaac Sim, with the word `vlm_router_brain`
(`--with mujoco,world_control=none,alpha.vlm_router_brain --join
openarm_sim:alpha`, or `peppy stack join openarm_sim:bravo --with
vlm_router_brain`) or, from an MCP client, the `stack.join` feature
`router_brain`; such a launch adds `--no-prebuild`, as the launch otherwise
builds the director for later joins. The router brain of a physical OpenArm
runs on the same models and takes the same two sets, from the shell that
joins the robot or from the shell that launched `physical`
([openarm/README.md](openarm/README.md#manipulation-workflows-on-a-physical-openarm-v2)).
Run join and remove on the coordinator, locally or with
`--core-node NAME`. A copy runs on the machine its name is placed on:
`OPTION:NAME@CORE_NODE` on `stack join` and on `--join`, and `--place
NAME@CORE_NODE` for a copy the launcher's file lists, else the
coordinator. A part of a copy, the instances one of its own axes brings,
runs where the word that selects it says: `--with ai_brain_vla@cn-gpu-box`
on `stack join`, `--with NAME.ai_brain_vla@cn-gpu-box` at launch, and runs
with the rest of the copy when the word names no machine. All
participating daemons must use the same Peppy version and workspace. See
[federation](https://docs.peppy.bot/advanced_guides/federation/) for
discovery and host setup.

| Axis | Declared by | Options |
|---|---|---|
| `simulation` | `simulation.json5`, `openarm_simulation.json5`, `so101_simulation.json5`, `botshare_simulation.json5` and `simulation_mcp.json5` (`one`) | `waldo` (deployed), `mujoco`, `isaac_sim`; `simulation.json5` offers the two that answer scene calls |
| `robot_control` | `simulation_mcp.json5` (`one`), `physical.json5`, `openarm_simulation.json5`, `so101_simulation.json5` and `botshare_simulation.json5` (`zero_or_one`) | `robot_control`: the robots' MCP endpoint on port 8900, one server every robot is listed on with its moves; deployed by `simulation_mcp.json5`, where `none` switches it off, and turned on elsewhere with `--with robot_control`. The server reads the simulation's clock in the simulation launchers and wall time in `physical.json5`. The option also deploys the framework's MCP endpoint on port 8903, where a client reads the fleet of the stack, halts the stack and clears the halt; in `simulation_mcp.json5` a client also adds and removes the file's robots there, up to four, and the other launchers leave its `stack` target vacant |
| `world_control` | `simulation_mcp.json5` (`one`) | `world_control` (deployed): the simulated world's MCP endpoint on port 8902, bound to the simulation and to the applier of worlds, `sim_harness_inst`, which runs workflows through the director of the `workflow_control` axis; requires `waldo`. `none` switches it off |
| `workflow_control` | `simulation_mcp.json5` and `physical.json5` (`one`), `so101_simulation.json5` (`zero_or_one`) | `workflow_control`: the workflow director, `workflow_director_inst`, and the workflows' MCP endpoint on port 8904, where a client checks workflows and runs them on the robots. In `simulation_mcp.json5` it is the one option of the axis, deployed, so every launch runs it, under every engine, with the world's endpoint and without it. `physical.json5` deploys it, and `none` switches it off. `so101_simulation.json5` turns it on with `--with workflow_control`. The director reads the simulation's clock in `simulation_mcp.json5` and `so101_simulation.json5`, and wall time in `physical.json5`. The director of `simulation_mcp.json5` allows the skills of the brain of a robot, `item_perception:v1` and `item_manipulation:v1`, and no `limb_motion:v1`. The directors of `so101_simulation.json5` and `physical.json5` allow `limb_state:v1` and `limb_motion:v1` beside the skills: an SO-101 has no brain, so a workflow reads it through `limb_state` and moves it through `limb_motion` alone, and an OpenArm v2 with its camera rig and a brain answers the skills |
| `stack_commander` | `simulation_mcp.json5` (`one`), `physical.json5`, `openarm_simulation.json5`, `so101_simulation.json5` and `botshare_simulation.json5` (`zero_or_one`) | `xr_commander`: the stack's teleoperation headset, `headset_inst`, its page on HTTPS port 4443; every arm robot whose `robot_commander` is `none` pairs its arms and grippers into it, and every base whose `navigator` is `none` its base; it drives one at a time, the robot chosen on its page (until one is chosen, the first robot that paired, which it keeps until that robot leaves). It holds the robot lease of the robot a person drives, while a hand drives it, through the last release burst, of a hand or of the base, and while a posture move of its own runs, so a program that asks the stack before it moves never takes that robot from the person. Under Waldo it holds the cameras of the robot it drives at their own rate through the simulation's `sim_sensor_streams`, which renders a camera that no client holds at 1 Hz. `simulation_mcp.json5` deploys it and `none` switches it off; the other launchers turn it on with `--with xr_commander`. Its status panel floats above its camera panels and shows the link state, the chosen robot and who holds it, each hand, the base, posture and recorder outcomes, and the drivers' alerts and motor health. `waldo_commander`, offered by `openarm_simulation.json5`, `so101_simulation.json5`, `botshare_simulation.json5` and `simulation_mcp.json5`: the Waldo commander, `waldo_commander_inst`, under Waldo alone, which leads from the operator's tracked hands; Waldo's "Start camera" panel tracks each hand on the webcam and gives its target, and every arm robot whose `robot_commander` is `none` pairs into it, an OpenArm its arms and grippers by side and an SO-101 its arm and gripper into the right hand; it drives the robot chosen on the panel, which offers the robots it drives. Every botshare base whose `navigator` is `none` pairs its base into it, and the stick, the arrow keys and a gamepad of Waldo's drive panel drive the base chosen on that panel; the panel shows once `drive_controls` is listed in the plugins of Waldo's fragment. It holds the robot lease of each robot it drives, taken at a hand's first target for the robot or at the stick's first deflection of its base, when it stops the moves in flight on the robot, and released once neither the hands nor the stick drive the robot and the last release burst on it ended. The four launchers select it with `--with waldo_commander`; a launch under another simulation is refused |
| `scene_commander` | Isaac Sim and Waldo | `web_scene_commander`: edits the simulation's scene and lists its spawned objects; on Waldo it also edits the scene's lighting, daylight and materials, and it shows a camera panel when a rendered rig runs |
| `robot` | the five launchers with robots (`zero_or_more`) | `openarm_sim` and `so101_sim` in `openarm_simulation.json5`, `so101_simulation.json5` and `simulation_mcp.json5`; `botshare_sim` in `botshare_simulation.json5` and `simulation_mcp.json5`; `openarm` and `so101` in `physical.json5` |
| `model` | an OpenArm | `openarm_v1` or `openarm_v2`, the robot's model id, named by the copy on hardware, `openarm_v2` unless named in a simulation: the initializer that names the model, written in place, and the `model` argument of the drivers, the backbone and the commanders; on a physical robot the file sets a v1's frames and CAN interfaces on its drivers |
| `robot_commander` | an OpenArm | `web_commander` (deployed), `ker_commander` on a v2 alone, and `none`, no commander of its own: the stack's commander, the headset or the Waldo commander, leads the robot when the stack runs one, and actions alone drive it otherwise. The axis declares `role: "robot_commander"`, so the fleet listing gives the option of a copy as the robot commander of that robot, which drives it outside the leases; while the stack is halted, the backbone holds the robot and drops what the commander streams |
| `robot_commander` | an SO-101 | `so101_leader` (deployed by `so101`) and `none` (deployed by `so101_sim`), no commander of its own: the stack's commander, the headset or the Waldo commander, leads the arm with its right hand when the stack runs one, and actions alone drive it otherwise. The axis declares `role: "robot_commander"`, as on an OpenArm |
| `recorder` | the robot | `lerobot_recorder`; needs a trigger: the record button of the browser panel or of the stack's headset leading the robot, or `recorder.record_episode` on the `robot_control` endpoint, where the recorder is listed whenever the stack serves it; an SO-101 has the headset's button and the endpoint |
| `camera_rig` | the robot | `cameras` on a physical robot, `cameras_sim` on a simulated one, an OpenArm's on a v2 alone, whose model places the cameras; either gives a v2's backbone the chest camera's geometry for its workspace answers; requires a consumer: a recorder, the `robot_control` endpoint, which lists the cameras, the stack's headset leading the robot, on a v2 the brain, which looks through the chest camera, or on a botshare base its navigator, which reads the camera into its grid |
| `brain` | an OpenArm | `ai_brain_vla`, whose models run on the GPU of its machine, and `vlm_router_brain`, whose models are hosted vision-language models, both nodes of the private node repository, and on a simulated OpenArm `task_director`, the router brain with the task director beside it; the tools of either are listed under the robot's name on the `robot_control` endpoint, and either runs on the copy's machine, or on the machine its word names (`ai_brain_vla@cn-gpu-box`). `simulation_mcp.json5` gives every `openarm_sim` copy `task_director` from its entry, the router brain with one of two sets from the shell that launches, `OPENAI_COMPATIBLE_API_BASE` and `OPENAI_COMPATIBLE_API_KEY`, or `GEMINI_API_KEY`, and the director `ANTHROPIC_API_KEY` before them, so both run on the coordinator. `physical.json5` gives the `vlm_router_brain` of an `openarm` copy the same models and the same two sets, from the shell that joins the robot or the shell that launched, so that brain runs on the coordinator too |
| `navigator` | a botshare base | `base_navigator`: the base's navigator, `navigator_inst`, which drives the base to a pose, or through poses in their order, around what its rendered camera and its swept lidar see, follows a path a caller gives, turns the base in place and drives it straight, on `base_navigation`'s goals, and plans the path of a navigation with nothing moved; it runs a navigation, a follow_path and a compute_path in map on the room mapper's loaded map and its zones, and leads the base on `drive_link`, the backbone pairing into it; it requires `cameras_sim` or `lidar_sim`, whose sensors its grid reads, and its tools are listed under the robot's name on the `robot_control` endpoint. `none` (deployed) runs none |
| `lidar_rig` | a botshare base | `lidar_sim`: the base's swept RPLIDAR S3, the relay `lidar` that streams its scans on `lidar_2d`; it requires a consumer: the room mapper, which maps from its scans, or the navigator, whose grid reads them. `none` sweeps none, as a swept lidar costs the simulation its rays: `botshare_simulation.json5` deploys `none`, and `simulation_mcp.json5` gives its base `lidar_sim` |
| `mapper` | a botshare base | `room_mapper`: the base's room mapper, `mapper_inst`, which maps the rooms the base drives in from the lidar's scans, saves the maps by name with the keepout and speed zones of each and keeps the base localized in the loaded one; it requires `lidar_sim` and the `robot_control` endpoint, which lists its tools under the robot's name. `none` runs none: `botshare_simulation.json5` deploys `none`, and `simulation_mcp.json5` gives its base `room_mapper` |

A copy selects one option per axis of its robot. `stack resolve` previews a
launch and each copy it names, in order, without starting nodes:

```sh
peppy stack resolve openarm_simulation --with mujoco
peppy stack resolve physical --join openarm:bravo --with xr_commander,bravo.openarm_v2,bravo.robot_commander=none,bravo.lerobot_recorder
peppy stack resolve physical --join openarm:bravo --with bravo.openarm_v2,bravo.robot_commander=none,bravo.cameras,bravo.vlm_router_brain,bravo.motion_planner
peppy stack resolve simulation_mcp --join so101_sim:charlie --with web_scene_commander
peppy stack resolve so101_simulation --join so101_sim:charlo
peppy stack resolve simulation_mcp --join so101_sim:delta
```

### Options that need the private node repository

Four options deploy a node of `private-nodes-hub`, the private node
repository of Peppy. Peppy registers the public repositories by itself, and
reads the private one only where someone registered it.

| Option | Axis | Node |
|---|---|---|
| `waldo` | `simulation` | `waldo` |
| `world_control` | `world_control` of `simulation_mcp.json5` | `sim_harness` |
| `vlm_router_brain` | `brain` of an OpenArm | `vlm_router_brain` |
| `ai_brain_vla` | `brain` of an OpenArm | `ai_brain_vla` |

With access to the repository, register it once, then refresh:

```sh
peppy repo add git@github.com:Peppy-bot/private-nodes-hub.git --ref '@{peppy-release}' --id 2000
peppy repo refresh
```

With the public repositories alone, a launch or a join that selects one of
these options is rejected before it builds anything, and names the node that
no registered repository publishes:

```
Launch failed (rejected):
  - deployment vlm_router_brain:v1:
  - Dependencies missing from nodes cache (...): vlm_router_brain:v1. Run `peppy repo refresh` or add the missing nodes to a configured repository.
```

`peppy stack resolve` of such a selection succeeds, and its report names the
node: `link rules not checked, 1 manifest(s) unavailable: vlm_router_brain:v1
(not in the nodes cache)`.

An OpenArm runs without a brain: its `brain` axis is `zero_or_one`, and
`openarm_simulation.json5`, `so101_simulation.json5` and `physical.json5`
select none. These launches need the public repositories alone:

```sh
peppy stack launch openarm_simulation --with mujoco                                   # an OpenArm v2 in MuJoCo, with its browser panel
peppy stack launch openarm_simulation --with mujoco,robot_control,alpha.cameras_sim   # the same, its moves and its cameras on the robots' MCP endpoint
peppy stack launch so101_simulation --with mujoco
peppy stack launch physical                                                           # then each robot joins
peppy stack join openarm:alpha --with openarm_v2
```

`simulation_mcp.json5` gives every OpenArm the router brain from its entry,
and its launch builds that brain. So with the public repositories alone its
launch is rejected, naming `vlm_router_brain:v1`, under MuJoCo and without
the world's endpoint too (`--with mujoco,world_control=none`).
`--no-prebuild` launches it without that build: an SO-101 then joins, and
the join of an OpenArm is rejected as above.

### What a copy can change

A copy reaches the stack's instances in three ways: the rendered camera rig
turns the simulation's rendering on, written in the launcher under the
robot's option, or at the top level in `simulation_mcp`; the copy's
instances pair into the simulation's limb and camera slots, which hold any
number of pairs, written in the robot's own fragments; and they join the
sets the MCP endpoint's targets declare, with `add_links` on
`robot_control_inst` under the robot's option. Copies deployed together must agree on
every field they both write. A copy named on the command line is composed as
a join, `--join OPTION:NAME` at launch and `stack join OPTION:NAME` later
alike, so a robot you can name at launch is a robot you can join later. Such
a copy may write to a stack instance only what already runs there, its pairs
and its set members aside; one that would change a running instance any
other way is refused, naming the instance and each field that differs. A
join therefore cannot turn rendering on: rendered cameras are selected by a
word on a copy the file lists (`--with alpha.cameras_sim`) or by the
launcher itself, as `simulation_mcp` does. A robot joined to a plain
`openarm_simulation`, `so101_simulation` or `botshare_simulation` has no
rendered camera, an SO-101's `wrist` included, while one joined to
`simulation_mcp` has its rig and motion planner; a v1 OpenArm joins it with
`--with openarm_v1,camera_rig=none,vlm_router_brain`, the router brain alone,
as the task director needs the rendered rig. The [planner](.github/scripts/launcher_combinations.py) reports such
copies as file-only.

### How a robot reaches a simulation

A simulated robot is the same nodes as a physical one, the initializer, the
backbone and its commander, with the simulation standing its limbs: it has
no driver node, and a simulated SO-101 no follower, the engine playing the
follower role toward the backbone. The initializer, which the `model` axis
deploys on an OpenArm, runs on every robot. Its `model` argument is the model
id verbatim, `openarm_v1`, `openarm_v2`, `so101` or `botshare_base`; it answers
`robot_identity`, `robot_guide` and `robot_ready`, and joins the simulation
through the `simulation_robot` contract, naming the copy the robot runs as and
the model to stand, with the model's URDF and SRDF. `robot_guide` answers
the park state of each arm in the model's SRDF. On hardware its `simulation` slot is vacant and its `limbs` slot links the
robot's drivers.

A backbone names its downstream links after its limbs: `left_arm`,
`right_arm`, `left_gripper` and `right_gripper` on an OpenArm, `arm` and
`gripper` on an SO-101, on hardware and in simulation alike. On hardware
each pairs with a driver; in a simulation each pairs into one of the
simulation's pairing slots, one per kind of pair and each holding any
number of pairs: `arms`, `grippers`, `rgb_cameras`, `rgbd_cameras` and
`bases`, which takes a base's wheels as one pair. A
pair's robot is its copy, a limb pair's limb is the backbone link it comes
from, and a camera pair's camera is its relay's name in the copy
(`wrist_left`, `wrist`), so a stack holds as many robots as its machines can
run, of any model. The simulation stays up when a robot is removed;
`stack reset` stops everything. A physical robot reads wall time and a
simulated one the simulation's clock, and the stack's MCP server reads one
clock, so the physical robots have a launcher of their own,
`physical.json5`, and the simulation launchers offer the simulated robots.
A simulated robot has no motors to report on, so the web and XR panels and
the robots' endpoint show no motor health for it.

| Robot | Rendered cameras its `camera_rig` axis offers |
|---|---|
| OpenArm v1 | None: the simulations render a rig on v2 links only, so `cameras_sim` on a v1 is refused |
| OpenArm v2 | `wrist_left`, `wrist_right`, `chest` |
| SO-101 | `wrist` |
| botshare base | `base_camera` (`cameras_sim`), a depth camera |

Waldo opens on the scene `default`, which stands no robot of its own, and
Isaac Sim an empty stage; every robot brings the model its fragment names. A
rendered camera rig is one robot's, and every engine renders one per robot
that selects it.

Isaac Sim requires a supported NVIDIA GPU. XR requires a reachable HTTPS
endpoint and a headset for operator control.

Each simulation fragment declares the clock domain `simulation`, supplied by
`simulation_inst`; a simulated robot's own instances declare it where they
are written, the launcher binds the commander, recorder and brain the robot
shares with its physical twin under the robot's option, and the simulation
launchers bind the MCP server and the stack's headset the same way. The
binding travels in the launch, so a
daemon runs a simulated robot and a physical one at the same time and needs no
flag and no restart to switch between them. `peppy clock list` shows the
domains a federation is running and what reads each one.

### Per-copy arguments

Colocated copies need distinct hardware interfaces and dataset directories,
and a copy whose URL must be known in advance needs a port of its own: the
browser panel and the MCP servers prefer their port and take another when it
is held, reporting the one they took. A copy's `arguments` in the file, or
`--set-arguments` on join, override its instances' arguments by the id
written in the fragment; `with` and `arguments` written on the entry itself
apply to every copy of the option, the ones it lists and the ones a join
adds, each copy's own winning per axis and per argument, and an entry or a
copy may carry `adjustments` with the fragment verbs, run after the
launcher's adjustments and before the copy's arguments. At launch,
`--with alpha.robot_commander=none` selects the axis of a copy the file
lists or the launch names. Values are
JSON5; the order of application is fragment values and adjustments, launcher
adjustments, the entry's then the copy's adjustments, then the entry's
arguments and the copy's over them. The [OpenArm guide](openarm/README.md#commanders-recording-and-cameras)
shows a second physical v2 on one host taking its own CAN bindings,
commander port and dataset directory. The launch
snapshots its launcher and fragment files; edits take effect on the next
launch.

## SO-101

The physical SO-101 is the `so101` option of `physical.json5`: one copy runs
the follower, the initializer, the backbone and the leader arm as its
commander, its ids under the copy's name (`alpha_follower_inst`,
`alpha_init_inst`, `alpha_backbone_inst`, `alpha_commander_inst`); the
[setup guide](so101/README.md) covers the host prerequisites. A workflow of
the `physical` stack binds an SO-101 that joins with `robot_commander=none`:
a run binds no robot that has a robot commander of its own. An SO-101 has
no brain, so the workflow reads its arm and its gripper through
`limb_state` and moves them through `limb_motion`, and it answers no
`item_manipulation`.

```sh
peppy stack launch physical
peppy stack join so101:alpha
peppy stack launch physical --with xr_commander                                     # the stack's headset
peppy stack join so101:alpha --with robot_commander=none,lerobot_recorder,cameras   # led by the headset
peppy stack launch physical --with robot_control                                    # the robots' MCP endpoint
peppy stack join so101:alpha --with robot_commander=none,cameras                    # driven over MCP, its camera served
```

The simulated SO-101 is the `so101_sim` option of `openarm_simulation`,
`so101_simulation` and `simulation_mcp`, and the robot
`so101_simulation.json5` lists as `alpha`. It runs the same
initializer and backbone with the simulation in the follower's place, and
comes up with no commander of its own, so it needs no SO-101 hardware:
actions drive it, and the stack's commander, the headset or the Waldo
commander, leads it with the right hand when the stack runs one. Its other
commander is `so101_leader`, a real leader arm driving the simulated
follower. The stack's `robot_control` endpoint
lists the arm's moves under either, and with `cameras_sim` the rendered
`wrist` camera:

```sh
peppy stack launch so101_simulation                                         # Waldo and one SO-101
peppy stack launch so101_simulation --with mujoco                           # the same robot, alone in MuJoCo
peppy stack launch so101_simulation --with isaac_sim
peppy stack launch so101_simulation --with robot_control,alpha.cameras_sim
peppy stack launch so101_simulation --with xr_commander                     # alpha led by the stack's headset
peppy stack launch so101_simulation --with waldo_commander                  # alpha led by the operator's right hand on Waldo's page
peppy stack join so101_sim:charlo                                           # an SO-101 beside the copies already standing
```

Over MCP a model drives the SO-101's arm and gripper, sees through its
camera and learns where its design lets it work by the robot's name on
`http://127.0.0.1:8900/robot_control/v1/mcp`, and, on `simulation_mcp`,
moves its base through the `simulation` endpoint.

## The simulated botshare base

The simulated mobile base is botshare.ai's OpenAMRobot 2.0 base, the
`botshare_sim` option of `botshare_simulation`, which lists it as
`alpha`, and of `simulation_mcp`, which stands it beside the arm robots.
Every simulation stands its model, a chassis on two driven hub-motor wheels
and four casters with a Gemini 336L depth camera at its front and the body of
an RPLIDAR S3 lidar. It runs the initializer and its backbone,
`botshare_backbone`, which drives the wheels on the simulation's `bases` slot,
places each base_motion goal by the robot's tree of frames, moves the base for
it and follows its leader on its `leader_base` slot, within the limits
botshare runs the robot at. The stack's
`robot_control` endpoint lists its moves, its odometry and the robot stop,
with `cameras_sim` the rendered `base_camera`, which needs that endpoint or
the navigator to consume it, and with `base_navigator` the navigator's
tools. With `lidar_sim` the base sweeps its lidar, which needs the room
mapper or the navigator to consume it, and with `room_mapper` the room
mapper maps the rooms the base drives in from the lidar's scans, saves
the maps by name and keeps the base localized in the loaded one, its tools
listed on that endpoint. The navigator, `base_navigator`, drives the base to
a pose, or through poses in their order, around what that camera and that
lidar see, and follows a path a caller gives clear of the same, leading the
base on the backbone's `leader_base` slot, so it needs `cameras_sim` or
`lidar_sim`. It plans the path of a navigation with nothing moved, and runs
a navigation, a follow_path and a compute_path in map on the room mapper's
loaded map and its zones:

```sh
peppy stack launch botshare_simulation                                         # Waldo and one base, alpha
peppy stack launch botshare_simulation --with mujoco                           # the same base in MuJoCo
peppy stack launch botshare_simulation --with isaac_sim
peppy stack launch botshare_simulation --with robot_control                    # alpha over MCP
peppy stack launch botshare_simulation --with robot_control,alpha.cameras_sim  # alpha over MCP, its camera served
peppy stack launch botshare_simulation --with robot_control,alpha.lidar_sim,alpha.room_mapper  # alpha over MCP, mapping rooms with its lidar
peppy stack launch botshare_simulation --with robot_control,alpha.cameras_sim,alpha.base_navigator  # alpha over MCP, its navigator driving it
peppy stack launch botshare_simulation --with robot_control,alpha.lidar_sim,alpha.room_mapper,alpha.base_navigator  # its navigator driving it in the room mapper's map
peppy stack join botshare_sim:bravo                                       # a base beside alpha
peppy stack launch simulation_mcp --join botshare_sim:india               # a base over MCP beside the arm robots, its camera served, its room mapper mapping with its lidar
peppy stack join botshare_sim:hotel                                       # a base beside the copies already standing
```

## Inspecting and testing

```sh
peppy stack resolve openarm_simulation --with mujoco,xr_commander --join openarm_sim:bravo --with bravo.robot_commander=none
peppy repo index --check .
python3 -m unittest discover -s .github/scripts -p 'test_*.py'
```

Resolve prints the flat plan and adjustment report, one `copy NAME:` line per
copy. Its report says explicitly when missing cached node manifests leave
link rules unchecked; run `peppy repo refresh` with the matching node
repositories registered for those checks. The CI combination planner
requires `peppy` on PATH.

The [workflow](.github/workflows/tests.yml) enumerates every state of every
axis, the fragments' own axes included: the launcher's own axes and each
listed copy's as launch words, each option an entry lists without a copy
named at launch with `--join`, and every copy a launcher can add as a join:
plain, the way an operator types it, and with its axes as join words. It validates every admitted combination
and launches a subset of the ones its runner can run, joining and removing
the planned copy: the launches that, between them, run every configured node
instance those combinations deploy and every pair of instances any of them
runs side by side, with every launcher launched at least once and every
robot joined plain at least once. The plan is split into shards, each a
job of its own that keeps together the launches of one launcher under one
simulation engine; the launches of a shard run one after the other on one
daemon, the stack reset between them. A pull request that
changes launcher files alone launches from the combinations whose resolved
plan differs from the base tree's; the run summary names every combination
left out and the launches that stand for it.

The peppy the workflow launches with, and the hub repositories it launches
against, come from the shared `hub-ci-peppy` action of the peppy repository:
every sibling hub at its branch named like the pull request's head branch
where it has one, and at its `main` otherwise. The run summary names the hub
commits that ran.

A joined copy comes up beside the copies the file deploys and the one the
launch names, so a launch of `simulation_mcp` under Waldo ends with a robot
on the stack's robots' endpoint, an arm robot paired into its headset,
and one of `openarm_simulation` with an SO-101 in the simulation. The
runner has no SO-101 hardware and no GPU, so of the simulated SO-101 it
launches the selections that open no device, the plain join and
`cameras_sim`, under Waldo and MuJoCo; `so101_leader` and Isaac Sim are
validated and skipped.
The headset launches on the runner like any node: it serves its page and
streams nothing until someone wearing a headset holds a grip. The Waldo
commander streams nothing until Waldo's panel tracks a hand. The launch job
holds the copy a launch names and the joined copy to the instances `peppy
stack resolve` previewed for them, every one of them running, so a plain
join that comes up under the fragment's default commander, where the
launcher's entry gives it another, fails the launch. The [skip
file](.github/unlaunchable-nodes.json5) lists the hardware the runner lacks,
and both brains of an OpenArm: they are nodes of the private node repository
whose image holds their source, so this public repository's CI resolves each
combination that selects one, holds it to the link rules and the daemon
scopes, and neither builds nor starts it. The launch job launches with
`--no-prebuild`, so no launch builds a brain for a later join either. The job
`public-hubs` holds the launches of an OpenArm that need the public
repositories alone to a daemon with no private repository, and a launch that
selects a brain there to its rejection.
Structural checks and runtime startup checks are separate results.

A launch or a join of a simulated robot returns only once the simulation
stands the robot. The launch job times each launch and join that stands a
robot, under Waldo and MuJoCo, and the run summary lists each wall time
against the stand budget of 174.5 s, `robot_initializer`'s setup budget
less the time it keeps for its leave report: cold for the first stand of a
model in an engine in the shard, when Waldo fetches the files of the model
that no earlier run fetched into its asset store on the shard's sticky disk,
and warm after it. The wall time also holds the images the command built
and the start of its other instances, so it is an upper bound of the stand.
The times are a report: they fail nothing.

## Configuration ownership

| Location | Owns |
|---|---|
| `physical.json5`, `openarm_simulation.json5`, `so101_simulation.json5`, `botshare_simulation.json5`, `mcp/simulation_mcp.json5`, `simulation/simulation.json5` | The simulation axis, the `robot_control` axis and, beside an arm robot, the `stack_commander` axis, the `workflow_control` axis of `physical.json5`, `so101_simulation.json5` and `mcp/simulation_mcp.json5` with the contracts that the director of the first two allows, the robot options, what the file deploys, the server's and the headset's clock, Waldo's headset panel and the commander its "Start camera" panel reads, and under each robot option the robot's connections to the stack: its listing on the `robot_control` endpoint, what the stack's headset and the Waldo commander reach of it, its commander's tuning, telemetry and clock, its recorder's rig, dataset and clock, its brain's clock and listing, its router brain's models and motion planner and, in `physical.json5` and `mcp/simulation_mcp.json5`, the launch variables of that brain, its motion planner's camera, clock and listing, and the simulation's rendering under its rig; the scope of the `stack` target of the framework's endpoint, which `physical.json5`, `openarm_simulation.json5`, `so101_simulation.json5` and `botshare_simulation.json5` leave vacant; `mcp/simulation_mcp.json5` also turns rendering on from the launch, serves the simulated world's endpoint, and gives the framework's endpoint the robots it can add, and `simulation/simulation.json5` declares no robot options at all |
| `openarm/fragments/openarm.json5`, `openarm_sim.json5` | One OpenArm each, physical or simulated: the four CAN drivers on a physical robot, a v2 set to a v1's frames and interfaces per model, the backbone, with the initializer as the other publisher of the tree it places each command's pose by, its leader sockets vacant until the file releases the ones the selected leader drives, or, under the stack's headset or, on a simulated robot, the Waldo commander, with `robot_commander` `none`, switched to pose mode and paired into that commander's slots by side, the model, robot commander, recorder, camera rig, brain and motion planner axes, the role of the robot commander axis, the model's `model`, the rig's consumer rule and the recorder's trigger rule |
| `botshare/fragments/botshare_sim.json5` | One simulated botshare base: the initializer, the backbone with every parameter of the base the model stands, the initializer as the other publisher of the tree it places each goal by, and its wheels on the simulation's `bases` slot, the transform server, the rig axis and the rig's consumer rule, the navigator axis, the backbone's pairing into the navigator and the navigator's rule for the rig, the lidar rig axis and its consumer rule, and the mapper axis, the mapper among the tree's publishers, its lidar rule and its caller rule |
| `botshare/fragments/base_navigator.json5` | The simulated base's navigator: its Nav2 1.5.2 values, each by the file and line that declares it, its clock, its links to the backbone, the initializer and the publishers of the robot's tree, and its adjustments that bind the rendered camera, the swept lidar and the room mapper of the axes that run them |
| `botshare/fragments/lidar_sim.json5`, `room_mapper.json5` | The botshare base's swept lidar, its relay on the simulation's `lidars` slot with its link to the initializer's `sensor_mounts`, and the room mapper that maps from it, with every parameter of slam_toolbox's mapping and Nav2's AMCL and where each comes from |
| `so101/fragments/so101.json5`, `so101_sim.json5` | One SO-101 each: the follower, or the simulation slots the backbone leads, the initializer, the backbone, which places each command's pose through the transform server, with its sockets vacant until the file releases the ones the selected leader drives, or, under the stack's headset or, on a simulated robot, the Waldo commander, with `robot_commander` `none`, switched to pose mode and paired into that commander's right slots, the axes, the role of the robot commander axis, the default commander, the rig's consumer rule and the recorder's trigger rule |
| `teleop/fragments/` | The stack's commanders, one per stack: the headset, `xr_commander.json5`, one `headset_inst`, its command rate and gripper opening, and the Waldo commander, `waldo_commander.json5`, one `waldo_commander_inst` on the simulation's clock reading Waldo's hand targets, with the rule that refuses it under another simulation; each for every robot the launcher pairs into it, what it reaches of a robot written in the launcher under the robot, and the backbone's pairs into it in the robot's file |
| `openarm/fragments/web_commander.json5`, `ker_commander.json5`, `so101/fragments/so101_leader.json5` | The leaders that stream, each its own commander node, the panel binding its record button and the panel and the KER writing `openarm_v1` under the robot's model; the robot file releases the backbone sockets the selected leader drives |
| `openarm/fragments/cameras.json5`, `cameras_sim.json5`, `so101/fragments/cameras.json5`, `cameras_sim.json5`, `botshare/fragments/cameras_sim.json5` | The physical and rendered camera rigs, each camera's link to the initializer's `sensor_mounts`, which gives the frame its pictures name, the headset's tuning of a physical one, and a rendered relay's control link to Waldo |
| `openarm/fragments/ai_brain_vla.json5` | The environment aware action layer beside a robot commander; the backbone refuses its goals while the headset streams the robot |
| `so101/fragments/motion_planner.json5` | An SO-101's motion planner, on the physical and the simulated SO-101 alike: its clearance, start tolerance and sampling, its map empty, and its links to the initializer and to the backbone |
| `openarm/fragments/motion_planner.json5` | A v2's motion planner, on the physical and the simulated OpenArm alike: its clearance, start tolerance, map, sampling and planning time, and its links to the initializer, which names the robot's model, and to the backbone, the chest camera left vacant until the launcher binds the rig's |
| `openarm/fragments/lerobot_recorder.json5`, `so101/fragments/lerobot_recorder.json5` | The family's recorder: its rate and the limbs it films |
| `simulation/fragments/` | The simulations, Waldo's `waldo_commander` slot vacant until a launcher that runs the Waldo commander binds it, the Isaac viewer, and the scene commander, which binds its lighting, daylight, materials and camera panels to Waldo |
| `common/fragments/none.json5` | The empty option, which deploys nothing, so an axis carrying it can be switched off |
| `mcp/` | The four MCP endpoints, the framework's (`fragments/framework_controls.json5`, with the scope of its `fleet` target), the robots' (`fragments/robot_control.json5`), the simulated world's (`fragments/world_control.json5`) and the workflows' with the workflow director (`fragments/workflow_control.json5`), the launcher whose robots are driven over MCP and from the stack's headset by default, and the guide to the endpoints and clients |

OpenArm's web commander references OpenArm interfaces, so its fragment
stays under `openarm/fragments/`. The stack's headset and Waldo commander are
shared by both robots, so their fragments sit under `teleop/fragments/`. The four MCP endpoints are served by the server built into peppy,
so their fragments sit together under `mcp/fragments/`, the workflow director in the fragment of
the endpoint that serves it. A launcher
whose command surface is MCP lives under `mcp/` and composes the same robot
and simulation fragments as the others. Any axis can carry the empty option,
so it sits under `common/fragments/`.

Fragment paths are relative to the file that names them: the launcher's directory for its options, the fragment's for the options of its own axes. A repository launcher can reference siblings, such as `../simulation/fragments/mujoco.json5`. The nearest valid `peppy_repository.json5` defines the boundary; parent traversal and symlinks must stay within it. Standalone launchers are confined to their own directory. A fragment file is named for the option that selects it, and a simulated variant of an option takes the `_sim` suffix: `openarm` and `openarm_sim`, `so101` and `so101_sim`, `cameras` and `cameras_sim`. An option that names several files names its own last: the `robot_control` option of each launcher names `framework_controls.json5`, then `robot_control.json5`.

After adding or moving a launcher, run `peppy repo index .` and commit the
index. Fragments use `launcher_fragment/v1` and are excluded from the
launcher index.

Conditions use OR within an option list and AND across axes. A fragment's
guards and constraints name its own axes and the launcher's; a launcher's
name the launcher's, and an entry under a robot option the robot's own
axes too. For example, `physical.json5` binds physical-driver alerts into
the stack's headset under its `openarm` option when the stack runs the
headset and the robot runs no commander of its own:

```json5
when: { stack_commander: "xr_commander", robot_commander: "none" }
```

The same condition syntax applies to adjustments and constraints. Shared
behavior uses one grouped condition; different argument values, such as v1/v2
hardware models or per-simulation dataset labels, have separate adjustments.

## Release requirements

Use a Peppy release whose launchers deploy options (`{ simulation: "waldo" }`
in `deployments`) and the matching nodes-hub release with the OpenArm nodes' `model`,
`sim_mujoco`, `sim_isaac`, the backbones whose downstream links carry
their limbs' names, the `xr_commander` that implements `headset` and the
`waldo_commander` that implements `drivable_robots`, leads the stick of
Waldo's drive panel (shown once Waldo's fragment lists `drive_controls`) and
holds robot leases, the Waldo release with the same
four pairing slots, the `headsets` slot its `headset_teleop` panel reads, the
`hand_targets` and `drive_targets` it implements and the `waldo_commander`
slot its `hand_teleop` panel and its drive panel's stick read, and the MCP hub release with
`robot_control:v1`, with refreshed repository entries for the scene
commander and Isaac viewer. Both brains of an OpenArm come from the
private-nodes-hub release, with Waldo and the applier of worlds.
Refresh repository caches after upgrading. Rebuild application nodes with the matching SDK.
