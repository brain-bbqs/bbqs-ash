import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # dispatch/

import prune_assets  # noqa: E402

pytestmark = pytest.mark.ai_generated


def record(path: str, /, *, blob: str, size: int = 1) -> dict:
    return {"asset_id": f"id-{path}", "path": path, "blob": blob, "zarr": None, "size": size}


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("rawbids/**", "rawbids/sub-1/ses-1/beh/a.mp4", True),
        ("rawbids/**", "sourcedata/rawbids/sub-1/a.mp4", False),
        ("sub-*/ses-*/beh/**", "sub-1/ses-1/beh/a.json", True),
        ("sub-*/ses-*/*.json", "sub-1/ses-1/beh/a.json", False),  # * never crosses a /
        ("sub-*/ses-*/*.json", "sub-1/ses-1/a.json", True),
        ("sourcedata/*.csv", "sourcedata/mice.tsv", False),
        ("**/*.json", "a.json", True),
    ],
)
def test_match_path_matches_one_segment_per_segment(pattern, path, expected):
    assert prune_assets.match_path(pattern=pattern, path=path) is expected


def test_plan_prune_flags_matched_content_no_remaining_asset_shares():
    records = [
        record("rawbids/sub-1/a.mp4", blob="video"),
        record("rawbids/sub-1/a.json", blob="old-sidecar"),
        record("sourcedata/rawbids/sub-1/a.mp4", blob="video"),
        record("sourcedata/rawbids/sub-1/a.json", blob="new-sidecar"),
    ]

    matched, unique = prune_assets.plan_prune(records=records, globs=["rawbids/**"])

    assert [item["path"] for item in matched] == ["rawbids/sub-1/a.mp4", "rawbids/sub-1/a.json"]
    assert [item["path"] for item in unique] == ["rawbids/sub-1/a.json"]


def test_dry_run_deletes_nothing(monkeypatch, capsys):
    calls = []

    def fake_request(*, path, method="GET", body=None):
        calls.append(method)
        return {"results": [record("rawbids/a.mp4", blob="video")], "next": None}

    monkeypatch.setattr(prune_assets.remote, "api_request", fake_request)

    exit_code = prune_assets.main(["000001", "--glob", "rawbids/**"])

    assert exit_code == 0
    assert calls == ["GET"]
    assert "1 assets match" in capsys.readouterr().out


def test_apply_deletes_each_matched_asset(monkeypatch):
    deleted = []

    def fake_request(*, path, method="GET", body=None):
        if method == "DELETE":
            deleted.append(path)
            return None
        return {
            "results": [record("rawbids/a.mp4", blob="video"), record("sourcedata/rawbids/a.mp4", blob="video")],
            "next": None,
        }

    monkeypatch.setattr(prune_assets.remote, "api_request", fake_request)

    exit_code = prune_assets.main(["000001", "--glob", "rawbids/**", "--apply"])

    assert exit_code == 0
    assert deleted == ["dandisets/000001/versions/draft/assets/id-rawbids/a.mp4/"]
