import io
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # dispatch/

import remote  # noqa: E402
from remote import OutputRule, RemoteAsset  # noqa: E402

pytestmark = pytest.mark.ai_generated


def asset(path: str, *, size: int = 1, modified: str = "2026-01-01T00:00:00Z") -> RemoteAsset:
    return RemoteAsset(path=path, size=size, modified=modified)


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("raw/*", "raw/ses-1", True),
        ("raw/*", "raw/ses-1/inner", False),  # * never crosses a /
        ("raw/*", "raw/.transfer", False),  # nor matches a hidden name
        ("raw/.*", "raw/.transfer", True),
        ("raw/*/*.rec", "raw/day/a.rec", True),
        ("raw/[Ss]ess*/*.rec", "raw/Session_1/a.rec", True),
        ("raw/*.REC", "raw/a.rec", False),
    ],
)
def test_match_glob_follows_glob_semantics_per_segment(pattern, path, expected):
    assert remote.match_glob(pattern=pattern, path=path) is expected


def test_discover_remote_sessions_finds_folders_and_applies_excludes():
    assets = [
        asset("raw/ses-1/a.bin"),
        asset("raw/ses-2/a.bin"),
        asset("raw/ses-skip/a.bin"),
        asset("raw/notes.txt"),
    ]

    sessions = remote.discover_remote_sessions(assets, include=["raw/*"], exclude=["*-skip"], context=[])

    assert [(session.session_id, session.path) for session in sessions] == [
        ("ses-1", "raw/ses-1"),
        ("ses-2", "raw/ses-2"),
    ]
    assert sessions[0].download_paths == ["raw/ses-1/"]
    assert [a.path for a in sessions[0].assets] == ["raw/ses-1/a.bin"]


def test_context_pulls_sibling_folders_and_root_files_but_nothing_else():
    assets = [
        asset("raw/day1/rec1.rec/rec1.rec", size=10),
        asset("raw/day1/Videos/cam1.avi", size=100),
        asset("raw/day1/other.rec/other.rec", size=10),
        asset("raw/day2/Videos/cam1.avi", size=100),
        asset("raw/skeleton.toml", size=1),
        asset("raw/sessions.csv", size=1),
    ]

    sessions = remote.discover_remote_sessions(
        assets, include=["raw/*/*.rec"], exclude=[], context=["../Videos", "/raw/*.toml", "../missing"]
    )

    session = {session.session_id: session for session in sessions}["rec1.rec"]
    assert session.download_paths == ["raw/day1/Videos/", "raw/day1/rec1.rec/", "raw/skeleton.toml"]
    assert session.size == 111


def test_context_may_not_climb_out_of_the_dandiset():
    with pytest.raises(ValueError, match="climbs out"):
        remote.resolve_context(session_path="raw/ses-1", context=["../../../x"])


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("raw/0235-0237/03.19.2026/Session1/0235HS3_0237HS4_20260319_105012.rec", datetime(2026, 3, 19, 10, 50, 12)),
        ("raw/sessions/20250827_141755", datetime(2025, 8, 27, 14, 17, 55)),
        ("raw/01_-_Self_Reward/20260924_Mele_Mew", datetime(2026, 9, 24)),
        ("raw/sub-1_ses-20260306T114321", datetime(2026, 3, 6, 11, 43, 21)),
        ("raw/2022-10-07/sample", datetime(2022, 10, 7)),
        ("raw/20250101/20250202_x", datetime(2025, 2, 2)),  # the session's own name wins over its folder
        ("raw/20251399_x", None),  # not a real date
        ("raw/10072022120554", None),  # MMDDYYYYHHMMSS, needs a recorded pattern
        ("raw/07102026-Session1", None),
        ("raw/experiment_135", None),
    ],
)
def test_recorded_at_reads_the_recording_date_from_the_path(path, expected):
    session = remote.RemoteSession(session_id=path.rsplit("/", 1)[-1], path=path)

    assert remote.recorded_at(session) == expected


def test_recorded_at_uses_the_projects_pattern():
    sessions = json.loads((Path(remote.__file__).parent / "sessions.json").read_text())["labs"]
    kemere = remote.RemoteSession(session_id="07102026-Session1", path="sourcedata/raw/07102026-Session1")
    slap = remote.RemoteSession(session_id="10072022120554", path="sessions/2022-10-07/10072022120554")

    assert remote.recorded_at(kemere, pattern=sessions["kemere"]["recorded"]) == datetime(2026, 7, 10)
    assert remote.recorded_at(slap, pattern=sessions["talmo/slap-2m"]["recorded"]) == datetime(2022, 10, 7, 12, 5, 54)
    assert remote.recorded_at(kemere, pattern=r"^(?P<year>\d{4})(?P<month>\d{2})(?P<day>\d{2})") is None


def test_natural_key_compares_numbers_as_numbers():
    assert sorted(["experiment_100", "experiment_99", "experiment_101"], key=remote.natural_key) == [
        "experiment_99",
        "experiment_100",
        "experiment_101",
    ]


def test_fingerprint_changes_with_inputs_and_code():
    session = remote.RemoteSession(session_id="s", path="raw/s", assets=[asset("raw/s/a")])
    changed = remote.RemoteSession(
        session_id="s", path="raw/s", assets=[asset("raw/s/a", modified="2026-02-01T00:00:00Z")]
    )

    base = session.fingerprint(conversion_hash="h1")

    assert session.fingerprint(conversion_hash="h1") == base
    assert session.fingerprint(conversion_hash="h2") != base
    assert changed.fingerprint(conversion_hash="h1") != base


@pytest.mark.parametrize(
    ("published", "count", "expected"),
    [
        (["sub-1/sub-1_ses-20260101T101010.nwb", "sub-2/sub-2_ses-20260101T101010.nwb"], 2, {"a_20260101_101010.rec"}),
        (["sub-1/sub-1_ses-20260101T101010.nwb"], 2, set()),
        (["sub-1/sub-1_ses-20260101T101010.nwb"], 1, {"a_20260101_101010.rec"}),
    ],
)
def test_published_sessions_need_the_rules_count_of_matches(published, count, expected):
    rule = OutputRule(
        pattern=r"_(?P<date>\d{8})_(?P<time>\d{6})\.rec$", glob="sub-*/sub-*_ses-{date}T{time}.nwb", count=count
    )

    actual = remote.published_sessions(
        ["a_20260101_101010.rec", "unrecognized"], outputs=rule, assets=[asset(path) for path in published]
    )

    assert actual == expected


def test_list_assets_pages_through_the_api_with_the_archive_key(monkeypatch):
    monkeypatch.setenv("EMBER_DANDI_API_KEY", "secret-value")
    pages = {
        "first": {"results": [{"path": "b", "size": 2, "modified": "m"}], "next": "https://example.org/second"},
        "https://example.org/second": {"results": [{"path": "a", "size": 1, "modified": "m"}], "next": None},
    }
    requests = []

    def fake_urlopen(request, timeout):
        requests.append(request)
        key = "first" if "page_size" in request.full_url else request.full_url
        return io.BytesIO(json.dumps(pages[key]).encode())

    monkeypatch.setattr(remote.urllib.request, "urlopen", fake_urlopen)

    assets = remote.list_assets("000001")

    assert [a.path for a in assets] == ["a", "b"]
    assert requests[0].full_url.startswith("https://api-dandi.emberarchive.org/api/dandisets/000001/versions/draft/")
    assert requests[0].get_header("Authorization") == "token secret-value"
