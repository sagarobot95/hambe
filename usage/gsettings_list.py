#!/usr/bin/env python3
"""Add or remove one entry in a GSettings string list, as printed by `gsettings get`.

  gsettings_list.py add    "<current value>" <uuid>   -> prints the new list
  gsettings_list.py remove "<current value>" <uuid>   -> prints the new list

Handles "@as []" (gsettings' empty list), keeps other entries and their order, and never duplicates.
"""
import ast
import sys


def parse(value):
    v = value.strip()
    if v.startswith("@as"):
        v = v[3:].strip()
    items = ast.literal_eval(v) if v else []
    if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
        raise ValueError(f"not a string list: {value!r}")
    return items


def render(items):
    return "[" + ", ".join("'" + i.replace("\\", "\\\\").replace("'", "\\'") + "'" for i in items) + "]"


def main(argv):
    if len(argv) != 4 or argv[1] not in ("add", "remove"):
        print(__doc__, file=sys.stderr)
        return 2
    op, current, uuid = argv[1], argv[2], argv[3]
    items = parse(current)
    if op == "add" and uuid not in items:
        items.append(uuid)
    elif op == "remove":
        items = [i for i in items if i != uuid]
    print(render(items))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
