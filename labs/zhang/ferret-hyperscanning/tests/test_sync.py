#!/usr/bin/env python3
"""Unit tests for the Trodes packet reader, the session clock and the frame-pulse alignment.

The reader is exercised on the committed mock recording (``tests/example_raw/``) and on
small files built here from its base station header, so the tests need neither PyAV
nor real data.

Run with::

    python3 -m pytest tests/ -q
"""

from __future__ import annotations

import datetime
import shutil
import struct
import sys
from pathlib import Path

import numpy
import pytest

TESTS = Path(__file__).resolve().parent
PROJECT = TESTS.parent
sys.path.insert(0, str(PROJECT / "code"))

import _zhang_ferret_hyperscanning_to_nwb as core  # noqa: E402
import batch_convert  # noqa: E402

pytestmark = pytest.mark.ai_generated

REC_STEM = "0236HS3_0237HS4_20260401_130419"
REC_DIR = TESTS / "example_raw" / batch_convert.RAW_SUBTREE / "0236-0237" / "04.01.2026" / f"{REC_STEM}.rec"
BASE_STATION = REC_DIR / f"{REC_STEM}.rec"
MERGED = {tag: REC_DIR / tag / f"{REC_STEM}_{tag}_merged.rec" for tag in ("0236HS3", "0237HS4")}
CONFIG_PATH = PROJECT / "code" / "config.yaml"
CLOCK = core.TrodesClock(timestamp_at_creation=1000, sampling_rate=20000.0)
PULSE_TIMESTAMPS = list(range(3010, 3300, 25))
SYNC_CFG = {
    "channel": "Controller_Din1",
    "edge": "rising",
    "source": "base_station",
    "fallback": "merged",
    "on_count_mismatch": "trim_end",
    "provisional_starting_time": 0.0,
}


def write_base_station_copy(path, /, *, timestamps, levels=None, sync=0x55):
    """A base-station file with the fixture's header and one 22-byte packet per timestamp."""
    trodes = core.read_trodes_file(BASE_STATION)
    header = BASE_STATION.read_bytes()[: trodes.header_size]
    levels = levels if levels is not None else [0] * len(timestamps)
    with open(path, "wb") as handle:
        handle.write(header)
        for timestamp, level in zip(timestamps, levels):
            handle.write(bytes([sync, level]) + bytes(16) + struct.pack("<I", timestamp))
    return path


def test_read_trodes_file_builds_the_layout_from_the_header():
    trodes = core.read_trodes_file(BASE_STATION)
    assert (trodes.packet_size, trodes.timestamp_byte) == (22, 18)
    assert trodes.digital_channels["Controller_Din1"] == (1, 0)
    assert trodes.digital_channels["Controller_Din8"] == (1, 7)
    assert (trodes.sampling_rate, trodes.timestamp_at_creation) == (20000.0, 1000)
    assert trodes.system_time_at_creation == datetime.datetime(2026, 4, 1, 17, 4, 19, tzinfo=datetime.timezone.utc)


def test_merged_layout_adds_the_ephys_channels():
    trodes = core.read_trodes_file(MERGED["0236HS3"])
    assert trodes.packet_size == 22 + 2 * 32


@pytest.mark.parametrize("path", [BASE_STATION, *MERGED.values()])
@pytest.mark.parametrize("block", [core.PACKET_BLOCK, 7])
def test_rising_edges_match_the_pulse_train(path, block, monkeypatch):
    monkeypatch.setattr(core, "PACKET_BLOCK", block)
    trodes = core.read_trodes_file(path)
    timestamps = numpy.concatenate(
        [core._block_timestamps(trodes=trodes, block=chunk) for chunk in core._packet_blocks(trodes)]
    )
    edges = core.digital_edge_timestamps(trodes=trodes, channel="Controller_Din1")
    expected = [pulse for pulse in PULSE_TIMESTAMPS if timestamps[0] < pulse <= timestamps[-1] and pulse in timestamps]
    assert edges.tolist() == expected


