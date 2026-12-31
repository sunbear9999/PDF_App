"""For the author of the example project: ``python -m core.services.example_project <command>``.

    init                         write the files to fill in
    objects PROJECT [text]       list ids for objects.json
    propose PROJECT TO           list file names and details for the documents, to be checked by you
    prepare PROJECT TO           make a tidy copy with the checked names and details; the original is only read
    build PROJECT                pack the project
    validate                     check the result; exit code 1 when it must not be released
    ask [--record]               ask questions.json with the embedding model and compare; --record after each build

The guide is assets/example_project/README.md.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

from core.services.example_project import builder, files, objects, prepare, questions, validator, working_copy
from core.services.example_project.bundle import ExampleError, bundle_folder, read_bundle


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


def _propose(options) -> int:
    print(f'Written: {prepare.propose(options.project, options.to)}\nCorrect it, set "checked" to true, then run prepare.')
    return 0


def _prepare(options) -> int:
    target, done = prepare.prepare(options.project, options.to)
    print("\n".join([*done, f"\nThe copy to build from: {target}"]))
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


def _ask(options) -> int:
    with tempfile.TemporaryDirectory(prefix="papyrus-example-", ignore_cleanup_errors=True) as scratch:
        bundle = read_bundle(options.folder)
        print(questions.ask(bundle, working_copy.make_copy(bundle, Path(scratch)), record=options.record))
    return 0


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
    for name, run in (("propose", _propose), ("prepare", _prepare)):
        tidying = commands.add_parser(name)
        tidying.add_argument("project", type=Path)
        tidying.add_argument("to", type=Path)
        tidying.set_defaults(run=run)
    building = commands.add_parser("build")
    building.add_argument("project", type=Path)
    building.add_argument("--keep-chats", action="store_true", help="keep saved chats (they are removed by default)")
    building.set_defaults(run=_build)
    commands.add_parser("validate").set_defaults(run=_validate)
    asking = commands.add_parser("ask")
    asking.add_argument("--record", action="store_true", help="store what is found now as the expected result")
    asking.set_defaults(run=_ask)
    options = parser.parse_args(argv)
    try:
        return options.run(options)
    except ExampleError as exc:
        print(f"PROBLEM  {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
