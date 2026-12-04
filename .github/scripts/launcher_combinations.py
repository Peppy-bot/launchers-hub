#!/usr/bin/env python3
"""Enumerate, scope, plan and launch the repository's launcher combinations.

enumerate prints launcher paths and fragment references, followed by
seven-column combo records: kind, launcher, launch words, the options a
launch names copies of with `--join`, joined option, join words, placement. It covers every state of every axis the launcher and its
fragments declare, every copy an axis that runs as copies can add with
`stack join`, plain and under every selection of its own axes, and every
state of the axes of each copy the file deploys, written as the
`NAME.axis=option` launch words that select them. A `one_or_more` axis the
file leaves without a copy is filled by every launch, one of its options
named with `--join`. A declared core_nodes list requests local placement in
CI.

scope decides what a change can reach from the files it touches: every
combination, the combinations whose resolved plan the change moves, or
nothing. A change to metadata alone (the code owners, the other workflows,
the review, agent and editor settings, documentation and the licence) reaches
nothing. A launcher's description is prose that no launch reads, so the
resolved plan leaves it out, and a change to it alone moves no plan.

plan previews every combination through peppy stack resolve, its join
included, the combinations of one launcher in one process. Constraints
classify refused combinations. The skip file
classifies unavailable hardware and rollout dependencies. A joined copy
comes up beside the copies the file deploys. A resolve whose report says the
link rules or the daemon scopes went unchecked fails the plan, naming the
caches to fill; where LINK_RULES_UNPROVABLE says why this machine's caches
lack a node manifest, the combinations whose link rules alone went
unchecked pass, stay out of the plan, and are named in the run summary.
A plain join of an option a daemon scope lists, whose robot's initializer
names another model than the scope gives the option, fails the plan.
Of the launchable combinations in scope it keeps the launches that, between
them, run every configured node instance and every pair of instances that run
side by side. A resolve names the launch variables the launch needs from the
shell that launches, and the sets of each `any_of` of which it needs one
complete set; for each launcher with planned launches, where a launchable
combination that joins no copy after the launch needs any, it plans one more
launch of the launcher that runs without them, which must be refused, and
where an `any_of` has a set of two variables or more, one that holds that
set in part beside the other sets, which must be refused too. A launcher
whose joins alone need launch variables has no such launch. One planned
launch of a launcher holds the first set of each `any_of` it needs, so each
`any_of` comes up once through its first set. It splits the plan into
shards, each launched by a job of its own, and keeps together the launches
of one launcher under one simulation engine, which build the same node
images.

launch takes one shard of the plan. It runs the refused launches first,
each without the launch variables it needs, or with a set held in part:
each must be refused, with a message that names every variable it lacks,
and that says that a set is held in part where one is, and must leave the
stack's nodes as they were, so it added and built none.

It then runs the planned launches one after the other on the running daemon,
resetting the stack between them, holds each joined copy to the instances
its preview promised, every one of them running, and reports each one's
outcome. Each join runs without the launch variables its launcher names, so
the instances it starts take them from the values the daemon kept from the
launch. It also times each command that stands a robot in a simulation,
cold or warm, against the stand budget: a report, which fails nothing.

The JSON5 subset reader reports unsupported syntax with its file and line.
"""

import argparse
import collections
import contextlib
import enum
import itertools
import json
import math
import os
import posixpath
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import PurePosixPath

# The most combinations this planner enumerates for one launcher, by its own
# count, the combinations it resolves (launcher_selections): each stack
# selection bare, with each selection of the copies the file deploys, and
# with a plain join and every selection of each copy option joined. It is
# the next power of two above the largest count of a launcher of this
# repository. `enumerate` refuses a launcher above it, naming the launcher's
# count.
COMBINATION_CEILING = 16384

# The most combinations peppy's cross-combination check enumerates for one
# launcher, by peppy's count (peppy_selection_count): peppy dev 3ca29d51,
# crates/daemon-config-internal/src/launcher/compose/check.rs:29. Above it,
# `peppy repo index --check` fails the launcher: it reports the skipped
# cross-combination checks as a problem (check.rs:24-28).
PEPPY_COMBINATION_CEILING = 8192

# Both constraint refusals (`... requires ..., which this selection (...) does
# not satisfy` and `... forbids ..., which this selection (...) has`) carry this
# phrase. It is what separates a combination refused by design from a launcher
# that is broken. A daemon scope refusal can quote a constraint refusal, so the
# planner reads DAEMON_SCOPE_REFUSAL_MARK first.
CONSTRAINT_REFUSAL_MARK = "which this selection"

# `stack resolve` refuses a flat launcher whose daemon scopes a launch would
# reject with this phrase: a scope that does not parse, a feature whose axis or
# option the robot lacks, or a feature set that does not compose as a join over
# the stack. The scope is the launcher author's, so the refusal is a broken
# launcher whatever text it quotes, a constraint refusal or a join that would
# change an instance that runs included.
DAEMON_SCOPE_REFUSAL_MARK = "the flat launcher breaks daemon scope rules a launch would reject"

# A copy named on the command line is composed as a join, so it is refused
# where it writes a stack instance differently from how that instance runs
# (`joining NAME would change INSTANCE, which already runs`); the refusal
# carries this phrase. Such a copy runs where the launcher's file deploys
# it, whose selections this check covers as launch words; it is not a broken
# launcher.
JOIN_CHANGE_MARK = "would change"

# `stack resolve` holds the flat plan to the launch-time link rules only where
# this machine's caches hold every deployed node's manifest, and to the daemon
# scope rules only where they hold the exposure documents of every exposure
# deployment. For each family it could not check, it writes a report line to
# stderr opening with its phrase. A run whose caches are cold resolves every
# combination without checking one, so the line fails the plan and names the
# caches to fill.
LINK_RULES_UNCHECKED_MARK = "link rules not checked"
DAEMON_SCOPES_UNCHECKED_MARK = "daemon scopes not checked"
UNCHECKED_MARKS = (LINK_RULES_UNCHECKED_MARK, DAEMON_SCOPES_UNCHECKED_MARK)

# `stack resolve` writes one report line for each launch variable the launch
# needs from the shell that launches: a variable that an instance the launch
# starts takes from the launch environment, or that an instance a join
# through a daemon scope of the launch can start takes. A launch without one
# of them is refused before it builds anything.
LAUNCH_VARIABLE_NEED = re.compile(
    r"^launch variables: the launch needs `([^`]+)` from the shell that launches"
)
# It writes one line for each `any_of` of which the launch needs one complete
# set: an instance takes the first of its sets that the shell holds complete.
# The line names each set, `A` and `B`, or of `C`, before the words that
# close the list. A launch without any name of the sets is refused.
LAUNCH_VARIABLE_SET_NEED = re.compile(
    r"^launch variables: the launch needs one set of (.+?), from the shell that launches: "
)
# A name in backticks.
BACKTICKED = re.compile(r"`([^`]+)`")
# The words between two sets of the line of an `any_of`.
NEXT_SET = ", or of "
# What a refusal of a set held in part says.
SET_HELD_IN_PART = "in part"

# The value a launch is given for each launch variable it holds beside the
# environment of the job: an http address on loopback, which the base address
# of an API needs, and which a key takes as any other text. No launch here
# calls a provider or an API: a node's start checks that each value is set
# and has its form, and no launch runs a search or a grab.
GIVEN_VALUE = "http://127.0.0.1:9/launchers-hub-ci-no-call"

# The environment variable the step that fills the caches sets when it knows
# they are short: its value says why, in one clause, and a resolve reporting
# the link rules unchecked is then the expected outcome. The private hub needs
# a deploy key a fork's pull request is not given, which is the case it names.
# It excuses the link rules alone: every exposure document comes from the MCP
# hub, which every run registers, so a resolve reporting the daemon scopes
# unchecked fails the plan whatever this variable says.
LINK_RULES_UNPROVABLE = "LINK_RULES_UNPROVABLE"

# The name every previewed and launched copy joins under in CI. A copy name is
# unique on the stack, and the simulation launchers deploy `alpha`.
COPY_NAME = "bravo"

CARDINALITIES = ("one", "zero_or_one", "one_or_more", "zero_or_more")

# The cardinalities whose axis runs as named copies.
COPY_CARDINALITIES = ("one_or_more", "zero_or_more")


# ---------------------------------------------------------------------------
# A JSON5-subset reader: objects, arrays, strings, numbers, the three literals,
# // and /* */ comments, unquoted keys, trailing commas. Nothing else.
# ---------------------------------------------------------------------------

_IDENT = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
_ESCAPES = {
    '"': '"',
    "'": "'",
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}


class Json5Error(ValueError):
    """The file is not JSON5 this reader understands, with file and line."""


class _Parser:
    def __init__(self, text, label):
        self.text = text
        self.label = label
        self.pos = 0

    def fail(self, message):
        line = self.text.count("\n", 0, self.pos) + 1
        raise Json5Error(f"{self.label}:{line}: {message}")

    def peek(self):
        return self.text[self.pos] if self.pos < len(self.text) else ""

    def expect(self, char):
        if self.peek() != char:
            self.fail(f"expected {char!r}, found {self.peek()!r}")
        self.pos += 1

    def skip_ws(self):
        while True:
            while self.peek() in (" ", "\t", "\r", "\n"):
                self.pos += 1
            if self.text.startswith("//", self.pos):
                newline = self.text.find("\n", self.pos)
                self.pos = len(self.text) if newline < 0 else newline + 1
            elif self.text.startswith("/*", self.pos):
                end = self.text.find("*/", self.pos + 2)
                if end < 0:
                    self.fail("unterminated block comment")
                self.pos = end + 2
            else:
                return

    def parse_document(self):
        self.skip_ws()
        value = self.parse_value()
        self.skip_ws()
        if self.pos != len(self.text):
            self.fail(f"trailing content after the document: {self.peek()!r}")
        return value

    def parse_value(self):
        self.skip_ws()
        char = self.peek()
        if char == "{":
            return self.parse_object()
        if char == "[":
            return self.parse_array()
        if char in ('"', "'"):
            return self.parse_string()
        match = _IDENT.match(self.text, self.pos)
        if match:
            word = match.group(0)
            self.pos = match.end()
            if word in ("true", "false", "null"):
                return {"true": True, "false": False, "null": None}[word]
            self.fail(f"bare word {word!r} is not a value")
        match = _NUMBER.match(self.text, self.pos)
        if match and char:
            self.pos = match.end()
            number = match.group(0)
            return float(number) if any(c in number for c in ".eE") else int(number)
        self.fail(f"expected a value, found {char!r}")

    def parse_object(self):
        self.expect("{")
        obj = {}
        while True:
            self.skip_ws()
            if self.peek() == "}":
                self.pos += 1
                return obj
            match = _IDENT.match(self.text, self.pos)
            if self.peek() in ('"', "'"):
                key = self.parse_string()
            elif match:
                key = match.group(0)
                self.pos = match.end()
            else:
                self.fail(f"expected a key, found {self.peek()!r}")
            self.skip_ws()
            self.expect(":")
            obj[key] = self.parse_value()
            self.skip_ws()
            if self.peek() == ",":
                self.pos += 1
            elif self.peek() != "}":
                self.fail(f"expected ',' or '}}', found {self.peek()!r}")

    def parse_array(self):
        self.expect("[")
        arr = []
        while True:
            self.skip_ws()
            if self.peek() == "]":
                self.pos += 1
                return arr
            arr.append(self.parse_value())
            self.skip_ws()
            if self.peek() == ",":
                self.pos += 1
            elif self.peek() != "]":
                self.fail(f"expected ',' or ']', found {self.peek()!r}")

    def parse_string(self):
        quote = self.peek()
        self.pos += 1
        out = []
        while True:
            if self.pos >= len(self.text):
                self.fail("unterminated string")
            char = self.text[self.pos]
            if char == quote:
                self.pos += 1
                return "".join(out)
            if char == "\n":
                self.fail("unterminated string (newline before the closing quote)")
            if char == "\\":
                self.pos += 1
                escape = self.peek()
                if escape == "u":
                    hex_digits = self.text[self.pos + 1 : self.pos + 5]
                    if len(hex_digits) != 4 or not all(
                        c in "0123456789abcdefABCDEF" for c in hex_digits
                    ):
                        self.fail("malformed \\u escape")
                    out.append(chr(int(hex_digits, 16)))
                    self.pos += 5
                elif escape in _ESCAPES:
                    out.append(_ESCAPES[escape])
                    self.pos += 1
                else:
                    self.fail(f"unknown escape \\{escape}")
            else:
                out.append(char)
                self.pos += 1


def load_json5(path, label):
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
    except OSError as error:
        raise Json5Error(f"{label}: cannot read: {error}") from error
    return _Parser(text, label).parse_document()