def test_falling_edges_follow_the_pulse_width():
    edges = core.digital_edge_timestamps(
        trodes=core.read_trodes_file(BASE_STATION), channel="Controller_Din1", edge="falling"
    )
    assert edges.tolist() == [pulse + 2 for pulse in PULSE_TIMESTAMPS]


def test_a_high_first_packet_is_not_an_edge(tmp_path):
    path = write_base_station_copy(tmp_path / "high.rec", timestamps=[10, 11, 12, 13], levels=[1, 0, 1, 1])
    edges = core.digital_edge_timestamps(trodes=core.read_trodes_file(path), channel="Controller_Din1")
    assert edges.tolist() == [12]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"channel": "Controller_Din9"}, "no digital channel"),
        ({"channel": "Controller_Din1", "edge": "both"}, "edge must be"),
    ],
)
def test_digital_edge_timestamps_rejects_bad_requests(kwargs, message):
    with pytest.raises(ValueError, match=message):
        core.digital_edge_timestamps(trodes=core.read_trodes_file(BASE_STATION), **kwargs)


def test_a_packet_without_its_sync_byte_fails(tmp_path):
    path = write_base_station_copy(tmp_path / "bad.rec", timestamps=[10, 11], sync=0x00)
    with pytest.raises(ValueError, match="packet 0 does not start with the sync byte"):
        core.digital_edge_timestamps(trodes=core.read_trodes_file(path), channel="Controller_Din1")


def test_trodes_clock_counts_from_timestamp_at_creation():
    seconds = CLOCK.seconds([1000, 3010, 21000])
    assert seconds.tolist() == [0.0, 0.1005, 1.0]


@pytest.mark.parametrize("block", [core.PACKET_BLOCK, 7])
def test_sample_times_keep_the_gap_of_a_merged_file(block, monkeypatch):
    monkeypatch.setattr(core, "PACKET_BLOCK", block)
    times = core.read_sample_times(trodes=core.read_trodes_file(MERGED["0236HS3"]), clock=CLOCK)
    assert (times.starting_time, times.sample_count) == (0.102, 240)
    assert (times.gap_count, times.missing_samples, times.repeated_samples) == (1, 3, 0)
    assert times.timestamps[[0, 99, 100, -1]].tolist() == pytest.approx([0.102, 0.10695, 0.10715, 0.1141])


def test_sample_times_without_gaps_are_a_starting_time():
    times = core.read_sample_times(trodes=core.read_trodes_file(MERGED["0237HS4"]), clock=CLOCK)
    assert (times.starting_time, times.timestamps) == (0.1025, None)


def test_sample_times_keep_a_repeated_timestamp(tmp_path):
    path = write_base_station_copy(tmp_path / "repeat.rec", timestamps=[1000, 1002, 1003, 1003, 1004])
    times = core.read_sample_times(trodes=core.read_trodes_file(path), clock=CLOCK)
    assert (times.gap_count, times.missing_samples, times.repeated_samples) == (1, 1, 1)
    assert times.timestamps.tolist() == [0.0, 0.0001, 0.00015, 0.00015, 0.0002]


def test_sample_times_reject_a_backward_step(tmp_path):
    path = write_base_station_copy(tmp_path / "back.rec", timestamps=[1000, 1002, 1001])
    with pytest.raises(ValueError, match="step backwards 1 time"):
        core.read_sample_times(trodes=core.read_trodes_file(path), clock=CLOCK)


PULSES = numpy.array([0.1, 0.2, 0.3, 0.4])


@pytest.mark.parametrize(
    ("pulse_times", "frame_count", "policy", "method", "trimmed", "expected"),
    [
        (PULSES, 4, "trim_end", "pulses", 0, [0.1, 0.2, 0.3, 0.4]),
        (PULSES, 3, "trim_end", "pulses_trim_end", 1, [0.1, 0.2, 0.3]),
        (PULSES, 2, "trim_start", "pulses_trim_start", 2, [0.3, 0.4]),
        (PULSES, 3, "provisional", "provisional", 0, None),
        (PULSES, 5, "trim_end", "provisional", 0, None),
        (PULSES, 0, "trim_end", "provisional", 0, None),
        (None, 4, "trim_end", "provisional", 0, None),
        (PULSES[:0], 4, "trim_end", "provisional", 0, None),
    ],
)
def test_align_frames(pulse_times, frame_count, policy, method, trimmed, expected):
    timing = core.align_frames(
        pulse_times=pulse_times, frame_count=frame_count, on_count_mismatch=policy, provisional_starting_time=0.5
    )
    assert (timing.method, timing.trimmed) == (method, trimmed)
    if expected is None:
        assert (timing.timestamps, timing.starting_time) == (None, 0.5)
        assert timing.reason
    else:
        assert timing.timestamps.tolist() == expected


