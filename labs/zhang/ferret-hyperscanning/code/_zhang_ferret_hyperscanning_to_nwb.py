#!/usr/bin/env python3
"""Convert one Zhang-lab ferret hyperscanning recording into NWB files.

A recording is one SpikeGadgets ``.rec`` directory. It holds the base-station
Trodes file of the same name and, per animal, a subdirectory with the Trodes
file that merges in that animal's datalogger ephys. The five behavior videos
and five calibration videos of that session sit in a sibling ``Videos/``
directory::

    Ferret_Hyperscanning/<pair>/<MM.DD.YYYY>/
      <stem>.rec/                 <stem> is <A>HS<n>_<B>HS<m>_<YYYYMMDD>_<HHMMSS>
        <stem>.rec                base station, no ephys
        <A>HS<n>/<stem>_<A>HS<n>_merged.rec
        <B>HS<m>/<stem>_<B>HS<m>_merged.rec
      Videos/
        cam<NN>-<MMDDYYYYHHMMSS>-0000.avi
        cam<NN>-cal-<MMDDYYYYHHMMSS>-0000.avi

A day with two recordings of one pair holds each, with its own ``Videos/``,
in a ``Session_1/`` or ``Session1/`` subfolder of the date folder. The lab's
spelling varies in places, and these variants are accepted: a session token
in the stem (``_Session1_``, ``_sess1_``, ``_Sess1_``), ``Merge`` glued to
the date (``_Merge20260423_``), ``merged.rec`` without its underscore
(``…_0237HS4merged.rec``), and ``Calibration`` for ``cal`` in a video name.
A merged file sitting loose in the ``.rec`` directory, outside its animal's
folder, is found too. A recording whose names contradict its files is read
through its entry under ``corrections`` in the config, which can rename it
or point at an animal's merged file.

The recording becomes two NWB files, one per animal, in the DANDI layout, with the shared videos placed next to the
lower-numbered animal's file and referenced from both, plus a third file holding the calibration videos as their
own session of that animal::

    <output>/
      sub-<A>/
        sub-<A>_ses-<label>_behavior+ecephys.nwb
        sub-<A>_ses-<label>calibration_image.nwb
        sub-<A>_ses-<label>_cam<NN>_video.avi
        sub-<A>_ses-<label>_cam<NN>_calibration.avi
      sub-<B>/
        sub-<B>_ses-<label>_behavior+ecephys.nwb

Each animal's file is assembled by a NeuroConv ``ConverterPipe``: the
SpikeGadgets interface supplies the ephys with its device, electrode-group
and electrode-table plumbing, keeping only that headstage's channels, and
one ``ExternalVideoInterface`` per behavior video supplies the ``ImageSeries``
and its camera device.

Every time in the files is on one clock, the Trodes timestamp counted from
the base station header's ``timestampAtCreation``, which is the
``session_start_time``. The ephys keeps the merged file's own per-sample
timestamps, so its offset from that start and any gaps are kept. Each
behavior video frame takes the time of one rising edge of the camera trigger
(``Controller_Din1``) in the base station file. The calibration videos were
filmed before Trodes started, so they carry no pulses and keep a provisional
start and their header rate.

Example CLI usage
-----------------
python3 _zhang_ferret_hyperscanning_to_nwb.py \\
    --input path/to/0236HS3_0237HS4_20260401_130419.rec \\
    --output path/to/standardized/000547 --config config.yaml
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import datetime
import functools
import os
import re
import shutil
import zoneinfo
from pathlib import Path
from xml.etree import ElementTree

import neuroconv
import neuroconv.datainterfaces.behavior.video.video_utils
import numpy
import yaml
from neuroconv.datainterfaces import ExternalVideoInterface, SpikeGadgetsRecordingInterface
from neuroconv.tools.nwb_helpers import configure_and_write_nwbfile

REC_NAME_PATTERN = re.compile(
    r"^(?P<subject_a>\d{4})HS(?P<headstage_a>\d+)_(?P<subject_b>\d{4})HS(?P<headstage_b>\d+)"
    r"(?:_(?P<session_token>[Ss]ess(?:ion)?_?\d+))?"
    r"_(?:Merge)?(?P<date>\d{8})_(?P<time>\d{6})$"
)
PAIR_DIRNAME_PATTERN = re.compile(r"^\d{4}-\d{4}$")
SESSION_DIRNAME_PATTERN = re.compile(r"^[Ss]ess(?:ion)?_?\d+$")
VIDEO_NAME_PATTERN = re.compile(
    r"^cam(?P<camera>\d+)(?P<calibration>-cal(?:ibration)?)?-(?P<stamp>\d{14})-\d{4}\.avi$", re.IGNORECASE
)
MERGED_SUFFIXES = ("_merged.rec", "merged.rec")
CORRECTION_KEYS = frozenset({"name", "merged", "reason"})
VIDEO_STAMP_FORMAT = "%m%d%Y%H%M%S"
VIDEOS_DIRNAME = "Videos"
VIDEO_KINDS = ("video", "calibration")
STREAMS_SUFFIX = "behavior+ecephys"
ELECTRICAL_SERIES_KEY = "spikegadgets_recording"
HEADER_END_TAG = b"</Configuration>"
HEADER_READ_LIMIT = 64 * 1024 * 1024
SYNC_BYTE = 0x55
TIMESTAMP_BYTES = 4
PACKET_BLOCK = 1 << 20
EDGE_STEPS = {"rising": 1, "falling": -1}
COUNT_MISMATCH_POLICIES = ("trim_end", "trim_start", "provisional")
CALIBRATION_SESSION_SUFFIX = "calibration"
CALIBRATION_STREAMS_SUFFIX = "image"


class MissingInputError(FileNotFoundError):
    """A recording whose inputs aren't all uploaded yet, as opposed to one that failed to convert."""


@dataclasses.dataclass(frozen=True)
class Headstage:
    """One animal's headstage as the ``.rec`` basename lists it."""

    subject: str
    headstage: str
    position: int

    @property
    def tag(self):
        """``0236HS3``, as folder and file names label this animal's headstage."""
        tag = f"{self.subject}HS{self.headstage}"
        return tag