# ---------------------------------------------------------------------------
# The launcher model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Axis:
    """One component axis, with the axes each of its options' fragments
    declare in turn."""

    name: str
    cardinality: str
    options: list[str]
    #: The option the document deploys on this axis, if it deploys one.
    deployed: str | None = None
    #: Per option, the axes its fragments declare.
    nested: dict[str, list["Axis"]] = field(default_factory=dict)

    @property
    def allows_unfilled(self):
        return self.cardinality in ("zero_or_one", "zero_or_more")

    @property
    def repeatable(self):
        """Runs as named copies: the file's `deployments`, then `stack join`."""
        return self.cardinality in COPY_CARDINALITIES


@dataclass(frozen=True)
class Copy:
    """A copy the file deploys: its name, the axis and option it runs, and
    the options its `with` selects on that option's own axes."""

    name: str
    axis: str
    option: str
    selected: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Launcher:
    """One launcher: its axes, the fragment files its options compose, the
    copies its file deploys, the options it sets up without listing a copy,
    and its declared core-node placement."""

    axes: list[Axis]
    references: list[str]
    copies: list[Copy]
    declares_core_nodes: bool
    #: The options of repeatable axes whose entry lists no copy: a launch
    #: starts one with `--join OPTION:NAME`.
    unlisted: tuple = ()


def deployed_option(entry, label):
    """The `{ <axis>: "<option>" }` pair one `deployments` entry deploys, or
    None where the entry deploys a node under `source`."""
    if not isinstance(entry, dict):
        raise Json5Error(f"{label}: a `deployments` entry is an object")
    if "source" in entry:
        return None
    keys = [key for key in entry if key not in ("instances", "with", "arguments", "adjustments")]
    if len(keys) != 1 or not isinstance(entry[keys[0]], str):
        raise Json5Error(
            f"{label}: a `deployments` entry deploys a node under `source` or one "
            "component's option, `{ <component>: \"<option>\" }`"
        )
    return keys[0], entry[keys[0]]


def option_entries(document, label):
    """The `{ <axis>: "<option>" }` entries of a document's `deployments`,
    as an axis-to-option map, beside the node entries."""
    pairs = (deployed_option(entry, label) for entry in document.get("deployments", []))
    return dict(pair for pair in pairs if pair)


def deployed_copies(document, axes, label):
    """The copies a launcher's `deployments` run, and the options it sets
    up without listing one: one copy per `instances` entry of a repeatable
    axis, each carrying what its `with` selects on the axes of the option it
    runs, the entry's `with` under the copy's own; and, unlisted, each
    option of a repeatable axis whose entry lists no copy, which `--join
    OPTION:NAME` starts with the launch."""
    repeatable = {axis.name for axis in axes if axis.repeatable}
    copies = []
    unlisted = []
    for entry in document.get("deployments", []):
        pair = deployed_option(entry, label)
        if pair is None or pair[0] not in repeatable:
            continue
        axis, option = pair
        instances = entry.get("instances", [])
        if not isinstance(instances, list):
            raise Json5Error(
                f"{label}: axis `{axis}` runs as named copies: "
                f'`{{ {axis}: "{option}", instances: [{{ instance_id: "alpha" }}] }}`'
            )
        if not instances:
            unlisted.append(option)
        for instance in instances:
            name = instance.get("instance_id") if isinstance(instance, dict) else None
            if not isinstance(name, str):
                raise Json5Error(f"{label}: a copy of `{axis}` has no `instance_id`")
            selected = {**entry.get("with", {}), **instance.get("with", {})}
            copies.append(Copy(name, axis, option, selected))
    return copies, tuple(unlisted)


def read_axes(document, label, scope, read_option):
    """The axes a document declares, `read_option(axis, option, spec)`
    returning the axes the option's fragments declare."""
    components = document.get("components", [])
    if not isinstance(components, list):
        raise Json5Error(f"{label}: `components` is a list")
    deployed = option_entries(document, label)
    axes = []
    for component in components:
        if not isinstance(component, dict) or "name" not in component:
            raise Json5Error(f"{label}: a component of `components` has no `name`")
        name = component["name"]
        for refused in ("default", "optional", "components"):
            if refused in component:
                raise Json5Error(
                    f"{label}: component `{name}` declares `{refused}`; the option a document "
                    "starts with is a `deployments` entry, cardinality says how many may run, "
                    "and an option's fragment declares its own components"
                )
        options = component.get("options", {})
        if not isinstance(options, dict) or not options:
            raise Json5Error(f"{label}: component `{name}` declares no options")
        cardinality = component.get("cardinality", "one")
        if cardinality not in CARDINALITIES:
            raise Json5Error(f"{label}: use cardinality: {', '.join(CARDINALITIES)}")
        if scope == "fragment" and cardinality in COPY_CARDINALITIES:
            raise Json5Error(
                f"{label}: component `{name}` declares {cardinality} inside a fragment; copies "
                "are the launcher's to deploy"
            )
        nested = {option: read_option(name, option, spec) for option, spec in options.items()}
        axes.append(Axis(name, cardinality, list(options), deployed.get(name), nested))
    for axis_name in deployed:
        if not any(axis.name == axis_name for axis in axes):
            raise Json5Error(f"{label}: `deployments` deploys `{axis_name}`, which is not a component")
    return axes


#: The keys an option object takes: the files it names, the launcher's writes
#: for it, and the body keys a fragment document takes.
OPTION_KEYS = ("fragments", "adjustments")
BODY_KEYS = ("deployments", "components", "constraints", "core_nodes", "framework")


#: The `deployments`, `components`, `constraints` and `core_nodes` of a body
#: are lists, and `framework` is an object; `peppy` refuses any other shape.
BODY_SHAPES = {
    "deployments": list,
    "components": list,
    "constraints": list,
    "core_nodes": list,
    "framework": dict,
}


#: The operations an adjustment writes, as `peppy`'s `Adjustment` declares
#: them. A key outside this set is a typo the daemon refuses.
#: `set_daemon_scopes` gives the daemon targets of an MCP exposure instance
#: their scopes, by target name; `peppy` parses each scope against the
#: exposure when it resolves the launcher, so the planner reads it as a map.
#: `set_env_from_launch` names the launch variables of the target: the
#: variables it takes from the environment of the launch, a list of names or
#: an `any_of` of two lists of them or more, each name in one list only.
ADJUSTMENT_OPERATIONS = (
    "set_arguments",
    "set_framework",
    "set_links",
    "add_links",
    "unset_links",
    "set_daemon_scopes",
    "set_env_from_launch",
)


def writes_operation(entry, operation):
    """Whether an adjustment writes `operation`. An empty
    `set_env_from_launch` takes every launch variable from the target, so it
    writes; any other operation writes only where it holds something."""
    if operation == "set_env_from_launch":
        return operation in entry
    return bool(entry.get(operation))


def launch_variable_lists(written, label, target):
    """The lists of names of one `set_env_from_launch`, as `peppy` reads it:
    a list of names, or an object whose one key `any_of` holds two lists of
    names or more, none empty. Each list is checked by the caller."""
    if not isinstance(written, dict):
        return [written]
    sets = written.get("any_of")
    if set(written) != {"any_of"} or not isinstance(sets, list) or len(sets) < 2 or any(
        not isinstance(names, list) or not names for names in sets
    ):
        raise Json5Error(
            f"{label}: adjustment on `{target}` writes `set_env_from_launch` as a list of "
            "variable names, or as `{ any_of: [...] }` of two lists of them or more"
        )
    return sets


def check_adjustments(written, label):
    """The shape of one `adjustments` list, as `peppy` reads it: a list of
    entries, each naming a target, at least one operation it writes and,
    where it guards, a selection."""
    if not isinstance(written, list):
        raise Json5Error(f"{label}: `adjustments` is a list of entries")
    for entry in written:
        if not isinstance(entry, dict) or not entry.get("target"):
            raise Json5Error(f"{label}: an adjustment names its `target`: an instance id, or a list of instance ids")
        target = entry["target"]
        targets = target if isinstance(target, list) else [target]
        if not all(isinstance(name, str) and name for name in targets):
            raise Json5Error(f"{label}: an adjustment's `target` is an instance id, or a list of instance ids")
        if len(set(targets)) != len(targets):
            raise Json5Error(f"{label}: an adjustment's `target` list names an instance twice")
        target = ", ".join(targets)
        for key in entry:
            if key not in ("target", "when") and key not in ADJUSTMENT_OPERATIONS:
                raise Json5Error(
                    f"{label}: adjustment on `{target}` writes `{key}`; an adjustment writes "
                    + ", ".join(f"`{name}`" for name in ADJUSTMENT_OPERATIONS)
                )
        written_operations = [key for key in ADJUSTMENT_OPERATIONS if writes_operation(entry, key)]
        if not written_operations:
            raise Json5Error(
                f"{label}: adjustment on `{target}` names no operation; write "
                + ", ".join(f"`{name}`" for name in ADJUSTMENT_OPERATIONS)
            )
        if "when" in entry and not entry["when"]:
            raise Json5Error(
                f"{label}: adjustment on `{target}` declares an empty `when`; "
                "name the axes it guards on, or leave `when` out"
            )
        for key in ("set_arguments", "set_links", "add_links", "set_daemon_scopes"):
            if any(not name.strip() for name in (entry.get(key) or {})):
                raise Json5Error(
                    f"{label}: adjustment on `{target}` names an empty key under `{key}`"
                )
        if any(not slot.strip() for slot in (entry.get("unset_links") or [])):
            raise Json5Error(f"{label}: adjustment on `{target}` unsets an empty link key")
        variable_lists = launch_variable_lists(entry.get("set_env_from_launch", []), label, target)
        for variables in variable_lists:
            if not isinstance(variables, list) or any(
                not isinstance(variable, str) or not variable.strip() for variable in variables
            ):
                raise Json5Error(
                    f"{label}: adjustment on `{target}` writes `set_env_from_launch` as a list of "
                    "variable names"
                )
            if len(set(variables)) != len(variables):
                raise Json5Error(
                    f"{label}: adjustment on `{target}` names one launch variable twice in "
                    "`set_env_from_launch`"
                )
        every_name = [variable for variables in variable_lists for variable in variables]
        if len(set(every_name)) != len(every_name):
            raise Json5Error(
                f"{label}: adjustment on `{target}` names one launch variable in two sets of "
                "`set_env_from_launch`; each variable is in one set only"
            )
        for slot, targets in (entry.get("add_links") or {}).items():
            if not targets:
                raise Json5Error(
                    f"{label}: adjustment on `{target}` adds no target to slot `{slot}`"
                )
            if len(set(targets)) != len(targets):
                raise Json5Error(
                    f"{label}: adjustment on `{target}` adds one target to slot `{slot}` twice"
                )
            if any(not isinstance(one, str) or not one.strip() for one in targets):
                raise Json5Error(
                    f"{label}: adjustment on `{target}` adds an empty target to slot `{slot}`"
                )


def fragment_parts(spec, label, depth=1, axis=None):
    """An option's fragment parts in order: the files it names, then a body
    written in place. A path string names one file, and an object names them
    under `fragments` and carries the launcher's `adjustments` for the option
    beside a body of its own. `depth` says how deep the option sits: an option
    inside a body, two levels down, carries no `adjustments`."""
    if isinstance(spec, str):
        if not spec.strip():
            raise Json5Error(
                f"{label}: a fragment path cannot be empty; name a `launcher_fragment/v1` "
                "file relative to this document's directory"
            )
        return [spec]
    if isinstance(spec, list):
        raise Json5Error(
            f"{label}: an option is a fragment path or an object; several fragments are "
            'listed as `{ fragments: ["a.json5", "b.json5"] }`'
        )
    if not isinstance(spec, dict):
        raise Json5Error(f"{label}: an option is a fragment path or an object")
    for key in spec:
        if key not in OPTION_KEYS and key not in BODY_KEYS:
            raise Json5Error(
                f"{label}: unknown key `{key}`; an option takes "
                f"{', '.join(f'`{known}`' for known in (*OPTION_KEYS, *BODY_KEYS))}"
            )
    files = spec.get("fragments")
    if files is not None and (
        not isinstance(files, list)
        or not files
        or any(not isinstance(part, str) or not part.strip() for part in files)
    ):
        raise Json5Error(
            f"{label}: `fragments` names at least one `launcher_fragment/v1` path, "
            "or is left out"
        )
    if "adjustments" in spec:
        if axis and isinstance(spec.get("adjustments"), list):
            for entry in spec["adjustments"]:
                if isinstance(entry, dict) and axis in (entry.get("when") or {}):
                    raise Json5Error(
                        f"{label}: adjustment on `{entry.get('target')}` guards on `{axis}`, "
                        "the axis this option fills; selecting the option is the guard, so "
                        "name the other axes only"
                    )
        if depth > 1:
            raise Json5Error(
                f"{label}: declares `adjustments`, which an option inside a body does not "
                "carry: write them under the option whose body declares this axis, or, in a "
                "fragment file, under the fragment's own top-level `adjustments`"
            )
        if spec["adjustments"] == []:
            raise Json5Error(
                f"{label}: `adjustments` names no entry; leave the key out, or name the "
                "entries it runs"
            )
        check_adjustments(spec["adjustments"], label)
    for key, shape in BODY_SHAPES.items():
        if key in spec and not isinstance(spec[key], shape):
            kind = "a list" if shape is list else "an object"
            raise Json5Error(f"{label}: `{key}` is {kind}")
    body = {key: value for key, value in spec.items() if key not in OPTION_KEYS}
    return [*(files or []), *([body] if body else [])]


