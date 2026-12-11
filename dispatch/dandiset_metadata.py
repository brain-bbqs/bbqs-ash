#!/usr/bin/env python3
"""Set the metadata of dandisets from a YAML file kept in this repository.

Under ``dandisets``, the file maps six-digit dandiset ids to the metadata fields to set, in the archive's
own schema (``<api>/schemas/?model=Dandiset``). Each field given replaces that field of the dandiset's
draft whole. Fields not given keep their current value. Other top-level keys are free for YAML anchors
the dandisets share. Fields the archive computes itself, such as ``citation`` or ``access``, are refused.

Without ``--apply`` it prints what would change and changes nothing. With it, each changed draft is
saved, and the archive's verdict on the saved metadata is printed. The exit code is 1 when the archive
finds the metadata invalid. ``--check`` changes nothing and exits 3 when some draft differs from the file,
which is how dispatch decides whether a run needs to apply it.

Example CLI usage (from the repository root)
--------------------------------------------
python3 dispatch/dandiset_metadata.py labs/talmo/code/dandiset_metadata.yaml
python3 dispatch/dandiset_metadata.py labs/talmo/code/dandiset_metadata.yaml --only 000643 --apply
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

import remote
import yaml

COMPUTED_FIELDS = {
    "@context",
    "access",
    "assetsSummary",
    "citation",
    "dateCreated",
    "dateModified",
    "id",
    "identifier",
    "manifestLocation",
    "repository",
    "schemaKey",
    "schemaVersion",
    "url",
    "version",
}
DANDISET_ID = re.compile(r"^\d{6}$")
VALIDATION_WAIT_SECONDS = 60
CHANGES_PENDING_EXIT = 3


def load_targets(path: Path, /) -> dict[str, dict[str, Any]]:
    """The fields to set, per dandiset id, as plain JSON values."""
    document = yaml.safe_load(path.read_text())
    if not isinstance(document, dict) or not isinstance(document.get("dandisets"), dict):
        raise ValueError(f"{path}: expected a top-level `dandisets` mapping")
    targets = {}
    for dandiset_id, fields in document["dandisets"].items():
        dandiset_id = str(dandiset_id)
        if not DANDISET_ID.match(dandiset_id):
            raise ValueError(f"{path}: {dandiset_id!r} is not a six-digit dandiset id (quote it in YAML)")
        if not isinstance(fields, dict) or not fields:
            raise ValueError(f"{path}: dandiset {dandiset_id} names no fields to set")
        computed = sorted(set(fields) & COMPUTED_FIELDS)
        if computed:
            raise ValueError(f"{path}: dandiset {dandiset_id} sets fields the archive computes: {computed}")
        targets[dandiset_id] = json.loads(json.dumps(fields))
    return targets


def changed_fields(*, current: dict[str, Any], fields: dict[str, Any]) -> list[str]:
    changed = [name for name, value in fields.items() if current.get(name) != value]
    return changed


def describe_change(*, name: str, before: Any, after: Any) -> str:
    before_lines = json.dumps(before, indent=2, ensure_ascii=False).splitlines() if before is not None else []
    after_lines = json.dumps(after, indent=2, ensure_ascii=False).splitlines()
    diff = difflib.unified_diff(
        before_lines, after_lines, fromfile=f"{name} (now)", tofile=f"{name} (new)", lineterm=""
    )
    text = "\n".join(diff)
    return text


def fetch_draft(dandiset_id: str, /) -> dict[str, Any]:
    metadata = remote.api_request(path=f"dandisets/{dandiset_id}/versions/draft/")
    return metadata


def save_draft(*, dandiset_id: str, metadata: dict[str, Any]) -> None:
    remote.api_request(
        path=f"dandisets/{dandiset_id}/versions/draft/",
        method="PUT",
        body={"name": metadata["name"], "metadata": metadata},
    )


def wait_for_verdict(dandiset_id: str, /) -> dict[str, Any]:
    """The draft's validation status, once the archive has finished validating it or the wait runs out."""
    deadline = time.monotonic() + VALIDATION_WAIT_SECONDS
    while True:
        info = remote.api_request(path=f"dandisets/{dandiset_id}/versions/draft/info/")
        if info.get("status") not in ("Pending", "Validating") or time.monotonic() > deadline:
            return info
        time.sleep(3)


def sync_dandiset(*, dandiset_id: str, fields: dict[str, Any], apply: bool) -> tuple[bool, bool]:
    """Print and, with ``apply``, save the changes to one dandiset. Returns whether anything differed, and
    whether the metadata saved is valid."""
    current = fetch_draft(dandiset_id)
    changed = changed_fields(current=current, fields=fields)
    print(f"== {dandiset_id} ({current.get('name')}): {len(changed)} field(s) to change")
    for name in changed:
        print(describe_change(name=name, before=current.get(name), after=fields[name]))
    if not changed or not apply:
        return bool(changed), True

    save_draft(dandiset_id=dandiset_id, metadata={**current, **fields})
    info = wait_for_verdict(dandiset_id)
    errors = info.get("version_validation_errors") or []
    print(f"   saved. Archive status: {info.get('status')}")
    for error in errors:
        print(f"   invalid: {error.get('field')}: {error.get('message')}")
    return True, not errors


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", type=Path, help="YAML file with a `dandisets` mapping.")
    parser.add_argument("--only", action="append", default=[], help="Dandiset id to restrict to. Repeatable.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="Save the changes. Without it nothing is changed.")
    mode.add_argument(
        "--check", action="store_true", help=f"Exit {CHANGES_PENDING_EXIT} when some draft differs, changing nothing."
    )
    return parser


def main(argv: list[str] | None = None, /) -> int:
    args = build_arg_parser().parse_args(argv)
    targets = load_targets(args.file)
    unknown = sorted(set(args.only) - set(targets))
    if unknown:
        print(f"--only names dandisets the file does not: {unknown}", file=sys.stderr)
        return 2
    selected = {key: value for key, value in targets.items() if not args.only or key in args.only}
    results = [
        sync_dandiset(dandiset_id=dandiset_id, fields=fields, apply=args.apply)
        for dandiset_id, fields in selected.items()
    ]
    if not all(valid for _, valid in results):
        return 1
    exit_code = CHANGES_PENDING_EXIT if args.check and any(changed for changed, _ in results) else 0
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
