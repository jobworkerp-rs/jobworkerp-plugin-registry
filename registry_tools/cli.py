"""Command line entry points behind the scripts in scripts/.

They parse arguments, print, and turn RegistryToolError into exit code 1.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

from registry_tools import candidate, jsonio, pull_request, registry, rules, verify
from registry_tools.errors import RegistryToolError, fail


def _add_skip_verify(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--skip-verify", action="store_true", help="local use only; CI always verifies")


def _check(head: object, base: object, changed: list[str] | None, *, skip_verify: bool) -> int:
    """Runs the rules, the change rules and, unless skipped, release verification.

    `changed` None skips the path rule; only local runs of check-registry
    without --changed-files do that.
    """
    result = registry.changes(base, head)
    errors = rules.index_errors(head) + result.errors
    if changed is not None:
        errors += registry.path_errors(changed, entries_changed=head != base)
    verified = 0
    if not errors and result.added_versions:
        if skip_verify:
            print(f"warning: added versions were not verified: {result.added_versions}")
        else:
            errors += verify.verify_added_versions(head, result.added_versions)
            verified = len(result.added_versions)
    if errors:
        for error in errors:
            fail(error)
        return 1
    print(f"ok: {len(head['plugins'])} plugins; verified {verified} added versions")
    return 0


def check_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Checks the registry index against the rules and main.")
    parser.add_argument("--index", default=registry.INDEX_PATH)
    parser.add_argument("--base", required=True, help="index.json of main; a missing file means the empty index")
    parser.add_argument("--changed-files", help="file listing the paths the pull request changes")
    _add_skip_verify(parser)
    args = parser.parse_args(argv)

    head = registry.load(args.index)
    base = registry.load(args.base) if Path(args.base).is_file() else registry.EMPTY_INDEX
    changed = None
    if args.changed_files:
        changed = [line.strip() for line in Path(args.changed_files).read_text().splitlines() if line.strip()]
    return _check(head, base, changed, skip_verify=args.skip_verify)


def verify_pull_request_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Checks a pull request merged into main (or a pushed range), reading it only as data."
    )
    parser.add_argument("--repo", default=".", help="the git repository (main's trusted checkout)")
    parser.add_argument("--base-ref", default="HEAD", help="main, or the commit before a push")
    parser.add_argument("--head-ref", required=True, help="the pull request head, or the pushed commit")
    _add_skip_verify(parser)
    args = parser.parse_args(argv)
    try:
        merged = candidate.build_candidate(Path(args.repo), args.base_ref, args.head_ref)
    except RegistryToolError as error:
        return fail(error)
    return _check(merged.index, merged.base_index, merged.changed_files, skip_verify=args.skip_verify)


def verify_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verifies a plugin release and prints its index entry.")
    parser.add_argument("repo", help="repository name under jobworkerp-rs, e.g. whisper-runner")
    parser.add_argument("tag", help="release tag, e.g. v0.3.0")
    parser.add_argument("id", help="plugin id, e.g. whisper")
    parser.add_argument("--runner-name", help="expected runner_name (for a plugin already listed)")
    args = parser.parse_args(argv)
    try:
        result = verify.verify_release(args.repo, args.tag, args.id, expected_runner_name=args.runner_name)
    except RegistryToolError as error:
        return fail(error)
    json.dump(dataclasses.asdict(result), sys.stdout, indent=2)
    print()
    return 0


def _load_details(path: str) -> dict[str, dict]:
    """--details: {"<id>": {"description": "...", "license": "..."}} for the plugins listed for the first time."""
    try:
        details = jsonio.load(path)
    except (OSError, json.JSONDecodeError) as error:
        raise registry.RegistryError(f"cannot read the details file: {error}") from None
    if not isinstance(details, dict) or not all(
        isinstance(item, dict) and all(isinstance(item.get(k), (str, type(None))) for k in ("description", "license"))
        for item in details.values()
    ):
        raise registry.RegistryError('the details file must map each id to {"description": "...", "license": "..."}')
    return details


def add_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verifies a release and adds it to the registry index, with each of its plugins given."
    )
    parser.add_argument("repo")
    parser.add_argument("tag")
    parser.add_argument("ids", nargs="+", metavar="id", help="plugin ids; one release may carry several plugins")
    parser.add_argument("--description", help="with one id: required for a new plugin")
    parser.add_argument("--license", help="with one id: SPDX expression; required for a new plugin")
    parser.add_argument(
        "--details",
        help='JSON file {"<id>": {"description": "...", "license": "..."}} for new plugins; replaces --description and --license',
    )
    parser.add_argument("--index", default=registry.INDEX_PATH)
    parser.add_argument(
        "--open-pr",
        action="store_true",
        help="commit on a new branch, push and open a pull request (needs GITEA_API_URL, GITEA_REPOSITORY, GITEA_TOKEN)",
    )
    args = parser.parse_args(argv)
    try:
        single_flags = args.description is not None or args.license is not None
        if args.details is not None and single_flags:
            raise registry.RegistryError("--details replaces --description and --license")
        if len(args.ids) > 1 and single_flags:
            raise registry.RegistryError("with several ids, give the descriptions and licenses with --details")
        if len(set(args.ids)) != len(args.ids):
            raise registry.RegistryError("an id is given more than once")
        if args.details is not None:
            details = _load_details(args.details)
        else:
            details = {args.ids[0]: {"description": args.description, "license": args.license}}

        index = registry.load(args.index)
        # Every plugin is verified before the index changes, so one failure adds none.
        verified = {}
        for plugin_id in args.ids:
            listed = registry.plugins_of(index).get(plugin_id)
            verified[plugin_id] = verify.verify_release(
                args.repo, args.tag, plugin_id, expected_runner_name=listed["runner_name"] if listed else None
            )
        updated = index
        for plugin_id, release in verified.items():
            given = details.get(plugin_id, {})
            updated = registry.add_entry(
                updated, args.repo, plugin_id, release, description=given.get("description"), license=given.get("license")
            )
        version = verified[args.ids[0]].version
        names = ", ".join(args.ids)
        if args.open_pr:
            branch_name = args.ids[0] if len(args.ids) == 1 else args.repo
            url = pull_request.open_pull_request(
                args.index,
                f"add/{branch_name}-{version}",
                f"feat(registry): add {names} {version}",
                lambda: registry.dump(updated, args.index),
            )
            print(url)
        else:
            registry.dump(updated, args.index)
            print(f"added {names} {version} to {args.index}")
    except RegistryToolError as error:
        return fail(error)
    return 0