class Reader:
    """Reads a launcher and every fragment it composes, collecting the
    repository-relative path of each fragment file."""

    def __init__(self, root):
        self.root = root
        self.references = set()

    def launcher(self, path):
        document = load_json5(os.path.join(self.root, path), path)
        if not isinstance(document, dict):
            raise Json5Error(f"{path}: a launcher document is an object")
        directory = posixpath.dirname(path)

        def read_option(axis, option, spec):
            return self.option_axes(spec, directory, f"{path} option {axis}.{option}", 1, axis)

        axes = read_axes(document, path, "launcher", read_option)
        copies, unlisted = deployed_copies(document, axes, path)
        return Launcher(
            axes,
            sorted(self.references),
            copies,
            bool(document.get("core_nodes")),
            unlisted,
        )

    def option_axes(self, spec, directory, label, depth, axis=None):
        """The axes an option's fragments declare, their own options read
        one level down; a fragment two levels down declares none."""
        axes = []
        for part in fragment_parts(spec, label, depth, axis):
            if isinstance(part, str):
                reference = posixpath.normpath(posixpath.join(directory, part))
                self.references.add(reference)
                body = load_json5(os.path.join(self.root, reference), reference)
                body_directory = posixpath.dirname(reference)
                body_label = reference
            else:
                body, body_directory, body_label = part, directory, f"inline fragment of {label}"
            if not isinstance(body, dict):
                raise Json5Error(f"{body_label}: a fragment document is an object")
            if depth > 1:
                if body.get("components"):
                    raise Json5Error(
                        f"{body_label}: a fragment two levels below the launcher declares no components"
                    )
                continue

            def read_option(axis, option, nested_spec):
                return self.option_axes(
                    nested_spec, body_directory,
                    f"{body_label} option {axis}.{option}", depth + 1, axis,
                )

            axes.extend(read_axes(body, body_label, "fragment", read_option))
        return axes


def read_launcher(root, path):
    """One launcher and every fragment it composes."""
    return Reader(root).launcher(path)


# ---------------------------------------------------------------------------
# enumerate
# ---------------------------------------------------------------------------


def axis_states(axis):
    """Every state of one axis, peppy's order: options in declaration
    order, unfilled last where the cardinality allows."""
    states = list(axis.options)
    if axis.allows_unfilled:
        states.append(None)
    return states


def peppy_selection_count(launcher):
    """The selection space of `launcher` as peppy's cross-combination check
    counts it (peppy dev 3ca29d51, crates/daemon-config-internal/src/launcher/
    compose/check.rs:220-239 `above_ceiling` and :750-778 `axis_state_count`,
    `copy_space_size`, `stack_space_size`; launcher/types.rs:211-225 and
    composition.rs:79-86 for which axes are the stack's and which allow
    none): the stack's space times one plus the space of every option of a
    repeatable axis. An axis counts its options, and one more where it may
    stay unfilled; an option's space is the product of its own axes' counts,
    one level deep; the stack's space is, over the stack's axes, the product
    of each axis's options' spaces summed, plus one where it may stay
    unfilled."""

    def states(axis):
        return len(axis.options) + int(axis.allows_unfilled)

    def option_space(axis, option):
        return math.prod(states(own) for own in axis.nested.get(option, []))

    stack = math.prod(
        sum(option_space(axis, option) for option in axis.options) + int(axis.allows_unfilled)
        for axis in launcher.axes
        if not axis.repeatable
    )
    copies = sum(option_space(axis, option) for axis in launcher.axes if axis.repeatable for option in axis.options)
    return stack * (1 + copies)


def is_fixed(axis):
    """A `one` axis with a single option, deployed, holds that option in
    every launch and is no choice to write out; its option's axes stay in
    reach."""
    return axis.deployed is not None and axis.cardinality == "one" and len(axis.options) == 1


def selections_of(axes, head=()):
    """Every combination of the states of `axes` and of the axes their
    selected options bring in reach, as lists of `(axis, option)`."""
    selections = [list(head)]
    for axis in axes:
        extended = []
        for selection in selections:
            for option in axis_states(axis):
                entry = selection + ([] if is_fixed(axis) else [(axis.name, option)])
                nested = axis.nested.get(option, []) if option else []
                extended.extend(selections_of(nested, entry))
        selections = extended
    return selections


@dataclass(frozen=True)
class Combination:
    """One launch: the words over the stack's axes, the options `--join
    OPTION:NAME` starts a copy of with the launch, and, joined afterwards,
    at most one copy."""

    words: list
    join_option: str | None = None
    join_words: list = field(default_factory=list)
    launch_joins: tuple = ()


def copy_selections(axes, copy):
    """Every selection of a deployed copy's own axes other than the one it
    already runs, as the `NAME.axis=option` launch words that select it."""
    own = next((axis.nested.get(copy.option, []) for axis in axes if axis.name == copy.axis), [])
    runs = {axis.name: copy.selected.get(axis.name, axis.deployed) for axis in own}
    return [
        [(f"{copy.name}.{axis}", option) for axis, option in selection]
        for selection in selections_of(own)
        if any(option != runs.get(axis) for axis, option in selection)
    ]


def defaults_fill(axes):
    """Whether a copy that writes no word is complete: every `one` axis of
    `axes` deploys a default, and so do the axes that default brings in
    reach. A `one` axis without a default is named by every join."""
    return all(
        axis.cardinality != "one" or (axis.deployed is not None and defaults_fill(axis.nested.get(axis.deployed, [])))
        for axis in axes
    )


def join_selections(own):
    """Every join of one option, as the selections its join words write out.
    The plain join comes first where the option's defaults complete the copy:
    it writes no word, so the copy is whatever the launcher's entry for the
    option and the option's fragment give it, and it is the join an operator
    types. Every selection of the option's own axes that writes a word
    follows, in peppy's order. A selection leaving every axis unfilled writes
    none, so it is the plain join."""
    selections = selections_of(own)
    plain = [selection for selection in selections if not render_words(selection)]
    if not plain and defaults_fill(own):
        plain = [[]]
    return plain + [selection for selection in selections if render_words(selection)]


def launcher_selections(axes, copies=(), unlisted=()):
    """Every launch of the launcher, peppy's order: each stack selection
    bare, then with each deployed copy's own axes selected by launch word,
    then with each option the file sets up without listing a copy started
    by `--join OPTION:NAME`, then with every copy a repeatable axis can add
    joined onto it. A `one_or_more` axis the file leaves without a copy is
    filled by every launch, which names one of its options with `--join`,
    each option in turn; a join onto that stack would run under the name the
    launch's copy holds, so the joins are left out."""
    stack = [axis for axis in axes if not axis.repeatable]
    deployed = [words for copy in copies for words in copy_selections(axes, copy)]
    joined = [
        (option, selection)
        for axis in axes
        if axis.repeatable
        for option in axis.options
        for selection in join_selections(axis.nested.get(option, []))
    ]
    held = [
        axis
        for axis in axes
        if axis.cardinality == "one_or_more" and all(copy.axis != axis.name for copy in copies)
    ]
    held_options = {option for axis in held for option in axis.options}
    others = [option for option in unlisted if option not in held_options]
    combinations = []
    for selection in selections_of(stack):
        if not held:
            combinations.append(Combination(selection))
            for words in deployed:
                combinations.append(Combination(selection + words))
            for option in unlisted:
                combinations.append(Combination(selection, launch_joins=(option,)))
            for option, own in joined:
                combinations.append(Combination(selection, option, own))
            continue
        for names in itertools.product(*(axis.options for axis in held)):
            combinations.append(Combination(selection, launch_joins=names))
            for words in deployed:
                combinations.append(Combination(selection + words, launch_joins=names))
            for option in others:
                combinations.append(Combination(selection, launch_joins=names + (option,)))
    return combinations


def render_words(selection):
    return ",".join(f"{axis}={option}" for axis, option in selection if option)


# ---------------------------------------------------------------------------
# The inventory: every launcher and every combination it admits
# ---------------------------------------------------------------------------


def combination_label(name, words, join_option, join_words, local, launch_joins=()):
    """A combination's display name: the launcher, its selection, the copies
    it starts with `--join`, its join, its placement."""
    label = f"{name} ({words})" if words else name
    for option in launch_joins:
        label += f" --join {option}:{COPY_NAME}"
    if join_option:
        label += f" + join {join_option}"
        if join_words:
            label += f" ({join_words})"
    if local:
        label += " [--local]"
    return label


@dataclass(frozen=True)
class Candidate:
    """One combination of one launcher, spelled the way `peppy` takes it:
    launch words, the option joined afterwards, the join's own words."""

    launcher: str
    path: str
    words: str
    join_option: str
    join_words: str
    #: The launcher declares `core_nodes`, which CI places on the one daemon.
    local: bool
    #: The copies the launcher's file deploys, which a join comes up beside.
    file_copies: tuple = ()
    #: The options `--join OPTION:NAME` starts a copy of with the launch.
    launch_joins: tuple = ()

    @property
    def key(self):
        return (self.launcher, self.words, self.launch_joins, self.join_option, self.join_words)

    @property
    def launch_key(self):
        """The combination `stack launch` alone brings up: this one without
        its join."""
        return (self.launcher, self.words, self.launch_joins, "", "")

    @property
    def names_a_copy(self):
        """The combination names a copy on the command line, with the launch
        or on a `stack join` after it."""
        return bool(self.launch_joins or self.join_option)

    @property
    def label(self):
        return combination_label(
            self.launcher, self.words, self.join_option, self.join_words, self.local,
            self.launch_joins,
        )


@dataclass(frozen=True)
class LauncherInventory:
    """One launcher of the repository index: its file, the fragment files
    its options compose, and every combination of its axes."""

    name: str
    path: str
    references: list
    candidates: list

    @property
    def files(self):
        return {self.path, *self.references}


def read_index(root):
    """The launchers `peppy_repository.json5` lists, name to path."""
    index = load_json5(os.path.join(root, "peppy_repository.json5"), "peppy_repository.json5")
    launchers = index.get("launchers") if isinstance(index, dict) else None
    if not isinstance(launchers, dict) or not launchers:
        raise Json5Error("peppy_repository.json5: lists no `launchers`")
    paths = {}
    for name, entry in launchers.items():
        if not isinstance(entry, dict) or "path" not in entry:
            raise Json5Error(f"peppy_repository.json5: launcher `{name}` has no `path`")
        paths[name] = entry["path"]
    return paths


def read_launcher_inventory(root, name, path):
    launcher = read_launcher(root, path)
    combinations = launcher_selections(launcher.axes, launcher.copies, launcher.unlisted)
    if len(combinations) > COMBINATION_CEILING:
        raise Json5Error(
            f"{path}: the selection space has {len(combinations)} combinations, "
            f"more than the {COMBINATION_CEILING} this check enumerates"
        )
    file_copies = tuple(copy.name for copy in launcher.copies)
    candidates = [
        Candidate(
            name,
            path,
            render_words(combination.words),
            combination.join_option or "",
            render_words(combination.join_words),
            launcher.declares_core_nodes,
            file_copies,
            combination.launch_joins,
        )
        for combination in combinations
    ]
    return LauncherInventory(name, path, launcher.references, candidates)


def read_inventory(root):
    """Every launcher the index lists, in its order."""
    return [
        read_launcher_inventory(root, name, path) for name, path in read_index(root).items()
    ]


def read_base_inventory(root):
    """The inventory of the tree a pull request branched from. That tree is
    read as a reference, not as the thing under test: a launcher of it this
    reader refuses is left out, so every combination of the launcher's
    current file counts as changed."""
    try:
        index = read_index(root)
    except Json5Error:
        return []
    inventory = []
    for name, path in index.items():
        try:
            inventory.append(read_launcher_inventory(root, name, path))
        except Json5Error:
            continue
    return inventory


def command_enumerate(root):
    for launcher in read_inventory(root):
        print(f"launcher\t{launcher.name}\t{launcher.path}\t{','.join(launcher.references)}")
        for candidate in launcher.candidates:
            print(
                "combo\t{}\t{}\t{}\t{}\t{}\t{}".format(
                    candidate.launcher,
                    candidate.words,
                    ",".join(candidate.launch_joins),
                    candidate.join_option,
                    candidate.join_words,
                    "local" if candidate.local else "-",
                )
            )


