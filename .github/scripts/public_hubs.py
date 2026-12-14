#!/usr/bin/env python3
"""What the public hubs alone launch of an OpenArm, and what they refuse.

    public_hubs.py

It runs against a daemon whose registry holds the public hubs alone, which
the job public-hubs of .github/workflows/tests.yml starts. The brains of an
OpenArm, ai_brain_vla and vlm_router_brain, and the task director, which the
brain option task_director deploys beside the router brain, are nodes of the
private hub, as waldo and sim_harness are, so that daemon holds the manifest
of none of them.

Each launch of PUBLIC_LAUNCHES, which the Readme gives to a reader with the
public hubs alone, must resolve, and `peppy stack resolve` must check the
link rules and the daemon scopes over the manifest of every node it deploys:
so no node of it comes from the private hub.

A launch of an OpenArm that selects a brain must be rejected before it
builds anything, with a message that names the node of the brain and says to
add it to a configured repository, and must leave the nodes of the stack as
they were.

Every check runs, so a red run names each one that failed.
"""

import os
import subprocess
import sys

from launcher_combinations import UNCHECKED_MARKS, stack_nodes

# The launches a reader with the public hubs alone runs: an OpenArm with no
# brain in MuJoCo, alone and on the robots' MCP endpoint with its rendered
# cameras, and on hardware.
PUBLIC_LAUNCHES = (
    ("openarm_simulation", "--with", "mujoco"),
    ("openarm_simulation", "--with", "mujoco,robot_control,alpha.cameras_sim"),
    ("physical", "--join", "openarm:alpha", "--with", "alpha.openarm_v2"),
)

# The brain options of an OpenArm, each named after the node of the private
# hub it deploys, and the parts of the copy that a launch of the option
# selects beside it: the task director needs the robot's rendered cameras and
# its motion planner, which the constraints of openarm_sim.json5 require.
PRIVATE_BRAINS = {
    "ai_brain_vla": (),
    "vlm_router_brain": (),
    "task_director": ("cameras_sim", "motion_planner"),
}
BRAIN_TAG = "v1"

# What the rejection of a launch says to do about a node that no registered
# repository publishes.
MISSING_NODE_REMEDY = "add the missing nodes to a configured repository"

STACK_LIST = ("peppy", "stack", "list", "--json")


class Fault(Exception):
    """A check that did not hold."""


def run_peppy(argv, document=False):
    """Runs one peppy command and gives its output to the job's log. With
    `document`, the command prints a document on stdout, a flat launcher or
    the listing of the stack: peppy's logging is held to errors, so stdout
    carries the document alone, and the log gets what the command says
    beside it, the report of a resolve."""
    print(f"$ {' '.join(argv)}", flush=True)
    env = {**os.environ, "RUST_LOG": "error"} if document else None
    completed = subprocess.run(argv, text=True, capture_output=True, env=env)
    print(completed.stderr if document else output_of(completed), end="", flush=True)
    return completed


def output_of(completed):
    return completed.stdout + completed.stderr


def unchecked_lines(completed):
    """The lines of a resolve's report that name a rule it could not check."""
    return [
        line
        for line in output_of(completed).splitlines()
        if any(mark in line for mark in UNCHECKED_MARKS)
    ]


def brain_launch(brain):
    """The words of a simulated OpenArm in MuJoCo with `brain` and the parts
    its option needs beside it."""
    parts = (*PRIVATE_BRAINS[brain], brain)
    return ("openarm_simulation", "--with", ",".join(["mujoco", *(f"alpha.{part}" for part in parts)]))


def resolved(launch, run):
    """The run of `peppy stack resolve` over `launch`, which must resolve."""
    argv = ["peppy", "stack", "resolve", *launch]
    completed = run(argv, document=True)
    if completed.returncode != 0:
        raise Fault(f"`{' '.join(argv)}` does not resolve with the public hubs alone")
    return completed


def nodes_of_the_stack(run):
    return stack_nodes(run(list(STACK_LIST), document=True).stdout)


def resolves_whole(launch, run):
    """`launch` resolves with every rule checked over every node manifest."""
    argv = ["peppy", "stack", "resolve", *launch]
    unchecked = unchecked_lines(resolved(launch, run))
    if unchecked:
        raise Fault(
            f"`{' '.join(argv)}` deploys a node that no public hub publishes: "
            + " ".join(unchecked)
        )


def rejected_before_any_build(brain, run):
    """A launch with `brain` is rejected, naming the node the public hubs do
    not publish and what to do about it, and builds and adds no node."""
    node = f"{brain}:{BRAIN_TAG}"
    launch = brain_launch(brain)
    # A daemon that reads the manifest of the brain would launch it, and build
    # the whole stack first: the registry then holds more than the public
    # hubs, and nothing below would test what this job is for.
    if not any(node in line for line in unchecked_lines(resolved(launch, run))):
        raise Fault(
            f"`peppy stack resolve {' '.join(launch)}` reads the manifest of {node}, so the "
            "registry of this daemon holds more than the public hubs"
        )
    before = nodes_of_the_stack(run)
    argv = ["peppy", "stack", "launch", *launch]
    completed = run(argv)
    if completed.returncode == 0:
        raise Fault(f"`{' '.join(argv)}` was not rejected, with no repository that publishes {node}")
    missing = [text for text in (node, MISSING_NODE_REMEDY) if text not in output_of(completed)]
    if missing:
        raise Fault(
            f"the rejection of `{' '.join(argv)}` does not say "
            + " and ".join(f"`{text}`" for text in missing)
        )
    after = nodes_of_the_stack(run)
    if after != before:
        raise Fault(
            f"`{' '.join(argv)}` was rejected after it changed the nodes of the stack, from "
            f"{', '.join(before) or 'none'} to {', '.join(after) or 'none'}"
        )


def faults(run):
    """The message of each check that did not hold."""
    checks = [(resolves_whole, launch) for launch in PUBLIC_LAUNCHES]
    checks += [(rejected_before_any_build, brain) for brain in PRIVATE_BRAINS]
    found = []
    for check, subject in checks:
        try:
            check(subject, run)
        except Fault as fault:
            found.append(str(fault))
    return found


def main():
    found = faults(run_peppy)
    for message in found:
        print(f"::error::{message}", flush=True)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