def test_align_frames_rejects_an_unknown_policy():
    with pytest.raises(ValueError, match="on_count_mismatch"):
        core.align_frames(pulse_times=PULSES, frame_count=4, on_count_mismatch="pad", provisional_starting_time=0.0)


def test_config_sync_block_is_complete():
    sync_cfg = core.load_cfg(CONFIG_PATH)["video"]["sync"]
    assert sync_cfg == SYNC_CFG


def copy_recording(tmp_path, /):
    target = tmp_path / "0236-0237" / "04.01.2026" / REC_DIR.name
    shutil.copytree(REC_DIR, target)
    return target


@pytest.mark.parametrize("missing_base_station", [False, True])
def test_read_frame_pulses_falls_back_to_the_merged_file(tmp_path, missing_base_station):
    rec_dir = copy_recording(tmp_path)
    if missing_base_station:
        (rec_dir / f"{REC_STEM}.rec").unlink()
    identity = core.parse_rec_identity(rec_dir)
    pulses, source = core.read_frame_pulses(identity=identity, sync_cfg=SYNC_CFG, clock=CLOCK)
    expected_source = MERGED["0236HS3"].name if missing_base_station else BASE_STATION.name
    assert source.name == expected_source
    assert pulses[0] == pytest.approx(0.103 if missing_base_station else 0.1005)


def test_read_frame_pulses_without_a_fallback_finds_none(tmp_path):
    rec_dir = copy_recording(tmp_path)
    (rec_dir / f"{REC_STEM}.rec").unlink()
    identity = core.parse_rec_identity(rec_dir)
    pulses, source = core.read_frame_pulses(identity=identity, sync_cfg={**SYNC_CFG, "fallback": None}, clock=CLOCK)
    assert (pulses, source) == (None, None)


def test_session_start_time_is_the_clock_file_creation_time():
    cfg = core.load_cfg(CONFIG_PATH)
    start = core.session_start_time(identity=core.parse_rec_identity(REC_DIR), cfg=cfg)
    assert start.isoformat() == "2026-04-01T13:04:19-04:00"


def test_calibration_output_is_its_own_session_of_the_host_animal(tmp_path):
    identity = core.parse_rec_identity(REC_DIR)
    path = core.calibration_output_path(output_dir=tmp_path, identity=identity)
    assert path == tmp_path / "sub-0236" / "sub-0236_ses-20260401T130419calibration_image.nwb"


def test_calibration_start_time_is_the_earliest_stamp():
    cfg = core.load_cfg(CONFIG_PATH)
    names = ["cam14-cal-04012026121856-0000.avi", "cam68-cal-04012026121850-0000.avi"]
    start = core.calibration_start_time(calibration_videos=[Path(name) for name in names], cfg=cfg, fallback=None)
    assert start.isoformat() == "2026-04-01T12:18:50-04:00"


@pytest.mark.parametrize("with_calibration_nwb", [False, True])
def test_is_converted_needs_the_calibration_file(tmp_path, with_calibration_nwb):
    rec_dir = copy_recording(tmp_path / "in")
    shutil.copytree(REC_DIR.parent / "Videos", rec_dir.parent / "Videos")
    identity = core.parse_rec_identity(rec_dir)
    out_dir = tmp_path / "out"
    paths = list(core.output_paths(output_dir=out_dir, identity=identity).values())
    if with_calibration_nwb:
        paths.append(core.calibration_output_path(output_dir=out_dir, identity=identity))
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
    converted = batch_convert.is_converted(rec_dir=rec_dir, standardized_dir=out_dir, corrections={})
    assert converted == with_calibration_nwb
