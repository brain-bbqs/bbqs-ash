#!/usr/bin/env python3
"""Convert a Talmo lab LUC3D collection into a BIDS study dataset.

One invocation converts one dataset of ``config.yaml`` (``mouse-dyad-10m`` or ``slap-2m``), reading
its collection under ``--input`` and writing the study under ``--output``::

    <output>/                       DatasetType "study"
      dataset_description.json
      README
      sourcedata/rawbids/           DatasetType "raw", BEP047 videos with JSON sidecars
      derivatives/pipeline-luc3d/   one NWB file per session holding its pose, plus the calibration files
                                    and the models in their native formats

Videos, calibration files and models are copied byte-for-byte under BIDS names. Nothing is re-encoded.
Each session's 2D pose, 3D pose, reprojections and scores are written into one NWB file with ``ndx-pose``,
every value at the float64 precision of its source file.

A session whose ``scans.tsv`` already exists is skipped unless ``--overwrite`` is given. Dispatch appends
it when this file or the config changes. Sessions convert in parallel, one worker per CPU unless ``--jobs``
caps it. With ``--results`` the sessions left unconverted are written as
``{"pending": {name: reason}, "failed": {name: reason}}``, keyed by session folder name.

Example CLI usage (from the repository root)
--------------------------------------------
python3 labs/talmo/code/convert_luc3d_to_bids.py \\
    --input ember-incoming/000641 --output ember-standardized/000643 \\
    --config labs/talmo/code/config.yaml --dataset mouse-dyad-10m
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import dataclasses
import datetime
import gc
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import threading
import traceback
import uuid
import zoneinfo
from fractions import Fraction
from pathlib import Path
from typing import Any

import h5py
import hdmf.backends.hdf5.h5_utils
import hdmf.common
import hdmf.data_utils
import ndx_pose
import numpy
import pynwb
import pynwb.device
import pynwb.file
import pynwb.image
import sleap_io
import tomllib
import tqdm
import yaml

__version__ = "0.2.0"

RAW_DATASET = "sourcedata/rawbids"
DERIVATIVE_DATASET = "derivatives/pipeline-luc3d"
# The lab's documents describe videos and pose alike, so they sit in the study's own docs/. The one
# document that concerns the pose alone sits at the derivative's root, beside its dataset description.
STUDY_DOCUMENTS_DIRECTORY = "docs"
DERIVATIVE_DOCUMENTS_DIRECTORY = "derivatives/pipeline-luc3d"
DERIVATIVE_DOCUMENTS = {"mouse_skeleton.toml"}
LAB_README = "README.md"
RAW_LINK_NAME = "rawbids"
CODE_URL = "https://github.com/brain-bbqs/bbqs-ash/tree/main/labs/talmo"
OPEN_QUESTIONS_URL = "https://github.com/brain-bbqs/bbqs-ash/blob/main/labs/talmo/OPEN_QUESTIONS.md"

H264_PROFILE_IDC = {
    "Constrained Baseline": "4240",
    "Baseline": "4200",
    "Main": "4d00",
    "Extended": "5800",
    "High": "6400",
    "High 10": "6e00",
    "High 4:2:2": "7a00",
    "High 4:4:4 Predictive": "f400",
}


class SourceDataError(Exception):
    """The source files of a session do not have the expected shape."""


class PendingSession(Exception):
    """A session cannot convert yet because an input it needs is not in the deposit."""


@dataclasses.dataclass
class Context:
    """Everything a session conversion needs besides the session itself."""

    settings: dict[str, Any]
    dataset: dict[str, Any]
    dataset_key: str
    collection_dir: Path
    output_dir: Path
    ffprobe_bin: str
    link: str
    overwrite: bool
    skeleton: dict[str, Any]
    session_sheet: dict[str, dict[str, str]]
    quality_frames: dict[tuple[str, str], int]
    lab_tables: dict[str, dict[str, dict[str, str]]]
    lab_table_paths: list[Path]


@dataclasses.dataclass
class SessionOutcome:
    """What one session produced, for the dataset-level tables and the run report."""

    session_id: str
    status: str
    reason: str = ""
    subject: str = ""
    session_row: dict[str, Any] = dataclasses.field(default_factory=dict)
    participant_row: dict[str, Any] = dataclasses.field(default_factory=dict)
    ignored: list[str] = dataclasses.field(default_factory=list)
    warnings: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class CameraVideo:
    """What the NWB needs of one camera's video."""

    file_name: str
    frame_count: int | None
    frame_rate: float | None
    width: int | None
    height: int | None


@dataclasses.dataclass
class Track2D:
    """One track of one camera's 2D file, as arrays over frames."""

    points: numpy.ndarray
    confidence: numpy.ndarray
    scores: numpy.ndarray
    first_frame: int = 0


# ---------------------------------------------------------------------------
# Identity rules. Each naming decision lives in exactly one function.
# ---------------------------------------------------------------------------


def sanitize_label(text: str, /) -> str:
    """Reduce text to the alphanumeric characters BIDS and DANDI labels allow."""
    label = re.sub(r"[^0-9A-Za-z]", "", text)
    return label


def dyad_session_label(folder_name: str, /) -> str:
    """``20250827_141755`` becomes ``20250827141755``."""
    match = re.fullmatch(r"(\d{8})_(\d{6})", folder_name)
    if match is None:
        raise SourceDataError(f"Session folder {folder_name!r} is not named YYYYMMDD_HHMMSS")
    label = match.group(1) + match.group(2)
    return label


def slap_session_label(folder_name: str, /) -> str:
    """``10072022120554`` (MMDDYYYYHHMMSS) becomes ``20221007120554``."""
    match = re.fullmatch(r"(\d{2})(\d{2})(\d{4})(\d{6})", folder_name)
    if match is None:
        raise SourceDataError(f"Session folder {folder_name!r} is not named MMDDYYYYHHMMSS")
    month, day, year, time = match.groups()
    label = year + month + day + time
    return label


def iso_from_label(label: str, /) -> str:
    """``20250827141804`` becomes ``2025-08-27T14:18:04``. The source carries no timezone."""
    iso = f"{label[0:4]}-{label[4:6]}-{label[6:8]}T{label[8:10]}:{label[10:12]}:{label[12:14]}"
    return iso


def split_track_name(track_name: str, /) -> tuple[str, str]:
    """``181321_0`` is ``<animal ID>_<number of tail marks>`` per the dataset card."""
    match = re.fullmatch(r"(\d+)_(\d+)", track_name)
    if match is None:
        raise SourceDataError(f"Track name {track_name!r} is not <animal ID>_<tail marks>")
    parts = (match.group(1), match.group(2))
    return parts


def dyad_subject_label(animal_ids: list[str], /) -> str:
    """One subject per unique pair of animals, whatever order they were tracked in."""
    label = "x".join(sorted(sanitize_label(animal_id) for animal_id in animal_ids))
    return label


def recording_label(camera: str, /) -> str:
    """The camera folder name, a serial number (MouseDyad-10M) or a position (SLAP-2M)."""
    label = sanitize_label(camera)
    return label


# ---------------------------------------------------------------------------
# Small file helpers
# ---------------------------------------------------------------------------


