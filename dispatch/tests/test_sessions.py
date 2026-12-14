import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # dispatch/

from prune_assets import match_path  # noqa: E402
from registry import load_registry  # noqa: E402
from remote import RemoteAsset, discover_remote_sessions, published_sessions  # noqa: E402
from sessions import SessionSpec, SessionSpecError, discover_sessions, load_session_specs  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.ai_generated


def test_load_session_specs_reads_the_committed_sessions_json():
    specs = load_session_specs(Path(__file__).resolve().parents[1] / "sessions.json")
    assert specs["kemere"].include == ["sourcedata/raw/*-Session*"]
    assert specs["kemere"].exclude == []


def test_retired_globs_match_no_file_the_current_code_writes():
    """A lab's committed expected output is what its current code writes, so no retired glob may match it."""
    projects = load_registry(REPO_ROOT / "dispatch" / "projects.json")
    specs = load_session_specs(REPO_ROOT / "dispatch" / "sessions.json")
    for project in projects:
        retired = specs[project.key].retired
        if not retired:
            continue
        expected = REPO_ROOT / "labs" / project.lab / "tests" / "expected_output" / (project.project or "")
        assert expected.is_dir(), f"{project.key} retires files but has no expected output at {expected}"
        paths = [path.relative_to(expected).as_posix() for path in expected.rglob("*") if path.is_file()]

        overlap = [path for path in paths if any(match_path(pattern=glob, path=path) for glob in retired)]

        assert overlap == [], project.key


def test_load_session_specs_requires_non_empty_include(tmp_path):
    path = tmp_path / "sessions.json"
    path.write_text(json.dumps({"labs": {"test-lab": {"include": []}}}))
    with pytest.raises(SessionSpecError, match="include"):
        load_session_specs(path)


def test_load_session_specs_rejects_no_labs(tmp_path):
    path = tmp_path / "sessions.json"
    path.write_text(json.dumps({"labs": {}}))
    with pytest.raises(SessionSpecError, match="no labs"):
        load_session_specs(path)


def test_discover_sessions_matches_directories_only(tmp_path):
    (tmp_path / "raw" / "ses-1").mkdir(parents=True)
    (tmp_path / "raw" / "ses-2").mkdir(parents=True)
    (tmp_path / "raw" / "notes.txt").write_text("x")

    spec = SessionSpec(include=["raw/*"])
    assert [p.name for p in discover_sessions(tmp_path, spec)] == ["ses-1", "ses-2"]


def test_discover_sessions_unions_multiple_include_patterns(tmp_path):
    (tmp_path / "raw" / "ses-1").mkdir(parents=True)
    (tmp_path / "extra" / "ses-2").mkdir(parents=True)

    spec = SessionSpec(include=["raw/*", "extra/*"])
    assert [p.name for p in discover_sessions(tmp_path, spec)] == ["ses-1", "ses-2"]


def test_discover_sessions_applies_exclude_by_basename(tmp_path):
    (tmp_path / "raw" / "ses-1").mkdir(parents=True)
    (tmp_path / "raw" / "ses-1-ignore").mkdir(parents=True)

    spec = SessionSpec(include=["raw/*"], exclude=["*-ignore"])
    assert [p.name for p in discover_sessions(tmp_path, spec)] == ["ses-1"]


def test_discover_sessions_applies_exclude_by_relative_path(tmp_path):
    (tmp_path / "raw" / "ses-1").mkdir(parents=True)
    (tmp_path / "raw" / "tmp-ses-2").mkdir(parents=True)

    spec = SessionSpec(include=["raw/*"], exclude=["raw/tmp-*"])
    assert [p.name for p in discover_sessions(tmp_path, spec)] == ["ses-1"]


def test_load_session_specs_accepts_a_lab_slash_project_key(tmp_path):
    path = tmp_path / "sessions.json"
    path.write_text(json.dumps({"labs": {"test-lab/in-lab": {"include": ["raw/*"]}}}))
    specs = load_session_specs(path)
    assert specs["test-lab/in-lab"].include == ["raw/*"]


def test_load_session_specs_reads_the_committed_suthana_in_lab_entry():
    specs = load_session_specs(Path(__file__).resolve().parents[1] / "sessions.json")
    # The folder itself: its .mat files are converted together, with the runtimes CSV beside them.
    assert specs["suthana/in-lab"].include == ["sourcedata/raw/Suthana-R61MH135106_In-Lab"]


def test_load_session_specs_reads_the_committed_suthana_seeber_2024_entry():
    specs = load_session_specs(Path(__file__).resolve().parents[1] / "sessions.json")
    assert specs["suthana/seeber-2024"].include == ["sourcedata/raw/Seeber_etal_2024_data_code"]


def test_load_session_specs_reads_context_outputs_seed_and_retired(tmp_path):
    path = tmp_path / "sessions.json"
    path.write_text(
        json.dumps(
            {
                "labs": {
                    "test-lab": {
                        "include": ["raw/*/*.rec"],
                        "context": ["../Videos"],
                        "outputs": [{"pattern": "(?P<n>\\d+)", "glob": "sub-*/*_ses-{n}.nwb", "count": 2}],
                        "seed": ["participants.tsv"],
                        "retired": ["sub-*/ses-*/*.json"],
                    }
                }
            }
        )
    )

    spec = load_session_specs(path)["test-lab"]

    assert spec.context == ["../Videos"]
    assert spec.outputs[0].count == 2
    assert spec.outputs[0].output_glob("rec_17") == "sub-*/*_ses-17.nwb"
    assert spec.seed == ["participants.tsv"]
    assert spec.retired == ["sub-*/ses-*/*.json"]