# ---------------------------------------------------------------------------
# scope: what a change can reach
# ---------------------------------------------------------------------------


#: The files under .github that .github/workflows/tests.yml runs or reads:
#: the workflow, the lockfile that pins the commits of its actions, its
#: scripts, the local actions and the skip file. A name that ends with `/` is
#: a directory.
TEST_HARNESS = (
    ".github/workflows/tests.yml",
    ".github/workflows/actions.lock",
    ".github/scripts/",
    ".github/actions/",
    ".github/unlaunchable-nodes.json5",
)

#: The directories of review, agent and editor settings, at any depth.
METADATA_DIRECTORIES = {".claude", ".opencodereview", ".vscode"}

#: The files that no launch and no check reads, by their lowercase name: the
#: licence, the notice and the MCP settings of the agents. A Markdown file is
#: metadata too. `.gitignore` is not: `peppy repo index` reads it.
METADATA_FILES = {"license", "license.txt", "notice", "notice.txt", ".mcp.json"}


def is_test_harness(path):
    """Whether the test workflow runs or reads the file at `path`."""
    return any(
        path.startswith(entry) if entry.endswith("/") else path == entry
        for entry in TEST_HARNESS
    )


def is_metadata(path):
    """Whether a file outside every launcher is one that no launch and no
    check reads.

    Under .github, each file is metadata but the test harness: the code
    owners, the templates and the other workflows. Outside it, documentation,
    the licence and the review, agent and editor settings are. Each other
    file is not, so a file that no rule names puts every combination in
    scope.
    """
    if path.startswith(".github/"):
        return not is_test_harness(path)
    parts = PurePosixPath(path).parts
    if METADATA_DIRECTORIES.intersection(parts):
        return True
    name = parts[-1].lower()
    return name.endswith(".md") or name in METADATA_FILES


class ScopeKind(enum.Enum):
    #: Every combination of every launcher.
    EVERYTHING = "everything"
    #: The combinations whose resolved plan differs from the base tree's.
    CHANGED = "changed"
    #: No combination: the change touches metadata alone.
    NOTHING = "nothing"


@dataclass(frozen=True)
class Scope:
    kind: ScopeKind
    reason: str
    #: The launcher files the pull request changes, for a changed scope: the
    #: launchers whose files hold one are the ones the change reaches.
    changed: tuple


def classify_scope(changed_files, launcher_files):
    """What a run covers, from the files a pull request changes (`None`
    outside a pull request) and the files the launchers are made of, in the
    pull request's tree and in its base.

    A launcher's whole behavior is the plan its combinations resolve to, so
    a change confined to launcher files reaches exactly the combinations
    whose plan it moves. Nothing narrower can be proven safe for a file
    outside every launcher, so it selects every combination, except
    metadata (see `is_metadata`), which nothing launches.
    """
    if changed_files is None:
        return Scope(ScopeKind.EVERYTHING, "no pull request diff narrows this run", ())
    if not changed_files:
        return Scope(ScopeKind.EVERYTHING, "the pull request's diff names no file", ())
    outside = [file for file in changed_files if file not in launcher_files]
    unknown = [file for file in outside if not is_metadata(file)]
    if unknown:
        return Scope(ScopeKind.EVERYTHING, f"`{unknown[0]}` is outside every launcher", ())
    if len(outside) == len(changed_files):
        return Scope(
            ScopeKind.NOTHING,
            "this pull request changes only metadata outside every launcher",
            (),
        )
    return Scope(
        ScopeKind.CHANGED,
        "this pull request changes launcher files alone, so only the combinations "
        "whose resolved plan differs from the base tree's can behave differently",
        tuple(file for file in changed_files if file in launcher_files),
    )


def read_pull_request(base_sha, base_root):
    """The files a pull request changes against the commit it branched from,
    with the tree of that commit extracted at `base_root`, so the plan can
    resolve the same combinations in both trees and keep the ones that
    differ. `None` outside a pull request (no `base_sha`), and when the base
    cannot be found or read: the run then covers every combination.

    With no rename detection, a moved or deleted file counts at its old path
    too.
    """
    if not base_sha:
        return None

    def run(command, **options):
        return subprocess.run(command, check=True, capture_output=True, **options).stdout

    try:
        base = run(["git", "merge-base", base_sha, "HEAD"], text=True).strip()
        diff = run(["git", "diff", "--no-renames", "--name-only", base, "HEAD"], text=True)
        archive = run(["git", "archive", base])
        os.makedirs(base_root, exist_ok=True)
        run(["tar", "-x", "-C", str(base_root)], input=archive)
    except subprocess.CalledProcessError as error:
        reason = os.fsdecode(error.stderr or b"").strip() or str(error)
    except OSError as error:
        reason = str(error)
    else:
        return [line for line in diff.splitlines() if line]
    print(
        f"::warning::could not read the pull request's base, so this run covers every "
        f"combination: {reason}",
        flush=True,
    )
    return None


def write_scope(scope, path):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(
            {"kind": scope.kind.value, "reason": scope.reason, "changed": list(scope.changed)},
            handle,
        )


def read_scope(path):
    with open(path, encoding="utf-8") as handle:
        document = json.load(handle)
    return Scope(ScopeKind(document["kind"]), document["reason"], tuple(document["changed"]))


SCOPE_HEADLINES = {
    ScopeKind.EVERYTHING: "Running every combination",
    ScopeKind.CHANGED: "Running the combinations this pull request changes",
    ScopeKind.NOTHING: "Running nothing",
}

#: Fragment that brings the workflow director into a launcher. Any change to a
#: launcher or fragment composing it triggers the workflow bundle end-to-end job.
WORKFLOW_CONTROL_FRAGMENT = "mcp/fragments/workflow_control.json5"


def workflow_launcher_files(root, base_root=None):
    """Repository-relative paths belonging to launchers that reference workflow_control."""
    files = set()
    for launcher in read_inventory(root):
        if WORKFLOW_CONTROL_FRAGMENT in launcher.files:
            files |= launcher.files
    if base_root is not None:
        for launcher in read_base_inventory(base_root):
            if WORKFLOW_CONTROL_FRAGMENT in launcher.files:
                files |= launcher.files
    return files


def workflow_e2e_needed(scope, workflow_files):
    """Whether the workflow bundle end-to-end check must run for `scope`."""
    if scope.kind is ScopeKind.EVERYTHING:
        return True
    if scope.kind is ScopeKind.CHANGED:
        return any(path in workflow_files for path in scope.changed)
    return False


def set_touches_sibling(resolved_set_json):
    """Whether `hub-ci-peppy`'s `set` output includes a non-default branch in peppy or a sibling hub."""
    if not resolved_set_json or not resolved_set_json.strip():
        return False
    try:
        data = json.loads(resolved_set_json)
    except ValueError:
        return False
    peppy = data.get("peppy") or {}
    if peppy.get("ref") not in (None, "dev"):
        return True
    for hub_name, entry in (data.get("hubs") or {}).items():
        if hub_name == "launchers-hub":
            continue
        if isinstance(entry, dict) and entry.get("ref") not in (None, "main", "checkout"):
            return True
    return False


def command_scope(root, changed_files, base_root, scope_path):
    """Write the scope of a change to `scope_path`, the run summary and the
    step outputs: `any`, whether anything is planned, and `workflow_e2e`.
    `base_root` holds the base tree of a pull request, `None` outside one."""
    launcher_files = set()
    for launcher in read_inventory(root):
        launcher_files |= launcher.files
    if base_root is not None:
        for launcher in read_base_inventory(base_root):
            launcher_files |= launcher.files
    scope = classify_scope(changed_files, launcher_files)
    write_scope(scope, scope_path)

    headline = f"{SCOPE_HEADLINES[scope.kind]}: {scope.reason}."
    print(headline)
    append_to_env_file("GITHUB_STEP_SUMMARY", f"\n{headline}\n")
    planned = "false" if scope.kind is ScopeKind.NOTHING else "true"
    workflow_e2e = "true" if workflow_e2e_needed(scope, workflow_launcher_files(root, base_root)) else "false"
    append_to_env_file("GITHUB_OUTPUT", f"any={planned}\nworkflow_e2e={workflow_e2e}\n")


def append_to_env_file(variable, text):
    """Appends to the file a GitHub Actions variable names, where there is
    one: the step summary, the step outputs."""
    path = os.environ.get(variable)
    if not path:
        return
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(text)


# ---------------------------------------------------------------------------
# resolve: what each combination would run
# ---------------------------------------------------------------------------


class Verdict(enum.Enum):
    LAUNCH = "launch"
    #: The launcher's own constraints refuse the selection.
    REFUSED = "refused"
    #: A deployed node needs what the runner lacks, per the skip file.
    SKIPPED = "skipped"
    #: The copy runs only where the launcher's file deploys it.
    FILE_ONLY = "file-only"
    #: It resolves, but this machine's caches lack a node manifest the link
    #: rules read or an exposure document the daemon scope rules read, so the
    #: resolve proves less than it looks like it proves.
    UNCHECKED = "unchecked"
    #: It does not resolve and nothing above explains why.
    BROKEN = "broken"


@dataclass(frozen=True)
class Resolution:
    verdict: Verdict
    detail: str
    #: The flattened launcher, where the combination resolves.
    plan: dict | None = None
    #: The launch variables the launch needs from the shell that launches,
    #: sorted, where the combination resolves.
    launch_variables: tuple = ()
    #: The `any_of`s of which the launch needs one complete set, where the
    #: combination resolves: each its sets in order, each set its names,
    #: sorted.
    any_ofs: tuple = ()

    def fingerprint(self, candidate):
        """Everything a launch of the combination depends on: two trees
        giving a combination the same fingerprint launch the same thing."""
        return canonical([
            self.verdict.value, self.detail, self.plan, candidate.local, list(self.launch_variables),
            self.any_ofs,
        ])


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def sanitize(text, limit=300):
    """One line, no tabs, no pipes (it lands in a markdown table), bounded."""
    line = re.sub(r"^(\[ERROR\] )?Error: ", "", text.strip())
    line = re.sub(r"[\t\r\n]+", " ", line).strip()
    if len(line) > limit:
        line = line[: limit - 3] + "..."
    return line.replace("|", "\\|")


def deployed_nodes(resolved):
    """The nodes a flattened launcher deploys, name to tag."""
    nodes = {}
    for deployment in resolved.get("deployments", []):
        source = deployment.get("source", {}) if isinstance(deployment, dict) else {}
        if isinstance(source, dict) and "name" in source:
            nodes[source["name"]] = source.get("tag", "")
    return nodes


def copy_instances(plan, name):
    """The ids of the instances a flattened launcher deploys for one copy.
    `core_node` is where the plan places an instance, which is the copy for
    a copy's instances and the core node a launcher declares for the rest,
    so a copy is read off the name it was joined under."""
    return sorted(
        instance.get("instance_id", "")
        for _node, instance in plan_instances(plan)
        if instance.get("core_node") == name
    )


def joined_into(plan, name):
    """What a joined copy is wired into beyond its own instances: what the
    copy comes up beside. A simulated robot's initializer and backbone link
    into the simulation's instance, and a copy that drives real hardware is
    wired into nothing outside itself."""
    own = set(copy_instances(plan, name))
    instances = plan_instances(plan)
    deployer_of = {instance.get("instance_id", ""): deployer for deployer, instance in instances}
    hosts = {
        target
        for _deployer, instance in instances
        if instance.get("instance_id", "") in own
        for target in wired_into(instance)
    } - own
    return frozenset(deployer_of[host] for host in hosts)


#: The node every robot runs to name its model, and its slot that links the
#: simulation the robot joins. A robot that drives its own hardware leaves
#: the slot vacant and joins no simulation.
INITIALIZER_NODE = "robot_initializer"
INITIALIZER_SIMULATION_SLOT = "simulation"


@dataclass(frozen=True)
class Stand:
    """A robot a simulation stands: the simulation's node and the model the
    robot's initializer names."""

    engine: str
    model: str


def robot_stands(plan, copies):
    """The robots the copies named in `copies` stand in a simulation, read
    off a flattened launcher: each copy's initializer whose simulation slot
    links an instance, as the node deploying that instance and the model the
    initializer names."""
    instances = plan_instances(plan)
    deployer_of = {instance.get("instance_id", ""): deployer for deployer, instance in instances}
    stands = []
    for deployer, instance in instances:
        if deployer != INITIALIZER_NODE or instance.get("core_node") not in copies:
            continue
        simulation = (instance.get("links") or {}).get(INITIALIZER_SIMULATION_SLOT)
        if not isinstance(simulation, str):
            continue
        engine = deployer_of.get(simulation.split("/", 1)[0])
        if engine is None:
            raise SystemExit(
                f"{instance.get('instance_id', 'an initializer')} joins the simulation "
                f"`{simulation}`, which the plan does not deploy"
            )
        stands.append(Stand(engine, str((instance.get("arguments") or {}).get("model", ""))))
    return stands