def write_json(*, path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def write_tsv(*, path: Path, columns: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
        writer.writerow(columns)
        for row in rows:
            writer.writerow(["n/a" if row.get(column) in (None, "") else row[column] for column in columns])


def read_tsv(path: Path, /) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open(newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    return rows


def merge_tsv(*, path: Path, key: str, columns: list[str], rows: list[dict[str, Any]]) -> None:
    """Add or replace rows by key, keeping rows written by earlier runs."""
    merged = {row[key]: row for row in read_tsv(path)}
    for row in rows:
        merged[row[key]] = row
    ordered = [merged[name] for name in sorted(merged)]
    write_tsv(path=path, columns=columns, rows=ordered)


def place_file(*, source: Path, destination: Path, link: str, overwrite: bool) -> None:
    """Copy or link one file to its output name without changing its bytes."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() or destination.is_symlink():
        if not overwrite and destination.stat().st_size == source.stat().st_size:
            return
        destination.unlink()
    if link == "hardlink":
        os.link(source, destination)
    elif link == "symlink":
        destination.symlink_to(source.resolve())
    else:
        shutil.copyfile(source, destination)


def relative_source(*, path: Path, ctx: Context) -> str:
    relative = path.relative_to(ctx.collection_dir).as_posix()
    return relative


# ---------------------------------------------------------------------------
# Video metadata
# ---------------------------------------------------------------------------


def run_ffprobe(*, path: Path, ffprobe_bin: str) -> dict[str, Any]:
    command = [ffprobe_bin, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    if ffprobe_bin.endswith(".py"):
        command = [sys.executable, *command]
    completed = subprocess.run(command, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise SourceDataError(f"ffprobe failed on {path.name}: {completed.stderr.strip()}")
    probe = json.loads(completed.stdout)
    return probe


def rfc6381_h264(stream: dict[str, Any], /) -> str | None:
    profile = H264_PROFILE_IDC.get(str(stream.get("profile", "")))
    level = stream.get("level")
    if profile is None or not isinstance(level, int) or level <= 0:
        return None
    codec = f"avc1.{profile}{level:02x}"
    return codec


def pixel_bit_depth(pixel_format: str, /) -> int:
    match = re.search(r"p(\d+)(le|be)$", pixel_format)
    depth = int(match.group(1)) if match else 8
    return depth


def build_video_sidecar(*, probe: dict[str, Any], path: Path) -> dict[str, Any]:
    """The BEP047 media fields, in the order the proposal lists them."""
    streams = [stream for stream in probe.get("streams", []) if stream.get("codec_type") == "video"]
    if len(streams) != 1:
        raise SourceDataError(f"{path.name} has {len(streams)} video streams, expected 1")
    stream = streams[0]
    if any(other.get("codec_type") == "audio" for other in probe.get("streams", [])):
        raise SourceDataError(f"{path.name} has an audio stream, which the mapping does not cover")

    duration = stream.get("duration") or probe.get("format", {}).get("duration")
    rate_text = str(stream.get("avg_frame_rate") or "0/1")
    rate = Fraction(rate_text) if not rate_text.endswith("/0") else Fraction(0)
    sidecar: dict[str, Any] = {}
    if duration is not None:
        sidecar["RecordingDuration"] = round(float(duration), 6)
    sidecar["VideoCodec"] = stream.get("codec_name")
    if stream.get("codec_name") == "h264" and rfc6381_h264(stream):
        sidecar["VideoCodecRFC6381"] = rfc6381_h264(stream)
    if rate:
        sidecar["VideoFrameRate"] = round(float(rate), 6)
    if stream.get("nb_frames"):
        sidecar["VideoFrameCount"] = int(stream["nb_frames"])
    sidecar["ImageWidth"] = stream.get("width")
    sidecar["ImageHeight"] = stream.get("height")
    if stream.get("pix_fmt"):
        sidecar["ImagePixelFormat"] = stream["pix_fmt"]
        sidecar["ImageBitDepth"] = pixel_bit_depth(stream["pix_fmt"])
    return sidecar


def camera_calibration_block(*, calibration_path: Path, camera: str, ctx: Context) -> dict[str, Any]:
    """The ``[cam_N]`` table of an anipose calibration whose ``name`` is this camera."""
    calibration = tomllib.loads(calibration_path.read_text())
    blocks = [table for table in calibration.values() if isinstance(table, dict) and table.get("name") == camera]
    if len(blocks) != 1:
        names = sorted(str(table.get("name")) for table in calibration.values() if isinstance(table, dict))
        raise SourceDataError(f"Camera {camera!r} is not in {calibration_path.name}, which lists {names}")
    block = {
        "Description": (
            "This camera's block of the anipose/sleap-anipose calibration, preserved verbatim. "
            "Not part of the BIDS specification."
        ),
        "SourceFile": relative_source(path=calibration_path, ctx=ctx),
        "Parameters": blocks[0],
    }
    return block


# ---------------------------------------------------------------------------
# Pose file contents
# ---------------------------------------------------------------------------


def _plain(value: Any, /) -> Any:
    """Turn an HDF5 value into something JSON can hold."""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if hasattr(value, "tolist"):
        return _plain(value.tolist())
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def load_skeleton(path: Path, /) -> dict[str, Any]:
    if not path.is_file():
        return {}
    skeleton_toml = tomllib.loads(path.read_text())
    skeleton = {"NodeNames": skeleton_toml.get("nodes", []), "Edges": skeleton_toml.get("edges", [])}
    return skeleton


# ---------------------------------------------------------------------------
# Emitting output files
# ---------------------------------------------------------------------------


def session_stem(*, subject: str, session: str) -> str:
    stem = f"sub-{subject}_ses-{session}"
    return stem


def session_directory(*, ctx: Context, dataset: str, subject: str, session: str) -> Path:
    """Videos sit in the ``beh`` datatype folder. The derivative claims no datatype and is flat per session."""
    directory = ctx.output_dir / dataset / f"sub-{subject}" / f"ses-{session}"
    if dataset == RAW_DATASET:
        directory = directory / "beh"
    return directory


def emit_video(
    *,
    ctx: Context,
    source: Path,
    subject: str,
    session: str,
    camera: str,
    extra: dict[str, Any],
    outcome: SessionOutcome,
) -> CameraVideo:
    """Place one camera's video in the raw dataset with its sidecar. Returns what the NWB needs of it.

    The sidecar holds what this video measures or names. What every video shares is in the raw
    dataset's root ``video.json`` (see ``write_dataset_files``)."""
    stem = f"{session_stem(subject=subject, session=session)}_recording-{recording_label(camera)}_video"
    directory = session_directory(ctx=ctx, dataset=RAW_DATASET, subject=subject, session=session)
    probe = run_ffprobe(path=source, ffprobe_bin=ctx.ffprobe_bin)
    sidecar = build_video_sidecar(probe=probe, path=source)
    sidecar.update(extra)
    sidecar["SourceFile"] = relative_source(path=source, ctx=ctx)

    expected_frames = ctx.quality_frames.get((outcome.session_id, camera))
    if expected_frames is not None and sidecar.get("VideoFrameCount") != expected_frames:
        outcome.warnings.append(
            f"{source.name}: {sidecar.get('VideoFrameCount')} frames, the lab's qc_views.csv says {expected_frames}"
        )

    place_file(source=source, destination=directory / f"{stem}.mp4", link=ctx.link, overwrite=ctx.overwrite)
    write_json(path=directory / f"{stem}.json", data=sidecar)
    video = CameraVideo(
        file_name=f"{stem}.mp4",
        frame_count=sidecar.get("VideoFrameCount"),
        frame_rate=sidecar.get("VideoFrameRate"),
        width=sidecar.get("ImageWidth"),
        height=sidecar.get("ImageHeight"),
    )
    return video


def emit_derivative(
    *, ctx: Context, subject: str, session: str, entities: str, suffix: str, sources: list[Path]
) -> None:
    """Place the native files of one derivative under a shared BIDS stem.

    They get no sidecar of their own. One sidecar per kind at the derivative's root describes them all
    (see ``derivative_sidecars``)."""
    stem = f"{session_stem(subject=subject, session=session)}{entities}_{suffix}"
    directory = session_directory(ctx=ctx, dataset=DERIVATIVE_DATASET, subject=subject, session=session)
    names = set()
    for source in sources:
        extension = ".slp" if source.name.endswith(".slp") else source.suffix
        name = f"{stem}{extension}"
        if name in names:
            raise SourceDataError(f"Two source files map to {name}")
        names.add(name)
        place_file(source=source, destination=directory / name, link=ctx.link, overwrite=ctx.overwrite)


def only_match(*, directory: Path, pattern: str, what: str) -> Path:
    matches = sorted(directory.glob(pattern))
    if len(matches) != 1:
        raise SourceDataError(f"{directory.name}: expected one {what} ({pattern}), found {len(matches)}")
    return matches[0]


def optional_match(*, directory: Path, pattern: str) -> Path | None:
    matches = sorted(directory.glob(pattern))
    if len(matches) > 1:
        raise SourceDataError(f"{directory.name}: more than one file matches {pattern}")
    match = matches[0] if matches else None
    return match


def write_scans(*, ctx: Context, subject: str, session: str, videos: list[CameraVideo], acq_time: str) -> None:
    stem = session_stem(subject=subject, session=session)
    directory = ctx.output_dir / RAW_DATASET / f"sub-{subject}" / f"ses-{session}"
    rows = [{"filename": f"beh/{name}", "acq_time": acq_time} for name in sorted(video.file_name for video in videos)]
    # Written last. Its presence marks the session as converted.
    write_tsv(path=directory / f"{stem}_scans.tsv", columns=["filename", "acq_time"], rows=rows)


SCANS_SIDECAR = {
    "filename": {"Description": "Path to the video, relative to the directory of the scans.tsv."},
    "acq_time": {
        "Description": (
            "Start of acquisition, from the timestamp in the source names. Local time of the acquisition "
            "computer. The source carries no timezone."
        )
    },
}


def scans_path(*, ctx: Context, subject: str, session: str) -> Path:
    stem = session_stem(subject=subject, session=session)
    path = ctx.output_dir / RAW_DATASET / f"sub-{subject}" / f"ses-{session}" / f"{stem}_scans.tsv"
    return path


def report_leftovers(*, session_dir: Path, handled: set[Path], outcome: SessionOutcome, ctx: Context) -> None:
    for path in sorted(session_dir.rglob("*")):
        if path.is_file() and path not in handled:
            outcome.ignored.append(relative_source(path=path, ctx=ctx))


# ---------------------------------------------------------------------------
# NWB: one file per session for the pose, written with ndx-pose
# ---------------------------------------------------------------------------
#
# The file replaces the 2D and 3D pose files the derivative used to hold in their native formats. Each
# animal gets one MultiCameraPoseEstimation, holding its 3D series and one PoseEstimation per camera.
# Everything is aligned by frame index: every series starts at 0 and runs at the session's frame rate.

NWB_SUFFIX = "behavior+image"
NWB_NAMESPACE = "https://github.com/brain-bbqs/bbqs-ash/labs/talmo"
SKELETON_NAME = "mouse"
# A series is cut into chunks of this many frames and gzipped, so that a remote reader fetches a window
# of the recording, not the whole series.
CHUNK_FRAMES = 16384
# A shorter series stays one contiguous block. The chunk index HDF5 keeps for a chunked dataset is larger
# than what compression saves on a short one.
COMPRESS_FROM_FRAMES = 1024
# HDF5 allocates metadata in blocks of this size. With the big arrays written last (see ``DeferredArray``),
# blocks of 1 MiB keep every object header and attribute in the first megabytes of the file.
META_BLOCK_BYTES = 1024 * 1024
# h5py serializes every HDF5 call, so sessions gain nothing by writing their NWB files side by side.
# Taking turns keeps one session's pose arrays in memory at a time, given that each turn ends with a
# gc.collect(): pynwb's containers refer to each other in cycles, which reference counting does not free.
NWB_LOCK = threading.Lock()
# Per-camera reprojection files repeat reprojections.h5 to within rounding. A larger difference is reported.
REPROJECTION_TOLERANCE = 1e-6

PIXEL_FRAME = (
    "Pixel coordinates in the frames of this camera's video. x runs right and y runs down. (0, 0) is the "
    "centre of the top-left pixel, as SLEAP stores points."
)
SLEAP_CONFIDENCE = (
    "SLEAP's score of each predicted point, stored as SLEAP wrote it, without rescaling. It can exceed 1. "
    "It is 0 for a node SLEAP did not place in a frame where the track has an instance, and NaN in a frame "
    "where the track has none."
)
ANALYSIS_SCORE_COLUMNS = (
    "Columns: 0 is SLEAP's instance score, 1 is SLEAP's tracking score, and 2 is the track occupancy, which "
    "is 1 in a frame where the track has an instance and 0 where it has none. Both scores are NaN where "
    "the occupancy is 0. These are the instance_scores, tracking_scores and track_occupancy of the "
    "analysis file SLEAP exported."
)


def nwb_path(*, ctx: Context, subject: str, session: str) -> Path:
    directory = session_directory(ctx=ctx, dataset=DERIVATIVE_DATASET, subject=subject, session=session)
    path = directory / f"{session_stem(subject=subject, session=session)}_{NWB_SUFFIX}.nwb"
    return path


def nwb_identifier(*, dataset_key: str, session: str) -> str:
    """A UUID5 of the dataset key and session label, so that a rerun writes the same identifier."""
    identifier = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{NWB_NAMESPACE}/{dataset_key}/ses-{session}"))
    return identifier


def rotation_matrix(rotation_vector: list[float], /) -> numpy.ndarray:
    """The matrix of an axis-angle (Rodrigues) rotation vector, by Rodrigues' formula."""
    vector = numpy.asarray(rotation_vector, dtype=numpy.float64)
    angle = float(numpy.linalg.norm(vector))
    if angle == 0.0:
        return numpy.eye(3)
    x, y, z = vector / angle
    cross = numpy.array([[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]])
    matrix = numpy.eye(3) + numpy.sin(angle) * cross + (1.0 - numpy.cos(angle)) * (cross @ cross)
    return matrix


class DeferredArray(hdmf.data_utils.GenericDataChunkIterator):
    """An array that HDMF writes after the rest of the file, in one piece.

    HDMF creates every group, attribute and short dataset first and fills iterators last. All a remote
    reader needs to list the file then sits at its start, not scattered among the data."""

    def __init__(self, *, array: numpy.ndarray, chunk_shape: tuple[int, ...]) -> None:
        self.array = array
        super().__init__(buffer_shape=array.shape, chunk_shape=chunk_shape)

    def _get_data(self, selection: tuple[slice, ...]) -> numpy.ndarray:
        return self.array[selection]

    def _get_maxshape(self) -> tuple[int, ...]:
        return self.array.shape

    def _get_dtype(self) -> numpy.dtype:
        return self.array.dtype


def stored(array: numpy.ndarray, /) -> Any:
    """Chunk a long array along time and gzip it. A short one is stored as it is (see ``COMPRESS_FROM_FRAMES``)."""
    frames = array.shape[0]
    if frames < COMPRESS_FROM_FRAMES:
        return array
    chunks = (min(frames, CHUNK_FRAMES), *array.shape[1:])
    wrapped = hdmf.backends.hdf5.h5_utils.H5DataIO(
        data=DeferredArray(array=array, chunk_shape=chunks),
        chunks=chunks,
        compression="gzip",
        compression_opts=4,
        shuffle=True,
    )
    return wrapped


def plural(*, count: int, noun: str) -> str:
    text = f"{count} {noun}" if count == 1 else f"{count} {noun}s"
    return text


def count_mice(*, count: int, kind: str = "") -> str:
    """``1 white mouse``, ``3 mice``."""
    text = f"{count} {kind} {'mouse' if count == 1 else 'mice'}".replace("  ", " ")
    return text


def doi_references(references: list[str], /) -> list[str]:
    """``https://doi.org/10.1/x`` becomes ``doi:10.1/x``. Other links are not publications."""
    prefix = "https://doi.org/"
    publications = [f"doi:{link.removeprefix(prefix)}" for link in references if link.startswith(prefix)]
    return publications


def new_nwbfile(
    *,
    ctx: Context,
    session: str,
    acq_time: str,
    session_description: str,
    notes: list[str],
    subject: pynwb.file.Subject,
) -> pynwb.NWBFile:
    dataset, metadata = ctx.dataset, ctx.dataset["nwb"]
    timezone = zoneinfo.ZoneInfo(metadata["timezone"])
    standing_notes = [
        f"PROVISIONAL (Q9): the source carries no timezone. session_start_time is the local time in the "
        f"source names, taken to be {metadata['timezone']}.",
        f"A Q with a number in this file refers to the open questions of the conversion, {OPEN_QUESTIONS_URL}.",
    ]
    nwbfile = pynwb.NWBFile(
        session_description=session_description,
        identifier=nwb_identifier(dataset_key=ctx.dataset_key, session=session),
        session_start_time=datetime.datetime.fromisoformat(acq_time).replace(tzinfo=timezone),
        session_id=session,
        experimenter=metadata["experimenter"],
        institution=metadata["institution"],
        lab=metadata["lab"],
        keywords=metadata["keywords"],
        experiment_description=f"{dataset['name']}. {dataset['description']}",
        related_publications=doi_references(ctx.settings["references"]),
        notes=" ".join([*notes, *standing_notes]),
        source_script=f"convert_luc3d_to_bids.py {__version__}, {CODE_URL}",
        source_script_file_name="convert_luc3d_to_bids.py",
        subject=subject,
    )
    return nwbfile


def skeleton_nodes(ctx: Context, /) -> list[str]:
    nodes = ctx.skeleton.get("NodeNames")
    if not nodes:
        raise SourceDataError("mouse_skeleton.toml is missing or names no nodes, and the NWB series are named by node")
    return nodes


def add_skeleton(*, behavior: pynwb.ProcessingModule, ctx: Context) -> ndx_pose.Skeleton:
    nodes = skeleton_nodes(ctx)
    edges = [[nodes.index(start), nodes.index(end)] for start, end in ctx.skeleton.get("Edges", [])]
    skeleton = ndx_pose.Skeleton(
        name=SKELETON_NAME, nodes=nodes, edges=numpy.array(edges, dtype="uint8").reshape(-1, 2)
    )
    behavior.add(ndx_pose.Skeletons(skeletons=[skeleton]))
    return skeleton


def add_camera(
    *,
    nwbfile: pynwb.NWBFile,
    ctx: Context,
    subject: str,
    session: str,
    label: str,
    video: CameraVideo,
    parameters: dict[str, Any],
    rate: float,
    model: pynwb.device.DeviceModel,
    serial_number: str | None,
    camera_count: int,
) -> tuple[ndx_pose.CalibratedCamera, pynwb.image.ImageSeries]:
    """One camera as a calibrated device, and its video as an external series linked by relative path."""
    missing = [key for key in ("matrix", "distortions", "rotation", "translation") if key not in parameters]
    if missing:
        raise SourceDataError(f"The calibration of camera {label} lacks {missing}")
    if video.frame_count is None:
        raise SourceDataError(f"{video.file_name} has no frame count, which an external NWB video series needs")
    what = f"Camera {label}" if serial_number is None else f"Camera with serial number {label}"
    among = "the only camera" if camera_count == 1 else f"one of the {camera_count} synchronized cameras"
    camera = ndx_pose.CalibratedCamera(
        name=f"camera_{label}",
        description=(
            f"{what}, {among} of the session. Its intrinsic matrix, distortion coefficients, rotation and "
            f"translation are its block of the session's anipose calibration, kept whole beside this file as "
            f"{session_stem(subject=subject, session=session)}_calibration.toml. The distortion coefficients "
            f"are in OpenCV's order (k1, k2, p1, p2, k3). The rotation matrix is the calibration's Rodrigues "
            f"vector as a matrix. Rotation and translation map world coordinates to this camera's frame. "
            f"{ctx.dataset['nwb']['pose_3d']['calibration_note']}"
        ),
        intrinsic_matrix=numpy.asarray(parameters["matrix"], dtype=numpy.float64),
        distortion_coefficients=numpy.asarray(parameters["distortions"], dtype=numpy.float64),
        rotation_matrix=rotation_matrix(parameters["rotation"]),
        translation_vector=numpy.asarray(parameters["translation"], dtype=numpy.float64),
        model=model,
        **({} if serial_number is None else {"serial_number": serial_number}),
    )
    nwbfile.add_device(camera)

    video_path = session_directory(ctx=ctx, dataset=RAW_DATASET, subject=subject, session=session) / video.file_name
    start = nwb_path(ctx=ctx, subject=subject, session=session).parent
    series = pynwb.image.ImageSeries(
        name=f"video_{label}",
        description=(
            f"Video of camera {label}, {video.width}x{video.height} pixels and {video.frame_count} frames. It "
            f"is not stored here. external_file is the path, relative to this file, of the session's video "
            f"in the raw BIDS dataset of this study ({RAW_DATASET}/). Frame k is at k divided by the "
            f"session's frame rate, the clock of every series in this file. The video's own properties are "
            f"in its JSON sidecar."
        ),
        external_file=[Path(os.path.relpath(video_path, start=start)).as_posix()],
        format="external",
        starting_frame=[0],
        num_samples=video.frame_count,
        **({} if None in (video.width, video.height) else {"dimension": [video.width, video.height]}),
        starting_time=0.0,
        rate=rate,
        device=camera,
    )
    nwbfile.add_acquisition(series)
    return camera, series


def add_cameras(
    *,
    nwbfile: pynwb.NWBFile,
    ctx: Context,
    subject: str,
    session: str,
    videos: dict[str, CameraVideo],
    calibrations: dict[str, dict[str, Any]],
    rate: float,
    serial_numbers: bool,
) -> dict[str, tuple[ndx_pose.CalibratedCamera, pynwb.image.ImageSeries]]:
    camera_settings = ctx.settings["camera"]
    model = pynwb.device.DeviceModel(
        name=camera_settings["ManufacturersModelName"],
        manufacturer=camera_settings["Manufacturer"],
        description="The camera model the preprint names for both collections, without a model number.",
    )
    nwbfile.add_device_model(model)
    cameras = {
        camera: add_camera(
            nwbfile=nwbfile,
            ctx=ctx,
            subject=subject,
            session=session,
            label=recording_label(camera),
            video=videos[camera],
            parameters=calibrations[camera],
            rate=rate,
            model=model,
            serial_number=camera if serial_numbers else None,
            camera_count=len(videos),
        )
        for camera in videos
    }
    return cameras


def node_series(
    *,
    nodes: list[str],
    points: numpy.ndarray,
    unit: str,
    reference_frame: str,
    rate: float,
    description: str,
    confidence: numpy.ndarray | None = None,
    confidence_definition: str | None = None,
    first_frame: int = 0,
) -> list[ndx_pose.PoseEstimationSeries]:
    """One series per skeleton node, from points shaped (frames, nodes, dimensions)."""
    if points.shape[1] != len(nodes):
        raise SourceDataError(f"A pose array holds {points.shape[1]} nodes, the skeleton names {len(nodes)}")
    series = []
    for index, node in enumerate(nodes):
        scores = {}
        if confidence is not None:
            scores = {"confidence": stored(confidence[:, index]), "confidence_definition": confidence_definition}
        series.append(
            ndx_pose.PoseEstimationSeries(
                name=node,
                description=description.format(node=node),
                data=stored(points[:, index, :]),
                unit=unit,
                reference_frame=reference_frame,
                starting_time=first_frame / rate,
                rate=rate,
                **scores,
            )
        )
    return series


def score_series(
    *, name: str, scores: numpy.ndarray, rate: float, description: str, first_frame: int = 0
) -> pynwb.TimeSeries:
    series = pynwb.TimeSeries(
        name=name,
        description=description,
        data=stored(scores),
        unit="a.u.",
        starting_time=first_frame / rate,
        rate=rate,
    )
    return series


def check_node_names(*, file: h5py.File, nodes: list[str], path: Path) -> None:
    if "node_names" in file:
        named = [_plain(name) for name in file["node_names"][()]]
        if named != nodes:
            raise SourceDataError(f"{path.name} names its nodes {named}, the skeleton names {nodes}")


def read_analysis_tracks(*, path: Path, nodes: list[str]) -> list[Track2D]:
    """The tracks of a SLEAP analysis file, whose arrays are (track, xy, node, frame).

    Points and scores stay views of the arrays read, so a camera's 2D is held in memory once."""
    with h5py.File(path, "r") as file:
        check_node_names(file=file, nodes=nodes, path=path)
        tracks = file["tracks"][()]
        point_scores = file["point_scores"][()]
        instance_scores = file["instance_scores"][()]
        tracking_scores = file["tracking_scores"][()]
        occupancy = file["track_occupancy"][()]
    count, frames = tracks.shape[0], tracks.shape[3]
    expected = {
        "tracks": (count, 2, len(nodes), frames),
        "point_scores": (count, len(nodes), frames),
        "instance_scores": (count, frames),
        "tracking_scores": (count, frames),
        "track_occupancy": (frames, count),
    }
    found = {
        "tracks": tracks.shape,
        "point_scores": point_scores.shape,
        "instance_scores": instance_scores.shape,
        "tracking_scores": tracking_scores.shape,
        "track_occupancy": occupancy.shape,
    }
    if found != expected:
        raise SourceDataError(f"{path.name} has shapes {found}, expected {expected}")
    read = [
        Track2D(
            points=numpy.transpose(tracks[track], (2, 1, 0)),
            confidence=point_scores[track].T,
            scores=numpy.column_stack(
                [instance_scores[track], tracking_scores[track], occupancy[:, track].astype(numpy.float64)]
            ),
        )
        for track in range(count)
    ]
    return read


def trim_to_occupied(track: Track2D, /) -> Track2D | None:
    """Cut an analysis file's track to the span from its first to its last frame that holds anything.

    None if no frame does. A frame holds something when it has a point, a score, or a set occupancy."""
    held = ~numpy.isnan(track.points).all(axis=(1, 2)) | ~numpy.isnan(track.confidence).all(axis=1)
    held |= ~numpy.isnan(track.scores[:, :2]).all(axis=1) | (track.scores[:, 2] > 0)
    occupied = numpy.flatnonzero(held)
    if occupied.size == 0:
        return None
    first, last = int(occupied[0]), int(occupied[-1]) + 1
    trimmed = Track2D(
        points=track.points[first:last],
        confidence=track.confidence[first:last],
        scores=track.scores[first:last],
        first_frame=track.first_frame + first,
    )
    return trimmed


def read_slp_tracks(*, path: Path, nodes: list[str]) -> tuple[list[Track2D | None], dict[str, Any]]:
    """The tracks of a SLEAP labels file, each over the span from its first to its last instance.

    Read instance by instance, since sleap-io's whole-file array is float32 and the file holds float64.
    Returns the tracks in the file's order, None for one without instances, and the file's provenance."""
    labels = sleap_io.load_slp(str(path), open_videos=False)
    named = [node.name for node in labels.skeleton.nodes]
    if named != nodes:
        raise SourceDataError(f"{path.name} names its nodes {named}, the skeleton names {nodes}")
    index_of = {id(track): index for index, track in enumerate(labels.tracks)}
    found: dict[int, dict[int, Any]] = {index: {} for index in range(len(labels.tracks))}
    for frame in labels.labeled_frames:
        for instance in frame.instances:
            if not isinstance(instance, sleap_io.PredictedInstance):
                raise SourceDataError(f"{path.name} has a hand-labeled instance in frame {frame.frame_idx}")
            if instance.track is None:
                raise SourceDataError(f"{path.name} has an instance without a track in frame {frame.frame_idx}")
            index = index_of[id(instance.track)]
            if frame.frame_idx in found[index]:
                raise SourceDataError(f"{path.name} has two instances of one track in frame {frame.frame_idx}")
            found[index][frame.frame_idx] = instance
    tracks: list[Track2D | None] = []
    for index in range(len(labels.tracks)):
        instances = found[index]
        if not instances:
            tracks.append(None)
            continue
        first, last = min(instances), max(instances) + 1
        points = numpy.full((last - first, len(nodes), 2), numpy.nan)
        confidence = numpy.full((last - first, len(nodes)), numpy.nan)
        scores = numpy.full((last - first, 2), numpy.nan)
        for frame_index, instance in instances.items():
            row = frame_index - first
            points[row] = instance.numpy()
            confidence[row] = instance.points["score"]
            scores[row] = [numpy.nan if score is None else score for score in (instance.score, instance.tracking_score)]
        tracks.append(Track2D(points=points, confidence=confidence, scores=scores, first_frame=first))
    provenance = dict(labels.provenance or {})
    return tracks, provenance


def read_points3d(*, path: Path, nodes: list[str]) -> numpy.ndarray:
    """A 3D file's ``tracks``, shaped (frames, tracks, nodes, xyz)."""
    with h5py.File(path, "r") as file:
        check_node_names(file=file, nodes=nodes, path=path)
        points = file["tracks"][()]
    if points.ndim != 4 or points.shape[2:] != (len(nodes), 3):
        raise SourceDataError(
            f"{path.name} has tracks shaped {points.shape}, expected (frames, tracks, {len(nodes)}, 3)"
        )
    return points


def software_of(*, provenance: dict[str, Any], defaults: dict[str, Any]) -> dict[str, str]:
    """Software, version and scorer of a 2D file, from its own provenance where it has one."""
    version = provenance.get("sleap_version") or provenance.get("sleap_nn_version")
    version = version or defaults.get("source_software_version")
    models = [Path(model) for model in provenance.get("model_paths") or []]
    # SLEAP 1.x names each model's training_config.json. sleap-nn names the model folder.
    names = [model.parent.name if model.name.endswith(".json") else model.name for model in models]
    fields = {"source_software": defaults["source_software"], "scorer": " and ".join(names) or defaults["scorer"]}
    if version:
        fields["source_software_version"] = str(version)
    return fields


def analysis_provenance(path: Path, /) -> dict[str, Any]:
    with h5py.File(path, "r") as file:
        text = _plain(file["provenance"][()]) if "provenance" in file else ""
    try:
        provenance = json.loads(text) if text else {}
    except json.JSONDecodeError:
        provenance = {}
    return provenance if isinstance(provenance, dict) else {}


def write_nwbfile(*, nwbfile: pynwb.NWBFile, path: Path) -> None:
    """Write beside the final name and move into place, so a failed write leaves no partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    try:
        with h5py.File(partial, "w", meta_block_size=META_BLOCK_BYTES) as file:
            with pynwb.NWBHDF5IO(file=file, mode="w") as io:
                # Not exhausting each iterator as it is met leaves every DeferredArray to the end.
                io.write(nwbfile, exhaust_dci=False)
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


def camera_view(
    *,
    name: str,
    track: Track2D,
    nodes: list[str],
    rate: float,
    description: str,
    series_description: str,
    confidence_definition: str,
    camera: tuple[ndx_pose.CalibratedCamera, pynwb.image.ImageSeries],
    skeleton: ndx_pose.Skeleton,
    software: dict[str, str],
) -> ndx_pose.PoseEstimation:
    """One track's 2D pose in one camera, linked to the camera and its video."""
    device, video = camera
    view = ndx_pose.PoseEstimation(
        name=name,
        description=description,
        pose_estimation_series=node_series(
            nodes=nodes,
            points=track.points,
            unit="pixels",
            reference_frame=PIXEL_FRAME,
            rate=rate,
            description=series_description,
            confidence=track.confidence,
            confidence_definition=confidence_definition,
            first_frame=track.first_frame,
        ),
        device=device,
        source_video=video,
        skeleton=skeleton,
        **software,
    )
    return view


def assign_slots(tracks: list[Track2D | None], /) -> list[int | None]:
    """The slot of each track, None for a track with nothing in it.

    A track takes the lowest slot that is free at its first frame and keeps it to its last. Tracks are
    placed in the order of their first frames, the lower track number first among equals. A camera then
    needs as many slots as it has tracks alive at once, however many tracks its file holds."""
    spans = sorted(
        (track.first_frame, index, track.first_frame + track.points.shape[0])
        for index, track in enumerate(tracks)
        if track is not None
    )
    free_from: list[int] = []
    slots: list[int | None] = [None] * len(tracks)
    for first, index, end in spans:
        slot = next((slot for slot, free in enumerate(free_from) if free <= first), len(free_from))
        if slot == len(free_from):
            free_from.append(end)
        else:
            free_from[slot] = end
        slots[index] = slot
    return slots


def add_loose_tracks(
    *,
    behavior: pynwb.ProcessingModule,
    tracks: list[Track2D | None],
    frames: int,
    label: str,
    nodes: list[str],
    rate: float,
    why: str,
    confidence_definition: str,
    score_columns: str,
    camera: tuple[ndx_pose.CalibratedCamera, pynwb.image.ImageSeries],
    skeleton: ndx_pose.Skeleton,
    software: dict[str, str],
) -> None:
    """Add a camera's tracks that are not assigned to an animal, in as few containers as hold them.

    The containers are the slots of ``assign_slots``. Each sits beside the animals' containers and spans
    ``frames`` frames from the start of the recording. The last column of a slot's scores is the number of
    the track that holds each frame."""
    slots = assign_slots(tracks)
    held = [index for index, slot in enumerate(slots) if slot is not None]
    if not held:
        return
    slot_count = max(slots[index] for index in held) + 1
    frames = max(frames, *(tracks[index].first_frame + tracks[index].points.shape[0] for index in held))
    width = tracks[held[0]].scores.shape[1]
    empty = len(tracks) - len(held)
    file_holds = plural(count=len(tracks), noun="track") + (f", {empty} of them empty" if empty else "")
    for slot in range(slot_count):
        members = [index for index in held if slots[index] == slot]
        points = numpy.full((frames, len(nodes), 2), numpy.nan)
        confidence = numpy.full((frames, len(nodes)), numpy.nan)
        scores = numpy.full((frames, width + 1), numpy.nan)
        for index in members:
            track = tracks[index]
            rows = slice(track.first_frame, track.first_frame + track.points.shape[0])
            points[rows] = track.points
            confidence[rows] = track.confidence
            scores[rows, :width] = track.scores
            scores[rows, width] = index
        slot_holds = "1 track" if len(members) == 1 else f"{len(members)} tracks, one after another"
        behavior.add(
            camera_view(
                name=f"PoseEstimation_{label}_slot{slot}",
                track=Track2D(points=points, confidence=confidence, scores=scores),
                nodes=nodes,
                rate=rate,
                description=(
                    f"Slot {slot} of the 2D tracks of camera {label}, aligned to the video by frame index. {why} "
                    f"The file holds {file_holds}, and the largest number alive at once is {slot_count}, "
                    f"counting a track from its first to its last frame. That is the number of slots. A track "
                    f"takes the lowest slot that is free at its first frame and keeps it to its last, so a slot "
                    f"is not an animal. This slot holds {slot_holds}. The last column of "
                    f"TrackScores_slot{slot}_{label} gives the number of the track that holds each frame. The "
                    f"series are NaN where the slot holds no track, or its track has no point."
                ),
                series_description=f"{{node}} of the 2D track in slot {slot} of camera {label}, in pixels.",
                confidence_definition=confidence_definition,
                camera=camera,
                skeleton=skeleton,
                software=software,
            )
        )
        behavior.add(
            score_series(
                name=f"TrackScores_slot{slot}_{label}",
                scores=scores,
                rate=rate,
                description=(
                    f"Per-frame values of slot {slot} of the 2D tracks of camera {label}. {score_columns} Column "
                    f"{width} is the number of the track that holds the frame, counted from 0 in the order of "
                    f"the camera's file. Every column is NaN in a frame where the slot holds no track."
                ),
            )
        )


def assigned_views(*, assigned: int, cameras: int) -> str:
    """How many cameras' 2D pose an animal's container holds, as a sentence for its description."""
    sentence = f"This container also holds the animal's 2D pose in {assigned} of the session's {cameras} cameras."
    if assigned < cameras:
        sentence += " A camera whose 2D tracks are not assigned to an animal has them in slots beside this container."
    return sentence


def add_camera_tracks(
    *,
    behavior: pynwb.ProcessingModule,
    views: list[list[ndx_pose.PoseEstimation]],
    scores: list[pynwb.TimeSeries],
    analysis: Path,
    camera: str,
    video: CameraVideo,
    who: list[str],
    names: list[str],
    kind: str,
    note: str,
    nodes: list[str],
    rate: float,
    device: tuple[ndx_pose.CalibratedCamera, pynwb.image.ImageSeries],
    skeleton: ndx_pose.Skeleton,
    software: dict[str, str],
    outcome: SessionOutcome,
) -> None:
    """Sort the 2D tracks of one camera's analysis file into the animals' containers.

    Track t is animal t only when the file has one track per animal. Otherwise none of its tracks is
    assigned, and they go beside the animals' containers, in slots."""
    label = recording_label(camera)
    tracks = read_analysis_tracks(path=analysis, nodes=nodes)
    frames = tracks[0].points.shape[0] if tracks else 0
    if frames != video.frame_count:
        outcome.warnings.append(f"Camera {camera}: the 2D pose has {frames} frames, the video {video.frame_count}")
    if len(tracks) != len(who):
        outcome.warnings.append(
            f"Camera {camera}: {len(tracks)} 2D tracks for {plural(count=len(who), noun='animal')}, so none is "
            f"assigned to an animal"
        )
        add_loose_tracks(
            behavior=behavior,
            tracks=[trim_to_occupied(track) for track in tracks],
            frames=frames,
            label=label,
            nodes=nodes,
            rate=rate,
            why=(
                f"The camera's file does not hold one track for each of the session's "
                f"{plural(count=len(who), noun='animal')}, so none of its tracks is assigned to an animal."
            ),
            confidence_definition=SLEAP_CONFIDENCE,
            score_columns=ANALYSIS_SCORE_COLUMNS,
            camera=device,
            skeleton=skeleton,
            software=software,
        )
        return
    for index, track in enumerate(tracks):
        views[index].append(
            camera_view(
                name=f"PoseEstimation_{label}",
                track=track,
                nodes=nodes,
                rate=rate,
                description=(
                    f"{kind} of {who[index]} in the video of camera {label}, aligned to the video by frame "
                    f"index. {note.format(track=index)}"
                ),
                series_description=f"{{node}} of {who[index]} in the video of camera {label}, in pixels.",
                confidence_definition=SLEAP_CONFIDENCE,
                camera=device,
                skeleton=skeleton,
                software=software,
            )
        )
        scores.append(
            score_series(
                name=f"TrackScores_{names[index]}_{label}",
                scores=track.scores,
                rate=rate,
                description=(
                    f"Per-frame scores of {who[index]} in camera {label}, 2D track {index} of the camera's file. "
                    f"{ANALYSIS_SCORE_COLUMNS}"
                ),
            )
        )


# ---------------------------------------------------------------------------
# MouseDyad-10M
# ---------------------------------------------------------------------------

DYAD_SESSION_COLUMNS = [
    "session_id",
    "acq_time",
    "source_session",
    "male_id",
    "female_id",
    "male_track_name",
    "female_track_name",
    "experimental_code",
    "frame_rate",
    "pose3d_frame_count",
    "male_age",
    "female_age",
    "calibration",
    "notes",
]
DYAD_PARTICIPANT_COLUMNS = [
    "participant_id",
    "species",
    "strain",
    "strain_supplier",
    "strain_supplier_code",
    "male_id",
    "female_id",
    "male_genotype",
    "female_genotype",
    "male_manipulation",
    "female_manipulation",
    "male_date_of_birth",
    "female_date_of_birth",
]


def clean_lab_value(value: str | None, /) -> str:
    """Drop the lab's parenthetical remarks, and treat its UNKNOWN markers as missing."""
    text = (value or "").strip()
    if not text or text.upper().startswith("UNKNOWN"):
        return ""
    cleaned = text.split(" (")[0].strip()
    return cleaned


def iso_age(*, born: str, on: str) -> str:
    """Age on a day as an ISO 8601 duration in days, the unit DANDI reads without rounding."""
    days = (datetime.date.fromisoformat(on) - datetime.date.fromisoformat(born)).days
    age = f"P{days}D"
    return age


def span_age_ranges(ranges: list[list[str]], /) -> str:
    """The widest ``youngest/oldest`` span over several ISO 8601 week ranges."""
    if not ranges:
        return ""
    weeks = [int(bound[1:-1]) for age_range in ranges for bound in age_range]
    span = f"P{min(weeks)}W/P{max(weeks)}W"
    return span


def check_against_lab_tables(*, session_id: str, roster: dict[str, Any], animals: list[str], ctx: Context) -> list[str]:
    """Compare what the 3D file says with the lab's subject table and session map."""
    warnings = []
    subjects = ctx.lab_tables.get("subjects", {})
    for animal, sex in zip(animals, ctx.dataset["track_sexes"], strict=True):
        row = subjects.get(animal)
        if row is None:
            if subjects:
                warnings.append(f"Animal {animal} is not in the lab's subject table")
        elif row.get("sex") != sex:
            raise SourceDataError(
                f"Animal {animal} is {row.get('sex')} in the lab's subject table, {sex} by track order"
            )
    sessions = ctx.lab_tables.get("sessions", {})
    row = sessions.get(session_id)
    if row is None:
        if sessions:
            warnings.append("Session is not in the lab's session map")
    elif [row.get("track_0_name"), row.get("track_1_name")] != roster["track_names"]:
        warnings.append(
            f"3D file names tracks {roster['track_names']}, the lab's session map says "
            f"{[row.get('track_0_name'), row.get('track_1_name')]}"
        )
    return warnings


def read_dyad_roster(path: Path, /) -> dict[str, Any]:
    with h5py.File(path, "r") as file:
        roster = {
            "track_names": [_plain(name) for name in file["track_names"][()]],
            "experimental_code": _plain(file["experimental_code"][()]) if "experimental_code" in file else None,
            "frame_rate": float(file["recording_frame_rate"][()]) if "recording_frame_rate" in file else None,
            "frame_count": int(file["tracks"].shape[0]),
        }
    return roster


SEX_WORDS = {"M": "male", "F": "female"}


def age_span(ages: list[str], /) -> str | None:
    """The ``youngest/oldest`` span of ISO 8601 ages in days, or the one age when they agree."""
    if not ages or not all(ages):
        return None
    days = sorted(int(age[1:-1]) for age in ages)
    span = f"P{days[0]}D" if days[0] == days[-1] else f"P{days[0]}D/P{days[-1]}D"
    return span


def dyad_subject(*, ctx: Context, subject: str, outcome: SessionOutcome) -> pynwb.file.Subject:
    """The pair as one NWB subject, with each animal's facts in its description."""
    row, participant, sex = outcome.session_row, outcome.participant_row, ctx.dataset["nwb"]["subject_sex"]
    profiles = []
    for word in SEX_WORDS.values():
        facts = [
            ctx.dataset["strain"],
            participant[f"{word}_genotype"],
            participant[f"{word}_manipulation"] and f"manipulation: {participant[f'{word}_manipulation']}",
            participant[f"{word}_date_of_birth"] and f"born {participant[f'{word}_date_of_birth']}",
            row[f"{word}_age"] and f"aged {row[f'{word}_age']} at this session",
        ]
        profiles.append(
            f"{word.capitalize()} {participant[f'{word}_id']}: {', '.join(fact for fact in facts if fact)}."
        )
    age = age_span([row[f"{word}_age"] for word in SEX_WORDS.values()])
    if age is None:
        outcome.warnings.append("No age for the NWB subject, since a date of birth is missing")
    nwb_subject = pynwb.file.Subject(
        subject_id=subject,
        species=ctx.settings["species"],
        sex=sex,
        strain=ctx.dataset["strain"],
        description=(
            f"A pair of mice recorded together. The subject is the pair, so sex is {sex} (unknown) and age "
            f"spans both animals. {' '.join(profiles)} The pose of each animal is in the "
            f"MultiCameraPoseEstimation container named after its ID."
        ),
        **({} if age is None else {"age": age}),
    )
    return nwb_subject


def write_dyad_nwb(
    *,
    ctx: Context,
    subject: str,
    session: str,
    acq_time: str,
    roster: dict[str, Any],
    animals: list[str],
    pose3d: Path,
    analyses: dict[str, Path],
    videos: dict[str, CameraVideo],
    calibrations: dict[str, dict[str, Any]],
    outcome: SessionOutcome,
) -> None:
    """One MouseDyad-10M session: each animal's 3D pose with its 2D pose in every camera."""
    metadata, nodes, row = ctx.dataset["nwb"], skeleton_nodes(ctx), outcome.session_row
    rate, code = roster["frame_rate"], roster["experimental_code"]
    if rate is None:
        raise SourceDataError(f"{pose3d.name} has no recording_frame_rate, the clock of the NWB series")
    who = [
        f"the {SEX_WORDS[sex]} mouse {animal}" for sex, animal in zip(ctx.dataset["track_sexes"], animals, strict=True)
    ]
    notes = [
        code
        and f"experimental_code: {code}. It is the lab's code for the session, whose meaning is not documented (Q9).",
        row["notes"] and f"Known issue: {row['notes']}",
    ]
    nwbfile = new_nwbfile(
        ctx=ctx,
        session=session,
        acq_time=acq_time,
        session_description=(
            f"Male {row['male_id']} and female {row['female_id']} interacting freely, filmed by "
            f"{plural(count=len(videos), noun='synchronized camera')} at {rate:.7g} Hz."
            + (f" The lab's code for the session is {code}." if code else "")
        ),
        notes=[note for note in notes if note],
        subject=dyad_subject(ctx=ctx, subject=subject, outcome=outcome),
    )
    cameras = add_cameras(
        nwbfile=nwbfile,
        ctx=ctx,
        subject=subject,
        session=session,
        videos=videos,
        calibrations=calibrations,
        rate=rate,
        serial_numbers=True,
    )
    behavior = nwbfile.create_processing_module(
        name="behavior",
        description=(
            "Pose of each animal. A MultiCameraPoseEstimation per animal holds its 3D pose and, per camera, "
            "its 2D pose. TrackScores series hold SLEAP's per-frame scores of each 2D track."
        ),
    )
    skeleton = add_skeleton(behavior=behavior, ctx=ctx)

    views: list[list[ndx_pose.PoseEstimation]] = [[] for _ in animals]
    scores: list[pynwb.TimeSeries] = []
    for camera, analysis in analyses.items():
        add_camera_tracks(
            behavior=behavior,
            views=views,
            scores=scores,
            analysis=analysis,
            camera=camera,
            video=videos[camera],
            who=who,
            names=animals,
            kind="2D pose",
            note=metadata["pose_2d"]["description"],
            nodes=nodes,
            rate=rate,
            device=cameras[camera],
            skeleton=skeleton,
            software=software_of(provenance=analysis_provenance(analysis), defaults=metadata["pose_2d"]),
            outcome=outcome,
        )

    points3d = read_points3d(path=pose3d, nodes=nodes)
    for index, animal in enumerate(animals):
        behavior.add(
            ndx_pose.MultiCameraPoseEstimation(
                name=f"MultiCameraPoseEstimation_{animal}",
                description=(
                    f"3D pose of {who[index]}, track {roster['track_names'][index]} of the lab's 3D file. "
                    f"{metadata['pose_3d']['description']} The 3D is aligned to the videos by frame index and "
                    f"has {points3d.shape[0]} frames. It can be a few frames shorter than a camera's 2D, since "
                    f"the lab trimmed it to the shortest camera. "
                    f"{assigned_views(assigned=len(views[index]), cameras=len(videos))}"
                ),
                pose_estimation_series=node_series(
                    nodes=nodes,
                    points=points3d[:, index],
                    unit=metadata["pose_3d"]["unit"],
                    reference_frame=metadata["pose_3d"]["reference_frame"],
                    rate=rate,
                    description=f"{{node}} of {who[index]} in 3D, in the arena frame.",
                ),
                pose_estimations=views[index],
                skeleton=skeleton,
                source_software=metadata["pose_3d"]["source_software"],
            )
        )
    for series in scores:
        behavior.add(series)
    write_nwbfile(nwbfile=nwbfile, path=nwb_path(ctx=ctx, subject=subject, session=session))


def convert_dyad_session(*, session_dir: Path, ctx: Context) -> SessionOutcome:
    outcome = SessionOutcome(session_id=session_dir.name, status="converted")
    session = dyad_session_label(session_dir.name)

    pose3d = optional_match(directory=session_dir, pattern="*_points3d_translated_rotated_metric.h5")
    if pose3d is None:
        raise PendingSession("No 3D pose file, which is the only source of the animal pair")
    roster = read_dyad_roster(pose3d)
    if len(roster["track_names"]) != 2:
        raise SourceDataError(f"3D file names {len(roster['track_names'])} tracks, expected 2")
    animals = [split_track_name(name)[0] for name in roster["track_names"]]
    subject = dyad_subject_label(animals)
    outcome.subject = subject
    sexes = ctx.dataset["track_sexes"]
    by_sex = dict(zip(sexes, zip(animals, roster["track_names"], strict=True), strict=True))
    outcome.warnings += check_against_lab_tables(session_id=session_dir.name, roster=roster, animals=animals, ctx=ctx)
    subjects = ctx.lab_tables.get("subjects", {})

    if scans_path(ctx=ctx, subject=subject, session=session).exists() and not ctx.overwrite:
        outcome.status = "skipped"
        return outcome

    handled = {pose3d}
    calibration_dir = session_dir / "calibration"
    calibration = only_match(directory=calibration_dir, pattern="*_calibration.toml", what="calibration")
    board = optional_match(directory=calibration_dir, pattern="*_cboard.toml")
    detections = optional_match(directory=calibration_dir, pattern="*_calibration.metadata.h5")
    for name, path in (("ChArUco board file", board), ("calibration detections file", detections)):
        if path is None:
            outcome.warnings.append(f"No {name}")

    cameras = sorted(path.name for path in session_dir.iterdir() if path.is_dir() and path.name != "calibration")
    if not cameras:
        raise SourceDataError("No camera folders")

    videos: dict[str, CameraVideo] = {}
    calibrations: dict[str, dict[str, Any]] = {}
    analyses: dict[str, Path] = {}
    timestamps = set()
    for camera in cameras:
        camera_dir = session_dir / camera
        video = only_match(directory=camera_dir, pattern="*.mp4", what="video")
        timestamp = video.stem.split("-")[-1]
        timestamps.add(timestamp)
        block = camera_calibration_block(calibration_path=calibration, camera=camera, ctx=ctx)
        calibrations[camera] = block["Parameters"]
        extra = {"DeviceSerialNumber": camera, "SourceTimestamp": timestamp, "CameraCalibration": block}
        videos[camera] = emit_video(
            ctx=ctx, source=video, subject=subject, session=session, camera=camera, extra=extra, outcome=outcome
        )
        handled.add(video)

        # The .slp holds the same predictions as the analysis file SLEAP exported from it, which is read.
        labels = optional_match(directory=camera_dir, pattern="*.slp")
        analysis = optional_match(directory=camera_dir, pattern="*.analysis.h5")
        handled.update(path for path in (labels, analysis) if path is not None)
        if analysis is not None:
            analyses[camera] = analysis
        elif labels is not None:
            raise SourceDataError(f"Camera {camera} has a .slp without the .analysis.h5 the NWB is written from")
        else:
            outcome.warnings.append(f"Camera {camera} has no 2D pose files")

    if len(timestamps) != 1:
        raise SourceDataError(f"Cameras disagree on the recording timestamp: {sorted(timestamps)}")
    acq_time = iso_from_label(timestamps.pop())
    all_videos = [videos[camera] for camera in cameras]

    emit_derivative(ctx=ctx, subject=subject, session=session, entities="", suffix="calibration", sources=[calibration])
    handled.add(calibration)
    for label, path in (("board", board), ("detections", detections)):
        if path is not None:
            emit_derivative(
                ctx=ctx,
                subject=subject,
                session=session,
                entities=f"_desc-{label}",
                suffix="calibration",
                sources=[path],
            )
            handled.add(path)

    male = subjects.get(by_sex.get("M", ("", ""))[0], {})
    female = subjects.get(by_sex.get("F", ("", ""))[0], {})
    outcome.session_row = {
        "session_id": f"ses-{session}",
        "acq_time": acq_time,
        "source_session": session_dir.name,
        "male_id": by_sex.get("M", ("", ""))[0],
        "female_id": by_sex.get("F", ("", ""))[0],
        "male_track_name": by_sex.get("M", ("", ""))[1],
        "female_track_name": by_sex.get("F", ("", ""))[1],
        "experimental_code": roster["experimental_code"],
        "frame_rate": roster["frame_rate"],
        "pose3d_frame_count": roster["frame_count"],
        **{
            f"{who}_age": iso_age(born=row["date_of_birth"], on=acq_time[:10]) if row.get("date_of_birth") else ""
            for who, row in (("male", male), ("female", female))
        },
        "calibration": calibration.name,
        "notes": ctx.dataset.get("session_notes", {}).get(session_dir.name, ""),
    }
    outcome.participant_row = {
        "participant_id": f"sub-{subject}",
        "species": ctx.settings["species"],
        "strain": ctx.dataset["strain"],
        "strain_supplier": ctx.dataset["strain_supplier"],
        "strain_supplier_code": ctx.dataset["strain_supplier_code"],
        "male_id": by_sex.get("M", ("", ""))[0],
        "female_id": by_sex.get("F", ("", ""))[0],
        "male_genotype": clean_lab_value(male.get("genotype")),
        "female_genotype": clean_lab_value(female.get("genotype")),
        "male_manipulation": clean_lab_value(male.get("manipulation")),
        "female_manipulation": clean_lab_value(female.get("manipulation")),
        "male_date_of_birth": male.get("date_of_birth", ""),
        "female_date_of_birth": female.get("date_of_birth", ""),
    }
    with NWB_LOCK:
        write_dyad_nwb(
            ctx=ctx,
            subject=subject,
            session=session,
            acq_time=acq_time,
            roster=roster,
            animals=animals,
            pose3d=pose3d,
            analyses=analyses,
            videos=videos,
            calibrations=calibrations,
            outcome=outcome,
        )
        gc.collect()
    report_leftovers(session_dir=session_dir, handled=handled, outcome=outcome, ctx=ctx)
    write_scans(ctx=ctx, subject=subject, session=session, videos=all_videos, acq_time=acq_time)
    return outcome


# ---------------------------------------------------------------------------
# SLAP-2M
# ---------------------------------------------------------------------------

SLAP_COAT_COLUMNS = ["white_mice", "agouti_mice", "black_mice"]
SLAP_SHEET_COLUMNS = [
    "animals",
    "white_mice",
    "agouti_mice",
    "black_mice",
    "obstacle_rating",
    "bedding",
    "difficulty",
    "frames",
    "duration",
]
SLAP_SESSION_COLUMNS = ["session_id", "acq_time", "source_session", *SLAP_SHEET_COLUMNS, "age_range", "notes"]
SLAP_PARTICIPANT_COLUMNS = [
    "participant_id",
    "species",
    "strain",
    "strain_supplier",
    "strain_supplier_code",
    "genotype",
    "animals",
    *SLAP_COAT_COLUMNS,
]


def strain_fields(groups: list[dict[str, Any]], /) -> dict[str, str]:
    """Strain name, supplier and supplier code of one or more coat-color groups.

    Within a group, " or " joins the strains its mice may be. Across groups, "; " joins them, in the
    same order in all three fields.
    """
    fields = {
        column: "; ".join(" or ".join(group[key]) or "n/a" for group in groups)
        for column, key in (
            ("strain", "strain"),
            ("strain_supplier", "supplier"),
            ("strain_supplier_code", "supplier_code"),
        )
    }
    return fields


# What a camera folder may hold, by the kind the NWB writer knows it as. A .slp that has an analysis
# file beside it holds the same points and scores, and is not read.
SLAP_CAMERA_PRODUCTS = {
    "proofread": {"read": "*.predictions.proofread.slp.analysis.h5", "same": "*.predictions.proofread.slp"},
    "predictions": {"read": "*.mp4.predictions.slp"},
    "reprojections": {"read": "*.reprojections.slp.h5", "same": "*.reprojections.slp"},
}

# What a session folder may hold. The pose files go into the NWB. The two TOML files are also copied,
# under the desc label given.
SLAP_SESSION_POSE = ["points3d.h5", "aligned_points3d.h5", "aligned_cage_points3d.h5", "reprojections.h5"]
SLAP_SESSION_CALIBRATION = {"calibration.toml": "", "alignment.toml": "arena"}


def slap_cohort_label(counts: dict[str, int], /) -> str:
    """One subject per combination of animals, as far as the lab's tables tell them apart.

    The tables give only how many white, agouti and black mice a session has, so the label is those
    three counts: one black mouse alone is ``cohortW0A0B1``. Sessions with equal counts share a subject
    even if different animals of a color took part, which the deposit cannot show.
    """
    label = f"cohortW{counts['white_mice']}A{counts['agouti_mice']}B{counts['black_mice']}"
    return label


def read_slap_counts(*, session_id: str, ctx: Context) -> dict[str, int]:
    """Animal counts per coat color, from the lab's session table or else the deposit's master sheet."""
    row = ctx.lab_tables.get("sessions", {}).get(session_id) or ctx.session_sheet.get(session_id)
    if row is None:
        raise PendingSession(
            "Session is in neither the lab's session table nor the master sheet, so its animals are unknown"
        )
    try:
        counts = {column: int(row[column]) for column in SLAP_COAT_COLUMNS}
    except (KeyError, ValueError) as error:
        raise SourceDataError(f"Animal counts are missing or not whole numbers: {error}") from error
    return counts


REPROJECTION_CONFIDENCE = (
    "The point score stored in the lab's reprojection file of this camera, as stored. The deposit does not "
    "say how it is computed (Q17). In the files checked it is 0.5 where the camera has no proofread 2D "
    "point to compare with, which is everywhere for side and sideL, and otherwise falls from 1 toward 0 as "
    "the reprojection moves away from the proofread 2D point. It is 0 where that file leaves the point out."
)
SIDE_CONFIDENCE = (
    "The side-camera model's score of each predicted point, stored as sleap-nn wrote it, without rescaling. "
    "It can exceed 1. It is NaN where the track has no point."
)
SIDE_SCORE_COLUMNS = (
    "Columns: 0 is the model's instance score and 1 is the tracker's tracking score, both as stored in the "
    "predictions file. Both are NaN in a frame where the track has no instance."
)
SIDE_WHY = (
    "The 2D tracks of this camera come from a separate bottom-up model for the side cameras. They are not "
    "proofread and not used by the 3D pose. A track here is a fragment the tracker followed, not an animal, "
    "and its number means nothing in another camera."
)


def slap_subject(*, ctx: Context, subject: str, counts: dict[str, int], outcome: SessionOutcome) -> pynwb.file.Subject:
    """The cohort as one NWB subject, with its coat-color groups in the description."""
    sex, age = ctx.dataset["nwb"]["subject_sex"], outcome.session_row["age_range"]
    groups = []
    for column in SLAP_COAT_COLUMNS:
        if counts[column]:
            color = column.removesuffix("_mice")
            group = ctx.dataset["coat_groups"][color]
            facts = [" or ".join(group["strain"]), group["genotype"], f"aged {'/'.join(group['age_range'])}"]
            groups.append(f"{count_mice(count=counts[column], kind=color)} ({', '.join(facts)})")
    nwb_subject = pynwb.file.Subject(
        subject_id=subject,
        species=ctx.settings["species"],
        sex=sex,
        strain=outcome.participant_row["strain"],
        description=(
            f"The mice of the session: {', '.join(groups)}. The subject is this cohort, so sex is {sex} (other) "
            f"and age spans its animals, as a range in weeks from estimated dates of birth. One mouse of the "
            f"collection was female and the rest male, and the sessions she is in are not recorded (Q14). The "
            f"lab gave the mice no IDs, so the pose tracks are numbered and not matched to a coat color."
        ),
        **({"age": age} if age else {}),
    )
    return nwb_subject


def alignment_matches(*, alignment: Path, camera_points: numpy.ndarray, arena_points: numpy.ndarray) -> bool:
    """Whether the arena points are R (p - t) of the camera-frame points, R and t being the alignment file's."""
    transform = tomllib.loads(alignment.read_text())
    try:
        rotation = numpy.array(transform["rotation"], dtype=numpy.float64)
        translation = numpy.array(transform["translation"], dtype=numpy.float64)
    except (KeyError, ValueError):
        return False
    if rotation.shape != (3, 3) or translation.shape != (3,) or camera_points.shape != arena_points.shape:
        return False
    moved = (camera_points - translation) @ rotation.T
    matches = bool(numpy.allclose(moved, arena_points, rtol=0.0, atol=1e-6, equal_nan=True))
    return matches


def add_reprojections(
    *,
    views: list[list[ndx_pose.PoseEstimation]],
    scores: list[pynwb.TimeSeries],
    source: Path,
    own_files: dict[str, Path],
    who: list[str],
    nodes: list[str],
    rate: float,
    cameras: dict[str, tuple[ndx_pose.CalibratedCamera, pynwb.image.ImageSeries]],
    skeleton: ndx_pose.Skeleton,
    software: str,
    outcome: SessionOutcome,
) -> None:
    """Each animal's 3D pose reprojected into every camera, from ``reprojections.h5``.

    Each camera also has a reprojection file of its own. It repeats these points to within rounding,
    leaves a few of them out, and scores each one. Its scores are kept, and its points are compared."""
    with h5py.File(source, "r") as file:
        reprojected = {name: file[name][()] for name in file if isinstance(file[name], h5py.Dataset)}
    expected = (len(who), len(nodes), 2)
    for camera in sorted(set(own_files) - set(reprojected)):
        outcome.warnings.append(f"Camera {camera}: {source.name} lacks it, so its own reprojection file is not written")
    for camera, points in sorted(reprojected.items()):
        if camera not in cameras:
            raise SourceDataError(f"{source.name} holds camera {camera!r}, which has no video")
        if points.ndim != 4 or points.shape[1:] != expected:
            raise SourceDataError(f"{source.name} holds {camera} shaped {points.shape}, expected (frames, {expected})")
        label, (device, video) = recording_label(camera), cameras[camera]
        scored = read_analysis_tracks(path=own_files[camera], nodes=nodes) if camera in own_files else None
        if scored is None:
            outcome.warnings.append(f"Camera {camera} has no reprojection file of its own, so no reprojection scores")
        elif (len(scored), scored[0].points.shape[0]) != (len(who), points.shape[0]):
            raise SourceDataError(
                f"{own_files[camera].name} holds {len(scored)} tracks of {scored[0].points.shape[0]} frames, "
                f"{source.name} holds {len(who)} of {points.shape[0]}"
            )
        for index, animal in enumerate(who):
            confidence = {}
            if scored is not None:
                difference = numpy.abs(scored[index].points - points[:, index])
                worst = 0.0 if numpy.isnan(difference).all() else float(numpy.nanmax(difference))
                extra = int((~numpy.isnan(scored[index].points) & numpy.isnan(points[:, index])).sum())
                if worst > REPROJECTION_TOLERANCE or extra:
                    outcome.warnings.append(
                        f"Camera {camera}, track {index}: its reprojection file differs from {source.name} by "
                        f"up to {worst:g} pixels and holds {extra} values that file lacks. The NWB holds the "
                        f"points of {source.name}"
                    )
                confidence = {"confidence": scored[index].confidence, "confidence_definition": REPROJECTION_CONFIDENCE}
                scores.append(
                    score_series(
                        name=f"TrackScores_track{index}_{label}_reprojection",
                        scores=scored[index].scores,
                        rate=rate,
                        description=(
                            f"Per-frame scores of the reprojection of {animal} into camera {label}, as stored in "
                            f"the lab's reprojection file of this camera. The deposit does not say how the scores "
                            f"are computed (Q17). Columns: 0 is the instance score, 1 is the tracking score, and "
                            f"2 is the track occupancy, which is 1 in a frame where the file has an instance of "
                            f"the track."
                        ),
                    )
                )
            views[index].append(
                ndx_pose.PoseEstimation(
                    name=f"PoseEstimation_{label}_reprojection",
                    description=(
                        f"The 3D pose of {animal} reprojected into the video of camera {label}, from the lab's "
                        f"{source.name}. A point can fall outside the image."
                        + (
                            " The lab's reprojection file of this camera repeats these points to within rounding, "
                            "leaves a few of them out, and gives each a score, kept here as the confidence."
                            if scored is not None
                            else ""
                        )
                    ),
                    pose_estimation_series=node_series(
                        nodes=nodes,
                        points=points[:, index],
                        unit="pixels",
                        reference_frame=PIXEL_FRAME,
                        rate=rate,
                        description=f"{{node}} of {animal} reprojected into camera {label}, in pixels.",
                        **confidence,
                    ),
                    device=device,
                    source_video=video,
                    skeleton=skeleton,
                    source_software=software,
                )
            )


def arena_landmarks(path: Path, /) -> hdmf.common.DynamicTable:
    with h5py.File(path, "r") as file:
        landmarks = file["tracks"][()]
    if landmarks.ndim != 4 or landmarks.shape[:2] != (1, 1) or landmarks.shape[3] != 3:
        raise SourceDataError(f"{path.name} has tracks shaped {landmarks.shape}, expected (1, 1, landmarks, 3)")
    table = hdmf.common.DynamicTable(
        name="ArenaLandmarks",
        description=(
            f"The {landmarks.shape[2]} arena landmarks of the lab's {path.name}, in the arena frame of the 3D "
            f"pose, in millimetres. The lab names no landmark, so the rows are numbered in the file's order."
        ),
        columns=[
            hdmf.common.VectorData(
                name=name,
                description=f"{name} of the landmark in the arena frame, in millimetres.",
                data=landmarks[0, 0, :, axis],
            )
            for axis, name in enumerate("xyz")
        ],
    )
    return table


def write_slap_nwb(
    *,
    ctx: Context,
    subject: str,
    session: str,
    acq_time: str,
    counts: dict[str, int],
    products: dict[str, Path],
    proofread: dict[str, Path],
    predictions: dict[str, Path],
    reprojections: dict[str, Path],
    videos: dict[str, CameraVideo],
    calibrations: dict[str, dict[str, Any]],
    outcome: SessionOutcome,
) -> None:
    """One SLAP-2M session: each animal's 3D pose with its proofread 2D and reprojections, and the side tracks."""
    metadata, nodes, row = ctx.dataset["nwb"], skeleton_nodes(ctx), outcome.session_row
    rates = {video.frame_rate for video in videos.values()}
    if len(rates) != 1 or None in rates:
        raise SourceDataError(f"The cameras do not share one frame rate, the clock of the NWB series: {rates}")
    rate, animal_count = rates.pop(), sum(counts.values())
    ratings = [
        f"{name} {row[column]}"
        for name, column in (
            ("obstacle rating", "obstacle_rating"),
            ("difficulty", "difficulty"),
            ("bedding", "bedding"),
        )
        if row.get(column)
    ]
    nwbfile = new_nwbfile(
        ctx=ctx,
        session=session,
        acq_time=acq_time,
        session_description=(
            f"{count_mice(count=animal_count).capitalize()} in the arena, filmed by "
            f"{plural(count=len(videos), noun='synchronized camera')} at {rate:.7g} Hz."
            + (f" From the lab's master sheet: {', '.join(ratings)}." if ratings else "")
        ),
        notes=[f"Known issue: {row['notes']}"] if row["notes"] else [],
        subject=slap_subject(ctx=ctx, subject=subject, counts=counts, outcome=outcome),
    )
    cameras = add_cameras(
        nwbfile=nwbfile,
        ctx=ctx,
        subject=subject,
        session=session,
        videos=videos,
        calibrations=calibrations,
        rate=rate,
        serial_numbers=False,
    )
    behavior = nwbfile.create_processing_module(
        name="behavior",
        description=(
            "Pose of each animal and the tracks of the side cameras. A MultiCameraPoseEstimation per animal "
            "holds its 3D pose in the arena frame and, per camera, its proofread 2D pose and the reprojection "
            "of its 3D pose. A second one per animal holds its 3D pose in the calibration frame. The "
            "PoseEstimation containers named slot hold the tracks of the side cameras, several tracks one after "
            "another in each. TrackScores series hold the per-frame scores of each track, and for a slot the "
            "number of the track it holds."
        ),
    )
    skeleton = add_skeleton(behavior=behavior, ctx=ctx)

    arena = (
        read_points3d(path=products["aligned_points3d.h5"], nodes=nodes) if "aligned_points3d.h5" in products else None
    )
    calibration_frame = read_points3d(path=products["points3d.h5"], nodes=nodes) if "points3d.h5" in products else None
    track_counts = {points.shape[1] for points in (arena, calibration_frame) if points is not None}
    if len(track_counts) > 1:
        raise SourceDataError(f"The 3D files disagree on the number of tracks: {sorted(track_counts)}")
    tracks = track_counts.pop() if track_counts else animal_count
    if tracks != animal_count:
        outcome.warnings.append(f"The 3D pose has {tracks} tracks, the lab's tables count {animal_count} animals")
    who = [f"the mouse of 3D track {index}" for index in range(tracks)]
    source_software = metadata["pose_3d"]["source_software"]

    views: list[list[ndx_pose.PoseEstimation]] = [[] for _ in who]
    scores: list[pynwb.TimeSeries] = []
    for camera, analysis in proofread.items():
        add_camera_tracks(
            behavior=behavior,
            views=views,
            scores=scores,
            analysis=analysis,
            camera=camera,
            video=videos[camera],
            who=who,
            names=[f"track{index}" for index in range(tracks)],
            kind="Proofread 2D pose",
            note=metadata["pose_2d"]["description"],
            nodes=nodes,
            rate=rate,
            device=cameras[camera],
            skeleton=skeleton,
            software=software_of(provenance={}, defaults=metadata["pose_2d"]),
            outcome=outcome,
        )
    proofread_counts = [len(animal_views) for animal_views in views]
    if "reprojections.h5" in products:
        add_reprojections(
            views=views,
            scores=scores,
            source=products["reprojections.h5"],
            own_files=reprojections,
            who=who,
            nodes=nodes,
            rate=rate,
            cameras=cameras,
            skeleton=skeleton,
            software=source_software,
            outcome=outcome,
        )
    elif reprojections:
        outcome.warnings.append("No reprojections.h5, so the cameras' own reprojection files are not written")

    aligned_name = f"{session_stem(subject=subject, session=session)}_desc-arena_calibration.toml"
    reference_frame = metadata["pose_3d"]["reference_frame"].format(alignment_file=aligned_name)
    if "alignment.toml" in products and arena is not None and calibration_frame is not None:
        if alignment_matches(alignment=products["alignment.toml"], camera_points=calibration_frame, arena_points=arena):
            reference_frame += (
                " A point p of the calibration frame is R (p - t) in the arena frame, R being the rotation and t "
                "the translation of that file."
            )
        else:
            outcome.warnings.append("aligned_points3d.h5 is not points3d.h5 under the transform of alignment.toml")
    for index, animal in enumerate(who):
        behavior.add(
            ndx_pose.MultiCameraPoseEstimation(
                name=f"MultiCameraPoseEstimation_track{index}",
                description=(
                    f"3D pose of {animal} in the arena frame. {metadata['pose_3d']['description']} The 3D is "
                    f"aligned to the videos by frame index. "
                    f"{assigned_views(assigned=proofread_counts[index], cameras=len(videos))} The side "
                    f"cameras have no proofread 2D. This container also holds the reprojection of the 3D pose "
                    f"into each camera, as PoseEstimation_<camera>_reprojection."
                ),
                pose_estimation_series=(
                    []
                    if arena is None
                    else node_series(
                        nodes=nodes,
                        points=arena[:, index],
                        unit=metadata["pose_3d"]["unit"],
                        reference_frame=reference_frame,
                        rate=rate,
                        description=f"{{node}} of {animal} in 3D, in the arena frame.",
                    )
                ),
                pose_estimations=views[index],
                skeleton=skeleton,
                source_software=source_software,
            )
        )
        if calibration_frame is not None:
            behavior.add(
                ndx_pose.MultiCameraPoseEstimation(
                    name=f"MultiCameraPoseEstimation_track{index}_calibrationframe",
                    description=(
                        f"3D pose of {animal} in the calibration frame, the frame of the camera extrinsics of "
                        f"this file, from the lab's points3d.h5. MultiCameraPoseEstimation_track{index} holds the "
                        f"same pose in the arena frame, with the 2D pose of each camera."
                    ),
                    pose_estimation_series=node_series(
                        nodes=nodes,
                        points=calibration_frame[:, index],
                        unit=metadata["pose_3d"]["unit"],
                        reference_frame=metadata["pose_3d"]["calibration_reference_frame"],
                        rate=rate,
                        description=f"{{node}} of {animal} in 3D, in the calibration frame.",
                    ),
                    skeleton=skeleton,
                    source_software=source_software,
                )
            )
    for series in scores:
        behavior.add(series)

    for camera, path in predictions.items():
        side_tracks, provenance = read_slp_tracks(path=path, nodes=nodes)
        reach = max(
            (track.first_frame + track.points.shape[0] for track in side_tracks if track is not None), default=0
        )
        if reach > videos[camera].frame_count:
            outcome.warnings.append(
                f"Camera {camera}: the 2D predictions reach frame {reach - 1}, the video has "
                f"{videos[camera].frame_count} frames"
            )
        add_loose_tracks(
            behavior=behavior,
            tracks=side_tracks,
            frames=videos[camera].frame_count,
            label=recording_label(camera),
            nodes=nodes,
            rate=rate,
            why=SIDE_WHY,
            confidence_definition=SIDE_CONFIDENCE,
            score_columns=SIDE_SCORE_COLUMNS,
            camera=cameras[camera],
            skeleton=skeleton,
            software=software_of(provenance=provenance, defaults=metadata["pose_2d_side"]),
        )
    if "aligned_cage_points3d.h5" in products:
        behavior.add(arena_landmarks(products["aligned_cage_points3d.h5"]))
    write_nwbfile(nwbfile=nwbfile, path=nwb_path(ctx=ctx, subject=subject, session=session))


def convert_slap_session(*, session_dir: Path, ctx: Context) -> SessionOutcome:
    session = slap_session_label(session_dir.name)
    counts = read_slap_counts(session_id=session_dir.name, ctx=ctx)
    subject = slap_cohort_label(counts)
    outcome = SessionOutcome(session_id=session_dir.name, status="converted", subject=subject)
    if scans_path(ctx=ctx, subject=subject, session=session).exists() and not ctx.overwrite:
        outcome.status = "skipped"
        return outcome

    calibration = only_match(directory=session_dir, pattern="calibration.toml", what="calibration")
    cameras = sorted(path.name for path in session_dir.iterdir() if path.is_dir())
    if not cameras:
        raise SourceDataError("No camera folders")

    handled: set[Path] = set()
    videos: dict[str, CameraVideo] = {}
    calibrations: dict[str, dict[str, Any]] = {}
    camera_files: dict[str, dict[str, Path]] = {kind: {} for kind in SLAP_CAMERA_PRODUCTS}
    for camera in cameras:
        camera_dir = session_dir / camera
        video = only_match(directory=camera_dir, pattern="*_h264_CRF20_denoised.mp4", what="video")
        match = re.match(rf"{re.escape(camera)}-(\d{{14}})-", video.name)
        timestamp = slap_session_label(match.group(1)) if match else None
        block = camera_calibration_block(calibration_path=calibration, camera=camera, ctx=ctx)
        calibrations[camera] = block["Parameters"]
        extra = {"DevicePosition": camera, "SourceTimestamp": timestamp, "CameraCalibration": block}
        videos[camera] = emit_video(
            ctx=ctx, source=video, subject=subject, session=session, camera=camera, extra=extra, outcome=outcome
        )
        handled.add(video)

        for kind, patterns in SLAP_CAMERA_PRODUCTS.items():
            read = optional_match(directory=camera_dir, pattern=patterns["read"])
            same = optional_match(directory=camera_dir, pattern=patterns["same"]) if "same" in patterns else None
            handled.update(path for path in (read, same) if path is not None)
            if read is not None:
                camera_files[kind][camera] = read
            elif same is not None:
                raise SourceDataError(
                    f"Camera {camera} has {same.name} without the analysis file the NWB is written from"
                )

    all_videos = [videos[camera] for camera in cameras]
    products: dict[str, Path] = {}
    for name in [*SLAP_SESSION_POSE, *SLAP_SESSION_CALIBRATION]:
        source = session_dir / name
        if not source.is_file():
            outcome.warnings.append(f"No {name}")
            continue
        handled.add(source)
        products[name] = source
        if name in SLAP_SESSION_CALIBRATION:
            label = SLAP_SESSION_CALIBRATION[name]
            entities = f"_desc-{label}" if label else ""
            emit_derivative(
                ctx=ctx, subject=subject, session=session, entities=entities, suffix="calibration", sources=[source]
            )

    sheet_row = ctx.session_sheet.get(session_dir.name)
    if sheet_row is None:
        outcome.warnings.append("Session is not in the master sheet, so its animal counts are unknown")
        sheet_row = {}
    acq_time = iso_from_label(session)
    present = [
        ctx.dataset["coat_groups"][column.removesuffix("_mice")] for column in SLAP_COAT_COLUMNS if counts[column]
    ]
    outcome.session_row = {
        "session_id": f"ses-{session}",
        "acq_time": acq_time,
        "source_session": session_dir.name,
        **{column: sheet_row.get(column, "") for column in SLAP_SHEET_COLUMNS},
        "age_range": span_age_ranges([group["age_range"] for group in present]),
        "notes": ctx.dataset.get("session_notes", {}).get(session_dir.name, ""),
    }
    outcome.participant_row = {
        "participant_id": f"sub-{subject}",
        "species": ctx.settings["species"],
        **strain_fields(present),
        "genotype": "; ".join(dict.fromkeys(group["genotype"] for group in present)),
        "animals": sum(counts.values()),
        **counts,
    }
    with NWB_LOCK:
        write_slap_nwb(
            ctx=ctx,
            subject=subject,
            session=session,
            acq_time=acq_time,
            counts=counts,
            products=products,
            proofread=camera_files["proofread"],
            predictions=camera_files["predictions"],
            reprojections=camera_files["reprojections"],
            videos=videos,
            calibrations=calibrations,
            outcome=outcome,
        )
        gc.collect()
    report_leftovers(session_dir=session_dir, handled=handled, outcome=outcome, ctx=ctx)
    write_scans(ctx=ctx, subject=subject, session=session, videos=all_videos, acq_time=acq_time)
    return outcome


# ---------------------------------------------------------------------------
# Derivative sidecars
# ---------------------------------------------------------------------------
#
# The calibration files are the only native files left beside the NWB. One sidecar at the derivative's
# root describes them all, by the BIDS inheritance principle: BIDS allows one applicable sidecar per
# directory level, and a desc-<label>_calibration.json beside it would apply to the same files.

DYAD_DERIVATIVE_SIDECARS = {
    "calibration.json": {
        "Description": (
            "Camera calibration in anipose/sleap-anipose format. Without a desc entity: the cameras' "
            "intrinsics, distortion and extrinsics. desc-board: the ChArUco board used. desc-detections: "
            "the board corners detected, triangulated and reprojected during the calibration."
        )
    },
}

SLAP_DERIVATIVE_SIDECARS = {
    "calibration.json": {
        "Description": (
            "Camera calibration. Without a desc entity: the cameras' intrinsics, distortion and extrinsics, "
            "in anipose format. desc-arena: the transform from the calibration frame to the arena."
        )
    },
}


# ---------------------------------------------------------------------------
# Layout registry
# ---------------------------------------------------------------------------

LAYOUTS = {
    "mouse-dyad": {
        "session_glob": "sessions/*",
        "convert": convert_dyad_session,
        "session_columns": DYAD_SESSION_COLUMNS,
        "participant_columns": DYAD_PARTICIPANT_COLUMNS,
        "derivative_sidecars": DYAD_DERIVATIVE_SIDECARS,
    },
    "slap": {
        "session_glob": "sessions/*/*",
        "convert": convert_slap_session,
        "session_columns": SLAP_SESSION_COLUMNS,
        "participant_columns": SLAP_PARTICIPANT_COLUMNS,
        "derivative_sidecars": SLAP_DERIVATIVE_SIDECARS,
    },
}

COLUMN_DESCRIPTIONS = {
    "participant_id": "One row per subject directory.",
    "species": "Binomial species name.",
    "strain": (
        "Name of the mouse strain or strains of the animals in the subject. ' or ' joins two strains the "
        "lab's records do not tell apart, and '; ' separates the coat-color groups of a cohort. Esr1-flox "
        "is, in the lab's words, the most likely line of the agouti mice."
    ),
    "strain_supplier": "Supplier of each strain, in the order of the strain column.",
    "strain_supplier_code": (
        "The supplier's catalog code for each strain, in the order of the strain column. n/a for a line "
        "bred in the lab's colony."
    ),
    "genotype": "Genotype or genotypes of the animals in the subject, as the lab reports them.",
    "male_genotype": "Genotype of the male, as the lab reports it.",
    "female_genotype": "Genotype of the female, as the lab reports it.",
    "male_manipulation": "Experimental manipulation of the male before the recordings, or none.",
    "female_manipulation": "Experimental manipulation of the female before the recordings, or none.",
    "male_date_of_birth": "Date of birth of the male, as the lab reports it.",
    "female_date_of_birth": "Date of birth of the female, as the lab reports it.",
    "male_age": "Age of the male on the day of the session, as an ISO 8601 duration in days.",
    "female_age": "Age of the female on the day of the session, as an ISO 8601 duration in days.",
    "age_range": (
        "Age range of the animals in the session, youngest/oldest, as ISO 8601 durations in weeks. It is a "
        "range because the lab has only estimated dates of birth, and describes the mice as about 10 weeks "
        "old. It spans the ranges of the strain groups present, each covering that group's estimated age "
        "over the recording days of 2022-10-07 to 2022-10-30."
    ),
    "male_id": "Animal ID of the male of the pair.",
    "female_id": "Animal ID of the female of the pair.",
    "male_track_name": "The male's track name in the 3D file, <animal ID>_<number of tail marks>.",
    "female_track_name": "The female's track name in the 3D file, <animal ID>_<number of tail marks>.",
    "session_id": "Session label.",
    "acq_time": "Start of acquisition, local time of the acquisition computer. The source carries no timezone.",
    "source_session": "Name of the session folder in the lab's deposit.",
    "experimental_code": "The lab's code for the session, verbatim. Its meaning is not documented.",
    "frame_rate": "Recording frame rate stored in the 3D file, in Hz.",
    "pose3d_frame_count": "Frames in the 3D file. It can be a few frames shorter than the videos.",
    "calibration": "Name of the calibration file the session uses.",
    "notes": "Known issues with the session, from the lab README and dataset card.",
    "animals": "Number of mice in the arena, from the lab's master sheet.",
    "white_mice": "Number of white mice, from the lab's master sheet.",
    "agouti_mice": "Number of agouti mice, from the lab's master sheet.",
    "black_mice": "Number of black mice, from the lab's master sheet.",
    "obstacle_rating": (
        "The lab's rating of the enrichment in the arena, 0 to 5, verbatim from the master sheet. The preprint "
        "lists six levels: none, interactive planar, single animal with one vertical object, multiple animals "
        "with one vertical object, multiple animals with several vertical objects, and multiple animals with "
        "several vertical and opaque objects. That the numbers follow this order is not stated."
    ),
    "bedding": "Bedding color, from the lab's master sheet.",
    "difficulty": "The lab's difficulty rating, from the number of animals and the enrichment objects.",
    "frames": "Frames per camera, from the lab's master sheet.",
    "duration": "Duration as the lab's master sheet gives it, in minutes. Blank for six sessions.",
}


def column_sidecar(columns: list[str], /) -> dict[str, Any]:
    sidecar = {column: {"Description": COLUMN_DESCRIPTIONS[column]} for column in columns}
    return sidecar


# ---------------------------------------------------------------------------
# Dataset-level files
# ---------------------------------------------------------------------------


def readme_text(*, title: str, ctx: Context, body: list[str]) -> str:
    lines = [title, "", ctx.dataset["description"], "", *body]
    issues = ctx.dataset.get("known_issues", [])
    if issues:
        lines += ["", "Known issues", ""] + [f"- {issue}" for issue in issues]
    text = "\n".join(lines) + "\n"
    return text


MICE_DIRECTORY = "sourcedata"

DYAD_MICE_COLUMNS = {
    "mouse_id": "Animal ID, as in the lab's subject table and the first part of each track name.",
    "species": "Binomial species name.",
    "strain": "Name of the mouse strain.",
    "strain_supplier": "Supplier of the strain. All nine animals were bred in the lab's colony.",
    "strain_supplier_code": "The supplier's catalog code for the strain. n/a for the lab's own colony.",
    "genotype": "Genotype, as the lab reports it.",
    "manipulation": "Experimental manipulation before the recordings, as the lab reports it, or none.",
    "sex": "Sex, from the lab's subject table. It agrees with the track order of every session.",
    "coat_color": "Coat color, from the lab's subject table.",
    "date_of_birth": "Date of birth, as the lab reports it.",
    "age_first_session": "Age on the day of the animal's first session, as an ISO 8601 duration in days.",
    "age_last_session": "Age on the day of the animal's last session, as an ISO 8601 duration in days.",
    "session_count": "Number of sessions the animal is in, from the lab's subject table.",
    "first_session": "Date of the animal's first session, YYYYMMDD.",
    "last_session": "Date of the animal's last session, YYYYMMDD.",
}

SLAP_MICE_COLUMNS = {
    "mouse_id": (
        "A placeholder, not an animal ID. The lab gave the mice no IDs and cannot recover which animals "
        "were in which session. Each row stands for one mouse of one coat color present on one day, named "
        "<date><color><number>. Mice were not matched by ID across days, so each day's mice are listed "
        "separately, and a mouse of the same color on another day may be the same animal. The number of "
        "rows for a day and color is the largest number of mice of that color seen together in one "
        "session that day, so it is the fewest mice the sessions require, not a count of the animals used."
    ),
    "species": "Binomial species name.",
    "date": "The day the mouse was recorded, YYYY-MM-DD.",
    "coat_color": "Coat color as the lab's session table names it: white, agouti or black.",
    "strain": (
        "Name of the strain of the coat-color group, as the lab reports it. Black mice are C57BL/6J. White "
        "mice are CD-1 or BALB/c, which are both albino and which the session table does not tell apart. "
        "Agouti mice are, in the lab's words, most likely its Esr1-flox line."
    ),
    "strain_supplier": "Supplier of each strain, in the order of the strain column.",
    "strain_supplier_code": (
        "The supplier's catalog code for each strain, in the order of the strain column. n/a for the "
        "agouti line, which was bred in the lab's colony."
    ),
    "strain_url": (
        "The supplier's page for the strain, as the lab gave it. Two links separated by a space are the two "
        "strains the white group may be. n/a for the agouti line, which was bred in-house."
    ),
    "genotype": (
        "Genotype of the coat-color group, as the lab reports it. The agouti mice are potentially "
        "Esr1-flox, which has no effect without a Cre cross."
    ),
    "sex": (
        "U (unknown), a placeholder. The lab reports that one mouse was female and the rest male, without "
        "saying which sessions she is in."
    ),
    "age": (
        "Age range of the coat-color group, youngest/oldest, as ISO 8601 durations in weeks. It is a range "
        "because the lab has only estimated dates of birth, and describes the mice as about 10 weeks old. "
        "It covers the group's estimated age over the recording days of 2022-10-07 to 2022-10-30."
    ),
    "session_count": "Number of sessions that day with at least this many mice of this color.",
}


def session_date(text: str, /) -> str:
    """``20250827`` becomes ``2025-08-27``."""
    date = f"{text[0:4]}-{text[4:6]}-{text[6:8]}"
    return date


def dyad_mice_rows(*, ctx: Context) -> list[dict[str, Any]]:
    rows = []
    for animal, row in sorted(ctx.lab_tables.get("subjects", {}).items()):
        born = row.get("date_of_birth", "")
        ages = {
            f"age_{which}_session": iso_age(born=born, on=session_date(row[f"{which}_session"])) if born else ""
            for which in ("first", "last")
        }
        rows.append(
            {
                "mouse_id": animal,
                "species": ctx.settings["species"],
                "strain": clean_lab_value(row.get("strain")),
                "strain_supplier": ctx.dataset["strain_supplier"],
                "strain_supplier_code": ctx.dataset["strain_supplier_code"],
                "genotype": clean_lab_value(row.get("genotype")),
                "manipulation": clean_lab_value(row.get("manipulation")),
                "sex": row.get("sex", ""),
                "coat_color": clean_lab_value(row.get("coat_color")),
                "date_of_birth": born,
                **ages,
                "session_count": row.get("n_sessions", ""),
                "first_session": row.get("first_session", ""),
                "last_session": row.get("last_session", ""),
            }
        )
    return rows


def slap_mice_rows(*, ctx: Context) -> list[dict[str, Any]]:
    """One placeholder row per mouse the sessions of a day require, per coat color."""
    per_day: dict[tuple[str, str], list[int]] = {}
    for session_id, row in ctx.lab_tables.get("sessions", {}).items():
        date = iso_from_label(slap_session_label(session_id))[:10]
        for column in SLAP_COAT_COLUMNS:
            per_day.setdefault((date, column.removesuffix("_mice")), []).append(int(row[column]))
    rows = []
    for (date, color), counts in sorted(per_day.items()):
        group = ctx.dataset["coat_groups"][color]
        for number in range(1, max(counts) + 1):
            rows.append(
                {
                    "mouse_id": f"{date.replace('-', '')}{color}{number}",
                    "species": ctx.settings["species"],
                    "date": date,
                    "coat_color": color,
                    **strain_fields([group]),
                    "strain_url": " ".join(group["strain_url"]),
                    "genotype": group["genotype"],
                    "sex": ctx.dataset["mouse_sex"],
                    "age": "/".join(group["age_range"]),
                    "session_count": sum(count >= number for count in counts),
                }
            )
    return rows


def write_mice(*, ctx: Context) -> None:
    """The individual animals, beside the raw dataset whose subjects are pairs or cohorts of them."""
    if ctx.dataset["layout"] == "mouse-dyad":
        columns, rows = DYAD_MICE_COLUMNS, dyad_mice_rows(ctx=ctx)
    else:
        columns, rows = SLAP_MICE_COLUMNS, slap_mice_rows(ctx=ctx)
    if not rows:
        return
    directory = ctx.output_dir / MICE_DIRECTORY
    write_tsv(path=directory / "mice.tsv", columns=list(columns), rows=rows)
    write_json(path=directory / "mice.json", data={name: {"Description": text} for name, text in columns.items()})


def write_dataset_files(*, ctx: Context) -> None:
    settings, dataset, output = ctx.settings, ctx.dataset, ctx.output_dir
    name = dataset["name"]
    generator = {
        "Name": "convert_luc3d_to_bids.py",
        "Version": __version__,
        "CodeURL": CODE_URL,
    }
    common = {
        "BIDSVersion": settings["bids_version"],
        "License": settings["license"],
        "Authors": settings["authors"],
        "Funding": settings["funding"],
        "EthicsApprovals": settings["ethics_approvals"],
        "ReferencesAndLinks": settings["references"],
    }

    write_json(
        path=output / "dataset_description.json",
        data={"Name": name, "DatasetType": "study", **common, "GeneratedBy": [generator]},
    )
    # The study root is also the dandiset root, where `dandi upload` needs a dandiset.yaml. `dandi validate`
    # reports that file as not part of BIDS unless the study ignores it.
    (output / ".bidsignore").write_text("dandiset.yaml\n")
    (output / "README").write_text(
        readme_text(
            title=f"{name} (BIDS study dataset)",
            ctx=ctx,
            body=[
                "Layout",
                "",
                "- sourcedata/rawbids/ holds the videos as a BEP047 raw BIDS dataset. Its subjects are pairs",
                "  or cohorts of mice. sourcedata/mice.tsv lists the individual mice.",
                "- derivatives/pipeline-luc3d/ holds one NWB file per session with its 2D and 3D pose, the",
                "  camera calibration files, the SLEAP models and the pose skeleton.",
                "- docs/ holds the lab's own README, manifest, quality tables and subject tables, which describe",
                "  the videos and the pose alike.",
                "",
                f"Institution: {dataset['institution']}",
                f"Housing: {settings['housing']}",
            ],
        )
    )

    raw = output / RAW_DATASET
    write_json(
        path=raw / "dataset_description.json",
        data={
            "Name": f"{name} videos",
            "DatasetType": "raw",
            **common,
            "ReferencesAndLinks": [*settings["references"], settings["bep047_reference"]],
            "GeneratedBy": [
                {**generator, "Description": "Places the videos under BEP047 names. Media metadata via ffprobe."}
            ],
        },
    )
    (raw / "README").write_text(
        readme_text(
            title=f"{name} videos",
            ctx=ctx,
            body=[
                "One video per camera per session, copied unmodified. The recording entity names the camera.",
                "Each video's sidecar holds what ffprobe measures of it, the camera's calibration block, the",
                "source file name and the timestamp in that name (SourceTimestamp).",
                "What every video shares, the camera model, StartTime and how the cameras are synchronized, is",
                "in video.json at this root. By the BIDS inheritance principle it applies to every video.",
                "scans.json and sessions.json here likewise describe the columns of every scans.tsv and",
                "sessions.tsv. The animals of each session are listed in the sessions.tsv of its subject.",
            ],
        )
    )
    shared_video = {"StartTime": 0, **settings.get("camera", {}), "Synchronization": dataset["synchronization"]}
    if "source_encoding" in dataset:
        shared_video["SourceEncoding"] = dataset["source_encoding"]
    write_json(path=raw / "video.json", data=shared_video)
    write_json(path=raw / "scans.json", data=SCANS_SIDECAR)

    root = output / DERIVATIVE_DATASET
    pipeline = [step for steps in dataset["generated_by"].values() for step in steps]
    write_json(
        path=root / "dataset_description.json",
        data={
            "Name": f"{name} pose",
            "DatasetType": "derivative",
            **common,
            "GeneratedBy": [*pipeline, generator],
            "SourceDatasets": [{"URL": f"../../{RAW_DATASET}/"}],
            "DatasetLinks": {RAW_LINK_NAME: f"../../{RAW_DATASET}"},
        },
    )
    # BIDS has no rule for these files. As OpenNeuroDerivatives datasets do, the derivative lists them in
    # a .bidsignore at its own root, the only level where the validator would otherwise reject them.
    (root / ".bidsignore").write_text(
        "/models\n/mouse_skeleton.toml\n*_pose.*\n*_calibration.*\n/calibration.json\n*.nwb\n"
    )
    for sidecar_name, sidecar in LAYOUTS[dataset["layout"]]["derivative_sidecars"].items():
        write_json(path=root / sidecar_name, data=sidecar)
    (root / "README").write_text(
        readme_text(
            title=f"{name} pose",
            ctx=ctx,
            body=[
                "One NWB file per session, sub-<subject>_ses-<session>_behavior+image.nwb, holds the session's",
                "pose with the ndx-pose extension: each animal's 3D pose, its 2D pose in every camera, SLEAP's",
                "scores, the cameras with their calibration, and links to the videos in sourcedata/rawbids/.",
                "Every value keeps the float64 precision of the lab's file it comes from. The NWB replaces the",
                "lab's per-camera SLEAP files and its 3D files, which stay in the incoming deposit.",
                "",
                "The camera calibration files stay beside each NWB file in their native formats and bytes.",
                "models/ holds the SLEAP models and mouse_skeleton.toml the skeleton, both verbatim.",
                "calibration.json at this root describes every calibration file below it, by the BIDS",
                "inheritance principle.",
                "",
                "None of these files is part of the BIDS specification, so the .bidsignore here lists them.",
            ],
        )
    )


def copy_tree(*, source: Path, destination: Path, ctx: Context) -> int:
    count = 0
    for path in sorted(source.rglob("*")):
        if path.is_file():
            target = destination / path.relative_to(source)
            place_file(source=path, destination=target, link=ctx.link, overwrite=ctx.overwrite)
            count += 1
    return count


def place_document(*, source: Path, directory: Path) -> None:
    """Copy one of the lab's documents. A table is written as TSV, the BIDS tabular format, with n/a in
    the empty cells of its rows, as BIDS requires. A blank last column otherwise ends each line in a bare
    tab, which viewers that trim lines read as one column short. The header stays as the lab wrote it."""
    directory.mkdir(parents=True, exist_ok=True)
    if source.suffix == ".csv":
        with source.open(newline="") as stream:
            rows = list(csv.reader(stream))
        writer_options = {}
    elif source.suffix == ".tsv":
        with source.open(newline="") as stream:
            rows = list(csv.reader(stream, delimiter="\t", quoting=csv.QUOTE_NONE))
        writer_options = {"quoting": csv.QUOTE_NONE}
    else:
        shutil.copyfile(source, directory / source.name)
        return
    filled = rows[:1] + [[cell if cell != "" else "n/a" for cell in row] for row in rows[1:]]
    with (directory / f"{source.stem}.tsv").open("w", newline="") as stream:
        csv.writer(stream, delimiter="\t", lineterminator="\n", **writer_options).writerows(filled)


def lab_readme_preface(*, ctx: Context) -> str:
    """A note heading the lab's README, which describes the collection as the lab deposited it."""
    dataset = ctx.dataset
    sentences = [
        f"This is the lab's own README for {dataset['name']}, unchanged below the line.",
        f"It describes the collection as the lab deposited it, at `{dataset['source']}/`.",
        f"In this BIDS study the videos are under `{RAW_DATASET}/`,",
        f"and the pose, calibration and models under `{DERIVATIVE_DATASET}/`.",
        f"The lab's tables are TSV files in this `{STUDY_DOCUMENTS_DIRECTORY}/` folder,",
        "with empty cells written as `n/a`.",
        "The `README` at the study root describes this layout.",
    ]
    excluded = sorted(dataset.get("excluded_sessions", {}))
    if excluded:
        sentences.append(f"Not converted, as the lab excluded them from its release: {', '.join(excluded)}.")
    paragraph = textwrap.fill(
        " ".join(sentences), width=100, initial_indent="> ", subsequent_indent="> ", break_on_hyphens=False
    )
    text = paragraph + "\n\n---\n\n"
    return text


def place_lab_readme(*, source: Path, directory: Path, ctx: Context) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    text = lab_readme_preface(ctx=ctx) + source.read_text()
    (directory / source.name).write_text(text)


def copy_collection_files(*, ctx: Context) -> list[str]:
    """Documents and models. Returns the collection-level files no rule covers."""
    handled = {"sessions", "models"}
    for name in ctx.dataset["documents"]:
        source = ctx.collection_dir / name
        handled.add(name)
        if source.is_file():
            directory = DERIVATIVE_DOCUMENTS_DIRECTORY if name in DERIVATIVE_DOCUMENTS else STUDY_DOCUMENTS_DIRECTORY
            if name == LAB_README:
                place_lab_readme(source=source, directory=ctx.output_dir / directory, ctx=ctx)
            else:
                place_document(source=source, directory=ctx.output_dir / directory)
        else:
            print(f"  document not found: {name}")
    for path in ctx.lab_table_paths:
        place_document(source=path, directory=ctx.output_dir / STUDY_DOCUMENTS_DIRECTORY)
    models = ctx.collection_dir / "models"
    if models.is_dir():
        count = copy_tree(source=models, destination=ctx.output_dir / DERIVATIVE_DATASET / "models", ctx=ctx)
        print(f"  models: {count} files")
    ignored = sorted(path.name for path in ctx.collection_dir.iterdir() if path.name not in handled)
    return ignored


def write_tables(*, ctx: Context, outcomes: list[SessionOutcome]) -> None:
    layout = LAYOUTS[ctx.dataset["layout"]]
    raw = ctx.output_dir / RAW_DATASET
    converted = [outcome for outcome in outcomes if outcome.status == "converted"]

    participants = {outcome.participant_row["participant_id"]: outcome.participant_row for outcome in converted}
    if participants or not (raw / "participants.tsv").exists():
        merge_tsv(
            path=raw / "participants.tsv",
            key="participant_id",
            columns=layout["participant_columns"],
            rows=list(participants.values()),
        )
    write_json(path=raw / "participants.json", data=column_sidecar(layout["participant_columns"]))

    by_subject: dict[str, list[dict[str, Any]]] = {}
    for outcome in converted:
        by_subject.setdefault(outcome.subject, []).append(outcome.session_row)
    for subject, rows in by_subject.items():
        directory = raw / f"sub-{subject}"
        merge_tsv(
            path=directory / f"sub-{subject}_sessions.tsv",
            key="session_id",
            columns=layout["session_columns"],
            rows=rows,
        )
    # Every subject's sessions.tsv has the same columns, so one sidecar at the root describes them all.
    write_json(path=raw / "sessions.json", data=column_sidecar(layout["session_columns"]))


# ---------------------------------------------------------------------------
# Batch
# ---------------------------------------------------------------------------


def resolve_worker_count(*, requested: int | None, task_count: int) -> int:
    available = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    workers = max(1, min(requested or available, task_count))
    return workers


def read_session_sheet(*, ctx_dataset: dict[str, Any], collection_dir: Path) -> dict[str, dict[str, str]]:
    name = ctx_dataset.get("session_sheet")
    if not name or not (collection_dir / name).is_file():
        return {}
    with (collection_dir / name).open(newline="") as stream:
        sheet = {row["session"]: row for row in csv.DictReader(stream, delimiter="\t")}
    return sheet


def read_lab_tables(
    *, dataset: dict[str, Any], config_dir: Path, table_paths: list[Path] | None
) -> tuple[dict[str, dict[str, dict[str, str]]], list[Path]]:
    """Tables the lab sent after the deposit, keyed by their first column.

    They sit beside the config. Dispatch passes them as ``--tables`` too, so that it hashes them and an
    edit forces a reprocess. A table the config names must then be among the paths given.
    """
    given = {path.name: path for path in table_paths or []}
    tables, paths = {}, []
    for name, file_name in (dataset.get("lab_tables") or {}).items():
        if table_paths is not None and file_name not in given:
            raise SystemExit(f"The config names the lab table {file_name}, which --tables does not list")
        path = given.get(file_name, config_dir / file_name)
        with path.open(newline="") as stream:
            reader = csv.DictReader(stream, delimiter="\t")
            key = reader.fieldnames[0]
            tables[name] = {row[key]: row for row in reader}
        paths.append(path)
    return tables, paths


def read_quality_frames(collection_dir: Path, /) -> dict[tuple[str, str], int]:
    """Frame counts the lab measured per session and camera, to cross-check ours against."""
    path = collection_dir / "qc_views.csv"
    if not path.is_file():
        return {}
    frames = {}
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            if row.get("video_nb_frames"):
                frames[(row["session"], row["camera"])] = int(float(row["video_nb_frames"]))
    return frames


def convert_one(*, session_dir: Path, ctx: Context) -> SessionOutcome:
    convert = LAYOUTS[ctx.dataset["layout"]]["convert"]
    try:
        outcome = convert(session_dir=session_dir, ctx=ctx)
    except PendingSession as error:
        outcome = SessionOutcome(session_id=session_dir.name, status="pending", reason=str(error))
    except Exception as error:  # noqa: BLE001 - one bad session must not stop the batch
        traceback.print_exc()
        outcome = SessionOutcome(
            session_id=session_dir.name, status="failed", reason=f"{type(error).__name__}: {error}"
        )
    return outcome


def convert_dataset(
    *,
    incoming_dir: Path,
    standardized_dir: Path,
    config_path: Path,
    dataset_key: str,
    overwrite: bool = False,
    jobs: int | None = None,
    link: str = "copy",
    ffprobe_bin: str = "ffprobe",
    results_path: Path | None = None,
    table_paths: list[Path] | None = None,
) -> int:
    settings = yaml.safe_load(config_path.read_text())
    if dataset_key not in settings["datasets"]:
        raise SystemExit(f"Unknown dataset {dataset_key!r}. Choices: {sorted(settings['datasets'])}")
    dataset = settings["datasets"][dataset_key]
    layout = LAYOUTS[dataset["layout"]]
    collection_dir = incoming_dir / dataset["source"]

    session_dirs = sorted(path for path in collection_dir.glob(layout["session_glob"]) if path.is_dir())
    if not session_dirs:
        print(f"No sessions found under {collection_dir}. Nothing to do.")
        if results_path is not None:
            write_json(path=results_path, data={"pending": {}, "failed": {}})
        return 0

    lab_tables, lab_table_paths = read_lab_tables(
        dataset=dataset, config_dir=config_path.parent, table_paths=table_paths
    )
    excluded = dataset.get("excluded_sessions") or {}
    for session_dir in session_dirs:
        if session_dir.name in excluded:
            print(f"  excluded [{session_dir.name}] {excluded[session_dir.name]}")
    session_dirs = [session_dir for session_dir in session_dirs if session_dir.name not in excluded]
    ctx = Context(
        settings=settings,
        dataset=dataset,
        dataset_key=dataset_key,
        collection_dir=collection_dir,
        output_dir=standardized_dir,
        ffprobe_bin=ffprobe_bin,
        link=link,
        overwrite=overwrite,
        skeleton=load_skeleton(collection_dir / "mouse_skeleton.toml"),
        session_sheet=read_session_sheet(ctx_dataset=dataset, collection_dir=collection_dir),
        quality_frames=read_quality_frames(collection_dir),
        lab_tables=lab_tables,
        lab_table_paths=lab_table_paths,
    )
    standardized_dir.mkdir(parents=True, exist_ok=True)
    print(f"{dataset['name']}: {len(session_dirs)} sessions under {collection_dir}")
    write_dataset_files(ctx=ctx)
    write_mice(ctx=ctx)
    ignored_top = copy_collection_files(ctx=ctx)

    workers = resolve_worker_count(requested=jobs, task_count=len(session_dirs))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(convert_one, session_dir=session_dir, ctx=ctx) for session_dir in session_dirs]
        progress = tqdm.tqdm(concurrent.futures.as_completed(futures), total=len(futures), unit="session")
        outcomes = [future.result() for future in progress]
    outcomes.sort(key=lambda outcome: outcome.session_id)
    write_tables(ctx=ctx, outcomes=outcomes)

    counts = {status: sum(outcome.status == status for outcome in outcomes) for status in STATUSES}
    print(", ".join(f"{count} {status}" for status, count in counts.items()))
    for outcome in outcomes:
        for warning in outcome.warnings:
            print(f"  warning [{outcome.session_id}] {warning}")
        if outcome.status in ("pending", "failed"):
            print(f"  {outcome.status} [{outcome.session_id}] {outcome.reason}")
    ignored = [f"{name} (collection level)" for name in ignored_top]
    ignored += [path for outcome in outcomes for path in outcome.ignored]
    if ignored:
        print(f"Ignored {len(ignored)} source files that no mapping rule covers:")
        for path in ignored:
            print(f"  {path}")

    pending = {outcome.session_id: outcome.reason for outcome in outcomes if outcome.status == "pending"}
    failed = {outcome.session_id: outcome.reason for outcome in outcomes if outcome.status == "failed"}
    if results_path is not None:
        write_json(path=results_path, data={"pending": pending, "failed": failed})
    exit_code = 1 if pending or failed else 0
    return exit_code


STATUSES = ("converted", "skipped", "pending", "failed")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--input", type=Path, required=True, help="Incoming dandiset directory")
    parser.add_argument("--output", type=Path, required=True, help="Standardized dandiset directory (the study root)")
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("config.yaml"))
    parser.add_argument("--dataset", required=True, help="Dataset key in the config (mouse-dyad-10m or slap-2m)")
    parser.add_argument("--overwrite", action="store_true", help="Reconvert sessions that already have output")
    parser.add_argument("--jobs", type=int, default=None, help="Parallel sessions (default: one per CPU)")
    parser.add_argument("--link", choices=["copy", "hardlink", "symlink"], default="copy", help="How to place files")
    parser.add_argument("--ffprobe", default="ffprobe", help="Path to the ffprobe executable")
    parser.add_argument("--results", type=Path, default=None, help="Write the sessions left unconverted to this JSON")
    parser.add_argument(
        "--tables", type=Path, nargs="+", default=None, help="The lab tables the config names (default: beside it)"
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None, /) -> int:
    args = build_arg_parser().parse_args(argv)
    exit_code = convert_dataset(
        incoming_dir=args.input,
        standardized_dir=args.output,
        config_path=args.config,
        dataset_key=args.dataset,
        overwrite=args.overwrite,
        jobs=args.jobs,
        link=args.link,
        ffprobe_bin=args.ffprobe,
        results_path=args.results,
        table_paths=args.tables,
    )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