@dataclasses.dataclass(frozen=True)
class RecordingIdentity:
    """A recording's animals and session, read from ``name``.

    ``name`` is the uploaded recording name unless a correction replaces it. A
    correction can also give an animal's merged file in ``merged_files``,
    keyed by headstage tag, and says why in ``correction_reason``.
    """

    rec_path: Path
    headstages: tuple[Headstage, Headstage]
    session_label: str
    name_start: datetime.datetime
    name: str
    merged_files: dict[str, Path] = dataclasses.field(default_factory=dict)
    correction_reason: str | None = None

    @property
    def pair(self):
        pair = "-".join(headstage.subject for headstage in self.headstages)
        return pair

    @property
    def host_subject(self):
        """The animal whose directory holds the shared video files."""
        host = min(headstage.subject for headstage in self.headstages)
        return host


def load_cfg(path, /):
    with open(path) as handle:
        cfg = yaml.safe_load(handle)
    return cfg


def resolve_rec_file(rec, /):
    """The Trodes file for *rec*, given either the ``.rec`` directory or the file itself."""
    rec = Path(rec)
    rec_path = rec / rec.name if rec.is_dir() else rec
    return rec_path


def merged_rec_path(*, identity, headstage):
    """The Trodes file holding *headstage*'s ephys, merged from its datalogger.

    A correction's file is taken while it exists. Otherwise the file is looked for in the headstage's folder, then
    loose in the recording folder, named after the recording as uploaded or as corrected. The expected spelling is
    returned when none exists, so a missing file is reported by its expected name.
    """
    tag = headstage.tag
    rec_dir = identity.rec_path.parent
    stems = dict.fromkeys([identity.rec_path.stem, identity.name])
    named = [
        folder / f"{stem}_{tag}{suffix}"
        for folder in (rec_dir / tag, rec_dir)
        for stem in stems
        for suffix in MERGED_SUFFIXES
    ]
    corrected = [identity.merged_files[tag]] if tag in identity.merged_files else []
    path = next((candidate for candidate in [*corrected, *named] if candidate.is_file()), named[0])
    return path


def derive_session_label(rec_stem, /):
    """``20260401T130419`` from ``0236HS3_0237HS4_20260401_130419``: alphanumeric, unique, sortable."""
    match = REC_NAME_PATTERN.match(rec_stem)
    if match is None:
        raise ValueError(f"not a recognized recording name: {rec_stem!r}")
    label = f"{match['date']}T{match['time']}"
    return label


def derive_subject_labels(rec_stem, /):
    """Both headstages from the ``.rec`` basename, in the order it lists them."""
    match = REC_NAME_PATTERN.match(rec_stem)
    if match is None:
        raise ValueError(f"not a recognized recording name: {rec_stem!r}")
    headstages = (
        Headstage(subject=match["subject_a"], headstage=match["headstage_a"], position=0),
        Headstage(subject=match["subject_b"], headstage=match["headstage_b"], position=1),
    )
    return headstages


def recording_corrections(cfg, /):
    """The config's per-recording corrections, keyed by the recording name as uploaded, each checked."""
    corrections = cfg.get("corrections") or {}
    for uploaded, correction in corrections.items():
        unknown = sorted(set(correction) - CORRECTION_KEYS)
        if unknown:
            raise ValueError(f"correction for {uploaded} has unknown keys {unknown}")
        if not correction.get("reason"):
            raise ValueError(f"correction for {uploaded} gives no reason")
        name = correction.get("name", uploaded)
        if REC_NAME_PATTERN.match(name) is None:
            raise ValueError(f"correction for {uploaded} names unrecognized recording {name!r}")
        tags = {headstage.tag for headstage in derive_subject_labels(name)}
        strays = sorted(set(correction.get("merged") or {}) - tags)
        if strays:
            raise ValueError(f"correction for {uploaded} gives merged files for {strays}, not headstages of {name}")
    return corrections


def parse_rec_identity(rec, /, *, corrections=None):
    """The animals, headstages and session of a recording, from its name or its entry in *corrections*."""
    rec_path = resolve_rec_file(rec)
    correction = (corrections or {}).get(rec_path.stem) or {}
    name = correction.get("name", rec_path.stem)
    match = REC_NAME_PATTERN.match(name)
    if match is None:
        raise ValueError(f"not a recognized recording name: {rec_path.name!r}")
    headstages = derive_subject_labels(name)
    container = rec_path.parent.parent
    date_dir = container.parent if SESSION_DIRNAME_PATTERN.match(container.name) else container
    pair_dirname = date_dir.parent.name
    expected_pair = "-".join(headstage.subject for headstage in headstages)
    if PAIR_DIRNAME_PATTERN.match(pair_dirname) and pair_dirname != expected_pair:
        raise ValueError(f"recording {rec_path.name} names pair {expected_pair} but sits under {pair_dirname}/")
    name_start = datetime.datetime.strptime(match["date"] + match["time"], "%Y%m%d%H%M%S")
    merged_files = {tag: rec_path.parent / relative for tag, relative in (correction.get("merged") or {}).items()}
    identity = RecordingIdentity(
        rec_path=rec_path,
        headstages=headstages,
        session_label=derive_session_label(name),
        name_start=name_start,
        name=name,
        merged_files=merged_files,
        correction_reason=correction.get("reason"),
    )
    return identity


@dataclasses.dataclass(frozen=True)
class TrodesFile:
    """A Trodes ``.rec`` file's packet layout and clock, as its XML header describes them.

    A packet is one sync byte, then each ``<Device>`` of ``<HardwareConfiguration>`` in the order the header lists
    them (``numBytes`` each), then the uint32 Trodes timestamp, then two bytes per ephys channel.
    """

    path: Path
    header_size: int
    packet_size: int
    timestamp_byte: int
    digital_channels: dict[str, tuple[int, int]]
    sampling_rate: float
    timestamp_at_creation: int | None
    system_time_at_creation: datetime.datetime | None

    def packets(self):
        """Every whole packet, memory-mapped, one row each."""
        raw = numpy.memmap(self.path, mode="r", dtype=numpy.uint8, offset=self.header_size)
        count = raw.size // self.packet_size
        packets = raw[: count * self.packet_size].reshape(count, self.packet_size)
        return packets