def scoped_models(plan):
    """The robot model each daemon scope of a flattened launcher gives the
    options it lists, option to model: a `robot_membership` scope names the
    model of each robot option a client may add, which the client shows
    before it adds one."""
    models = {}
    for _deployer, instance in plan_instances(plan):
        for scope in (instance.get("daemon_scopes") or {}).values():
            for entry in scope.get("options", []):
                models[entry["option"]] = entry["model"]
    return models


def initializer_models(plan, copy):
    """The models the initializers of the copy `copy` name, sorted."""
    return sorted(
        str((instance.get("arguments") or {}).get("model", ""))
        for deployer, instance in plan_instances(plan)
        if deployer == INITIALIZER_NODE and instance.get("core_node") == copy
    )


def scope_model_drift(plan, candidate):
    """Why the model a daemon scope gives an option is not the model of the
    robot a plain join of that option adds, or None where they agree or the
    combination joins no scoped option plainly. A join with no word of its
    own adds the robot a client adds with no feature, so its initializer
    names the model the scope must give."""
    joined = (*candidate.launch_joins, candidate.join_option)
    options = [option for option in joined if option]
    if len(options) != 1 or candidate.join_words:
        return None
    option, = options
    scoped = scoped_models(plan).get(option)
    if scoped is None:
        return None
    named = initializer_models(plan, COPY_NAME)
    if named == [scoped]:
        return None
    named_text = ", ".join(f"`{model}`" for model in named) or "no model"
    return (
        f"the daemon scope gives option `{option}` the model `{scoped}`, and the "
        f"{INITIALIZER_NODE} of its copy names {named_text}; write the model that "
        "the option's robot runs in the scope"
    )


def plan_instances(plan):
    """Every instance a flattened launcher deploys, and what deploys it: the
    node a deployment names, or the deployment's own source where it names
    none, which is how a deployment publishing MCP exposures reaches the
    stack. Two of those are two hosts, and a copy wired into one is proven
    apart from a copy wired into the other."""
    instances = []
    for deployment in plan.get("deployments", []):
        source = deployment.get("source", {}) if isinstance(deployment, dict) else {}
        name = source.get("name") if isinstance(source, dict) else None
        deployer = name or canonical(source)
        instances += [(deployer, instance) for instance in deployment.get("instances", [])]
    return instances


def wired_into(instance):
    """The instances one instance links to. A link names one instance, a list
    of them, or a vacancy, which names none; a link onto a pairing slot names
    the slot after the instance it is on (`simulation_inst/arms`)."""
    targets = []
    for key, value in (instance.get("links") or {}).items():
        if isinstance(value, str):
            targets.append(value)
        elif isinstance(value, list) and all(isinstance(item, str) for item in value):
            targets += value
        elif not (isinstance(value, dict) and "vacant" in value):
            raise SystemExit(
                f"the link `{key}` of {instance.get('instance_id', 'an instance')} is "
                f"neither an instance, a list of them, nor a vacancy: {value!r}"
            )
    return {target.split("/", 1)[0] for target in targets}


def read_node_reasons(path):
    """The skip file, which says of a node what no launcher can: what the
    runner it would launch on lacks. Node name to reason."""
    reasons = {}
    for entry in load_json5(path, path) or []:
        if not isinstance(entry, dict) or "node" not in entry:
            raise Json5Error(f"{path}: an entry has no `node`")
        reasons[entry["node"]] = entry.get("reason", "no reason given")
    return reasons


def previewed_words(join_words):
    """A previewed join's own selection, as the launch words that name its
    copy: `bravo.axis=option`, the way a word selects the own axis of a copy
    the file deploys."""
    return ",".join(f"{COPY_NAME}.{word}" for word in join_words.split(",") if word)


def resolve_selection(words, join_option, join_words, launch_joins=()):
    """The preview of one combination, as one selection of `peppy stack
    resolve --selections`: the words of the launch, with those of the copy
    it joins under that copy's name, and each copy it names with `--join`."""
    selection = ",".join(part for part in (words, previewed_words(join_words)) if part)
    named = (*launch_joins, join_option) if join_option else launch_joins
    return {
        "with": [word for word in selection.split(",") if word],
        "join": [f"{option}:{COPY_NAME}" for option in named],
    }


def launched_plan(resolved):
    """The flattened launcher that `stack resolve` gives, less its
    `description`: that is prose for the people who choose and start the
    launcher, and no launch reads it. So a change to the description alone
    moves no combination's plan."""
    return {key: value for key, value in resolved.items() if key != "description"}


def resolution_of(candidate, record, skips):
    """What a runner can do with one combination, from the record `peppy
    stack resolve --selections` printed for it: the flat launcher and the
    lines of the report, or the message the resolve fails with."""
    if "error" in record:
        output = record["error"].strip()
        if DAEMON_SCOPE_REFUSAL_MARK in output:
            return Resolution(Verdict.BROKEN, output)
        if CONSTRAINT_REFUSAL_MARK in output:
            return Resolution(Verdict.REFUSED, output)
        if candidate.names_a_copy and JOIN_CHANGE_MARK in output:
            return Resolution(Verdict.FILE_ONLY, output)
        return Resolution(Verdict.BROKEN, output)
    report = record["report"]
    unchecked = [line for line in report if any(mark in line for mark in UNCHECKED_MARKS)]
    if unchecked:
        return Resolution(Verdict.UNCHECKED, " ".join(unchecked))
    plan = launched_plan(record["launcher"])
    variables = needed_launch_variables(report)
    any_ofs = needed_any_ofs(report)
    nodes = deployed_nodes(plan)
    hits = [(node, skips[node]) for node in sorted(nodes) if node in skips]
    if hits:
        detail = "; ".join(f"deploys {node}: {reason}" for node, reason in hits)
        return Resolution(Verdict.SKIPPED, detail, plan, variables, any_ofs)
    # A joined copy comes up beside the copies the file deploys.
    return Resolution(Verdict.LAUNCH, "-", plan, variables, any_ofs)


def needed_launch_variables(report):
    """The launch variables the lines of a resolve's report say the launch
    needs from the shell that launches, sorted: each variable of a list, and
    each name of each set of an `any_of`."""
    names = set()
    for line in report:
        if need := LAUNCH_VARIABLE_NEED.match(line):
            names.add(need.group(1))
        elif sets := LAUNCH_VARIABLE_SET_NEED.match(line):
            names.update(BACKTICKED.findall(sets.group(1)))
    return tuple(sorted(names))


def needed_any_ofs(report):
    """The `any_of`s of which the lines of a resolve's report say the launch
    needs one complete set, in the order of the lines: each the tuple of its
    sets in order, each set the tuple of its names, sorted."""
    return tuple(
        tuple(tuple(sorted(BACKTICKED.findall(written))) for written in sets.group(1).split(NEXT_SET))
        for line in report
        if (sets := LAUNCH_VARIABLE_SET_NEED.match(line))
    )


def first_sets(resolution):
    """The names of the first set of each `any_of` the launch needs, sorted:
    the launch variables that make each `any_of` come up through its first
    set, whatever the environment of the job holds."""
    return sorted({name for any_of in resolution.any_ofs for name in any_of[0]})


def resolve_launcher(root, launcher, skips):
    """Every combination of one launcher previewed by one `peppy stack
    resolve --selections`, in the order of its candidates. One process reads
    the launcher, its fragments and this machine's caches once for all of
    them, and prints one record for each.

    A launcher peppy does not load fails the command with no record: every
    combination of it is broken, with what the command printed."""
    selections = "".join(
        json.dumps(resolve_selection(
            candidate.words, candidate.join_option, candidate.join_words, candidate.launch_joins,
        )) + "\n"
        for candidate in launcher.candidates
    )
    # peppy's own logging is held to errors, so a failure prints its cause
    # alone.
    resolve = subprocess.run(
        ["peppy", "stack", "resolve", launcher.path, "--selections", "-"],
        input=selections,
        capture_output=True,
        text=True,
        cwd=root,
        env={**os.environ, "RUST_LOG": "error"},
    )
    if resolve.returncode != 0:
        broken = Resolution(Verdict.BROKEN, (resolve.stderr + resolve.stdout).strip())
        return [broken for _ in launcher.candidates]
    records = resolve.stdout.splitlines()
    if len(records) != len(launcher.candidates):
        raise SystemExit(
            f"{launcher.path}: `peppy stack resolve --selections` printed {len(records)} "
            f"records for {len(launcher.candidates)} selections"
        )
    return [
        resolution_of(candidate, json.loads(record), skips)
        for candidate, record in zip(launcher.candidates, records)
    ]


def resolve_inventory(root, inventory, skips):
    """Every combination of `inventory` resolved, keyed like its candidate."""
    return {
        candidate.key: resolution
        for launcher in inventory
        for candidate, resolution in zip(launcher.candidates, resolve_launcher(root, launcher, skips))
    }


def changed_candidates(candidates, resolutions, base_candidates, base_resolutions):
    """The combinations whose launch the change can move: the ones the base
    tree lacks, and the ones it resolves to another fingerprint."""
    base_fingerprints = {
        candidate.key: base_resolutions[candidate.key].fingerprint(candidate)
        for candidate in base_candidates
    }
    return [
        candidate
        for candidate in candidates
        if resolutions[candidate.key].fingerprint(candidate)
        != base_fingerprints.get(candidate.key)
    ]


# ---------------------------------------------------------------------------
# coverage: the launches that stand for every launchable combination
# ---------------------------------------------------------------------------
#
# A launch proves that each node instance it deploys builds, starts and
# signals ready as configured, beside the instances it runs with. Two
# combinations deploying the same configured instances side by side prove
# the same thing, so the run launches a subset: every configuration of a
# node instance any selected combination deploys, and every pair of
# configurations any of them runs side by side, runs in at least one launch,
# and every launcher is launched at least once. A stack instance's
# configuration is its own: the links a copy adds to it are the copy's, so
# a server every robot is listed on is one configuration however many
# robots fill its sets, and each robot's instances count as themselves.
# What separates two combinations a launch cannot tell apart is already
# held by `peppy repo index --check` and by the resolve of every
# combination.
#
# The plain join is the one spelling a launch does tell apart. It writes no
# word, so the daemon alone decides what the copy is, from the launcher's
# entry for the option and the option's fragment, and the launch job holds
# what comes up to the preview. A join spelling the same selection out proves
# none of that. So each option of each launcher is joined plain in at least
# one launch, once for each set of instances the copy comes up wired into:
# standing a joined robot beside the ones already standing is each
# simulation's own work, so what one of them proves says nothing about the
# next. Where the joined option is the one the file deploys, the two copies
# carry the same settings and the same preferred port among them, which is
# the pair a join with words of its own may never form.


def instance_configurations(plan, copies):
    """Every node instance a flattened launcher deploys, as the canonical
    text of its source and its configuration: a copy's instance whole, a
    stack instance without the links into `copies`, which are the copies'
    own."""
    copy_of = {
        instance.get("instance_id", ""): instance.get("core_node")
        for _deployer, instance in plan_instances(plan)
    }
    configurations = set()
    for deployment in plan.get("deployments", []):
        for instance in deployment.get("instances", []):
            if instance.get("core_node") not in copies:
                instance = without_links_into(instance, copies, copy_of)
            configurations.add(canonical([deployment.get("source"), instance]))
    return configurations


def without_links_into(instance, copies, copy_of):
    """The instance with every link target inside `copies` dropped, and a
    slot left with none dropped with it. `copy_of` says where the plan
    places each instance, which is the copy for a copy's instances."""
    def outside(target):
        return copy_of.get(target.split("/", 1)[0]) not in copies

    links = {}
    for slot, value in (instance.get("links") or {}).items():
        if isinstance(value, str):
            if outside(value):
                links[slot] = value
        elif isinstance(value, list):
            kept = [target for target in value if not isinstance(target, str) or outside(target)]
            if kept:
                links[slot] = kept
        else:
            links[slot] = value
    return {**instance, "links": links} if links or "links" in instance else instance


def running_states(candidate, resolutions):
    """The sets of instances a combination's launch has running together,
    one after the other. A launch without a join has one: the resolved plan.
    A launch with a join has two: the launch itself, which is the same
    combination without its join, then the stack with the joined copy beside
    the file's copies."""
    resolution = resolutions[candidate.key]
    plan = resolution.plan
    copies = candidate.file_copies + ((COPY_NAME,) if candidate.launch_joins else ())
    if not candidate.join_option:
        return [instance_configurations(plan, copies)]
    launched = resolutions.get(candidate.launch_key)
    if launched is None or launched.plan is None:
        raise SystemExit(
            f"{candidate.label} resolves with its join, but the launch it joins, "
            f"{combination_label(candidate.launcher, candidate.words, '', '', candidate.local)}, "
            "does not resolve"
        )
    return [
        instance_configurations(launched.plan, copies),
        instance_configurations(plan, copies + (COPY_NAME,)),
    ]


