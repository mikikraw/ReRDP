#!/usr/bin/env python3
"""Apply one GUI installer plan as root, printing JSON progress lines."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, HERE)
import gui_plan  # noqa: E402


def main(argv):
    if os.geteuid() != 0:
        print(json.dumps({"error": "administrator rights are required"}), flush=True)
        return 1
    if len(argv) != 1 or not os.path.isfile(argv[0]):
        print(json.dumps({"error": "missing install plan"}), flush=True)
        return 1
    with open(argv[0], encoding="utf-8") as stream:
        plan = json.load(stream)

    def progress(index, total, label):
        print(json.dumps({"progress": [index, total, label]}), flush=True)

    try:
        gui_plan.run_plan(plan, progress=progress)
    except gui_plan.RebootRequired as error:
        print(json.dumps({"reboot": str(error)}), flush=True)
        return 3
    except Exception as error:
        print(json.dumps({"error": str(error)}), flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