@dataclasses.dataclass(frozen=True)
class TrodesClock:
    """Trodes timestamps as seconds from the session start, which is the header's ``timestampAtCreation``."""

    timestamp_at_creation: int
    sampling_rate: float

    def seconds(self, timestamps, /):
        seconds = (numpy.asarray(timestamps, dtype=numpy.int64) - self.timestamp_at_creation) / self.sampling_rate
        return seconds


@dataclasses.dataclass(frozen=True)
class SampleTimes:
    """When each sample of a merged file was recorded, on the session clock.

    ``timestamps`` is ``None`` when the Trodes timestamps run without a gap or repeat, and ``starting_time`` with
    the header rate then places every sample.
    """

    starting_time: float
    sample_count: int
    gap_count: int
    missing_samples: int
    repeated_samples: int
    timestamps: numpy.ndarray | None

    def describe(self):
        text = (
            f"Sample times are Trodes timestamps in seconds from timestampAtCreation, the session start. "
            f"The first sample is at {self.starting_time:.6f} s."
        )
        if self.timestamps is None:
            text += " The timestamps run without gaps, so the series is stored with a starting time and rate."
        else:
            text += (
                f" The timestamps skip {self.missing_samples} sample(s) in {self.gap_count} gap(s) and repeat "
                f"{self.repeated_samples} time(s), so each sample's own timestamp is stored. Gaps are left unfilled "
                "and a repeated timestamp is kept as recorded."
            )
        return text


@dataclasses.dataclass(frozen=True)
class VideoTiming:
    """How one video's frames were placed on the session clock."""

    method: str
    frame_count: int
    pulse_count: int | None = None
    trimmed: int = 0
    timestamps: numpy.ndarray | None = None
    starting_time: float | None = None
    reason: str = ""

    @property
    def synchronized(self):
        synchronized = self.timestamps is not None
        return synchronized

    def describe(self):
        if self.synchronized:
            text = (
                f"Frame k is timed by trigger pulse k ({self.method}): {self.pulse_count} pulses, "
                f"{self.frame_count} frames, {self.trimmed} pulse(s) trimmed."
            )
        else:
            text = (
                f"Not synchronized to the neural clock: {self.reason}. The series starts at a provisional "
                f"{self.starting_time} s and runs at the file's header frame rate ({self.frame_count} frames"
                + (f", {self.pulse_count} pulses)." if self.pulse_count is not None else ").")
            )
        return text

    def log_line(self):
        pulses = "none" if self.pulse_count is None else self.pulse_count
        line = f"pulses {pulses}, frames {self.frame_count}, trimmed {self.trimmed}, method {self.method}"
        return line


def _read_header(path, /):
    """The XML header of a Trodes file and the byte offset where its packets begin.

    The packets start after the line that closes ``</Configuration>``, as neo's SpikeGadgets reader counts it.
    """
    with open(path, "rb") as handle:
        header = handle.read(HEADER_READ_LIMIT)
    end = header.find(HEADER_END_TAG)
    if end < 0:
        raise ValueError(f"{path}: no {HEADER_END_TAG.decode()} in the first {HEADER_READ_LIMIT} bytes")
    tag_end = end + len(HEADER_END_TAG)
    line_end = header.find(b"\n", tag_end)
    header_size = line_end + 1 if line_end >= 0 else tag_end
    root = ElementTree.fromstring(header[:tag_end].decode("utf8", errors="replace"))
    return root, header_size


def read_trodes_file(path, /):
    """The packet layout, digital channels and clock attributes from *path*'s header."""
    root, header_size = _read_header(path)
    hardware = root.find("HardwareConfiguration")
    if hardware is None:
        raise ValueError(f"{path}: header has no HardwareConfiguration")
    offset = 1
    digital_channels = {}
    for device in hardware:
        if "numBytes" not in device.attrib:
            continue
        for channel in device:
            if channel.attrib.get("dataType") == "digital":
                byte = offset + int(channel.attrib["startByte"])
                digital_channels[channel.attrib["id"]] = (byte, int(channel.attrib["bit"]))
        offset += int(device.attrib["numBytes"])
    timestamp_byte = offset
    channel_count = int(hardware.attrib.get("numChannels", 0))
    spike_configuration = root.find("SpikeConfiguration")
    if spike_configuration is not None:
        channel_count = min(channel_count, sum(len(ntrode) for ntrode in spike_configuration))
    global_configuration = root.find("GlobalConfiguration")
    attributes = global_configuration.attrib if global_configuration is not None else {}
    system_time = None
    if attributes.get("systemTimeAtCreation", "").strip():
        milliseconds = int(attributes["systemTimeAtCreation"])
        system_time = datetime.datetime.fromtimestamp(milliseconds / 1000.0, tz=datetime.timezone.utc)
    timestamp_at_creation = int(attributes["timestampAtCreation"]) if "timestampAtCreation" in attributes else None
    trodes = TrodesFile(
        path=Path(path),
        header_size=header_size,
        packet_size=timestamp_byte + TIMESTAMP_BYTES + 2 * channel_count,
        timestamp_byte=timestamp_byte,
        digital_channels=digital_channels,
        sampling_rate=float(hardware.attrib["samplingRate"]),
        timestamp_at_creation=timestamp_at_creation,
        system_time_at_creation=system_time,
    )
    return trodes