def coverage_units(candidate, states, hosts):
    """What a launch of the combination proves: its launcher launches, each
    configured instance comes up, each two of them come up side by side, and
    a plain join gives the copy what its preview says, beside the file's
    copies, wired into the `hosts` this launch stands them in."""
    units = {("launcher", candidate.launcher)}
    if candidate.join_option and not candidate.join_words:
        units.add(("plain join", candidate.launcher, candidate.join_option, tuple(sorted(hosts))))
    for option in candidate.launch_joins:
        units.add(("launch join", candidate.launcher, option))
    for state in states:
        units.update(("configuration", configuration) for configuration in state)
        units.update(("pair", *pair) for pair in itertools.combinations(sorted(state), 2))
    return units


def select_launches(units_by_key):
    """The keys of a small set of combinations whose units are those of all
    of them, in the order given. Greedy: the combination proving the most
    that nothing selected proves yet goes next, the earliest on a tie, so the
    same inventory always selects the same launches."""
    everything = set().union(*units_by_key.values()) if units_by_key else set()
    covered = set()
    selected = set()
    while covered != everything:
        key = max(units_by_key, key=lambda key: len(units_by_key[key] - covered))
        selected.add(key)
        covered |= units_by_key[key]
    return [key for key in units_by_key if key in selected]


def covering_launches(units, selected, units_by_key):
    """The selected launches that, between them, prove what a combination
    left out would have."""
    remaining = set(units)
    covering = []
    for key in selected:
        if remaining & units_by_key[key]:
            covering.append(key)
            remaining -= units_by_key[key]
    return covering


# ---------------------------------------------------------------------------
# plan
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Launch:
    """One entry of the plan the launch job runs."""

    label: str
    launcher: str
    words: str
    join_option: str
    join_name: str
    join_words: str
    local: bool
    #: The instances the preview gives the copy named bravo, started with
    #: the launch or joined after it.
    join_instances: list
    #: The options `--join OPTION:NAME` starts a copy of with the launch.
    launch_joins: list = field(default_factory=list)
    #: The robots `stack launch` stands in a simulation: the file's copies
    #: and the copy the launch names.
    launch_stands: list = field(default_factory=list)
    #: The robot `stack join` stands in a simulation.
    join_stands: list = field(default_factory=list)
    #: The launch variables the launcher names, which the join runs without,
    #: so the instances it starts take them from the values the daemon kept
    #: from the launch.
    launch_variables: list = field(default_factory=list)
    #: The launch variables the launch holds `GIVEN_VALUE` for, beside the
    #: environment of the job: the first set of each `any_of` it needs, in
    #: one launch of each launcher that needs one.
    given: list = field(default_factory=list)

    @classmethod
    def of(cls, candidate, resolution, launch_variables, given=()):
        launched = candidate.file_copies + ((COPY_NAME,) if candidate.launch_joins else ())
        joined = (COPY_NAME,) if candidate.join_option else ()
        return cls(
            candidate.label,
            candidate.launcher,
            candidate.words,
            candidate.join_option,
            COPY_NAME if candidate.join_option else "",
            candidate.join_words,
            candidate.local,
            copy_instances(resolution.plan, COPY_NAME) if candidate.names_a_copy else [],
            list(candidate.launch_joins),
            robot_stands(resolution.plan, launched),
            robot_stands(resolution.plan, joined),
            list(launch_variables),
            list(given),
        )

    @classmethod
    def parse(cls, entry):
        """One entry of the plan file, as `write_plan` wrote it."""
        return cls(**{
            **entry,
            "launch_stands": [Stand(**stand) for stand in entry["launch_stands"]],
            "join_stands": [Stand(**stand) for stand in entry["join_stands"]],
        })

    @property
    def passed(self):
        """What the launch reports once it came up start to end."""
        return Status.PASSED

    def prove(self, run, stand_times):
        launch_start_to_end(self, run, stand_times)


@dataclass(frozen=True)
class RefusedLaunch:
    """A launch of a launcher whose combinations need launch variables, run
    without the variables it needs: it must be refused before it builds
    anything, with a message that names each of them."""

    label: str
    launcher: str
    words: str
    local: bool
    #: The options `--join OPTION:NAME` starts a copy of with the launch.
    launch_joins: list
    #: The launch variables the launch needs, which it runs without, and
    #: which its refusal names.
    variables: list
    #: The launch variables the launch holds `GIVEN_VALUE` for, beside the
    #: environment of the job.
    given: list = field(default_factory=list)
    #: Whether the launch holds a set of an `any_of` in part, which its
    #: refusal then says.
    holds_a_set_in_part: bool = False

    @classmethod
    def of(cls, candidate, resolution):
        variables = list(resolution.launch_variables)
        return cls(
            f"{candidate.label} without {', '.join(variables)}",
            candidate.launcher,
            candidate.words,
            candidate.local,
            list(candidate.launch_joins),
            variables,
        )

    @classmethod
    def holding_a_set_in_part(cls, candidate, resolution):
        """The launch of `candidate` that holds in part the first set of two
        variables or more of the `any_of`s it needs: it holds the first
        variable of the set and every variable of the other sets of its
        `any_of`, and runs without the other variables of the set, which its
        refusal names. None where no `any_of` has such a set."""
        for any_of in resolution.any_ofs:
            in_part = next((names for names in any_of if len(names) >= 2), None)
            if in_part is None:
                continue
            given = sorted({in_part[0], *(name for names in any_of if names != in_part for name in names)})
            missing = list(in_part[1:])
            return cls(
                f"{candidate.label} with {', '.join(given)}, without {', '.join(missing)}",
                candidate.launcher,
                candidate.words,
                candidate.local,
                list(candidate.launch_joins),
                missing,
                given,
                True,
            )
        return None

    @property
    def passed(self):
        """What the launch reports once it was refused as planned."""
        return Status.REFUSED

    def prove(self, run, _stand_times):
        refused_before_any_build(self, run)


@dataclass(frozen=True)
class Plan:
    """What the launch job runs: the refused launches, then the launches."""

    refused: list
    launches: list


def refused_launches(candidates, resolutions, launchers):
    """For each launcher of `launchers` whose combinations need launch
    variables, the launch that runs without them: of its launchable
    combinations that join no copy after the launch, the first that needs
    the most launch variables. After it, where an `any_of` of that launch has
    a set of two variables or more, the launch that holds that set in part.
    In the order of `candidates`."""
    chosen = {}
    for candidate in candidates:
        if candidate.launcher not in launchers or candidate.join_option:
            continue
        resolution = resolutions[candidate.key]
        if resolution.verdict is not Verdict.LAUNCH or not resolution.launch_variables:
            continue
        held = chosen.get(candidate.launcher)
        if held is None or len(resolution.launch_variables) > len(held[1].launch_variables):
            chosen[candidate.launcher] = (candidate, resolution)
    refused = []
    for candidate, resolution in chosen.values():
        refused.append(RefusedLaunch.of(candidate, resolution))
        in_part = RefusedLaunch.holding_a_set_in_part(candidate, resolution)
        if in_part is not None:
            refused.append(in_part)
    return refused


def launch_variables_by_launcher(candidates, resolutions):
    """The launch variables the combinations of each launcher need, launcher
    name to the sorted variables, for every launcher of `candidates`."""
    variables = {candidate.launcher: set() for candidate in candidates}
    for candidate in candidates:
        variables[candidate.launcher].update(resolutions[candidate.key].launch_variables)
    return {launcher: tuple(sorted(names)) for launcher, names in variables.items()}


def write_plan(plan, path):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(
            {
                "refused": [asdict(refused) for refused in plan.refused],
                "launches": [asdict(launch) for launch in plan.launches],
            },
            handle,
            separators=(",", ":"),
        )


def read_plan(path):
    with open(path, encoding="utf-8") as handle:
        written = json.load(handle)
    return Plan(
        [RefusedLaunch(**entry) for entry in written["refused"]],
        [Launch.parse(entry) for entry in written["launches"]],
    )


# ---------------------------------------------------------------------------
# shards: the plan split between the jobs that launch it
# ---------------------------------------------------------------------------

# The launch job runs as shards, each on a runner of its own, so that no
# runner runs for the whole plan: AWS interrupts a spot instance that runs
# for 30 minutes or more about 6 times as often, per job, as one that runs
# for 5 to 15. The split is an estimate, in minutes, from the launch jobs
# that ran each launch of a full plan one after the other on one runner.
#
# A shard builds the node images of its launches itself, so the launches
# that share their images stay in one shard: the launches of one launcher
# under one simulation engine are one group. The first launch of a group
# builds the images of the group, which took from 2 to 20 minutes in each
# measured run, and each launch after it takes from 0.3 to 0.5 minutes. A
# refused launch builds nothing, but counts as a launch.
GROUP_MINUTES = 6
LAUNCH_MINUTES = 0.5
# The estimate that one shard holds at most, where the number of groups
# and MAX_SHARDS permit. A shard also pays for its setup (the peppy
# install, the hub clones, the daemon boot), which is a few minutes.
SHARD_TARGET_MINUTES = 25
# Each shard is a runner and a sticky disk of its own, so the number of
# shards is limited. A full plan estimates from 160 to 180 minutes, in 13
# groups: 7 or 8 shards keep it near the target.
MAX_SHARDS = 8

# The launch word whose option names the simulation engine of a launch.
SIMULATION_AXIS = "simulation"


def shard_group(launch):
    """The group of a launch, planned or refused: its launcher and the
    simulation engine its words select, empty where they select none."""
    engine = next(
        (
            option
            for axis, _, option in (word.partition("=") for word in launch.words.split(","))
            if axis == SIMULATION_AXIS
        ),
        "",
    )
    return launch.launcher, engine


def group_minutes(plan):
    """The estimate of each group of `plan`, group to minutes."""
    launches = collections.Counter(shard_group(entry) for entry in plan.refused + plan.launches)
    return {group: GROUP_MINUTES + LAUNCH_MINUTES * count for group, count in launches.items()}


def shard_count(plan):
    """How many shards launch `plan`: enough to keep each near
    SHARD_TARGET_MINUTES, one at least, and at most MAX_SHARDS and one for
    each group. An empty plan has no shard."""
    minutes = group_minutes(plan)
    if not minutes:
        return 0
    wanted = math.ceil(sum(minutes.values()) / SHARD_TARGET_MINUTES)
    return max(1, min(MAX_SHARDS, len(minutes), wanted))


def split_plan(plan, count):
    """`plan` split into `count` plans, one for each shard. Each group goes
    whole to the shard with the lowest estimate so far, the group with the
    highest estimate first; between equals, the group with the lowest key
    goes first, to the shard with the lowest index. So the same plan always
    gives the same split. Each shard keeps the order of the plan, so it runs
    its refused launches first, on a stack that holds no launch yet. Where
    `count` is above the number of groups, the shards past them are empty."""
    minutes = group_minutes(plan)
    loads = [0.0] * count
    shard_of = {}
    for group in sorted(minutes, key=lambda group: (-minutes[group], group)):
        shard = min(range(count), key=lambda index: (loads[index], index))
        loads[shard] += minutes[group]
        shard_of[group] = shard
    shards = [Plan([], []) for _ in range(count)]
    for entry in plan.refused:
        shards[shard_of[shard_group(entry)]].refused.append(entry)
    for entry in plan.launches:
        shards[shard_of[shard_group(entry)]].launches.append(entry)
    return shards


def shards_summary(shards):
    """The run summary's account of the split: for each shard, its
    launches, its groups and its estimate."""
    rows = []
    for index, shard in enumerate(shards):
        minutes = group_minutes(shard)
        groups = ", ".join(
            f"{launcher} ({engine})" if engine else launcher for launcher, engine in sorted(minutes)
        )
        rows.append((
            str(index),
            str(len(shard.refused) + len(shard.launches)),
            groups,
            f"{sum(minutes.values()):g} min",
        ))
    return markdown_table("Launch shards", ("shard", "launches", "groups", "estimate"), rows)


def candidates_in_scope(scope, inventory, resolutions, base_root, skips):
    """The combinations a run of this scope plans. A changed scope reaches the
    launchers whose files hold a changed file: the base tree resolves those
    launchers alone, since a launcher made of unchanged files resolves in the
    base tree as it resolves here."""
    candidates = [candidate for launcher in inventory for candidate in launcher.candidates]
    if scope.kind is ScopeKind.EVERYTHING:
        return candidates
    if scope.kind is ScopeKind.NOTHING:
        return []
    if base_root is None:
        raise SystemExit("a run scoped to what changed needs --base-root to compare against")
    changed = set(scope.changed)
    reached = [launcher for launcher in inventory if launcher.files & changed]
    base_inventory = [
        launcher for launcher in read_base_inventory(base_root) if launcher.files & changed
    ]
    return changed_candidates(
        [candidate for launcher in reached for candidate in launcher.candidates],
        resolutions,
        [candidate for launcher in base_inventory for candidate in launcher.candidates],
        resolve_inventory(base_root, base_inventory, skips),
    )


