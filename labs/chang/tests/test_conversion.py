"""Golden integration coverage for the Chang partial-session converter."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest
import yaml

TESTS = Path(__file__).resolve().parent
LAB = TESTS.parent
EXAMPLE_RAW = TESTS / "example_raw"
EXPECTED_OUTPUT = TESTS / "expected_output"
CONFIG = LAB / "code" / "config.yaml"
sys.path.insert(0, str(LAB / "code"))

import convert_raw_to_bids as conversion  # noqa: E402

pytestmark = pytest.mark.ai_generated


def relative_files(root: Path, /) -> set[str]:
    return {path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()}


def assert_matches_golden(*, produced: Path, expected: Path) -> None:
    produced_files = relative_files(produced)
    expected_files = relative_files(expected)
    assert produced_files == expected_files
    for relative in sorted(expected_files):
        actual_path = produced / relative
        expected_path = expected / relative
        if relative.endswith(".json"):
            assert json.loads(actual_path.read_text()) == json.loads(expected_path.read_text())
        elif relative.endswith(".tsv") or Path(relative).name == "README":
            assert actual_path.read_text() == expected_path.read_text()
        else:
            assert actual_path.read_bytes() == expected_path.read_bytes()


def test_partial_sessions_match_golden_and_accept_later_modalities(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    shutil.copytree(EXAMPLE_RAW, raw_dir)
    output_dir = tmp_path / "standardized"
    converter = conversion.Converter(raw_dir=raw_dir, output_dir=output_dir, config_path=CONFIG)

    assert converter.run() == 0
    assert_matches_golden(produced=output_dir, expected=EXPECTED_OUTPUT)

    june_session = raw_dir / "20260623_Mew_Mele"
    september_session = raw_dir / "01_-_Self_Reward" / "20260924_Mele_Mew"
    september_video = september_session / "Mele_Mew_2026-09-24_11.04.27_AM-Camera_1_M122969.avi"
    source_video = next(june_session.glob("*.avi"))
    shutil.copy2(source_video, september_video)
    source_behavior = next(september_session.glob("*_bhv_data_*.json"))
    shutil.copy2(source_behavior, june_session / "20260623_Mew_Mele_bhv_data_20260623_171237.json")

    refreshed = conversion.Converter(raw_dir=raw_dir, output_dir=output_dir, config_path=CONFIG)
    assert refreshed.run() == 0
    june_beh = output_dir / "sourcedata" / "rawbids" / "sub-cohort1" / "ses-20260623" / "beh"
    september_beh = output_dir / "sourcedata" / "rawbids" / "sub-cohort1" / "ses-20260924" / "beh"
    assert len(list(june_beh.glob("*_events.tsv"))) == 1
    assert len(list(september_beh.glob("*_video.avi"))) == 1


def one_session_raw(*, tmp_path: Path, session: str, with_subjects: bool) -> Path:
    """The tree a one-session dispatch run downloads: one session folder plus, through ``context``, the
    subject table."""

    raw_dir = tmp_path / "raw"
    source = next(path for path in EXAMPLE_RAW.rglob(session) if path.is_dir())
    shutil.copytree(source, raw_dir / source.relative_to(EXAMPLE_RAW))
    if with_subjects:
        shutil.copy2(EXAMPLE_RAW / "SubjectRecord.csv", raw_dir / "SubjectRecord.csv")
    return raw_dir


def read_results(path: Path, /) -> dict[str, dict[str, str]]:
    return json.loads(path.read_text())


def test_a_session_without_cohort_metadata_fails_instead_of_converting_nothing(tmp_path: Path) -> None:
    raw_dir = one_session_raw(tmp_path=tmp_path, session="20260924_Mele_Mew", with_subjects=False)
    results = tmp_path / "results.json"

    exit_code = conversion.main(
        ["--input", str(raw_dir), "--output", str(tmp_path / "out"), "--config", str(CONFIG), "--results", str(results)]
    )

    assert exit_code == 1
    assert list(read_results(results)["failed"]) == ["20260924_Mele_Mew"]
    assert "no cohort metadata" in read_results(results)["failed"]["20260924_Mele_Mew"]


def test_a_session_with_nothing_convertible_yet_is_pending(tmp_path: Path) -> None:
    raw_dir = one_session_raw(tmp_path=tmp_path, session="20261105_Mele_Mew", with_subjects=True)
    for video in (raw_dir / "20261105_Mele_Mew").glob("*.avi"):
        video.unlink()
    results = tmp_path / "results.json"

    exit_code = conversion.main(
        ["--input", str(raw_dir), "--output", str(tmp_path / "out"), "--config", str(CONFIG), "--results", str(results)]
    )

    assert exit_code == 1
    assert read_results(results)["failed"] == {}
    assert list(read_results(results)["pending"]) == ["20261105_Mele_Mew"]
    assert not list((tmp_path / "out").rglob("ses-20261105"))


@pytest.mark.parametrize("contents", ["missing", "empty", "subjects-only"])
def test_an_input_without_session_folders_succeeds_with_nothing_written(tmp_path: Path, contents: str) -> None:
    raw_dir = tmp_path / "raw"
    if contents != "missing":
        raw_dir.mkdir()
    if contents == "subjects-only":
        shutil.copy2(EXAMPLE_RAW / "SubjectRecord.csv", raw_dir / "SubjectRecord.csv")

    exit_code = conversion.Converter(raw_dir=raw_dir, output_dir=tmp_path / "out", config_path=CONFIG).run()

    assert exit_code == 0
    assert not (tmp_path / "out").exists()


def test_repeated_camera_numbers_without_a_serial_map_fail_the_session(tmp_path: Path) -> None:
    raw_dir = one_session_raw(tmp_path=tmp_path, session="20261105_Mele_Mew", with_subjects=True)
    config = tmp_path / "config.yaml"
    settings = yaml.safe_load(CONFIG.read_text())
    settings["cameras"]["serial_numbers"] = {}
    config.write_text(yaml.safe_dump(settings))
    converter = conversion.Converter(raw_dir=raw_dir, output_dir=tmp_path / "out", config_path=config)

    exit_code = converter.run()

    assert exit_code == 1
    assert "both map to recording-camera5" in converter.failed["20261105_Mele_Mew"]


def test_a_one_session_run_keeps_the_seeded_session_rows(tmp_path: Path) -> None:
    raw_dir = one_session_raw(tmp_path=tmp_path, session="20261105_Mele_Mew", with_subjects=True)
    output_dir = tmp_path / "out"
    sessions_tsv = Path("sourcedata/rawbids/sub-cohort1/sub-cohort1_sessions.tsv")
    seeded = (EXPECTED_OUTPUT / sessions_tsv).read_text().splitlines()[:3]
    (output_dir / sessions_tsv).parent.mkdir(parents=True)
    (output_dir / sessions_tsv).write_text("\n".join(seeded) + "\n")

    exit_code = conversion.Converter(raw_dir=raw_dir, output_dir=output_dir, config_path=CONFIG).run()

    assert exit_code == 0
    assert (output_dir / sessions_tsv).read_text() == (EXPECTED_OUTPUT / sessions_tsv).read_text()