def _packet_blocks(trodes, /):
    """The file's packets in blocks, each checked for its sync byte so a misread layout fails loudly."""
    packets = trodes.packets()
    for start in range(0, packets.shape[0], PACKET_BLOCK):
        block = packets[start : start + PACKET_BLOCK]
        unsynced = numpy.flatnonzero(block[:, 0] != SYNC_BYTE)
        if unsynced.size:
            raise ValueError(
                f"{trodes.path}: packet {start + int(unsynced[0])} does not start with the sync byte, "
                "so the header's layout does not fit the data"
            )
        yield block


def _block_timestamps(*, trodes, block):
    columns = numpy.ascontiguousarray(block[:, trodes.timestamp_byte : trodes.timestamp_byte + TIMESTAMP_BYTES])
    timestamps = columns.view("<u4").ravel().astype(numpy.int64)
    return timestamps


def digital_edge_timestamps(*, trodes, channel, edge="rising"):
    """The Trodes timestamps at which digital input *channel* goes high (``rising``) or low (``falling``)."""
    if channel not in trodes.digital_channels:
        raise ValueError(f"{trodes.path}: no digital channel {channel!r} in {sorted(trodes.digital_channels)}")
    if edge not in EDGE_STEPS:
        raise ValueError(f"edge must be one of {sorted(EDGE_STEPS)}, not {edge!r}")
    byte, bit = trodes.digital_channels[channel]
    found = []
    previous = None
    for block in _packet_blocks(trodes):
        levels = ((block[:, byte] >> bit) & 1).astype(numpy.int8)
        joined = levels if previous is None else numpy.concatenate([[previous], levels])
        steps = numpy.flatnonzero(numpy.diff(joined) == EDGE_STEPS[edge]) + 1
        if previous is not None:
            steps -= 1
        found.append(_block_timestamps(trodes=trodes, block=block)[steps])
        previous = levels[-1]
    edges = numpy.concatenate(found) if found else numpy.zeros(0, dtype=numpy.int64)
    return edges


def read_sample_times(*, trodes, clock):
    """Each packet's time on *clock*, kept as a vector only when the timestamps skip or repeat.

    The vector is filled block by block from the memory map. A timestamp that steps backwards is not something
    the merge is known to produce, so it fails the recording rather than writing times out of order.
    """
    gap_count = missing = repeated = backwards = 0
    first = previous = None
    count = 0
    for block in _packet_blocks(trodes):
        timestamps = _block_timestamps(trodes=trodes, block=block)
        if first is None:
            first = int(timestamps[0])
        joined = timestamps if previous is None else numpy.concatenate([[previous], timestamps])
        steps = numpy.diff(joined)
        gaps = steps[steps > 1]
        gap_count += gaps.size
        missing += int((gaps - 1).sum())
        repeated += int((steps == 0).sum())
        backwards += int((steps < 0).sum())
        previous = int(timestamps[-1])
        count += timestamps.size
    if first is None:
        raise ValueError(f"{trodes.path}: holds no packets")
    if backwards:
        raise ValueError(f"{trodes.path}: Trodes timestamps step backwards {backwards} time(s)")
    vector = None
    if gap_count or repeated:
        vector = numpy.empty(count, dtype=numpy.float64)
        position = 0
        for block in _packet_blocks(trodes):
            seconds = clock.seconds(_block_timestamps(trodes=trodes, block=block))
            vector[position : position + seconds.size] = seconds
            position += seconds.size
    sample_times = SampleTimes(
        starting_time=float(clock.seconds(first)),
        sample_count=count,
        gap_count=gap_count,
        missing_samples=missing,
        repeated_samples=repeated,
        timestamps=vector,
    )
    return sample_times


def clock_rec_path(identity, /):
    """The file whose header anchors the session clock: the base station, else the first merged file present."""
    candidates = [identity.rec_path] + [
        merged_rec_path(identity=identity, headstage=headstage) for headstage in identity.headstages
    ]
    path = next((candidate for candidate in candidates if candidate.is_file()), identity.rec_path)
    return path


def session_clock(trodes, /):
    """The header's ``timestampAtCreation`` and rate, or the first packet's timestamp where the header lacks it."""
    origin = trodes.timestamp_at_creation
    if origin is None:
        first_block = next(_packet_blocks(trodes))
        origin = int(_block_timestamps(trodes=trodes, block=first_block[:1])[0])
    clock = TrodesClock(timestamp_at_creation=origin, sampling_rate=trodes.sampling_rate)
    return clock


def session_start_time(*, identity, cfg, trodes=None):
    """The clock file's ``systemTimeAtCreation`` when present, else the basename's timestamp, in the configured zone.

    ``systemTimeAtCreation`` is the wall-clock time of ``timestampAtCreation``, so time 0 of every series is it.
    """
    zone = zoneinfo.ZoneInfo(cfg["session"]["timezone"])
    trodes = trodes or read_trodes_file(clock_rec_path(identity))
    if trodes.system_time_at_creation is not None:
        start_time = trodes.system_time_at_creation.astimezone(zone)
    else:
        start_time = identity.name_start.replace(tzinfo=zone)
    return start_time


def read_frame_pulses(*, identity, sync_cfg, clock):
    """The camera trigger's edges in seconds on *clock*, and the file they came from.

    The configured ``source`` is read first and ``fallback`` after it, when the first is missing, unreadable or
    holds no edges. Returns ``(None, None)`` when no file has any.
    """
    sources = {
        "base_station": [identity.rec_path],
        "merged": [merged_rec_path(identity=identity, headstage=headstage) for headstage in identity.headstages],
    }
    order = [sync_cfg["source"], *([sync_cfg["fallback"]] if sync_cfg.get("fallback") else [])]
    for source in order:
        for path in sources[source]:
            if not path.is_file():
                continue
            try:
                edges = digital_edge_timestamps(
                    trodes=read_trodes_file(path), channel=sync_cfg["channel"], edge=sync_cfg["edge"]
                )
            except ValueError as error:
                print(f"Cannot read frame pulses from {path.name}: {error}", flush=True)
                continue
            if edges.size:
                pulses = clock.seconds(edges)
                return pulses, path
            print(f"{path.name}: no {sync_cfg['edge']} edges on {sync_cfg['channel']}", flush=True)
    return None, None


