"""For the author of the example project: ``python -m core.services.example_project <command>``.

    init                         write the files to fill in
    objects PROJECT [text]       list ids for objects.json
    build PROJECT                pack the project
    validate                     check the result; exit code 1 when it must not be released

The guide is assets/example_project/README.md.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from core.services.example_project import builder, files, objects, validator
from core.services.example_project.bundle import ExampleError, bundle_folder


def _init(options) -> int:
    written = builder.init(options.folder)
    print(f"Written to {options.folder}: {', '.join(written)}" if written else "Everything is there already.")
    return 0


def _objects(options) -> int:
    with files.closed_project(options.project) as conn:
        for kind in [options.kind] if options.kind else objects.KINDS:
            print(f"\n{kind}: {objects.KINDS[kind]}")
            for number, item in enumerate(objects.listing(conn, kind, options.text)):
                if number == options.limit:
                    print("  … more; narrow it down with --kind or a word")
                    break
                print(f"  {item.id}\n      {item.label}")
    return 0


def _build(options) -> int:
    manifest = builder.build(options.project, options.folder, keep_chats=options.keep_chats)
    print(f"Packed {len(manifest['documents'])} documents, {manifest['archive']['bytes'] / 1024 / 1024:.1f} MB.\n")
    return _validate(options)


def _validate(options) -> int:
    report = validator.validate(options.folder)
    for heading, lines in (("Facts", report.facts), ("Warnings", report.warnings), ("Problems", report.problems)):
        for line in lines:
            print(f"{heading[:-1].upper():8} {line}")
    print("\nNot ready for release." if report.problems else "\nReady for release.")
    return 1 if report.problems else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m core.services.example_project",
                                     description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--folder", type=Path, default=bundle_folder(), help="another place for the example")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init").set_defaults(run=_init)
    listing = commands.add_parser("objects")
    listing.add_argument("project", type=Path)
    listing.add_argument("text", nargs="?", default="")
    listing.add_argument("--kind", choices=list(objects.KINDS))
    listing.add_argument("--limit", type=int, default=40)
    listing.set_defaults(run=_objects)
    building = commands.add_parser("build")
    building.add_argument("project", type=Path)
    building.add_argument("--keep-chats", action="store_true", help="keep saved chats (they are removed by default)")
    building.set_defaults(run=_build)
    commands.add_parser("validate").set_defaults(run=_validate)
    options = parser.parse_args(argv)
    try:
        return options.run(options)
    except ExampleError as exc:
        print(f"PROBLEM  {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