@pytest.mark.parametrize(
    ("project_key", "session_id", "published"),
    [
        (
            "chang",
            "20260924_Mele_Mew",
            ["sourcedata/rawbids/sub-cohort1/ses-20260924/beh/sub-cohort1_ses-20260924_task-selfreward_events.tsv"],
        ),
        (
            "chang",
            "20261105_Mele_Mew",
            [
                "sourcedata/rawbids/sub-cohort1/ses-20261105/beh/"
                "sub-cohort1_ses-20261105_task-unknown_recording-camera7_video.avi"
            ],
        ),
        (
            "kemere",
            "07102026-Session1",
            ["sourcedata/rawbids/sub-multi/ses-20260710/sub-multi_ses-20260710_scans.tsv"],
        ),
        ("sanes", "experiment_135", ["autogenerated/sub-multi/sub-multi_ses-experiment135_behavior.nwb"]),
        ("sanes/ssa-gt", "experiment_280", ["sub-multi/sub-multi_ses-experiment280_behavior.nwb"]),
        (
            "suthana/in-lab",
            "Suthana-R61MH135106_In-Lab",
            ["in-lab_autogenerated/sub-S1/sub-S1_ses-inlab_behavior+ecephys.nwb"],
        ),
        (
            "suthana/seeber-2024",
            "Seeber_etal_2024_data_code",
            ["sourcedata/nwb/Seeber_etal_2024_data_code/Zenodo_compressed_groupSubject.nwb"],
        ),
        (
            "zhang/ferret-hyperscanning",
            "0235HS5_0236HS8_Merge20260423_142917.rec",
            [
                "sub-0235/sub-0235_ses-20260423T142917_behavior+ecephys.nwb",
                "sub-0236/sub-0236_ses-20260423T142917_behavior+ecephys.nwb",
            ],
        ),
        (
            "talmo/mouse-dyad-10m",
            "20250827_141755",
            [
                "derivatives/pipeline-luc3d/sub-181313x181321/ses-20250827141755/"
                "sub-181313x181321_ses-20250827141755_behavior+image.nwb"
            ],
        ),
        (
            "talmo/slap-2m",
            "10072022120554",
            [
                "derivatives/pipeline-luc3d/sub-cohortW0A0B1/ses-20221007120554/"
                "sub-cohortW0A0B1_ses-20221007120554_behavior+image.nwb"
            ],
        ),
    ],
)
def test_committed_output_rules_recognize_what_each_converter_publishes(project_key, session_id, published):
    """Published names taken from the standardized dandisets, or from the converters where none are published yet."""
    spec = load_session_specs(Path(__file__).resolve().parents[1] / "sessions.json")[project_key]
    assets = [RemoteAsset(path=path, size=1, modified="m") for path in published]

    actual = set().union(*(published_sessions([session_id], outputs=rule, assets=assets) for rule in spec.outputs))

    assert actual == {session_id}


@pytest.mark.parametrize(
    ("project_key", "session_id", "session"),
    [
        (
            "talmo/mouse-dyad-10m",
            "20250827_141755",
            "sub-181313x181321/ses-20250827141755/sub-181313x181321_ses-20250827141755",
        ),
        ("talmo/slap-2m", "10072022120554", "sub-cohortW0A0B1/ses-20221007120554/sub-cohortW0A0B1_ses-20221007120554"),
    ],
)
def test_talmo_session_published_before_the_nwb_does_not_count_as_published(project_key, session_id, session):
    """The videos and native pose files of the layout before the NWB are not the current code's output.

    A runner without a manifest would otherwise take such a session for converted and never write its NWB."""
    spec = load_session_specs(Path(__file__).resolve().parents[1] / "sessions.json")[project_key]
    earlier = [f"sourcedata/rawbids/{session}_scans.tsv", f"derivatives/pipeline-luc3d/{session}_desc-arena_pose.h5"]
    assets = [RemoteAsset(path=path, size=1, modified="m") for path in earlier]

    actual = set().union(*(published_sessions([session_id], outputs=rule, assets=assets) for rule in spec.outputs))

    assert actual == set()


def test_one_zhang_animal_alone_does_not_count_as_published():
    spec = load_session_specs(Path(__file__).resolve().parents[1] / "sessions.json")["zhang/ferret-hyperscanning"]
    assets = [RemoteAsset(path="sub-0236/sub-0236_ses-20260331T101851_behavior+ecephys.nwb", size=1, modified="m")]

    actual = published_sessions(["0236HS3_0237HS4_20260331_101851.rec"], outputs=spec.outputs[0], assets=assets)

    assert actual == set()


@pytest.mark.parametrize(
    "session_path", ["sourcedata/raw/20261105_Mele_Mew", "sourcedata/raw/01_-_Self_Reward/20260924_Mele_Mew"]
)
def test_chang_sessions_download_with_the_subject_table(session_path):
    """Without it the converter finds no cohort for the session (the 2026-12-04 run)."""
    spec = load_session_specs(Path(__file__).resolve().parents[1] / "sessions.json")["chang"]
    assets = [
        RemoteAsset(path=path, size=1, modified="m")
        for path in (
            "sourcedata/raw/SubjectRecord.csv",
            "sourcedata/raw/.transfer/transfer.json",
            f"{session_path}/video.avi",
        )
    ]

    sessions = discover_remote_sessions(assets, include=spec.include, exclude=spec.exclude, context=spec.context)

    assert [session.download_paths for session in sessions] == [
        [f"{session_path}/", "sourcedata/raw/SubjectRecord.csv"]
    ]