def align_frames(*, pulse_times, frame_count, on_count_mismatch, provisional_starting_time):
    """Frame k's time is trigger pulse k's.

    Extra pulses are dropped from the end (``trim_end``) or the start (``trim_start``), or the video falls back to
    provisional timing (``provisional``). Fewer pulses than frames, no pulses, or an unknown frame count always
    fall back, since some frame would have no pulse to take its time from.
    """
    if on_count_mismatch not in COUNT_MISMATCH_POLICIES:
        raise ValueError(f"on_count_mismatch must be one of {COUNT_MISMATCH_POLICIES}, not {on_count_mismatch!r}")
    provisional = functools.partial(
        VideoTiming, method="provisional", frame_count=frame_count, starting_time=float(provisional_starting_time)
    )
    if pulse_times is None or len(pulse_times) == 0:
        timing = provisional(reason="no trigger pulses were recorded")
        return timing
    pulse_count = len(pulse_times)
    if frame_count <= 0:
        timing = provisional(pulse_count=pulse_count, reason="the video header gives no frame count")
        return timing
    extra = pulse_count - frame_count
    if extra < 0:
        timing = provisional(pulse_count=pulse_count, reason=f"{-extra} more frames than trigger pulses")
        return timing
    if extra > 0 and on_count_mismatch == "provisional":
        timing = provisional(pulse_count=pulse_count, reason=f"{extra} more trigger pulses than frames")
        return timing
    if extra == 0:
        method, timestamps = "pulses", pulse_times
    elif on_count_mismatch == "trim_end":
        method, timestamps = "pulses_trim_end", pulse_times[:frame_count]
    else:
        method, timestamps = "pulses_trim_start", pulse_times[extra:]
    timing = VideoTiming(
        method=method,
        frame_count=frame_count,
        pulse_count=pulse_count,
        trimmed=extra,
        timestamps=numpy.asarray(timestamps, dtype=numpy.float64),
    )
    return timing


def video_frame_count(path, /):
    """The frame count from the video header, read the way NeuroConv's ``ExternalVideoInterface`` reads it."""
    with neuroconv.datainterfaces.behavior.video.video_utils.VideoCaptureContext(file_path=str(path)) as video:
        frame_count = int(video.get_video_frame_count())
    return frame_count


def video_timings(*, placed_videos, pulse_times, sync_cfg):
    """Each placed video's timing, keyed like *placed_videos*.

    Behavior videos follow the trigger pulses. Calibration videos were filmed before Trodes started and always
    keep the provisional timing.
    """
    timings = {}
    for (camera, kind), destination in sorted(placed_videos.items()):
        frame_count = video_frame_count(destination)
        if kind == "calibration":
            timing = VideoTiming(
                method="provisional",
                frame_count=frame_count,
                starting_time=float(sync_cfg["provisional_starting_time"]),
                reason="calibration videos were filmed before Trodes started, so no trigger pulses were recorded",
            )
        else:
            timing = align_frames(
                pulse_times=pulse_times,
                frame_count=frame_count,
                on_count_mismatch=sync_cfg["on_count_mismatch"],
                provisional_starting_time=sync_cfg["provisional_starting_time"],
            )
            if timing.trimmed:
                print(
                    f"WARNING: cam{camera} has {timing.trimmed} more trigger pulse(s) than frames, "
                    f"dropped by {timing.method}",
                    flush=True,
                )
            if not timing.synchronized:
                print(f"WARNING: cam{camera} {kind} left unsynchronized: {timing.reason}", flush=True)
        print(f"cam{camera} {kind}: {timing.log_line()}", flush=True)
        timings[(camera, kind)] = timing
    return timings


def match_videos(identity, /):
    """Per camera, the behavior and calibration videos nearest the recording's timestamp.

    Returns ``(matched, unmatched)``: ``matched`` maps a camera number to a
    ``{kind: path}`` dict, ``unmatched`` lists files in ``Videos/`` whose
    names the pattern does not recognize. A missing ``Videos/`` directory
    yields nothing matched.
    """
    videos_dir = identity.rec_path.parent.parent / VIDEOS_DIRNAME
    matched: dict[int, dict[str, Path]] = {}
    unmatched: list[Path] = []
    if not videos_dir.is_dir():
        return matched, unmatched
    candidates: dict[tuple[int, str], list[tuple[float, Path]]] = {}
    for path in sorted(videos_dir.iterdir()):
        match = VIDEO_NAME_PATTERN.match(path.name)
        if match is None:
            unmatched.append(path)
            continue
        kind = "calibration" if match["calibration"] else "video"
        stamp = datetime.datetime.strptime(match["stamp"], VIDEO_STAMP_FORMAT)
        distance = abs((stamp - identity.name_start).total_seconds())
        candidates.setdefault((int(match["camera"]), kind), []).append((distance, path))
    for (camera, kind), options in candidates.items():
        _, nearest = min(options)
        matched.setdefault(camera, {})[kind] = nearest
    return matched, unmatched


def load_session_log(path, /):
    with open(path, newline="") as handle:
        rows = list(csv.DictReader(handle))
    return rows


def _minutes(clock, /):
    hours, minutes = clock.split(":")
    total = int(hours) * 60 + int(minutes)
    return total


def find_session_row(rows, /, *, pair, start):
    """The session-log row for *pair* on *start*'s date, nearest by start time when the day has several."""
    date = start.date().isoformat()
    candidates = [row for row in rows if row["pair"] == pair and row["date"] == date]
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    rec_minutes = start.hour * 60 + start.minute
    timed = [row for row in candidates if row.get("start")]
    if not timed:
        return candidates[0]
    nearest = min(timed, key=lambda row: abs(_minutes(row["start"]) - rec_minutes))
    return nearest


