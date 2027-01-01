import argparse
from pathlib import Path

from tools.output import output_dir, write_json
from . import DEFAULT_ROOT, SAMPLES, scan


def main() -> None:
    parser = argparse.ArgumentParser(description="Trace SPT texture references (defaults to Phase 0)")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--template", action="append", default=[], help="Template ID, repeatable")
    parser.add_argument("--category", action="append", default=[], help="Ancestor ID, repeatable")
    parser.add_argument("--out", default="inventory", help="Subdirectory under workspace/")
    args = parser.parse_args()
    templates = args.template or ([] if args.category else SAMPLES.values())
    inventory = scan(templates, args.category, args.root)
    path = output_dir(args.out) / "inventory.json"
    write_json(path, inventory.report)
    print(f"{len(inventory.payloads)} textures -> {path}")


if __name__ == "__main__":
    main()