def command_plan(root, scope_path, base_root, skips_path, plan_path):
    skips = read_node_reasons(skips_path)
    scope = read_scope(scope_path)
    inventory = read_inventory(root)
    candidates = [candidate for launcher in inventory for candidate in launcher.candidates]
    resolutions = resolve_inventory(root, inventory, skips)
    unprovable = os.environ.get(LINK_RULES_UNPROVABLE, "").strip()
    for candidate in candidates:
        resolution = resolutions[candidate.key]
        if resolution.verdict is Verdict.BROKEN:
            print(resolution.detail, file=sys.stderr)
            raise SystemExit(
                f"{candidate.label} does not resolve and the launcher's constraints "
                "do not refuse it either"
            )
        if resolution.verdict is Verdict.UNCHECKED and not excused(resolution, unprovable):
            raise SystemExit(
                f"{candidate.label}: {resolution.detail}; register the repositories "
                "holding those nodes and exposures and run `peppy repo refresh` before planning"
            )
        drift = scope_model_drift(resolution.plan, candidate) if resolution.plan else None
        if drift is not None:
            raise SystemExit(f"{candidate.label}: {drift}")

    in_scope = candidates_in_scope(scope, inventory, resolutions, base_root, skips)

    launchable = [
        candidate for candidate in in_scope if resolutions[candidate.key].verdict is Verdict.LAUNCH
    ]
    units_by_key = {
        candidate.key: coverage_units(
            candidate,
            running_states(candidate, resolutions),
            joined_into(resolutions[candidate.key].plan, COPY_NAME)
            if candidate.join_option
            else frozenset(),
        )
        for candidate in launchable
    }
    selected = select_launches(units_by_key)
    by_key = {candidate.key: candidate for candidate in launchable}
    variables = launch_variables_by_launcher(candidates, resolutions)
    launches = launches_of(selected, by_key, resolutions, variables)
    refused = refused_launches(
        candidates, resolutions, {launch.launcher for launch in launches}
    )
    plan = Plan(refused, launches)
    write_plan(plan, plan_path)
    count = shard_count(plan)

    append_to_env_file(
        "GITHUB_STEP_SUMMARY",
        plan_summary(
            candidates, in_scope, resolutions, by_key, selected, units_by_key, unprovable
        )
        + refused_summary(refused)
        + (shards_summary(split_plan(plan, count)) if launches else ""),
    )
    append_to_env_file(
        "GITHUB_OUTPUT",
        f"launches={'true' if launches else 'false'}\n"
        f"shards={json.dumps(list(range(count)))}\n",
    )


def launches_of(selected, by_key, resolutions, variables):
    """The launches of the combinations `selected`, in order, each with the
    launch variables of its launcher, `variables`. The first launch of each
    launcher that needs an `any_of` holds the first set of each `any_of` it
    needs, so that set comes up once; the other launches take the sets that
    the environment of the job holds."""
    through_first_sets = set()
    launches = []
    for key in selected:
        candidate, resolution = by_key[key], resolutions[key]
        given = []
        if resolution.any_ofs and candidate.launcher not in through_first_sets:
            through_first_sets.add(candidate.launcher)
            given = first_sets(resolution)
        launches.append(Launch.of(candidate, resolution, variables[candidate.launcher], given))
    return launches


def refused_summary(refused):
    """The run summary's account of the refused launches, or nothing where
    the plan holds none."""
    if not refused:
        return ""
    return (
        f"\n### 🔑 Launches without their launch variables ({len(refused)})\n\n"
        "Each runs before the launches, without the launch variables it needs, or with a set "
        "of an `any_of` held in part, and must be refused before it builds anything, with a "
        "message that names each variable it lacks. "
        "Every join of the launches below runs without the launch variables of its "
        "launcher, so the instances it starts take them from the values the daemon "
        "kept from the launch.\n\n"
        + "".join(f"- {launch.label}\n" for launch in refused)
    )


def excused(resolution, unprovable):
    """Whether `unprovable`, the reason LINK_RULES_UNPROVABLE gives, covers
    every rule an unchecked resolution left unchecked: it covers the link
    rules alone."""
    return bool(unprovable) and DAEMON_SCOPES_UNCHECKED_MARK not in resolution.detail


def markdown_table(title, headers, rows):
    lines = [
        f"\n### {title} ({len(rows)})\n",
        f"| {' | '.join(headers)} |",
        f"| {' | '.join('---' for _ in headers)} |",
    ]
    lines += [f"| {' | '.join(row)} |" for row in rows]
    return "\n".join(lines) + "\n"


def folded(summary, body):
    return f"\n<details><summary>{summary}</summary>\n\n{body}\n</details>\n"


def launches_headline(in_scope, launchable, selected):
    if not in_scope:
        return "\n### 🚀 Launching nothing: this change moves no combination's resolved plan\n"
    if not selected:
        return (
            "\n### 🚀 Launching nothing: every combination this change reaches is "
            "refused or skipped\n"
        )
    return (
        f"\n### 🚀 Launching {len(selected)} of the {len(launchable)} launchable "
        "combinations in scope\n\n"
        "Every configured node instance those combinations deploy, and every pair of "
        "them they run side by side, runs in one of these launches.\n\n```diff\n"
        + "".join(f"+ {launchable[key].label}\n" for key in selected)
        + "```\n"
    )


def unchecked_note(candidates, resolutions, unprovable):
    """What a run whose caches are short owes its reader: the one reason, and
    every combination no link rule was checked over. Every combination of the
    inventory counts, in or out of scope, so a green run says what it left
    unproven whatever the change reaches."""
    unchecked = [
        candidate
        for candidate in candidates
        if resolutions[candidate.key].verdict is Verdict.UNCHECKED
    ]
    if not unchecked:
        return ""
    return (
        f"\n### 🔓 Link rules not checked ({len(unchecked)})\n\n"
        f"`peppy stack resolve` checked no link rule over these plans: {unprovable}. "
        "They resolve; none of them is launched.\n\n"
        + "".join(f"- {candidate.label}\n" for candidate in unchecked)
    )


def plan_summary(candidates, in_scope, resolutions, launchable, selected, units_by_key, unprovable):
    """The run summary's account of the plan: what launches, what each
    launch stands for, what is left out and why. A `diff` block is the one
    construct a step summary renders in color, so the launches are green `+`
    lines, spelled like the launch job's log groups."""
    parts = [
        launches_headline(in_scope, launchable, selected),
        unchecked_note(candidates, resolutions, unprovable),
    ]

    left_out = [key for key in launchable if key not in selected]
    if left_out:
        rows = [
            (
                launchable[key].label,
                "<br>".join(
                    launchable[cover].label
                    for cover in covering_launches(units_by_key[key], selected, units_by_key)
                ),
            )
            for key in left_out
        ]
        parts.append(
            folded(
                f"{len(left_out)} launchable combinations are proven by the launches above",
                markdown_table("🧩 Proven by other launches", ("combination", "launched as part of"), rows),
            )
        )

    in_scope_keys = {candidate.key for candidate in in_scope}
    unchanged = [
        candidate
        for candidate in candidates
        if candidate.key not in in_scope_keys
        and resolutions[candidate.key].verdict is Verdict.LAUNCH
    ]
    if unchanged:
        parts.append(
            folded(
                f"{len(unchanged)} launchable combinations resolve to the plan the base tree "
                "gives them, and are not launched",
                "\n".join(f"- {candidate.label}" for candidate in unchanged),
            )
        )

    for verdict, title, column in (
        (Verdict.REFUSED, "❌ Refused by the launcher's own constraints", "refusal"),
        (Verdict.SKIPPED, "⏭️ Skipped: hardware or rollout dependencies", "deploys"),
        (Verdict.FILE_ONLY, "🧷 Copies only the launcher's file deploys", "refusal"),
    ):
        rows = [
            (
                combination_label(
                    candidate.launcher, candidate.words, candidate.join_option,
                    candidate.join_words, False,
                ),
                sanitize(resolutions[candidate.key].detail),
            )
            for candidate in in_scope
            if resolutions[candidate.key].verdict is verdict
        ]
        if rows:
            parts.append(markdown_table(title, ("combination", column), rows))
    return "".join(parts)


# ---------------------------------------------------------------------------
# launch
# ---------------------------------------------------------------------------

# Raised from peppy's 180s default: a release compile of a heavy dependency
# can sit between cargo's progress lines for longer than that on a loaded
# machine, and the fix for a genuinely stuck build is the job's own timeout,
# not a mid-build abort that names no culprit.
BUILD_IDLE_TIMEOUT = ["--node-build-idle-timeout-secs", "900"]

STACK_RESET = ["peppy", "stack", "reset"]


class LaunchFailed(Exception):
    """A launch did not come up start to end as planned."""


class CommandFailed(LaunchFailed):
    """A `peppy` command of a launch exited non-zero."""

    def __init__(self, argv, returncode):
        super().__init__(f"`{' '.join(argv)}` exited {returncode}")


class JoinedCopyDiffers(LaunchFailed):
    """The joined copy does not run the instances its preview gave it."""

    def __init__(self, name, planned, running):
        super().__init__(
            f"copy `{name}` runs {', '.join(running) or 'no instance'}; "
            f"`peppy stack resolve` previewed {', '.join(planned)}"
        )


class LaunchNotRefused(LaunchFailed):
    """A launch run without the launch variables it needs came up."""

    def __init__(self, argv, variables):
        super().__init__(
            f"`{' '.join(argv)}` without {', '.join(variables)} exited 0; a launch "
            "without the launch variables it needs is refused before it builds anything"
        )


class RefusalNamesTooLittle(LaunchFailed):
    """A refusal that does not name every launch variable the launch needs."""

    def __init__(self, argv, unnamed):
        super().__init__(
            f"`{' '.join(argv)}` was refused, and its message does not name "
            + ", ".join(f"`{variable}`" for variable in unnamed)
        )


class RefusalHoldsNoSetInPart(LaunchFailed):
    """A refusal of a launch that holds a set in part that does not say so:
    the launch was refused for another reason."""

    def __init__(self, argv, given):
        super().__init__(
            f"`{' '.join(argv)}` with {', '.join(given)} was refused, and its message does not "
            f"say that a set is held {SET_HELD_IN_PART}"
        )


class RefusedLaunchChangedTheNodes(LaunchFailed):
    """A refused launch that changed the nodes of the stack, so it got as far
    as adding or building one."""

    def __init__(self, argv, before, after):
        super().__init__(
            f"`{' '.join(argv)}` was refused after it changed the nodes of the stack, "
            f"from {', '.join(before) or 'none'} to {', '.join(after) or 'none'}; a launch "
            "without its launch variables is refused before it builds anything"
        )


class JoinedCopyNotRunning(LaunchFailed):
    """An instance of the joined copy is not running once the join returned:
    a join ends when the simulation stands the robot, and a robot the engine
    takes out after that leaves its initializer finished, which the join
    reports nothing of."""

    def __init__(self, name, states):
        super().__init__(
            f"copy `{name}` is not running whole after its join: "
            + ", ".join(f"{instance_id} is {state}" for instance_id, state in sorted(states.items()))
        )


def run_peppy(argv, capture=False, without=(), given=()):
    """Runs one command of a launch, its output going to the job's log, or
    its stdout returned where `capture` asks for it, in the job's
    environment less the variables `without` names, with `GIVEN_VALUE` for
    each variable `given` names. A captured command's peppy logging is held
    to errors, so stdout carries the document it prints, or the error that
    ends it, alone."""
    notes = [f"with {', '.join(given)}"] if given else []
    notes += [f"without {', '.join(without)}"] if without else []
    print(f"$ {' '.join(argv)}{'  # ' + '; '.join(notes) if notes else ''}", flush=True)
    env = None
    if capture or without or given:
        env = {name: value for name, value in os.environ.items() if name not in without}
        env.update({name: GIVEN_VALUE for name in given})
    if capture:
        env["RUST_LOG"] = "error"
    return subprocess.run(
        argv, text=True, stdout=subprocess.PIPE if capture else None, env=env
    )


def checked(run, argv, capture=False, without=(), given=()):
    completed = run(argv, capture, without, given)
    if completed.returncode != 0:
        raise CommandFailed(argv, completed.returncode)
    return completed


def copy_instance_ids(listing, name):
    """The ids of the instances one copy minted, from `peppy stack list --json`."""
    return sorted(
        instance_id
        for core_node in json.loads(listing)["core_nodes"]
        for copy in core_node["copies"]
        if copy["name"] == name
        for instance_id in copy["instance_ids"]
    )