def session_notes(*, identity, session_row, cfg):
    """The NWB ``notes``: the pair, the session log's usable-data text and notes, and any naming correction."""
    notes = cfg["session"]["notes_template"].format(
        pair=identity.pair,
        usable_data=(session_row or {}).get("usable_data") or "not logged",
        notes=(session_row or {}).get("notes") or "none",
    )
    if identity.correction_reason:
        notes += f" Source names corrected for {identity.rec_path.parent.name}: {identity.correction_reason}"
    return notes


def select_channel_map(*, belly_up, cfg):
    key = "belly_up" if belly_up else "belly_down"
    channel_map = cfg["ecephys"]["channel_maps"][key]
    return channel_map


def headstage_channel_ids(*, channel_ids, position, channels_per_headstage):
    """This headstage's hardware channel ids within a merged file.

    A file holding exactly one headstage's channels is all this headstage. A
    file holding more is split assuming headstages occupy consecutive blocks
    in basename order (PROVISIONAL, Q8).
    """
    if len(channel_ids) == channels_per_headstage:
        return list(channel_ids)
    low = position * channels_per_headstage
    high = low + channels_per_headstage
    selected = [channel_id for channel_id in channel_ids if low <= int(channel_id) < high]
    return selected


def output_paths(*, output_dir, identity):
    """Each animal's NWB path for this recording, keyed by subject label."""
    paths = {}
    for headstage in identity.headstages:
        subject = headstage.subject
        filename = f"sub-{subject}_ses-{identity.session_label}_{STREAMS_SUFFIX}.nwb"
        paths[subject] = Path(output_dir) / f"sub-{subject}" / filename
    return paths


def calibration_session_label(identity, /):
    """``20260401T130419calibration``: the recording's label with a suffix, alphanumeric as DANDI wants."""
    label = f"{identity.session_label}{CALIBRATION_SESSION_SUFFIX}"
    return label


def calibration_output_path(*, output_dir, identity):
    """The calibration videos' NWB, a session of its own under the subject that holds the shared videos."""
    host = identity.host_subject
    filename = f"sub-{host}_ses-{calibration_session_label(identity)}_{CALIBRATION_STREAMS_SUFFIX}.nwb"
    path = Path(output_dir) / f"sub-{host}" / filename
    return path


def video_destination(*, output_dir, identity, camera, kind):
    host = identity.host_subject
    filename = f"sub-{host}_ses-{identity.session_label}_cam{camera}_{kind}.avi"
    destination = Path(output_dir) / f"sub-{host}" / filename
    return destination


