# MCP endpoints

The [MCP](https://modelcontextprotocol.io) endpoints of a stack are the
fragments under [fragments/](fragments/), which the launchers of this
repository compose on their own axes. The server built into `peppy` serves
exposures from the [MCP hub](https://github.com/Peppy-bot/mcp-hub), one
process and one port per deployment, each exposure at
`http://127.0.0.1:<port>/<name>/<tag>/mcp`. `peppy stack list` reports every
endpoint a running stack serves. The exposure documents are the whole
surface: what a client sees, its tool names, its prose and its policies are
written there, and this guide names them as the documents do. See the
[MCP exposure guide](https://docs.peppy.bot/advanced_guides/mcp/) for the
document format and the [repository README](../Readme.md) for the option
table and the copy semantics.

## The endpoints

A stack serves up to three endpoints, one per family of the MCP hub: a call to the framework, a call to the workflows and a call to a robot each go to their own endpoint, so the user and the model can always tell where a call goes. Every launcher with robots, `physical`, `openarm_simulation`, `so101_simulation` and `botshare_simulation`, serves the robots' endpoint and the framework's with `--with robot_control`; `physical` serves the workflows' endpoint in each launch that does not select `workflow_control=none`, and `so101_simulation` serves it with `--with workflow_control`.

| Family | Endpoint | Exposure | Bound to | Served by |
|---|---|---|---|---|
| Framework | `http://127.0.0.1:8903/framework_controls/v1/mcp` | `framework_controls:v1`: the stack of nodes that runs the robots: the fleet of the stack and the halt of the stack | the peppy daemon that started the server, within the scope the launcher gives each target | the four launchers with robots, with `--with robot_control`; each leaves the `stack` target vacant, so a client adds no robot there |
| Workflows | `http://127.0.0.1:8904/workflow_controls/v1/mcp` | `workflow_controls:v1`: the robots a workflow can bind, the check of a workflow, its runs, from their first stage or from a start stage, with their confirmations, suspensions, resumes, jumps to a stage and aborts, and the state and the journal of each run | the workflow director, `workflow_director_inst` | `physical`, unless the launch selects `workflow_control=none`, and `so101_simulation` with `--with workflow_control`; a run there calls `limb_state` and `limb_motion` |
| Robots | `http://127.0.0.1:8900/robot_control/v1/mcp` | `robot_control:v1`: every robot of the stack by name: who it is, its posture, arm and gripper moves, its limb state, a mobile base's moves and odometry, its cameras and their depth, where its design lets it work, its recorder, its motion planner and a mobile base's navigator and room mapper | each robot's initializer, backbone, rig, recorder, motion planner, navigator and room mapper | the four launchers with robots, with `--with robot_control` |

The three URLs are the stack's: the same for one robot or ten, and the same before and after any join or removal, so a client registers them once. A model reads one `instructions` block per endpoint. The framework's says it controls the stack of nodes, not the world and not the motion of a robot, and that a halt is not a motion and not a safety function; the robots' says it is the robots' own surface and names no other endpoint; the workflows' says it runs workflows on the robots, not the world, and moves a robot only through a run.

Each endpoint comes from an axis of the file that owns what it publishes:

- **The robots' endpoint** is the `robot_control` axis of every launcher with robots
  ([fragments/robot_control.json5](fragments/robot_control.json5)), selected with
  `--with robot_control`, one server
  for the whole stack, reading the simulation's clock in a simulation
  launcher and wall time in `physical.json5`. Every target of `robot_control:v1` is a set the
  robots fill, so the server takes no link of its own, and the launcher adds
  each robot's instances with `add_links` on `robot_control_inst`, under the
  option that selects the robot: its initializer for its identity and its
  sensor mounts, its transform server for the lookups in its tree of frames;
  on an arm robot its backbone for its limb state, its moves, where its
  design lets it work and, on an OpenArm, its collision readout, and its
  drivers on the physical robots for their motor health and alerts; on a
  mobile base its backbone for its base state and its moves, its
  navigator ([base_navigator](../botshare/fragments/base_navigator.json5))
  for its tools whenever it runs, and its room mapper
  ([room_mapper](../botshare/fragments/room_mapper.json5)) for its maps
  whenever it runs;
  so every robot of the stack is listed with what it is, how it stands and
  how a model moves it, under any commander; its
  recorder ([openarm](../openarm/fragments/lerobot_recorder.json5),
  [so101](../so101/fragments/lerobot_recorder.json5)) whenever it runs,
  so an episode starts over the endpoint under any commander; its motion
  planner ([openarm](../openarm/fragments/motion_planner.json5),
  [so101](../so101/fragments/motion_planner.json5)) whenever it runs; and
  the cameras of the rig
  ([cameras](../openarm/fragments/cameras.json5),
  [cameras_sim](../openarm/fragments/cameras_sim.json5)) whenever it runs,
  so a robot without a rig is listed with no camera. An OpenArm backbone's
  `robot.describe_workspace` and `robot.check_positions` judge what the
  chest camera sees from that camera's geometry: a v2's file binds its
  rig's chest camera to the backbone whenever the rig runs, the ZED Mini on
  hardware and the rendered camera in a simulation; without a rig, and on a v1, whose design carries
  no perception camera, the two tools check reach alone. An SO-101's one
  camera, `wrist`, is on its arm, so its design carries no perception camera
  and its two tools check reach alone. A join adds its robot's
  instances to the running server and a removal takes them out: the robot is
  listed when the join returns and gone when the remove returns. A rig whose
  only consumer is the endpoint is refused wherever the endpoint is off,
  with its reason.
- **The framework's endpoint** comes with the robots' endpoint, on the `robot_control` option of every launcher with robots ([fragments/framework_controls.json5](fragments/framework_controls.json5)). Its two targets, `stack` and `fleet`, are daemon targets: the peppy daemon that started the server serves them and no node implements them, so the server takes no link, and it runs on the coordinator. The fragment gives the `fleet` target its scope, `list` and `halt`, the members that `fleet.list` and `fleet.halt` call, so a client of every launcher with robots can halt the stack, and no MCP client clears a halt: the server serves no `fleet.clear_halt`, and the operator clears the halt with `peppy stack clear-halt`. `physical`, `openarm_simulation`, `so101_simulation` and `botshare_simulation` give the `stack` target the vacant scope, with the reason: their robots join from the command line, so their endpoint serves no `stack` tool.
- **The workflows' endpoint** is the `workflow_control` axis of
  `physical` and `so101_simulation`
  ([fragments/workflow_control.json5](fragments/workflow_control.json5)).
  `physical` deploys the axis with a `none`
  option, so `--with workflow_control=none` switches the workflows off, and
  `so101_simulation` turns it on with `--with workflow_control`.
  The fragment deploys the workflow director, `workflow_director_inst`, and
  the endpoint linked to it. The director finds its robots in the fleet
  listing: its `fleet` target gives it `list`, `contract`, `changes`,
  `lease` and `check_move`, so it takes no link to a robot and runs on the
  coordinator. Its `allowed_contracts` are `limb_state:v1` and
  `limb_motion:v1`: a workflow reads the arms and the grippers of a robot
  through `limb_state` and moves them through `limb_motion`. A run binds
  only a robot that has no robot commander of its own
  (`robot_commander=none`).
  `so101_simulation` binds the director to the
  simulation's clock, and the director of `physical` reads wall time. Each
  run keeps its journal under `/var/tmp/peppy_workflow_director` on the
  coordinator.

The robots' endpoint takes no link of its own, the framework's binds no
node, and the workflows' binds the director, so all three keep running when
every robot is removed. MuJoCo and Isaac Sim model no camera response, so
on a simulated robot the frame resources, `camera.info` and the geometry
tools work and the exposure, gain and white balance setters refuse with a
failure kind and a message, as the document tells a model to expect.

`peppy stack list` reports, for `peppy stack launch physical --with
robot_control`:

| Node | Instance | Endpoint |
|---|---|---|
| `mcp_framework_controls_v1:builtin` | `framework_controls_inst` | `http://127.0.0.1:8903/framework_controls/v1/mcp` |
| `mcp_robot_control_v1:builtin` | `robot_control_inst` | `http://127.0.0.1:8900/robot_control/v1/mcp` |
| `mcp_workflow_controls_v1:builtin` | `workflow_controls_inst` | `http://127.0.0.1:8904/workflow_controls/v1/mcp` |

## Registering the endpoints in a client

Every endpoint speaks streamable HTTP. Register one server per family; the
key spelling below (`mcpServers`, a `type` and a `url` per server) is the
common shape, and a client that spells the transport differently takes the
same three URLs:

```json
{
  "mcpServers": {
    "robots": { "type": "http", "url": "http://127.0.0.1:8900/robot_control/v1/mcp" },
    "framework_controls": { "type": "http", "url": "http://127.0.0.1:8903/framework_controls/v1/mcp" },
    "workflow_controls": { "type": "http", "url": "http://127.0.0.1:8904/workflow_controls/v1/mcp" }
  }
}
```

The servers bind `127.0.0.1`, so the client runs on the machine that
launched the stack, or reaches it through a tunnel. Each endpoint keeps its
own catalog, subscriptions and task handles: a tool name or a resource on
one is unknown to the others. Each server prefers its port and takes another
from the operating system when it is held, printing the one it took under
`MCP endpoints:`; the port is the `arguments.port` of the endpoint's
fragment under [fragments/](fragments/).

## One robot, two, many

```sh
peppy stack launch openarm_simulation --with robot_control,alpha.cameras_sim   # MuJoCo, alpha and its three cameras on the robots' endpoint
peppy stack join so101_sim:charlo                                              # an SO-101, listed when the join returns
peppy stack remove charlo                                                      # gone from the listing when the remove returns
peppy stack remove alpha                                                       # the endpoints keep running
```

`robot.list` on the robots' endpoint names every robot present, and every
other tool takes `robot`, one of those names. A robot's name is its copy's
name. The listing carries, per robot, its identity
(model and host), its arms and grippers, its cameras under `members`
(`camera` for color cameras, `depth_camera` for the ones carrying depth)
and, on a physical robot, its drivers under `motor_health` and `alerts`,
the tools it answers under `tools`, the resources it publishes under
`resources`, and notes on anything that could not be read. A call naming a
robot that is not there, a tool that robot does not answer or a camera it
does not have is refused, and the refusal names what is there. Resources are
published per robot: `alpha/robot.limb_state`,
`alpha/wrist_left/camera.latest_frame`,
`alpha/chest/depth_camera.latest_depth_picture` and
`alpha/chest/depth_camera.latest_depth_samples`,
and the server sends `resources/list_changed` when a join or a removal
changes the list.

A join cannot turn rendering on, so a robot joined from the command line has
a rendered camera only on a launch whose listed copy selects its rig
([What a copy can change](../Readme.md#what-a-copy-can-change)). An OpenArm
with its rig adds three rendered cameras to the simulation, an SO-101 one,
`wrist`, and a mobile base one, `base_camera`.

## The same client on the real robots

The robots' endpoint is the same document, `robot_control:v1`, whether a backbone drives the simulation's relays or the CAN drivers and whether the frames are rendered or captured, so a client written against it moves to the real robots unchanged. On hardware the `uvc_camera_linux` and `zed_camera` nodes fill the color and depth targets, and the launcher lists no profile or geometry for a physical rig, so `camera_profile.get` and the `camera_geometry` tools refuse for those cameras and the listing leaves them out of that robot's `tools`. A v2's backbone still reads the ZED Mini's geometry for its workspace tools. Keep `robots`, and launch `physical` with the endpoint, joining each robot with its rig. Keep the `framework_controls` entry for the fleet and the halt: `physical.json5` deploys the framework's endpoint with `--with robot_control` and leaves its `stack` target vacant, so it serves `fleet.list` and `fleet.halt` and no `stack` tool. No MCP client clears a halt ([Halting the stack](#halting-the-stack)). Every physical robot is joined from the command line, on the machine its hardware is wired to.

Keep the `workflow_controls` entry too: `physical.json5` deploys the workflow director and the workflows' endpoint, at the same URL, unless the launch selects `workflow_control=none`. Its director allows `limb_state:v1` and `limb_motion:v1`, as the director of `so101_simulation` does, so a workflow of arm and gripper moves checks and runs against the same contracts in both. A run binds only a robot that joins with `robot_commander=none`: the director refuses a robot that has a robot commander of its own.

```sh
peppy stack launch physical --with robot_control
peppy stack join openarm:alpha@jetson-1 --with openarm_v2,cameras,motion_planner
peppy stack join so101:bravo --with robot_commander=none,cameras
```

The server reads one clock: the simulation's beside a simulation and wall
time on the physical robots, so a stack under MCP is real or simulated, and
the physical robots have a launcher of their own.

## Halting the stack

The framework's endpoint of every launcher with robots serves two tools of its `fleet` target:

- `fleet.list` gives the fleet listing: the launcher, whether the stack is halted and the client that halted it, each robot with its option, its machine, its kind (`simulated` or `physical`), whether its software runs, its robot commander and its instances, and each lease.
- `fleet.halt` halts the stack, with no wait for the clients. The daemon ends every lease and writes the halt to disk. Until the halt is cleared, the daemon refuses every lease and every move of a robot that a client asks it about. Each MCP server, `peppy node call` and each lease holder cancel the goals that they sent on a member that moves a robot, and send no new command. A stop always goes through. The halt stays after a restart of the daemon.

The scope of the `fleet` target gives `list` and `halt` and not `clear_halt`, so the endpoint serves no `fleet.clear_halt`: an MCP client clears no halt. The operator clears it with `peppy stack clear-halt`, which starts nothing again: each client takes its leases again.

The backbone of each robot holds the robot while the stack is halted: it ends each planned move, holds each arm where it stands and each gripper where it is commanded, brings a base to rest, drops each setpoint that a leader streams, and refuses each goal that moves the robot with `halted`. So the halt also stops the robot of a robot commander, which drives its robot outside the leases. The robot commander of a robot is the option of its copy on the axis that declares `role: "robot_commander"`, the `robot_commander` axis of each OpenArm and SO-101: the browser panel, the KER or the leader arm. After `peppy stack clear-halt`, each backbone follows its leaders and takes goals again at once: a leader that streams moves its robot from its next setpoint. The leases and the halt are not a safety function: the emergency stop of the robots stays in their certified layers.

## A session

The tool names are the exposures' public names, `<target>.<verb>`, as the
documents under `framework/`, `robot/` and `workflow/` of the MCP hub
write them. With the stack up and `alpha` in it, `peppy stack launch
openarm_simulation --with robot_control,alpha.cameras_sim,alpha.robot_commander=none`,
an OpenArm v2 that actions alone drive:

1. Find the robots: call `robot.list` on the robots' endpoint. Every entry
   carries `robot`, the name every other tool takes, its `identity`
   (`model` and the `core_node` hosting it), its `limbs`, its cameras, the
   `tools` it answers and the `resources` it publishes. A `robot.move_arm`
   target names the robot frame in `frame`, by the name
   `robot.describe_sensors` gives. Every pose of the endpoint names its
   `frame` and its `timestamp`, by the frame rule of the endpoint's
   instructions.
2. Look through a wrist camera: read the resource
   `alpha/wrist_left/camera.latest_frame` on the robots' endpoint, the
   latest frame as a JPEG, published at no more than 2 Hz. The chest
   publishes its depth twice: `alpha/chest/depth_camera.latest_depth_picture`
   draws it as a grayscale JPEG to look at, and
   `alpha/chest/depth_camera.latest_depth_samples` carries the measurements
   as a 16-bit PNG in the unit `depth_camera.depth_info` reports. `camera.info` with
   `robot: alpha, camera: wrist_left` reports the stream's resolution,
   frame rate and encoding.
3. Move the robot: call `robot.move_to_ready` with `robot: alpha` and
   `duration_s` 0 for as fast as the joint limits allow. It is an
   action-backed tool. For a client that declares the MCP tasks extension,
   the call returns a task handle and `tasks/get` reports its progress. For
   any other client, the call answers once the move ends. Either way, the
   result gives `frame`, `timestamp`, `arm_names` and `grasp_points`: where
   the grasp point of each arm stood in the robot frame when the move
   ended. `arm_names` and `grasp_points` are empty when the robot has no
   fresh measured pose of an arm. A completed move does not prove that both arms arrived. An arm
   can stop short of the working posture, against an obstacle or where the
   collision guard holds it, so read the reported poses. A move that the
   robot refuses or that fails ends with an error that gives its failure
   kind, such as `leader_streaming` just after the headset let go of an
   arm, and a message.
   `robot.move_arm` plans from there, naming one of the arms `robot.list`
   gave the robot; the rest posture is not a place to plan Cartesian moves
   from.

## Reference stacks

```sh
peppy stack launch openarm_simulation --with robot_control,alpha.cameras_sim
peppy stack launch so101_simulation --with robot_control,alpha.cameras_sim
peppy stack launch so101_simulation --with robot_control,workflow_control
peppy stack launch botshare_simulation --with robot_control,alpha.cameras_sim
peppy stack launch physical --with robot_control
peppy stack join openarm:alpha --with openarm_v2,cameras,motion_planner
```

The first is a simulated OpenArm under its browser panel: the robots' endpoint with the three rendered cameras behind it, and the fleet and the halt of the framework's. The second is a simulated SO-101, its arm and wrist camera on the robots' endpoint. The third is the same robot with the workflows' endpoint beside the other two, where a client checks a workflow and runs it on `alpha`. The fourth is the simulated Botshare Mobile Platform, its moves, odometry, stop and depth camera on the robots' endpoint. The last two are the real robot, the robots' endpoint with the three physical cameras behind it, the fleet and the halt of the framework's endpoint, and the workflows' endpoint.

`peppy stack remove alpha` leaves the endpoints running. `peppy stack
resolve` previews any of these without starting a
node, its stdout the flat plan and its stderr the adjustment report;
`peppy stack launch` replaces the current stack.