def stack_nodes(listing):
    """The nodes the stack holds, as `name:tag`, sorted, from `peppy stack
    list --json`: the nodes a launch added, its instances running or not,
    and the daemon's own."""
    return sorted(
        f"{node.get('name')}:{node.get('tag')}"
        for core_node in json.loads(listing)["core_nodes"]
        for node in (core_node.get("stack") or {}).get("nodes", [])
    )


def copy_instance_states(listing, name):
    """What each instance one copy minted is doing, by id, from `peppy stack
    list --json`: the state peppy reports, `unhealthy` for a running instance
    that did not answer its health probe, and `missing` for one no stack
    lists."""
    states = {}
    for core_node in json.loads(listing)["core_nodes"]:
        for node in (core_node.get("stack") or {}).get("nodes", []):
            for instance in node["instances"]:
                state = instance["state"]
                if state == "running" and not instance.get("healthy", True):
                    state = "unhealthy"
                states[instance["instance_id"]] = state
    return {
        instance_id: states.get(instance_id, "missing")
        for instance_id in copy_instance_ids(listing, name)
    }


def launch_command(launch):
    argv = ["peppy", "stack", "launch", launch.launcher]
    if launch.words:
        argv += ["--with", launch.words]
    for option in launch.launch_joins:
        argv += ["--join", f"{option}:{COPY_NAME}"]
    if launch.local:
        argv.append("--local")
    return argv + BUILD_IDLE_TIMEOUT


def join_command(launch):
    argv = ["peppy", "stack", "join", f"{launch.join_option}:{launch.join_name}"]
    if launch.join_words:
        argv += ["--with", launch.join_words]
    return argv + BUILD_IDLE_TIMEOUT


def launch_start_to_end(launch, run, stand_times):
    """Launches one combination and returns once every node has ended its
    setup, then joins its copy where it plans one, beside the copies the
    file deploys. A simulated robot's initializer ends its setup when the
    simulation stands the robot, so a command that stands one returns after
    the stand, and `stand_times` times it. The copy the launch names with
    `--join` and the joined copy are held to the instances the preview gave
    them, every one of them running, so a copy that comes up as another
    robot than the one planned fails the launch, and a copy whose robot the
    engine took out after it stood fails it too."""
    with stand_times.timing(launch.label, "launch", launch.launch_stands):
        checked(run, launch_command(launch), given=launch.given)
    if launch.launch_joins:
        hold_copy_to_preview(launch, run)
    if launch.join_option:
        with stand_times.timing(launch.label, "join", launch.join_stands):
            checked(run, join_command(launch), without=launch.launch_variables)
        hold_copy_to_preview(launch, run)
        checked(run, ["peppy", "stack", "list"])
        checked(run, ["peppy", "stack", "remove", launch.join_name])
    checked(run, ["peppy", "stack", "list"])


def refused_before_any_build(refused, run):
    """Runs a launch without the launch variables it needs, or with a set
    held in part: it is refused, with a message that names each variable it
    lacks, and that says that a set is held in part where one is, and the
    stack holds the nodes it held before, so the launch added and built
    none."""
    listed = ["peppy", "stack", "list", "--json"]
    before = stack_nodes(checked(run, listed, capture=True).stdout)
    argv = launch_command(refused)
    completed = run(argv, True, refused.variables, refused.given)
    print(completed.stdout, end="", flush=True)
    if completed.returncode == 0:
        raise LaunchNotRefused(argv, refused.variables)
    unnamed = [variable for variable in refused.variables if f"`{variable}`" not in completed.stdout]
    if unnamed:
        raise RefusalNamesTooLittle(argv, unnamed)
    if refused.holds_a_set_in_part and SET_HELD_IN_PART not in completed.stdout:
        raise RefusalHoldsNoSetInPart(argv, refused.given)
    after = stack_nodes(checked(run, listed, capture=True).stdout)
    if after != before:
        raise RefusedLaunchChangedTheNodes(argv, before, after)


def hold_copy_to_preview(launch, run):
    """The copy named bravo runs the instances its preview gave it, every
    one of them running."""
    listing = checked(run, ["peppy", "stack", "list", "--json"], capture=True)
    minted = copy_instance_ids(listing.stdout, COPY_NAME)
    if minted != launch.join_instances:
        raise JoinedCopyDiffers(COPY_NAME, launch.join_instances, minted)
    stalled = {
        instance_id: state
        for instance_id, state in copy_instance_states(listing.stdout, COPY_NAME).items()
        if state != "running"
    }
    if stalled:
        raise JoinedCopyNotRunning(COPY_NAME, stalled)


# The stand budget of a simulated robot: robot_initializer's setup budget of
# 180 s, less the 5.5 s it keeps for its leave report. The run summary
# reads each stand time against it.
STAND_BUDGET_SECS = 174.5


@dataclass(frozen=True)
class StandTime:
    """One command of a launch that stood robots in a simulation, and the
    seconds it took from start to end."""

    label: str
    #: `launch` or `join`.
    command: str
    stands: tuple
    cold: bool
    seconds: float

    @property
    def engines(self):
        return ", ".join(sorted({stand.engine for stand in self.stands}))

    @property
    def models(self):
        return ", ".join(stand.model for stand in self.stands)

    @property
    def kind(self):
        return "cold" if self.cold else "warm"


class StandTimes:
    """The wall time of each command of the job that stands robots in a
    simulation. A command's stand is cold when no command before it in the
    job tried to stand one of its models in its engine: Waldo keeps the
    files of each model it stood in its asset store on the job's sticky
    disk, so the first stand of a model in a job fetches the files of the
    model that no earlier run fetched. A command that fails records no
    time, since its robot did not stand. The times are a report: nothing
    fails on them."""

    def __init__(self, clock):
        self.clock = clock
        self.tried = set()
        self.times = []

    @contextlib.contextmanager
    def timing(self, label, command, stands):
        """Times the command run in the block, when it stands robots and
        returns."""
        cold = any(stand not in self.tried for stand in stands)
        self.tried.update(stands)
        started = self.clock()
        yield
        if not stands:
            return
        timed = StandTime(label, command, tuple(stands), cold, self.clock() - started)
        self.times.append(timed)
        print(
            f"stood {timed.models} in {timed.engines} ({timed.kind}) in {timed.seconds:.1f} s",
            flush=True,
        )


def stand_summary(times):
    """The run summary's account of the stand times, in the order the
    commands ran, or nothing where no command stood a robot."""
    if not times:
        return ""
    rows = [
        (
            timed.label,
            f"`stack {timed.command}`",
            timed.engines,
            timed.models,
            timed.kind,
            f"{timed.seconds:.1f} s",
            f"{timed.seconds / STAND_BUDGET_SECS:.0%}",
        )
        for timed in times
    ]
    return markdown_table(
        "⏱️ Stand times",
        ("combination", "command", "engine", "robots", "stand", "wall time",
         f"of the {STAND_BUDGET_SECS} s stand budget"),
        rows,
    ) + (
        "\nEach command that stood a robot in a simulation, timed from start to "
        "end. A simulated robot's initializer ends its setup when the simulation "
        f"stands the robot, within the stand budget of {STAND_BUDGET_SECS} s, so "
        "the command returns after the stand. Its wall time also holds every "
        "image the command built and every other instance it started, so it is "
        "an upper bound of the stand. A stand is cold when it is the first stand "
        "of its model in its engine in this job. These times are a report: they "
        "fail nothing.\n"
    )


class Status(enum.Enum):
    PASSED = "✅ launched"
    REFUSED = "✅ refused before any build"
    FAILED = "❌ failed"
    NOT_LAUNCHED = "⏸️ not launched"


@dataclass(frozen=True)
class Outcome:
    label: str
    status: Status
    detail: str = ""


def workflow_command(name, message, **properties):
    """One GitHub Actions workflow command, its data escaped so a label can
    only ever be text."""

    def escaped(text, extra=()):
        for char, code in (("%", "%25"), ("\r", "%0D"), ("\n", "%0A"), *extra):
            text = text.replace(char, code)
        return text

    rendered = ",".join(
        f"{key}={escaped(value, ((':', '%3A'), (',', '%2C')))}" for key, value in properties.items()
    )
    print(f"::{name}{' ' + rendered if rendered else ''}::{escaped(message)}", flush=True)


def launch_and_reset(launch, run, stand_times):
    """One launch, planned or refused, inside its log group, and the reset
    that hands the next launch an empty stack. Returns the outcome and
    whether the stack is empty again."""
    workflow_command("group", launch.label)
    try:
        launch.prove(run, stand_times)
        failure = ""
    except LaunchFailed as error:
        failure = str(error)
    try:
        checked(run, STACK_RESET)
        stack_is_empty = True
    except CommandFailed as error:
        failure = f"{failure}; then {error}" if failure else str(error)
        stack_is_empty = False
    workflow_command("endgroup", "")
    if not failure:
        return Outcome(launch.label, launch.passed), stack_is_empty
    workflow_command("error", failure, title=launch.label)
    return Outcome(launch.label, Status.FAILED, failure), stack_is_empty


def launch_all(launches, run, stand_times):
    """Every launch of `launches`, planned or refused, one after the other
    on the one daemon. A failed launch does not stop the ones after it: the stack is reset and the run
    goes on, so a red run names every failing combination. A stack that does
    not reset is the exception: nothing launched onto it could be trusted,
    so the remaining launches are reported as not launched. `stand_times`
    times each command that stands a robot."""
    outcomes = []
    for index, launch in enumerate(launches):
        outcome, stack_is_empty = launch_and_reset(launch, run, stand_times)
        outcomes.append(outcome)
        if not stack_is_empty:
            reason = f"the stack did not reset after {launch.label}"
            outcomes += [
                Outcome(later.label, Status.NOT_LAUNCHED, reason)
                for later in launches[index + 1 :]
            ]
            break
    return outcomes


def command_launch(plan_path, shard, shards, clock=time.monotonic):
    """The launches of shard `shard` of the plan split into `shards`: its
    refused launches first, on the daemon whose stack holds no launch yet,
    then its launches."""
    if not 0 <= shard < shards:
        raise SystemExit(f"shard {shard} is not one of the {shards} shards of the plan")
    stand_times = StandTimes(clock)
    plan = split_plan(read_plan(plan_path), shards)[shard]
    outcomes = launch_all(plan.refused + plan.launches, run_peppy, stand_times)
    rows = [
        (outcome.label, f"{outcome.status.value} {sanitize(outcome.detail)}".strip())
        for outcome in outcomes
    ]
    passed = sum(outcome.status in (Status.PASSED, Status.REFUSED) for outcome in outcomes)
    append_to_env_file(
        "GITHUB_STEP_SUMMARY",
        f"\nShard {shard} of the {shards} shards: "
        f"{passed} of {len(outcomes)} launches went as planned.\n"
        + markdown_table("Launches", ("combination", "result"), rows)
        + stand_summary(stand_times.times),
    )
    if passed != len(outcomes):
        raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    subcommands = parser.add_subparsers(dest="command", required=True)

    enumerate_parser = subcommands.add_parser(
        "enumerate", help="print the launcher and combination inventory"
    )
    enumerate_parser.add_argument("--root", default=".")

    scope_parser = subcommands.add_parser(
        "scope", help="decide what a change can reach, from the files it touches"
    )
    scope_parser.add_argument("--root", default=".")
    scope_parser.add_argument(
        "--base-sha", default="", help="the base commit of the pull request, empty outside one"
    )
    scope_parser.add_argument(
        "--base-root", required=True, help="where to extract the tree the pull request branched from"
    )
    scope_parser.add_argument("--scope", required=True, help="where to write the decision")

    plan_parser = subcommands.add_parser(
        "plan", help="resolve the combinations in scope and pick the launches that cover them"
    )
    plan_parser.add_argument("--root", default=".")
    plan_parser.add_argument("--scope", required=True, help="the decision `scope` wrote")
    plan_parser.add_argument("--base-root", help="the tree the pull request branched from")
    plan_parser.add_argument("--skips", required=True, help="the nodes the runner cannot launch")
    plan_parser.add_argument("--plan", required=True, help="where to write the launches")

    launch_parser = subcommands.add_parser(
        "launch", help="launch every planned combination start to end on the running daemon"
    )
    launch_parser.add_argument("--plan", required=True, help="the launches `plan` wrote")
    launch_parser.add_argument("--shard", type=int, required=True, help="the shard this job launches, from 0")
    launch_parser.add_argument("--shards", type=int, required=True, help="how many shards launch the plan")

    args = parser.parse_args()
    try:
        if args.command == "enumerate":
            command_enumerate(args.root)
        elif args.command == "scope":
            changed_files = read_pull_request(args.base_sha, args.base_root)
            base_root = args.base_root if changed_files is not None else None
            command_scope(args.root, changed_files, base_root, args.scope)
        elif args.command == "plan":
            command_plan(args.root, args.scope, args.base_root, args.skips, args.plan)
        else:
            command_launch(args.plan, args.shard, args.shards)
    except Json5Error as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