def link_or_copy(*, source, destination):
    """Hard-link *source* to *destination* when the filesystem allows it, copy otherwise."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        destination.unlink()
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


def place_videos(*, matched, output_dir, identity, overwrite):
    """Put the session's videos into the host subject's directory; returns ``{(camera, kind): destination}``."""
    placed = {}
    for camera, videos in sorted(matched.items()):
        for kind in VIDEO_KINDS:
            source = videos.get(kind)
            if source is None:
                continue
            destination = video_destination(output_dir=output_dir, identity=identity, camera=camera, kind=kind)
            if destination.exists() and not overwrite:
                print(f"Video exists, keeping: {destination}", flush=True)
            else:
                link_or_copy(source=source, destination=destination)
            placed[(camera, kind)] = destination
    return placed


def _subject_metadata(*, subject, cfg):
    subjects = cfg["subjects"]
    metadata = dict(subjects["defaults"])
    metadata.update(subjects.get(subject, {}))
    metadata["subject_id"] = subject
    metadata.setdefault("description", f"Ferret {subject}")
    return metadata


def _video_series_name(*, camera, kind):
    prefix = "BehaviorVideo" if kind == "video" else "CalibrationVideo"
    name = f"{prefix}Cam{camera}"
    return name


def _video_interfaces(*, placed_videos, timings):
    """One ``ExternalVideoInterface`` per placed video, keyed by its metadata key, timed by *timings*."""
    interfaces = {}
    for (camera, kind), destination in sorted(placed_videos.items()):
        metadata_key = f"{kind}_cam{camera}"
        interface = ExternalVideoInterface(
            file_paths=[Path(destination).resolve()],
            metadata_key=metadata_key,
            video_name=_video_series_name(camera=camera, kind=kind),
        )
        timing = timings[(camera, kind)]
        if timing.synchronized:
            interface.set_aligned_timestamps([timing.timestamps])
        else:
            interface.set_aligned_starting_time(timing.starting_time)
        interfaces[metadata_key] = interface
    return interfaces


def _video_metadata(*, metadata, placed_videos, timings, cfg):
    """Point every video at one shared camera device per camera number and describe each series."""
    camera_cfg = cfg["devices"]["camera"]
    for (camera, kind), destination in sorted(placed_videos.items()):
        metadata_key = f"{kind}_cam{camera}"
        default_device_key = f"{metadata_key}_camera"
        metadata["Devices"].pop(default_device_key, None)
        camera_key = f"camera_cam{camera}"
        metadata["Devices"][camera_key] = {
            "name": camera_cfg["name_template"].format(camera=camera),
            "description": camera_cfg["description"],
            "manufacturer": camera_cfg["manufacturer"],
        }
        if kind == "video":
            description = f"Behavior video from camera {camera} (source file {destination.name})."
        else:
            description = (
                f"ChArUco board calibration video for camera {camera}, filmed before the session "
                f"(source file {destination.name})."
            )
        description += " " + timings[(camera, kind)].describe()
        metadata["Behavior"]["ExternalVideos"][metadata_key].update(
            description=description, device_metadata_key=camera_key
        )


def _relativize_video_paths(*, nwbfile, placed_videos, nwb_path):
    """The video interface stores the absolute path it read; DANDI needs it relative to the NWB file."""
    for (camera, kind), destination in placed_videos.items():
        series = nwbfile.acquisition[_video_series_name(camera=camera, kind=kind)]
        series.fields["external_file"] = [os.path.relpath(destination, nwb_path.parent)]


def _common_nwbfile_metadata(cfg, /):
    session_cfg = cfg["session"]
    common = {
        "lab": session_cfg["lab"],
        "institution": session_cfg["institution"],
        "experimenter": list(session_cfg["experimenter"]),
        "experiment_description": session_cfg["experiment_description"],
        "keywords": list(session_cfg["keywords"]),
        "related_publications": list(session_cfg["related_publications"]),
    }
    return common


def _videos_of_kind(placed_videos, /, *, kind):
    selected = {key: path for key, path in placed_videos.items() if key[1] == kind}
    return selected


def build_nwbfile(
    *, identity, headstage, cfg, placed_videos, timings, clock, start_time, nwb_path, belly_up, session_row
):
    """One animal's NWBFile: its headstage channels plus the shared behavior videos, all on the session clock."""
    partner = identity.headstages[1 - headstage.position]
    ecephys_cfg = cfg["ecephys"]
    channel_map = select_channel_map(belly_up=belly_up, cfg=cfg)
    behavior_videos = _videos_of_kind(placed_videos, kind="video")

    ephys_path = merged_rec_path(identity=identity, headstage=headstage)
    interface = SpikeGadgetsRecordingInterface(file_path=ephys_path)
    recording = interface.recording_extractor
    channel_ids = headstage_channel_ids(
        channel_ids=recording.get_channel_ids(),
        position=headstage.position,
        channels_per_headstage=ecephys_cfg["channels_per_headstage"],
    )
    if not channel_ids:
        raise ValueError(
            f"no channels for headstage HS{headstage.headstage} (position {headstage.position}) in {ephys_path}"
        )
    subset = recording.select_channels(channel_ids)
    local_channels = numpy.array(
        [int(channel_id) % ecephys_cfg["channels_per_headstage"] for channel_id in subset.get_channel_ids()]
    )
    regions = numpy.array([channel_map["odd" if channel % 2 else "even"] for channel in local_channels])
    subset.set_property("group_name", regions)
    subset.set_property("reference_electrode", numpy.isin(local_channels, ecephys_cfg["reference_channels"]))
    subset.set_property("headstage_channel", local_channels)
    interface.recording_extractor = subset

    sample_times = read_sample_times(trodes=read_trodes_file(ephys_path), clock=clock)
    if sample_times.sample_count != subset.get_num_samples():
        raise ValueError(
            f"{ephys_path}: read {sample_times.sample_count} packet timestamps for {subset.get_num_samples()} samples"
        )
    if sample_times.timestamps is None:
        subset.shift_times(sample_times.starting_time)
    else:
        subset.set_times(sample_times.timestamps)
    print(f"{ephys_path.name}: {sample_times.describe()}", flush=True)

    device_key = "headstage"
    device_name = cfg["devices"]["headstage"]["name_template"].format(headstage=headstage.headstage)
    session_cfg = cfg["session"]
    channel_map_name = "Belly-up" if belly_up else "Belly-down"
    notes = session_notes(identity=identity, session_row=session_row, cfg=cfg)

    video_interfaces = _video_interfaces(placed_videos=behavior_videos, timings=timings)
    converter = neuroconv.ConverterPipe(data_interfaces={"ecephys": interface, **video_interfaces})
    metadata = converter.get_metadata()
    metadata["NWBFile"].update(
        {
            "session_description": session_cfg["description_template"].format(
                subject=headstage.subject,
                headstage=headstage.headstage,
                partner=partner.subject,
                partner_headstage=partner.headstage,
                channel_map=channel_map_name,
            ),
            "identifier": f"zhang-ferret-hyperscanning-{identity.session_label}-sub-{headstage.subject}",
            "session_start_time": start_time,
            "session_id": identity.session_label,
            "notes": notes,
            **_common_nwbfile_metadata(cfg),
        }
    )
    metadata["Subject"] = _subject_metadata(subject=headstage.subject, cfg=cfg)
    metadata.setdefault("Devices", {})[device_key] = {
        "name": device_name,
        "description": cfg["devices"]["headstage"]["description"],
        "manufacturer": cfg["devices"]["headstage"]["manufacturer"],
    }
    if behavior_videos:
        _video_metadata(metadata=metadata, placed_videos=behavior_videos, timings=timings, cfg=cfg)
    metadata["Ecephys"]["ElectrodeGroups"] = {
        region: {
            "name": region,
            "description": details["description"],
            "location": details["location"],
            "device_metadata_key": device_key,
        }
        for region, details in ecephys_cfg["regions"].items()
    }
    metadata["Ecephys"]["ElectricalSeries"][ELECTRICAL_SERIES_KEY][
        "description"
    ] = f"{ecephys_cfg['electrical_series_description']}. {sample_times.describe()}"
    metadata["Ecephys"]["Electrodes"] = [
        {"name": "reference_electrode", "description": ecephys_cfg["reference_note"]},
        {"name": "headstage_channel", "description": "Channel index within this animal's headstage (0-31)"},
    ]

    nwbfile = converter.create_nwbfile(metadata=metadata)
    _relativize_video_paths(nwbfile=nwbfile, placed_videos=behavior_videos, nwb_path=nwb_path)
    return nwbfile


def calibration_start_time(*, calibration_videos, cfg, fallback):
    """The earliest calibration video's filename stamp in the configured zone, else *fallback*.

    The stamp is the only record of when the calibration was filmed. It is not on the Trodes clock, which is why
    the behavior videos are not timed by theirs.
    """
    zone = zoneinfo.ZoneInfo(cfg["session"]["timezone"])
    stamps = []
    for source in calibration_videos:
        match = VIDEO_NAME_PATTERN.match(Path(source).name)
        if match is not None:
            stamps.append(datetime.datetime.strptime(match["stamp"], VIDEO_STAMP_FORMAT).replace(tzinfo=zone))
    start_time = min(stamps) if stamps else fallback
    return start_time


