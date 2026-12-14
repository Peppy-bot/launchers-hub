# MCP launchers

The launchers whose command surface is [MCP](https://modelcontextprotocol.io)
live here. Each composes the same robot and simulation fragments as the
other launchers, and lists its robots on the server built into `peppy`
serving exposures from the
[MCP hub](https://github.com/Peppy-bot/mcp-hub), one process and one port
per deployment, each exposure at
`http://127.0.0.1:<port>/<name>/<tag>/mcp`. `peppy stack list` reports every
endpoint a running stack serves. The exposure documents are the whole
surface: what a client sees, its tool names, its prose and its policies are
written there, and this guide names them as the documents do. See the
[MCP exposure guide](https://docs.peppy.bot/advanced_guides/mcp/) for the
document format and the [repository README](../Readme.md) for the option
table and the copy semantics.

## The endpoints

`simulation_mcp` serves four endpoints, one per family of the MCP hub: a call to the framework, a call to the workflows, a call to the simulated world and a call to a robot each go to their own endpoint, so the user and the model can always tell where a call goes. The other launchers with robots serve the robots' endpoint and the framework's, with `--with robot_control`, and no simulated world's endpoint; `physical` serves the workflows' endpoint in each launch that does not select `workflow_control=none`, and `so101_simulation` serves it with `--with workflow_control`. The boundary between the robots' and the simulated world's is whether what a model does transfers to the physical robots:

| Family | Endpoint | Exposure | Bound to | On the physical robots |
|---|---|---|---|---|
| Framework | `http://127.0.0.1:8903/framework_controls/v1/mcp` | `framework_controls:v1`: the stack of nodes that runs the robots: the robots it can add, adding one and removing one, the fleet of the stack, and the halt of the stack | the peppy daemon that started the server, within the scope the launcher gives each target | the fleet and the halt; `physical.json5` leaves the `stack` target vacant, so a client adds no robot there |
| Workflows | `http://127.0.0.1:8904/workflow_controls/v1/mcp` | `workflow_controls:v1`: the robots a workflow can bind, the check of a workflow, its runs, from their first stage or from a start stage, with their confirmations, suspensions, resumes, jumps to a stage and aborts, and the state and the journal of each run | the workflow director, `workflow_director_inst` | yes, unless the launch selects `workflow_control=none`; a run there calls `item_manipulation` and `limb_motion`, as a run in `so101_simulation` does. A run in `simulation_mcp` calls `item_manipulation` and no `limb_motion` |
| Robots | `http://127.0.0.1:8900/robot_control/v1/mcp` | `robot_control:v1`: every robot of the stack by name: who it is, its posture, arm and gripper moves, its limb state, a mobile base's moves and odometry, its cameras and their depth, where its design lets it work, its brain, its task director, its recorder, its motion planner and a mobile base's navigator | each robot's initializer, backbone, rig, brain, task director, recorder, motion planner and navigator | yes |
| Simulated world | `http://127.0.0.1:8902/simulation/v1/mcp` | `simulation:v1`: the scene, the controls of its objects, its light sources, its materials, a picture of it from any viewpoint, its clock, where a robot can work in it, the rate of its robots' sensor streams, and its worlds: the live world as a world document, the check and the apply of a world, a workflow run in one and the judges that check it | the simulation, and for its worlds the applier of worlds, `sim_harness_inst` | no |

The four URLs are the stack's: the same for one robot or ten, and the same before and after any join or removal, so a client registers them once. A model reads four `instructions` blocks. The framework's says it controls the stack of nodes, not the world and not the motion of a robot, and that a halt is not a motion and not a safety function; the robots' says it is the robots' own surface and names no other endpoint, so a client of the physical robots reads it alone; the simulated world's says it configures a simulated world and, through its world target, applies worlds and runs workflows in it, with no effect on and no counterpart in the physical robot; the workflows' says it runs workflows on the robots, not the world, and moves a robot only through a run.

Each endpoint comes from an axis of the file that owns what it publishes:

- **The robots' endpoint** is the `robot_control` axis of every launcher with robots
  ([fragments/robot_control.json5](fragments/robot_control.json5)), deployed by
  `simulation_mcp` and selected with `--with robot_control` on the others, one server
  for the whole stack, reading the simulation's clock in a simulation
  launcher and wall time in `physical.json5`. Every target of `robot_control:v1` is a set the
  robots fill, so the server takes no link of its own, and the launcher adds
  each robot's instances with `add_links` on `robot_control_inst`, under the
  option that selects the robot: its initializer for its identity and its
  sensor mounts, its transform server for the lookups in its tree of frames;
  on an arm robot its backbone for its limb state, its moves, where its
  design lets it work and, on an OpenArm, its collision readout, and its
  drivers on the physical robots for their motor health and alerts; on a
  mobile base its backbone for its base state and its moves, and its
  navigator ([base_navigator](../botshare/fragments/base_navigator.json5))
  for its tools whenever it runs;
  so every robot of the stack is listed with what it is, how it stands and
  how a model moves it, under any commander; its
  recorder ([openarm](../openarm/fragments/lerobot_recorder.json5),
  [so101](../so101/fragments/lerobot_recorder.json5)) whenever it runs,
  so an episode starts over the endpoint under any commander; the brain's
  actions ([ai_brain_vla](../openarm/fragments/ai_brain_vla.json5) or
  [vlm_router_brain](../openarm/fragments/vlm_router_brain.json5)) whenever
  it runs; an OpenArm's
  [task director](../openarm/fragments/task_director.json5), its
  `task_director` target, whenever its brain option is `task_director`; and the cameras of the rig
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
  listed when the join returns and gone when the remove returns. `--with robot_control=none` launches
  `simulation_mcp` without it, and a rig whose only consumer is the
  endpoint is refused wherever the endpoint is off, with its reason.
- **The framework's endpoint** comes with the robots' endpoint, on the `robot_control` option of every launcher with robots ([fragments/framework_controls.json5](fragments/framework_controls.json5)), so `--with robot_control=none` switches both off on `simulation_mcp`. Its two targets, `stack` and `fleet`, are daemon targets: the peppy daemon that started the server serves them and no node implements them, so the server takes no link, and it runs on the coordinator. The fragment gives the `fleet` target its scope, `list` and `halt`, the members that `fleet.list` and `fleet.halt` call, so a client of every launcher with robots can halt the stack, and no MCP client clears a halt: the server serves no `fleet.clear_halt`, and the operator clears the halt with `peppy stack clear-halt`. `physical`, `openarm_simulation`, `so101_simulation` and `botshare_simulation` give the `stack` target the vacant scope, with the reason: their robots join from the command line, so their endpoint serves no `stack` tool. `simulation_mcp` gives the `stack` target its scope with a top-level `set_daemon_scopes` adjustment on `framework_controls_inst`: the robot options a client can add, `openarm_sim`, `so101_sim` and `botshare_sim`, each with its `model`, the model its robot initializer names (`openarm_v2`, `so101`, `botshare_base`), and with one line that says what the robot is and how it stands, and `max_copies`, the most robots of these options on the stack, four. With no feature a robot comes up as the entry of its option selects it, so every OpenArm has its brain and the task director ([The brain of each OpenArm](#the-brain-of-each-openarm)), which the line of `openarm_sim` says; its one feature, `router_brain` (axis `brain`, option `vlm_router_brain`), keeps the router brain alone, with no node of the private node repository. No description in the scope names a model id: only the `model` of an option does. The CI fails a scope whose `model` is not the model that a plain join of the option adds. Every robot it adds is listed on the robots' endpoint, so the framework's endpoint comes with that endpoint alone, under Waldo, MuJoCo and Isaac Sim alike, and needs no constraint.
- **The simulated world's endpoint** is the `world_control` axis of
  `simulation_mcp` ([fragments/world_control.json5](fragments/world_control.json5)),
  deployed by the file, with a `none` option that switches it off. It binds
  the simulation and the applier of worlds, under an instance id of its own,
  so the browser scene panel runs beside it. It binds `object_controls`,
  `scene_lighting`, `scene_daylight`, `scene_materials`, `scene_view`,
  `simulation_clock`, `scene_workspace` and `sim_sensor_streams`, which
  Waldo alone implements, so the launcher refuses it under MuJoCo or Isaac
  Sim with that reason. Its `world` target is the applier of worlds,
  `sim_harness_inst`, which applies worlds and runs workflows in them on
  Waldo's `simulation_world`, with the workflow director, which the
  `workflow_control` axis deploys in every launch. The applier homes
  each simulated robot through its backbone, which the option links into its
  `limb_state`, `limb_motion` and `postures` slots, and it adds and removes
  robots under the same `robot_membership` scope as the framework's endpoint: one
  `set_daemon_scopes` adjustment targets both. With `--with
  robot_control=none` a robot that joins has no consumer of its cameras, so
  the applier's `stack` target is vacant and `world.get`, `world.check`,
  `world.apply`, `world.reset` and `world.run` refuse; `world.judge` and the
  scene tools of the endpoint stay.
- **The workflows' endpoint** is the `workflow_control` axis of
  `simulation_mcp`, `physical` and `so101_simulation`
  ([fragments/workflow_control.json5](fragments/workflow_control.json5)).
  In `simulation_mcp` the axis has one option, deployed by the file, and no
  `none`: every launch runs the workflows, under Waldo, MuJoCo and Isaac
  Sim alike, with the simulated world's endpoint and without it, so the
  applier of worlds always finds the director it binds. The launcher's
  selections number more than half the 16384 that peppy's check of a
  launcher enumerates. `physical` deploys the axis with a `none`
  option, so `--with workflow_control=none` switches the workflows off, and
  `so101_simulation` turns it on with `--with workflow_control`.
  The fragment deploys the workflow director, `workflow_director_inst`, and
  the endpoint linked to it. The director finds its robots in the fleet
  listing: its `fleet` target gives it `list`, `contract`, `changes`,
  `lease` and `check_move`, so it takes no link to a robot and runs on the
  coordinator. Its `allowed_contracts` are the skills of the brain of a
  robot, `item_perception:v1` and `item_manipulation:v1`, and
  `task_director:v1`, a task given in words that an OpenArm's task director
  runs. The director of
  `simulation_mcp` allows no `limb_motion:v1`: a workflow there commands the
  skills of a robot, not its arm and gripper moves. The directors of
  `so101_simulation` and `physical` allow `limb_state:v1` and
  `limb_motion:v1` beside the skills: an SO-101 has no brain, and an
  OpenArm joins `physical` without one unless its join selects it, so a
  workflow reads the arm and the gripper of such a robot through
  `limb_state` and moves them through `limb_motion` alone, and an OpenArm
  that joins with its camera rig and a brain answers the skills. The
  director of `so101_simulation`, which wires an OpenArm's task director,
  allows `task_director:v1` too.
  `simulation_mcp` and `so101_simulation` bind the director to the
  simulation's clock, and the director of `physical` reads wall time. Each
  run keeps its journal under `/var/tmp/peppy_workflow_director` on the
  coordinator.

The robots' and the simulated world's endpoints bind the simulation or
nothing, the framework's binds no node, and the workflows' binds the
director, so all four keep running when every robot is removed. Only Waldo
models the cameras' response, so under the other two engines the frame
resources, `camera.info` and the geometry tools work and the exposure, gain
and white balance setters refuse with a failure kind and a message, as the
document tells a model to expect.

## simulation_mcp

[simulation_mcp.json5](simulation_mcp.json5) is `openarm_simulation` with
the botshare base of `botshare_simulation` beside its robots, the four
endpoints and the stack's headset deployed and every robot driven over MCP
and from the headset by default. It lists no robot, so its bare launch is
Waldo, the headset and the four endpoints alone. Each arm robot entry states
the rendered rig for every copy of its option and no commander of its own
(`robot_commander` `none`), and the base's entry the rendered rig and no
navigator, so every robot named on the command line, at
launch with `--join OPTION:NAME` or later with `stack join`, and every robot
added over MCP, is driven over MCP with its cameras and paired into the
headset too: `--join openarm_sim:alpha` starts `alpha`, an OpenArm v2, with
the launch. A launch or a join of a simulated robot returns only once the
simulation stands the robot. The launcher turns the simulation's rendering
on itself, which a join cannot, so every robot joined onto it gets its rig;
a v1 OpenArm, which the simulations render no rig for, joins with `--with
openarm_v1,camera_rig=none,vlm_router_brain`: the task director needs the
rendered rig, so a v1 has the router brain alone.

The headset is the deployed option of the file's `stack_commander` axis;
`--with stack_commander=none` switches it off. It drives one robot at a
time: the one chosen on its page or, until one is chosen, the first robot
that paired, which it keeps until that robot leaves. Waldo's headset panel
shows the page's URL and a **Send to headset** button that opens the page
in the headset through Meta's Web Launch. An MCP client and the headset
share the robots through the robot leases. A squeeze
takes the lease of the robot and stops the moves in flight on it, so a
client's move in flight ends cancelled. While the headset holds a robot, the
stack refuses a client's move on it with the failure kind `leased`, naming
the headset; the headset releases the lease after the last release burst,
of a hand or of the base, once no posture move of its own runs.

`--with waldo_commander` runs the Waldo commander in the headset's place:
Waldo's "Start camera" panel tracks each of the operator's hands on the
webcam, and the commander leads every arm robot that runs no commander of
its own, an OpenArm's arms and grippers by side and an SO-101's arm and
gripper with the right hand, the robot chosen on the panel. It shares the
robots with an MCP client through the robot leases as the headset does: a
hand's first target for a robot takes its lease and stops the moves in
flight on it, the stack refuses a client's move on it with `leased` while
the commander holds it, and the commander releases the lease after the
release burst of the last hand on it. It leads every botshare base that
runs no navigator from the stick of Waldo's drive panel, the arrow keys or
a gamepad, the base chosen on the panel, and holds the base's lease the
same way: the stick's first deflection of a base takes its robot's lease
and stops the moves in flight on it, and the commander releases the lease
once neither the hands nor the stick drive the robot and the last release
burst on it ended. `peppy stack join botshare_sim:india` joins a base it
leads. Waldo's drive panel, with its stick, shows once `drive_controls` is
listed in the plugins of Waldo's fragment,
[simulation/fragments/waldo.json5](../simulation/fragments/waldo.json5). The Waldo commander runs under Waldo alone; a launch under another
simulation is refused.

### The brain of each OpenArm

Every OpenArm of this launcher runs
[vlm_router_brain](../openarm/fragments/vlm_router_brain.json5), the brain
whose models are hosted vision-language models: the entry of `openarm_sim`
selects it, at launch and in each join, so no client adds an OpenArm
without a brain. The brain is a node of the private node repository, as
Waldo and the applier of worlds are, and the launch builds it, so this
launcher needs that repository registered whatever it selects
([Options that need the private node repository](../Readme.md#options-that-need-the-private-node-repository)). The launcher sets both of its models to Gemini
Robotics-ER, `gemini-robotics-er-2-preview`: the perception model, which
finds the items, and the manipulation model, which aligns the grab and the
place. `brain.get_model` on the robots' endpoint reports it for both roles.
The launcher writes the perception model although it is the node's own
default, so a change of that default does not change the brain of this
stack. The entry selects the brain option `task_director`, which deploys
the router brain and, beside it, the
[task director](../openarm/fragments/task_director.json5): it runs a task
given in words on the robot, through the brain's skills and the robot's own
contracts, and is listed under the robot as `task_director`, which a
workflow step calls through the workflow director. `--with
vlm_router_brain` on a join keeps the router brain alone, and so does the
feature `router_brain` of `stack.join`. The director's node is in the
private node repository, as Waldo's is, so without that repository, under
MuJoCo or Isaac Sim, an OpenArm joins with that word or that feature:
`peppy stack launch simulation_mcp --no-prebuild --with
mujoco,world_control=none,alpha.vlm_router_brain --join openarm_sim:alpha`,
or `peppy stack join openarm_sim:bravo --with vlm_router_brain`.
`--no-prebuild` keeps the launch from building the director for later
joins.

The director calls its models with `ANTHROPIC_API_KEY`, or through the
OpenAI-compatible API below, and never with `GEMINI_API_KEY`. The launcher
names for it the `any_of` `ANTHROPIC_API_KEY`, else the API's two variables,
else `GEMINI_API_KEY`, so a launch with the brain's set needs nothing more:
with `GEMINI_API_KEY` alone the director runs, reports no model provider
and refuses each task, and with `ANTHROPIC_API_KEY` beside `GEMINI_API_KEY`
the brain takes Google's key and the director Anthropic's.
A `peppy stack join` gives the director the set that its own shell
holds complete, as it does for the brain, also when the launch kept
`ANTHROPIC_API_KEY`: a join from a shell that exports `GEMINI_API_KEY`
alone starts a director with no model. Such a join exports
`ANTHROPIC_API_KEY`, or the API's two variables, in its own shell too.

The brain reaches that model one of two ways, from the shell that launches
the stack: through an OpenAI-compatible API, a local model server among
them, whose base address and key are `OPENAI_COMPATIBLE_API_BASE` and
`OPENAI_COMPATIBLE_API_KEY`, or at Google's API, whose key is
`GEMINI_API_KEY`. The launcher names both sets as an `any_of` of launch
variables of the brain, with `set_env_from_launch`: the brain takes the
first set that the shell holds complete, and no variable of the other, so
with all three exported it calls its models through the API. Through the
API it asks for each model by its catalog name, so the API serves
`gemini-robotics-er-2-preview` under that name. The daemon keeps the values
for the life of the stack and gives the set to the brain of each OpenArm
that the launch or a later join starts: a `stack.join` of the framework's
endpoint takes the set of the launch. A `peppy stack join` takes a set that
its own shell holds complete, also when the launch kept the other set, else
the set of the launch, and every value of the set comes from that one
source: a key of the join shell never reaches a base address of the launch.
No other node receives them.

- A launch that can start an OpenArm needs one complete set: a launch with
  the robots' endpoint, whose `stack.join` adds OpenArms, and a launch with
  an OpenArm in `--join`. Without one the launch is refused before it
  builds anything, with a message that names both sets, the brain
  `brain_inst` of the option `openarm_sim`, and `framework_controls_inst`
  and `sim_harness_inst`, whose `stack.join` can add an OpenArm.
- A launch whose shell holds one of `OPENAI_COMPATIBLE_API_BASE` and
  `OPENAI_COMPATIBLE_API_KEY` without the other is refused too, also with
  `GEMINI_API_KEY`, and the message names the variable that the set lacks:
  the brain never takes Google's key in place of an API that the shell names
  in part.
- A launch with `--with robot_control=none` and no OpenArm in `--join`
  starts no brain and needs neither set, but it keeps the values for each
  later join, so it is refused too when its shell holds one of the API's two
  variables without the other. A `peppy stack join` of an OpenArm onto it
  needs one complete set in the shell that joins, or in the shell that
  launched.
- A `peppy stack join` whose shell holds one of the API's two variables
  without the other is refused, also when the launch kept a complete set:
  export both in the shell that joins, or neither.
- The brain and the director take launch variables, so they run on the
  coordinator: an OpenArm on another machine joins with both on the
  coordinator, `--with task_director@self`, and `stack.join` adds an
  OpenArm on `this_core_node` only.
- The word `ai_brain_vla` in a `peppy stack join` replaces the router brain
  and the task director with the brain whose models run on the GPU of its machine. The launch does
  not build `ai_brain_vla`, so that join builds it.
- `brain.list_models` also lists the models of the brain's catalog that it
  reaches through OpenRouter. With `GEMINI_API_KEY`, the launcher gives the
  brain no other key, so `brain.switch_model` to one of them fails with
  `resource_unavailable`. Through the API, the switch asks the API for the
  model by its catalog name, and fails with the API's message when the API
  does not serve it.

`peppy stack list` reports, for the bare launch:

| Node | Instance | Endpoint |
|---|---|---|
| `mcp_framework_controls_v1:builtin` | `framework_controls_inst` | `http://127.0.0.1:8903/framework_controls/v1/mcp` |
| `mcp_robot_control_v1:builtin` | `robot_control_inst` | `http://127.0.0.1:8900/robot_control/v1/mcp` |
| `mcp_simulation_v1:builtin` | `world_control_inst` | `http://127.0.0.1:8902/simulation/v1/mcp` |
| `mcp_workflow_controls_v1:builtin` | `workflow_controls_inst` | `http://127.0.0.1:8904/workflow_controls/v1/mcp` |

### Registering the endpoints in a client

Every endpoint speaks streamable HTTP. Register one server per family; the
key spelling below (`mcpServers`, a `type` and a `url` per server) is the
common shape, and a client that spells the transport differently takes the
same four URLs:

```json
{
  "mcpServers": {
    "robots": { "type": "http", "url": "http://127.0.0.1:8900/robot_control/v1/mcp" },
    "simulation": { "type": "http", "url": "http://127.0.0.1:8902/simulation/v1/mcp" },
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

### Adding a robot over MCP

The bare launch stands no robot, and a client adds one on the framework's
endpoint, then stands it at a work surface on the simulated world's:

1. `stack.list` reports the robot options the stack can add, under
   `options`: `openarm_sim`, `so101_sim` and `botshare_sim`, each
   with its `model`, of which
   `scene.preview_asset` on the simulated world's endpoint shows a picture
   as `robot/<model>`, the line of the scope that says what the robot is and
   how it stands, and its `features`: `router_brain` on `openarm_sim`, none
   on the others. It reports the
   machines a robot can run on: `this_core_node`, the machine of this stack, and
   `core_nodes`, that machine and every live machine of the federation, read
   again on every call. It also reports the robots of these options on the
   stack, under `copies`, which `stack.remove` can remove, each with its
   `name`, `option`, `core_node` and `features`, and `max_copies`, four.
2. `stack.join` with a `name`, an `option`, a `core_node` and `features`
   adds a robot, as `peppy stack join OPTION:NAME@CORE_NODE` does: the
   launcher's entry for the option gives it the rendered rig and, on an arm
   robot, no commander of its own, so the headset leads it, and an OpenArm
   the router brain and the task director. Every field is required;
   `features` is empty, or, for an OpenArm with the router brain alone and
   no node of the private node repository, `router_brain` on
   `this_core_node`. An OpenArm runs on `this_core_node` only: its brain
   takes its variables from the launch, so the addition of an OpenArm on
   another machine is refused. Every `copies` item of `stack.list` is a
   `stack.join` input, and for a robot that `stack.join` added, that input
   adds the same robot on the same machine.
   Progress messages report each step. The launch built the software of
   every robot of the scope on the stack's machine, so an addition there
   builds nothing; a robot on another machine builds its software there,
   which can take minutes the first time, and so can fetching a robot's
   files into the simulation.
   The call completes only once the simulation stands the robot, on a free
   spot of the floor that the simulation chooses, a robot clamped on a table
   edge too. `robot.list` on the robots' endpoint and
   `scene.get_robots_list` on the simulated world's then list it. The call
   is refused, with a failure kind and a message, when the stack holds four
   robots of these options, when a robot of the stack has the name, while
   another change of the stack runs, and for a feature that the option does
   not offer or that the call names twice. It ends with
   `resource_unavailable` for a machine that is not live, with the live
   machines in its message. An addition that fails
   is undone, and the call ends with an error that gives the failure kind
   and a message that says why.
3. `workspace.stand_at` on the simulated world's endpoint stands the robot
   at a work surface of the loaded scene, by its stance: a standing robot
   at the surface's joining spot, a mounted robot clamped on the edge of its
   top. `workspace.describe` then says whether the robot can work the
   surface.
4. `stack.remove` with a `name` removes a robot of these options, one that
   a launch named or `peppy stack join` added included.

The launch of `simulation_mcp` builds on its machine the nodes of each
robot option of the scope before it starts the stack: `botshare_backbone`, `openarm_backbone`,
`robot_initializer`, `sim_rgb_camera`, `sim_rgbd_camera`, `so101_backbone`
and the OpenArm's brain `vlm_router_brain` and `task_director`. It starts none of them, and `peppy stack list`
shows them `Ready` with no instance. So the first launch after a peppy
upgrade, after a hub change of a robot node or on a new machine takes
longer, and each addition on that machine then adds and starts the robot's
nodes and builds none. An addition runs the node versions the launch
built: launch again for newer ones. `peppy stack launch simulation_mcp
--no-prebuild` builds only what the launch starts, and each addition then
builds its robot's software; `--with robot_control=none` deploys no
framework endpoint, so it builds no robot either. A `peppy stack join` of
one of these options on this machine builds nothing too, unless a `--with`
word selects a part that the entry of its option does not select, such as
`web_commander` or `ai_brain_vla`.

A cancel of a call stops the addition or the removal at the step it
reached, and the stack ends it as a failure at that step ends it: an
addition is undone, and a removal leaves the robot listed. A call that
closes, by a lost connection too, is cancelled, and a task outlives its
connection. `stack.list` lists an added robot under `copies` once its
addition completed. Call `stack.recent_calls` for the calls of this
endpoint. A client that closes a call after a time with no response and no
progress cancels the addition: an addition can stay silent while the
daemon adds or starts a node that prints nothing. The endpoint itself
cancels an addition or a removal that sends no progress for 660 s, its
progress window, and the call or the task fails.

### One robot, two, many

```sh
export GEMINI_API_KEY=...                                                          # the key of the brain of each OpenArm, or:
export OPENAI_COMPATIBLE_API_BASE=... OPENAI_COMPATIBLE_API_KEY=...                # the API the brain of each OpenArm calls
export ANTHROPIC_API_KEY=...                                                       # the key of the task director of each OpenArm, else it takes the API's set
peppy stack launch simulation_mcp                                                  # Waldo and the four endpoints, no robot listed
peppy stack launch simulation_mcp --join openarm_sim:alpha                         # alpha, an OpenArm v2
peppy stack launch simulation_mcp --join openarm_sim:alpha --join so101_sim:charlie   # alpha and an SO-101
peppy stack launch simulation_mcp --with waldo_commander --join openarm_sim:alpha --join so101_sim:charlie   # the same, led by the operator's hands
peppy stack join openarm_sim:bravo                                                 # a second OpenArm, listed when the join returns
peppy stack join so101_sim:foxtrot                                                 # another SO-101, with its wrist camera
peppy stack join openarm_sim:delta --with ai_brain_vla                             # an OpenArm with ai_brain_vla in place of the router brain, which this join builds
peppy stack join openarm_sim:echo --with web_commander                             # one under the browser panel, which the headset does not lead
peppy stack remove bravo                                                           # gone from the listing when the remove returns
peppy stack remove alpha                                                           # the endpoints keep running, listing the rest
```

`robot.list` on the robots' endpoint names every robot present, and every
other tool takes `robot`, one of those names. A robot's name is its copy's
name, so `alpha` here is `alpha` in the simulated world's
`scene.get_robots_list` too. The listing carries, per robot, its identity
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

A `--with` word on a join wins on its own axis and the entry's other axes
stay selected, so the rendered rig runs for every v2, SO-101 and mobile
base: `--with
web_commander` puts that robot under its own browser panel, which the
headset does not drive, and `--with web_commander,lerobot_recorder` is the
browser panel with the recorder filming. `--join openarm_sim:alpha --with
robot_control=none,stack_commander=none,alpha.web_commander,alpha.lerobot_recorder`
on the launch is the world's and the workflows' endpoints alone, alpha
under the browser panel with the recorder filming its rig:
`robot_control=none` switches the framework's endpoint off with the
robots'. A robot joined onto it needs
words that give its rig a consumer and its recorder a trigger, such as
`--with web_commander,lerobot_recorder`. An OpenArm with its rig adds three
rendered cameras to the simulation, an SO-101 one, `wrist`, and a mobile
base one, `base_camera`.

The simulated world's endpoint binds the simulation, not a robot, so it
lists and places every robot whatever its commander and its model:
`scene.get_robots_list` names `alpha`, `charlie`, `delta`, `echo` and
`foxtrot`, and `scene.move_robot` moves the base of any of them.

`--with mujoco,world_control=none` is the robots', the framework's and the
workflows' endpoints under MuJoCo, where `stack.join` adds a robot as it
does under Waldo; `--with mujoco` on its own is refused, since the world's
endpoint needs Waldo. That launch deploys no Waldo and no applier of worlds,
and it still builds the router brain of its OpenArms, so it needs the
private node repository as the bare launch does. Every simulation stands any number of robots at once. The
framework's endpoint adds a robot only while the stack holds fewer than
four robots of its options, counting the ones named at launch and joined
from the command line; the limit holds for that endpoint alone.

### One robot on several machines

A robot runs on the machine its name is placed on, the coordinator unless
`OPTION:NAME@CORE_NODE` names another, and each part of it, the instances
one of its own axes brings, runs where the word that selects it says. So
`ai_brain_vla` can run on a machine with an NVIDIA GPU while its robot runs
beside the simulation. The router brain takes its variables from the
launch, so it runs on the coordinator, and an OpenArm on another machine
places it there:

```sh
peppy stack join openarm_sim:delta --with ai_brain_vla@cn-gpu-box                       # delta here, ai_brain_vla on cn-gpu-box
peppy stack launch simulation_mcp --join openarm_sim:xiaozhu --with xiaozhu.ai_brain_vla@cn-gpu-box   # the same at launch
peppy stack join openarm_sim:golf@cn-jetson-1 --with ai_brain_vla@self                  # golf on cn-jetson-1, ai_brain_vla on the coordinator
peppy stack join openarm_sim:hotel@cn-jetson-1 --with task_director@self                # hotel on cn-jetson-1, its router brain and task director on the coordinator
```

A machine is the core node name a daemon runs under, and `self` names the
coordinator. The scope of the framework's endpoint offers no feature that
places a brain on its own machine: `stack.join` adds an OpenArm with its
router brain and task director, or with the feature `router_brain` its
router brain alone, on `this_core_node`. `peppy stack list` prints each robot
with its machine and its selections, `brain=ai_brain_vla@cn-gpu-box` for a
brain on another machine, in the words that `stack join` takes to add it
again. A robot on another machine than the simulation's streams its
cameras to and from the simulation's machine. `ai_brain_vla` runs its
perception models on the NVIDIA GPU of its machine, or slowly on the CPU of
a machine without one, and its first load on a machine downloads about
7 GB of weights there. A
removal stops the robot on each of its machines, and warns for a machine
that is not live, whose instances stay there until `peppy stack reset` runs
on it.

### The same client on the real robots

The robots' endpoint is the same document, `robot_control:v1`, whether a backbone drives the simulation's relays or the CAN drivers and whether the frames are rendered or captured, so a client written against it moves to the real robots unchanged. On hardware the `uvc_camera_linux` and `zed_camera` nodes fill the color and depth targets, and the launcher lists no profile or geometry for a physical rig, so `camera_profile.get` and the `camera_geometry` tools refuse for those cameras and the listing leaves them out of that robot's `tools`. A v2's backbone still reads the ZED Mini's geometry for its workspace tools. The simulated world's endpoint has no counterpart there (its title and instructions say so): drop the `simulation` entry, keep `robots`, and launch `physical` with the endpoint, joining each robot with its rig. Keep the `framework_controls` entry for the fleet and the halt: `physical.json5` deploys the framework's endpoint with `--with robot_control` and leaves its `stack` target vacant, so it serves `fleet.list` and `fleet.halt` and no `stack` tool. No MCP client clears a halt ([Halting the stack](#halting-the-stack)). Every physical robot is joined from the command line, on the machine its hardware is wired to.

Keep the `workflow_controls` entry too: `physical.json5` deploys the workflow director and the workflows' endpoint, at the same URL, unless the launch selects `workflow_control=none`. Its director allows `item_perception:v1` and `item_manipulation:v1`, so a workflow that finds, picks up, places and drops items in the simulation runs on a physical OpenArm v2 that joins with its camera rig and a brain, and `limb_state:v1` and `limb_motion:v1`, through which a workflow reads and moves a robot that has no brain. A run binds only a robot that joins with `robot_commander=none`: the director refuses a robot that has a robot commander of its own. `physical.json5` writes on the router brain of an OpenArm the adjustment that `simulation_mcp.json5` writes: both models on Gemini Robotics-ER, and the same `any_of` of launch variables ([The brain of each OpenArm](#the-brain-of-each-openarm)). A launch of `physical` needs a set complete only when it starts a router brain, in an OpenArm that it names with `--join`, and it keeps a set that its shell holds for each later join. The [OpenArm guide](../openarm/README.md#manipulation-workflows-on-a-physical-openarm-v2) gives the launch, the join and the variables.

```sh
peppy stack launch physical --with robot_control
peppy stack join openarm:alpha@jetson-1 --with openarm_v2,cameras,motion_planner
peppy stack join so101:bravo --with robot_commander=none,cameras
peppy stack join openarm:charlie --with openarm_v2,robot_commander=none,cameras,vlm_router_brain,motion_planner   # a v2 that runs manipulation workflows
```

The server reads one clock: the simulation's beside a simulation and wall
time on the physical robots, so a stack under MCP is real or simulated, and
the physical robots have a launcher of their own.

### Halting the stack

The framework's endpoint of every launcher with robots serves two tools of its `fleet` target:

- `fleet.list` gives the fleet listing: the launcher, whether the stack is halted and the client that halted it, each robot with its option, its machine, its kind (`simulated` or `physical`), whether its software runs, its robot commander and its instances, and each lease.
- `fleet.halt` halts the stack, with no wait for the clients. The daemon ends every lease and writes the halt to disk. Until the halt is cleared, the daemon refuses every lease and every move of a robot that a client asks it about. Each MCP server, `peppy node call` and each lease holder cancel the goals that they sent on a member that moves a robot, and send no new command. A stop always goes through. The halt stays after a restart of the daemon.

The scope of the `fleet` target gives `list` and `halt` and not `clear_halt`, so the endpoint serves no `fleet.clear_halt`: an MCP client clears no halt. The operator clears it with `peppy stack clear-halt`, which starts nothing again: each client takes its leases again.

The backbone of each robot holds the robot while the stack is halted: it ends each planned move, holds each arm where it stands and each gripper where it is commanded, brings a base to rest, drops each setpoint that a leader streams, and refuses each goal that moves the robot with `halted`. So the halt also stops the robot of a robot commander, which drives its robot outside the leases. The robot commander of a robot is the option of its copy on the axis that declares `role: "robot_commander"`, the `robot_commander` axis of each OpenArm and SO-101: the browser panel, the KER or the leader arm. After `peppy stack clear-halt`, each backbone follows its leaders and takes goals again at once: a leader that streams moves its robot from its next setpoint. The setup calls of the simulation, `scene.move_robot` and `workspace.stand_at`, place a robot in the simulated world and do not ask the daemon: the halt does not stop them. The leases and the halt are not a safety function: the emergency stop of the robots stays in their certified layers.

### A session

The tool names are the exposures' public names, `<target>.<verb>`, as the
documents under `framework/`, `robot/` and `simulation/` of the MCP hub
write them. With the stack up and `alpha` in it, `peppy stack launch
simulation_mcp --join openarm_sim:alpha`, or the bare launch and
`stack.join` with `name: alpha`, `option: openarm_sim`, the
`this_core_node` of `stack.list` as `core_node` and no feature on the
framework's endpoint:

1. Find the robots: call `robot.list` on the robots' endpoint. Every entry
   carries `robot`, the name every other tool takes, its `identity`
   (`model` and the `core_node` hosting it), its `limbs`, its cameras, the
   `tools` it answers and the `resources` it publishes. Then call `scene.get_robots_list` on the simulation
   endpoint: the entry whose `robot` matches is the same robot, with
   `position`, where its base stands in the simulated world, and
   `orientation`, which way it faces, `[0, 0, z, w]`, which is
   `[0, 0, sin(yaw/2), cos(yaw/2)]` for a turn of `yaw = 2 * atan2(z, w)`
   about +Z, both in the frame `world`. A point `p` in the
   robot frame, which a `robot.move_arm` target names in `frame` by the name
   `robot.describe_sensors` gives, stands in the simulated world at
   `position + Rz(yaw) * p`, which is how something is placed where the
   robot can reach it: the `target` of `scene.spawn_object` takes an
   orientation of its own to turn what it places, and the `target` of
   `scene.move_robot` takes the robot's. Every pose of either endpoint names its `frame` and its
   `timestamp`, by the frame rule of that endpoint's instructions.
2. Discover the lights: call `lighting.get_lighting` on the simulation
   endpoint. It lists every light with its id, kind, the properties it
   supports and each property's unit and current value, and, for the lamps
   and the environment map, each property's bounds and authored default;
   every `light_id` the setters take comes from this list. The sun, the
   moon and the sky follow the scene's daylight, and every setter refuses
   them.
3. Dim a lamp: call `lighting.set_light_intensity` with the lamp's
   `light_id` and a lower luminous flux in lumens. The setter validates the
   whole request first, refuses out-of-bounds values without changing
   anything, and answers with the effective value after the call, so read
   the response rather than assuming the request took. The change shows in
   every view the simulation renders, the robots' cameras included. To
   change the sun, the moon and the sky, set the local hour with
   `daylight.set_daylight_time` or the weather with `daylight.set_weather`;
   `daylight.get_daylight` reports where the sun and the moon stand.
4. Look through a wrist camera: read the resource
   `alpha/wrist_left/camera.latest_frame` on the robots' endpoint, the
   latest frame as a JPEG, published at no more than 2 Hz. The chest
   publishes its depth twice: `alpha/chest/depth_camera.latest_depth_picture`
   draws it as a grayscale JPEG to look at, and
   `alpha/chest/depth_camera.latest_depth_samples` carries the measurements
   as a 16-bit PNG in the unit `depth_camera.depth_info` reports. `camera.info` with
   `robot: alpha, camera: wrist_left` reports the stream's resolution,
   frame rate and encoding; `camera.set_exposure` and `camera.set_gain`
   carry their bounds in their schemas and their modes and units in their
   descriptions.
5. Move the robot: call `robot.move_to_ready` with `robot: alpha` and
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

The simulation endpoint sets the rest of the world up the same way:
`scene.get_assets_list` before `scene.spawn_object` or `scene.move_robot`,
and `scene.get_objects_list` before `scene.move_object` or
`scene.apply_force`. `scene.load_scene` replaces every object, the ones the
old scene placed included, and `scene.clear_scene` removes them all. Both
leave every robot where it stands. Both restore the authored lighting,
daylight and materials only when they change the selected scene or its
scale.
Once the world is arranged, `workspace.describe` says where on each work
surface a robot can work and `workspace.check` whether it can work given
objects where they stand, measured in the world. It is for setting up and
checking, never for completing a task: to move an object, grasp it with a
robot through the robots' endpoint.

### Reference stacks

```sh
peppy stack launch openarm_simulation --with web_scene_commander
peppy stack launch simulation_mcp --join openarm_sim:alpha
peppy stack launch simulation_mcp --join openarm_sim:alpha --with web_scene_commander
peppy stack launch simulation_mcp --join openarm_sim:alpha --with mujoco,world_control=none
peppy stack launch openarm_simulation --with robot_control,alpha.cameras_sim
peppy stack launch so101_simulation --with robot_control,alpha.cameras_sim
peppy stack launch botshare_simulation --with robot_control,alpha.cameras_sim
peppy stack launch physical --with robot_control
peppy stack join openarm:alpha --with openarm_v2,cameras,motion_planner
```

The first is the browser scene commander on Waldo with `alpha` under the browser panel: the scene panel, the lighting, daylight and materials panels the scene commander binds to Waldo, and no MCP endpoint. The second is this launcher's four endpoints, the headset and `alpha`, named at launch, with no browser panel. The third adds the browser scene commander beside them, and with the rendered rig running its page carries the camera panel too, listing the same three relays the robots' endpoint serves. The fourth is the robots', the framework's and the workflows' endpoints, under MuJoCo. The fifth is the same robot on the `openarm_simulation` launcher, selected by launch words and under its browser panel: the robots' endpoint and the fleet and the halt of the framework's, since the simulated world's axis, the robots that the framework's endpoint adds and the deployed headset are this launcher's. The sixth is a simulated SO-101 on its own launcher, its arm and wrist camera on the robots' endpoint. The seventh is the simulated botshare base on its own launcher, its moves, odometry, stop and depth camera on the robots' endpoint. The last two are the real robot, the robots' endpoint with the three physical cameras behind it, the fleet and the halt of the framework's endpoint, and the workflows' endpoint.

`peppy stack remove alpha` leaves the four endpoints running with the
simulation. `peppy stack resolve` previews any of these without starting a
node, its stdout the flat plan and its stderr the adjustment report;
`peppy stack launch` replaces the current stack.
