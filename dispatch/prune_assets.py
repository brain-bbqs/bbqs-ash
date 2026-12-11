#!/usr/bin/env python3
"""Delete the assets of a dandiset's draft whose paths match the given globs.

``dandi upload`` adds and replaces files but never deletes them. When a converter's output layout
changes, the files of the old layout stay on the archive beside the new ones. This removes them.

A glob matches one path segment per segment, as in ``glob.glob``, and ``**`` matches any number of
segments. Before anything is deleted, the matched assets whose content no remaining asset shares are
listed. Those are the only copies of what they hold, so a glob too broad for the layout shows up there.

Without ``--apply`` it only reports. With it, the matched assets are deleted. Dispatch deletes a project's
``retired`` globs (sessions.json) the same way on its own, once every session is converted by the current
code.

Example CLI usage (from the repository root)
--------------------------------------------
python3 dispatch/prune_assets.py 000643 --glob 'rawbids/**'
python3 dispatch/prune_assets.py 000643 --glob 'rawbids/**' --apply
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import fnmatch
import sys
from typing import Any

import remote

PAGE_SIZE = 1000
DELETE_WORKERS = 4
DELETE_ATTEMPTS = 3
LISTED_UNIQUE = 20


def match_path(*, pattern: str, path: str) -> bool:
    return _match_parts(pattern.strip("/").split("/"), path.strip("/").split("/"))


def _match_parts(pattern: list[str], path: list[str], /) -> bool:
    if not pattern:
        return not path
    if pattern[0] == "**":
        matched = any(_match_parts(pattern[1:], path[start:]) for start in range(len(path) + 1))
        return matched
    if not path or not fnmatch.fnmatchcase(path[0], pattern[0]):
        return False
    return _match_parts(pattern[1:], path[1:])


def list_asset_records(dandiset_id: str, /) -> list[dict[str, Any]]:
    """Every asset of the draft, with its id and the blob or Zarr that holds its content."""
    url = f"dandisets/{dandiset_id}/versions/draft/assets/?page_size={PAGE_SIZE}&order=path"
    records = []
    while url:
        page = remote.api_request(path=url)
        records += page["results"]
        url = page.get("next")
    return records


def content_key(record: dict[str, Any], /) -> str:
    key = record.get("blob") or record.get("zarr") or record["asset_id"]
    return key


def plan_prune(*, records: list[dict[str, Any]], globs: list[str]) -> tuple[list[dict], list[dict]]:
    """The assets the globs match, and those of them whose content would leave the dandiset."""
    matched = [record for record in records if any(match_path(pattern=g, path=record["path"]) for g in globs)]
    matched_ids = {record["asset_id"] for record in matched}
    kept_content = {content_key(record) for record in records if record["asset_id"] not in matched_ids}
    unique = [record for record in matched if content_key(record) not in kept_content]
    return matched, unique


def delete_asset(*, dandiset_id: str, asset_id: str) -> str | None:
    """Deletes one asset. Returns the last error, or None once it is gone."""
    error = None
    for _ in range(DELETE_ATTEMPTS):
        try:
            remote.api_request(path=f"dandisets/{dandiset_id}/versions/draft/assets/{asset_id}/", method="DELETE")
            return None
        except Exception as exception:  # noqa: BLE001 -- every failure is retried, then reported
            error = str(exception)
    return error


def delete_assets(*, dandiset_id: str, records: list[dict[str, Any]]) -> dict[str, str]:
    """Deletes the assets of *records*. Returns the error of each that could not be deleted, by path."""
    with concurrent.futures.ThreadPoolExecutor(DELETE_WORKERS) as executor:
        errors = list(
            executor.map(lambda record: delete_asset(dandiset_id=dandiset_id, asset_id=record["asset_id"]), records)
        )
    failed = {record["path"]: error for record, error in zip(records, errors) if error}
    return failed


def report(*, matched: list[dict], unique: list[dict]) -> None:
    size = sum(record["size"] for record in matched)
    print(f"{len(matched)} assets match, {size / 1e9:.2f} GB of paths")
    folders = collections.Counter(
        record["path"].rsplit("/", 1)[0] if "/" in record["path"] else "." for record in matched
    )
    print(f"  in {len(folders)} folders, the largest: {folders.most_common(5)}")
    extensions = collections.Counter(record["path"].rsplit(".", 1)[-1] for record in unique)
    print(f"{len(unique)} of them hold content no remaining asset shares, by extension: {dict(extensions)}")
    for record in unique[:LISTED_UNIQUE]:
        print(f"  {record['path']} ({record['size']} bytes)")
    if len(unique) > LISTED_UNIQUE:
        print(f"  ... and {len(unique) - LISTED_UNIQUE} more")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dandiset", help="Six-digit dandiset id.")
    parser.add_argument("--glob", action="append", required=True, help="Asset path glob to delete. Repeatable.")
    parser.add_argument("--apply", action="store_true", help="Delete the matched assets. Without it nothing changes.")
    return parser


def main(argv: list[str] | None = None, /) -> int:
    args = build_arg_parser().parse_args(argv)
    records = list_asset_records(args.dandiset)
    matched, unique = plan_prune(records=records, globs=args.glob)
    print(f"== {args.dandiset}: {len(records)} assets")
    report(matched=matched, unique=unique)
    if not args.apply or not matched:
        return 0

    failed = delete_assets(dandiset_id=args.dandiset, records=matched)
    print(f"deleted {len(matched) - len(failed)} assets, {len(failed)} failed")
    for path, error in list(failed.items())[:LISTED_UNIQUE]:
        print(f"  {path}: {error}")
    exit_code = 1 if failed else 0
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