def build_calibration_nwbfile(*, identity, cfg, placed_videos, timings, start_time, nwb_path):
    """The host animal's calibration session: the ChArUco videos, unsynchronized, with their camera devices."""
    calibration_videos = _videos_of_kind(placed_videos, kind="calibration")
    host = identity.host_subject
    label = calibration_session_label(identity)
    video_interfaces = _video_interfaces(placed_videos=calibration_videos, timings=timings)
    converter = neuroconv.ConverterPipe(data_interfaces=video_interfaces)
    metadata = converter.get_metadata()
    metadata["NWBFile"].update(
        {
            "session_description": cfg["session"]["calibration_description_template"].format(
                pair=identity.pair, session=identity.session_label
            ),
            "identifier": f"zhang-ferret-hyperscanning-{label}-sub-{host}",
            "session_start_time": start_time,
            "session_id": label,
            **_common_nwbfile_metadata(cfg),
        }
    )
    metadata["Subject"] = _subject_metadata(subject=host, cfg=cfg)
    metadata.setdefault("Devices", {})
    _video_metadata(metadata=metadata, placed_videos=calibration_videos, timings=timings, cfg=cfg)
    nwbfile = converter.create_nwbfile(metadata=metadata)
    _relativize_video_paths(nwbfile=nwbfile, placed_videos=calibration_videos, nwb_path=nwb_path)
    return nwbfile


def _write(nwbfile, /, *, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    configure_and_write_nwbfile(nwbfile, nwbfile_path=path, backend="hdf5")


def convert_session(*, rec, output_dir, cfg, session_log=None, overwrite=False):
    """Convert one recording into its two subject files and its calibration file; returns the written NWB paths."""
    identity = parse_rec_identity(rec, corrections=recording_corrections(cfg))
    if identity.correction_reason:
        print(f"{identity.rec_path.name}: read through its correction. {identity.correction_reason}", flush=True)
    output_dir = Path(output_dir)
    # Checked before the videos are placed, which copies about 170 GB when it cannot hard-link.
    missing_ephys = [
        path
        for path in (merged_rec_path(identity=identity, headstage=headstage) for headstage in identity.headstages)
        if not path.is_file()
    ]
    if missing_ephys:
        raise MissingInputError(f"no merged ephys file at {', '.join(str(path) for path in missing_ephys)}")
    matched, unmatched = match_videos(identity)
    for path in unmatched:
        print(f"Ignoring unrecognized file in {VIDEOS_DIRNAME}/: {path.name}", flush=True)
    expected_cameras = set(cfg["video"]["cameras"])
    for kind in VIDEO_KINDS:
        missing = sorted(camera for camera in expected_cameras if kind not in matched.get(camera, {}))
        if missing:
            print(f"{identity.rec_path.name}: no {kind} file for camera(s) {missing}", flush=True)

    session_row = None
    if session_log:
        session_row = find_session_row(session_log, pair=identity.pair, start=identity.name_start)
        if session_row is None:
            print(
                f"{identity.rec_path.name}: no session-log row for {identity.pair} on {identity.name_start.date()}",
                flush=True,
            )
    belly_up = bool(int(session_row["belly_up"])) if session_row else False

    clock_file = read_trodes_file(clock_rec_path(identity))
    clock = session_clock(clock_file)
    start_time = session_start_time(identity=identity, cfg=cfg, trodes=clock_file)
    sync_cfg = cfg["video"]["sync"]
    pulse_times, pulse_source = read_frame_pulses(identity=identity, sync_cfg=sync_cfg, clock=clock)
    if pulse_source is not None:
        print(f"{identity.rec_path.name}: {len(pulse_times)} frame pulses from {pulse_source.name}", flush=True)

    placed_videos = place_videos(matched=matched, output_dir=output_dir, identity=identity, overwrite=overwrite)
    timings = video_timings(placed_videos=placed_videos, pulse_times=pulse_times, sync_cfg=sync_cfg)
    paths = output_paths(output_dir=output_dir, identity=identity)
    written = []
    for headstage in identity.headstages:
        nwb_path = paths[headstage.subject]
        nwbfile = build_nwbfile(
            identity=identity,
            headstage=headstage,
            cfg=cfg,
            placed_videos=placed_videos,
            timings=timings,
            clock=clock,
            start_time=start_time,
            nwb_path=nwb_path,
            belly_up=belly_up,
            session_row=session_row,
        )
        _write(nwbfile, path=nwb_path)
        written.append(nwb_path)
    calibration_videos = {
        key: matched[key[0]]["calibration"] for key in _videos_of_kind(placed_videos, kind="calibration")
    }
    if calibration_videos:
        nwb_path = calibration_output_path(output_dir=output_dir, identity=identity)
        nwbfile = build_calibration_nwbfile(
            identity=identity,
            cfg=cfg,
            placed_videos=placed_videos,
            timings=timings,
            start_time=calibration_start_time(
                calibration_videos=calibration_videos.values(), cfg=cfg, fallback=start_time
            ),
            nwb_path=nwb_path,
        )
        _write(nwbfile, path=nwb_path)
        written.append(nwb_path)
    return written


def load_session_log_for(cfg, /, *, config_path):
    """The session log named in *cfg*, resolved relative to the config file; ``[]`` when unset."""
    relative = cfg.get("session_log", {}).get("path")
    if not relative:
        return []
    log_path = Path(config_path).parent / relative
    rows = load_session_log(log_path)
    return rows


def parse_args():
    parser = argparse.ArgumentParser(
        description="Convert one ferret hyperscanning .rec recording to per-subject NWB files"
    )
    parser.add_argument("--input", required=True, type=Path, help="The .rec directory (or the .rec file inside it)")
    parser.add_argument("--output", required=True, type=Path, help="Standardized output directory (DANDI layout)")
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(__file__).parent / "config.yaml",
        help="YAML config (default: config.yaml next to this script)",
    )
    parser.add_argument("--overwrite", action="store_true", help="Replace output files that already exist")
    arguments = parser.parse_args()
    return arguments


def main():
    args = parse_args()
    cfg = load_cfg(args.config)
    session_log = load_session_log_for(cfg, config_path=args.config)
    written = convert_session(
        rec=args.input, output_dir=args.output, cfg=cfg, session_log=session_log, overwrite=args.overwrite
    )
    for path in written:
        print(f"Wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
