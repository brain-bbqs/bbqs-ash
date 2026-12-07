#!/usr/bin/env python3
"""Convert Chang-lab dyadic recordings into a partial-friendly BEP047 tree."""

from __future__ import annotations

import argparse
import csv
import dataclasses
import datetime
import fractions
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
import zoneinfo
from collections import defaultdict
from pathlib import Path
from typing import Any

import h5py
import numpy
import tqdm
import yaml

VERSION = "0.2.0"
SESSION_PATTERN = re.compile(r"^(?P<date>\d{8})_(?P<animal1>[^_]+)_(?P<animal2>[^_]+)$")
VIDEO_PATTERN = re.compile(r"Camera_(?P<camera>\d+)_(?P<serial>[^.]+)\.avi$", re.IGNORECASE)
NWB_TEXT = h5py.string_dtype()
EVENT_COLUMNS = [
    "onset",
    "duration",
    "trial_type",
    "trial_number",
    "value",
    "participant_id",
    "lever_id",
    "pull_or_release",
    "strain_gauge",
    "potentiometer",
    "furthest_potentiometer",
    "pump",
    "first_pull_id",
    "first_pull_animal",
    "rewarded",
    "task_type",
    "automated_lever_enabled_index",
    "pulltime_thres",
    "lever1_animal",
    "lever2_animal",
    "levers_initial_force",
    "levers_increased_force",
    "source_time",
    "time_reference",
    "source_file",
]


@dataclasses.dataclass(frozen=True)
class Participant:
    participant_id: str
    sex: str
    date_of_birth: str


@dataclasses.dataclass(frozen=True)
class Cohort:
    cohort_id: str
    participant_ids: tuple[str, ...]
    relationship: str


@dataclasses.dataclass(frozen=True)
class Session:
    cohort: Cohort
    session_label: str
    task_label: str
    source_paths: tuple[Path, ...]

    @property
    def subject_label(self) -> str:
        return self.cohort.cohort_id

    @property
    def prefix(self) -> str:
        return f"sub-{self.subject_label}_ses-{self.session_label}_task-{self.task_label}"


def sanitize_label(value: str, /) -> str:
    """Return a lowercase BIDS entity label containing only alphanumerics."""

    return re.sub(r"[^A-Za-z0-9]", "", value).lower()


def normalize_date(value: str, /) -> str:
    value = value.strip()
    for date_format in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y"):
        try:
            return datetime.datetime.strptime(value, date_format).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"unsupported date value: {value!r}")


def load_config(path: Path, /) -> dict[str, Any]:
    with path.open(encoding="utf-8") as stream:
        config = yaml.safe_load(stream)
    if not isinstance(config, dict):
        raise ValueError(f"configuration must be a mapping: {path}")
    return config


def read_rows(*, path: Path, delimiter: str) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream, delimiter=delimiter))


def load_participants(raw_dir: Path, /) -> tuple[dict[str, Participant], list[Cohort], Path | None]:
    normalized_path = raw_dir / "participants.tsv"
    legacy_path = raw_dir / "SubjectRecord.csv"
    participants: dict[str, Participant] = {}
    cohorts: list[Cohort] = []

    if normalized_path.exists():
        rows = read_rows(path=normalized_path, delimiter="\t")
        grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
        for row in rows:
            cohort_id = sanitize_label(row.get("cohort_id", ""))
            if not cohort_id:
                raise ValueError(f"missing cohort_id in {normalized_path}")
            grouped[cohort_id].append(row)
            participant_id = row.get("participant_id", "").removeprefix("sub-").strip()
            participants[participant_id] = Participant(
                participant_id=participant_id,
                sex=row.get("sex", "U").strip().upper() or "U",
                date_of_birth=normalize_date(row["date_of_birth"]),
            )
        for cohort_id, cohort_rows in sorted(grouped.items()):
            cohorts.append(
                Cohort(
                    cohort_id=cohort_id,
                    participant_ids=tuple(row["participant_id"].removeprefix("sub-").strip() for row in cohort_rows),
                    relationship=cohort_rows[0].get("relationship", "n/a").strip() or "n/a",
                )
            )
        return participants, cohorts, normalized_path

    if legacy_path.exists():
        for row in read_rows(path=legacy_path, delimiter=","):
            cohort_id = f"cohort{sanitize_label(row['Dyad'])}"
            member_ids: list[str] = []
            for position in ("1", "2"):
                participant_id = row[f"Animal {position} Name"].strip()
                member_ids.append(participant_id)
                participant = Participant(
                    participant_id=participant_id,
                    sex=row[f"Animal {position} Sex"].strip().upper(),
                    date_of_birth=normalize_date(row[f"Animal {position} DOB"]),
                )
                previous = participants.get(participant_id)
                if previous is not None and previous != participant:
                    raise ValueError(f"conflicting metadata for participant {participant_id}")
                participants[participant_id] = participant
            cohorts.append(
                Cohort(
                    cohort_id=cohort_id,
                    participant_ids=tuple(member_ids),
                    relationship=row.get("Relationship", "n/a").strip() or "n/a",
                )
            )
        return participants, cohorts, legacy_path

    return participants, cohorts, None


def derive_task_label(*, session_dir: Path, raw_dir: Path, default_task: str) -> str:
    if session_dir.parent == raw_dir:
        return sanitize_label(default_task) or "unknown"
    without_ordinal = re.sub(r"^\d+[^A-Za-z0-9]+", "", session_dir.parent.name)
    return sanitize_label(without_ordinal) or sanitize_label(default_task) or "unknown"


def discover_sessions(
    *, raw_dir: Path, cohorts: list[Cohort], default_task: str
) -> tuple[list[Session], dict[str, str]]:
    """Sessions grouped by cohort, date and task, plus each session folder that matches no cohort."""

    cohort_by_members = {frozenset(cohort.participant_ids): cohort for cohort in cohorts}
    grouped_paths: dict[tuple[str, str, str], list[Path]] = defaultdict(list)
    failures: dict[str, str] = {}

    for path in sorted(raw_dir.rglob("*")):
        if not path.is_dir():
            continue
        match = SESSION_PATTERN.fullmatch(path.name)
        if match is None:
            continue
        member_ids = frozenset((match.group("animal1"), match.group("animal2")))
        cohort = cohort_by_members.get(member_ids)
        if cohort is None:
            failures[path.name] = f"no cohort metadata matches session {path.relative_to(raw_dir)}"
            continue
        session_label = match.group("date")
        task_label = derive_task_label(session_dir=path, raw_dir=raw_dir, default_task=default_task)
        grouped_paths[(cohort.cohort_id, session_label, task_label)].append(path)

    cohorts_by_id = {cohort.cohort_id: cohort for cohort in cohorts}
    sessions = [
        Session(
            cohort=cohorts_by_id[cohort_id],
            session_label=session_label,
            task_label=task_label,
            source_paths=tuple(paths),
        )
        for (cohort_id, session_label, task_label), paths in sorted(grouped_paths.items())
    ]
    return sessions, failures


def recording_label(*, source: Path, index: int, serial_cameras: dict[str, int]) -> tuple[str, str]:
    """The BIDS recording label and device serial of one video.

    The camera number comes from the serial when ``config.yaml`` maps it, since the acquisition software's
    filename numbers changed between sessions and repeat within one (Q9).
    """

    match = VIDEO_PATTERN.search(source.name)
    if match is None:
        return f"camera{index}", "PROVISIONAL-unknown"
    serial = match.group("serial")
    camera = serial_cameras.get(serial, match.group("camera"))
    label = f"camera{sanitize_label(str(camera))}"
    return label, serial


def write_json(*, path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def format_cell(value: Any, /) -> str:
    if value is None or value == "":
        return "n/a"
    if isinstance(value, float):
        return f"{value:.9f}".rstrip("0").rstrip(".")
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    return str(value)


def write_tsv(*, path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({field: format_cell(row.get(field)) for field in fieldnames})


def split_listing(value: str | None, /) -> set[str]:
    if not value or value == "n/a":
        return set()
    return set(value.split(","))


def load_json(path: Path, /) -> Any:
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def session_files(session: Session, /) -> list[Path]:
    return sorted(path for source_path in session.source_paths for path in source_path.iterdir() if path.is_file())


def classify_json(path: Path, /) -> str | None:
    name = path.name.lower()
    if "_trialrecord_" in name:
        return "trial_record"
    if "_bhv_data_" in name:
        return "behavior"
    if "_lever_reading_" in name:
        return "lever"
    if "_session_info_" in name:
        return "session_info"
    if "_supp_data_" in name:
        return "supplemental"
    return None


def trial_offsets(behavior_rows: list[dict[str, Any]], /) -> dict[int, float]:
    grouped: dict[int, list[float]] = defaultdict(list)
    for row in behavior_rows:
        grouped[int(row["trial_number"])].append(float(row["time_points"]))
    offsets: dict[int, float] = {}
    current_offset = 0.0
    for trial_number in sorted(grouped):
        offsets[trial_number] = current_offset
        current_offset += max(grouped[trial_number])
    return offsets


def empty_event(*, source_file: str, source_time: Any, time_reference: str) -> dict[str, Any]:
    row = dict.fromkeys(EVENT_COLUMNS)
    row.update(
        {
            "duration": 0,
            "source_file": source_file,
            "source_time": source_time,
            "time_reference": time_reference,
        }
    )
    return row


def build_events(
    *, session: Session, json_files: list[Path]
) -> tuple[list[dict[str, Any]], dict[str, Any], list[Path]]:
    files_by_role: dict[str, list[Path]] = defaultdict(list)
    ignored: list[Path] = []
    for path in json_files:
        role = classify_json(path)
        if role is None:
            ignored.append(path)
        else:
            files_by_role[role].append(path)

    loaded: dict[str, list[Any]] = defaultdict(list)
    for role, paths in files_by_role.items():
        for path in paths:
            loaded[role].append(load_json(path))

    behavior_rows = [row for document in loaded["behavior"] for row in document]
    offsets = trial_offsets(behavior_rows)
    session_info_by_trial: dict[int, dict[str, Any]] = {}
    for document in loaded["session_info"]:
        for index, row in enumerate(document, start=1):
            session_info_by_trial[index] = row

    events: list[dict[str, Any]] = []
    for path, document in zip(files_by_role["trial_record"], loaded["trial_record"], strict=True):
        for source in document:
            trial_number = int(source["trial_number"])
            row = empty_event(
                source_file=path.name,
                source_time=source["trial_starttime"],
                time_reference="session",
            )
            row.update(
                {
                    "onset": float(source["trial_starttime"]),
                    "trial_type": "trial_record",
                    "trial_number": trial_number,
                    "participant_id": source.get("first_pull_animal"),
                    "first_pull_id": source.get("first_pull_id"),
                    "first_pull_animal": source.get("first_pull_animal"),
                    "rewarded": source.get("rewarded"),
                    "task_type": source.get("task_type"),
                    "automated_lever_enabled_index": source.get("automated_lever_enabled_index"),
                    "pulltime_thres": source.get("pulltime_thres"),
                }
            )
            info = session_info_by_trial.get(trial_number, {})
            for field in (
                "lever1_animal",
                "lever2_animal",
                "levers_initial_force",
                "levers_increased_force",
            ):
                row[field] = info.get(field)
            events.append(row)

    if not loaded["trial_record"]:
        for path, document in zip(files_by_role["session_info"], loaded["session_info"], strict=True):
            for trial_number, source in enumerate(document, start=1):
                row = empty_event(
                    source_file=path.name,
                    source_time=source["first_pull_time"],
                    time_reference="session",
                )
                row.update(
                    {
                        "onset": float(source["first_pull_time"]),
                        "trial_type": "session_info",
                        "trial_number": trial_number,
                        "task_type": source.get("task_type"),
                        "pulltime_thres": source.get("pulltime_thres"),
                        "lever1_animal": source.get("lever1_animal"),
                        "lever2_animal": source.get("lever2_animal"),
                        "levers_initial_force": source.get("levers_initial_force"),
                        "levers_increased_force": source.get("levers_increased_force"),
                    }
                )
                events.append(row)

    for path, document in zip(files_by_role["behavior"], loaded["behavior"], strict=True):
        for source in document:
            trial_number = int(source["trial_number"])
            source_time = float(source["time_points"])
            row = empty_event(source_file=path.name, source_time=source_time, time_reference="trial")
            row.update(
                {
                    "onset": offsets.get(trial_number, 0.0) + source_time,
                    "trial_type": "behavior_event",
                    "trial_number": trial_number,
                    "value": source.get("behavior_events"),
                }
            )
            events.append(row)

    lever_animal_map: dict[str, str] = {}
    if session_info_by_trial:
        first_info = session_info_by_trial[min(session_info_by_trial)]
        lever_animal_map = {str(key): value for key, value in first_info.get("lever_animal_map", {}).items()}
    for path, document in zip(files_by_role["lever"], loaded["lever"], strict=True):
        for source in document:
            trial_number = int(source["trial_number"])
            source_time = float(source["readout_timepoint"])
            lever_id = source.get("lever_id")
            row = empty_event(source_file=path.name, source_time=source_time, time_reference="trial")
            row.update(
                {
                    "onset": offsets.get(trial_number, 0.0) + source_time,
                    "trial_type": "lever_sample",
                    "trial_number": trial_number,
                    "participant_id": lever_animal_map.get(str(lever_id)),
                    "lever_id": lever_id,
                    "pull_or_release": source.get("pull_or_release"),
                    "strain_gauge": source.get("strain_gauge"),
                    "potentiometer": source.get("potentiometer"),
                    "furthest_potentiometer": source.get("furthest_potentiometer"),
                }
            )
            events.append(row)

    supplemental_metadata: list[dict[str, Any]] = []
    for path, document in zip(files_by_role["supplemental"], loaded["supplemental"], strict=True):
        supplemental_metadata.append(
            {
                "SourceFile": path.name,
                "TeensyPort": document.get("teensy_port"),
                "PumpPort": document.get("pump_port"),
                "PumpSystem": document.get("pump_system"),
            }
        )
        for source in document.get("manual_reward_times", []):
            row = empty_event(
                source_file=path.name,
                source_time=source["time_s"],
                time_reference="session",
            )
            row.update(
                {
                    "onset": float(source["time_s"]),
                    "trial_type": "manual_reward",
                    "pump": source.get("pump"),
                }
            )
            events.append(row)

    events.sort(key=lambda row: (float(row["onset"]), str(row["trial_type"]), str(row["source_file"])))
    metadata = {
        "TaskName": session.task_label,
        "onset": {
            "Description": (
                "Event onset in seconds from session start. Trial-relative source clocks are normalized with "
                "cumulative terminal behavior-event times."
            ),
            "Units": "s",
        },
        "duration": {"Description": "Event duration. Source records are instantaneous.", "Units": "s"},
        "trial_type": {
            "Description": "Neutral source-record category; no unknown behavioral meaning is inferred.",
            "Levels": {
                "trial_record": "Trial summary from TrialRecord JSON.",
                "session_info": "Trial summary synthesized when only session_info JSON is available.",
                "behavior_event": "Raw coded behavioral event.",
                "lever_sample": "Sparse lever and sensor readout.",
                "manual_reward": "Manual reward record.",
            },
        },
        "value": {
            "Description": (
                "Raw behavior_events numeric code. Meanings are PROVISIONAL and will be added when the lab "
                "supplies a codebook."
            )
        },
        "source_time": {"Description": "Unmodified timestamp from the source JSON.", "Units": "s"},
        "time_reference": {
            "Description": "Whether source_time was session-relative or trial-relative before normalization."
        },
        "participant_id": {"Description": "Individual participant identifier when explicitly recoverable."},
        "trial_number": {"Description": "One-indexed source trial number."},
        "lever_id": {"Description": "Raw lever identifier."},
        "pull_or_release": {
            "Description": "Raw pull_or_release numeric value; meaning is PROVISIONAL pending the lab codebook."
        },
        "strain_gauge": {"Description": "Raw strain-gauge readout; units were not supplied."},
        "potentiometer": {"Description": "Raw potentiometer readout; units were not supplied."},
        "furthest_potentiometer": {"Description": "Raw furthest-potentiometer readout; units were not supplied."},
        "pump": {"Description": "Raw reward-pump identifier."},
        "first_pull_id": {"Description": "Raw first-pull lever identifier from TrialRecord."},
        "first_pull_animal": {"Description": "Individual identified as making the first pull."},
        "rewarded": {"Description": "Raw rewarded numeric value; meaning is PROVISIONAL pending the codebook."},
        "task_type": {"Description": "Raw task_type numeric value; meaning is PROVISIONAL pending the codebook."},
        "automated_lever_enabled_index": {"Description": "Raw automated-lever-enabled index from TrialRecord."},
        "pulltime_thres": {"Description": "Pull-time threshold from the source JSON.", "Units": "s"},
        "lever1_animal": {"Description": "Individual assigned to lever 1 for the trial."},
        "lever2_animal": {"Description": "Individual assigned to lever 2 for the trial."},
        "levers_initial_force": {"Description": "Raw initial lever-force setting; units were not supplied."},
        "levers_increased_force": {"Description": "Raw increased lever-force setting; units were not supplied."},
        "source_file": {"Description": "Incoming JSON filename from which the row was derived."},
        "ChangSessionMetadata": {
            "Description": "Lab-specific acquisition metadata retained from source JSON; not a BIDS-defined object.",
            "ParticipantIDs": list(session.cohort.participant_ids),
            "LeverAnimalMap": lever_animal_map,
            "SupplementalSystems": supplemental_metadata,
            "SourceFiles": [path.name for path in json_files if path not in ignored],
            "ProvisionalInterpretations": [
                "Trial-relative clocks are accumulated using the preceding trial terminal event.",
                "Manual reward timestamps are treated as session-relative.",
                "Numeric event, task, reward, and pull/release values are preserved without semantic labels.",
            ],
        },
    }
    return events, metadata, ignored


def parse_rate(value: str | None, /) -> float | None:
    if not value or value == "0/0":
        return None
    return float(fractions.Fraction(value))


def image_bit_depth(pixel_format: str | None, /) -> int | None:
    if not pixel_format:
        return None
    match = re.search(r"p(?P<bits>\d{2})", pixel_format)
    if match is not None:
        return int(match.group("bits"))
    return 16 if "16" in pixel_format else 10 if "10" in pixel_format else 8


def acquisition_time(*, source: Path, timezone_name: str) -> str:
    match = re.search(
        r"(?P<date>\d{4}-\d{2}-\d{2})_(?P<hour>\d{2})\.(?P<minute>\d{2})\.(?P<second>\d{2})_(?P<ampm>AM|PM)",
        source.name,
        re.IGNORECASE,
    )
    if match is None:
        date_match = re.search(r"(?P<date>\d{8})", source.name)
        if date_match is None:
            return "n/a"
        local_time = datetime.datetime.strptime(date_match.group("date"), "%Y%m%d")
    else:
        timestamp_text = (
            f"{match.group('date')} {match.group('hour')}:{match.group('minute')}:"
            f"{match.group('second')} {match.group('ampm')}"
        )
        local_time = datetime.datetime.strptime(
            timestamp_text,
            "%Y-%m-%d %I:%M:%S %p",
        )
    return local_time.replace(tzinfo=zoneinfo.ZoneInfo(timezone_name)).isoformat()


def probe_video(*, source: Path, ffprobe_bin: str, timezone_name: str) -> tuple[str, dict[str, Any]]:
    completed = subprocess.run(
        [
            ffprobe_bin,
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(source),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    probe = json.loads(completed.stdout)
    streams = probe.get("streams", [])
    video = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
    if video is None:
        raise ValueError(f"no video stream found in {source}")
    has_audio = any(stream.get("codec_type") == "audio" for stream in streams)
    suffix = "audiovideo" if has_audio else "video"
    frame_rate = parse_rate(video.get("avg_frame_rate") or video.get("r_frame_rate"))
    duration_value = video.get("duration") or probe.get("format", {}).get("duration")
    duration = float(duration_value) if duration_value is not None else None
    frame_count_value = video.get("nb_frames")
    frame_count = int(frame_count_value) if frame_count_value not in (None, "N/A") else None
    if frame_count is None and duration is not None and frame_rate is not None:
        frame_count = round(duration * frame_rate)
    pixel_format = video.get("pix_fmt")
    sidecar: dict[str, Any] = {
        "RecordingDuration": duration,
        "VideoCodec": video.get("codec_name"),
        "VideoFrameRate": frame_rate,
        "VideoFrameCount": frame_count,
        "ImageWidth": video.get("width"),
        "ImageHeight": video.get("height"),
        "ImagePixelFormat": pixel_format,
        "ImageBitDepth": image_bit_depth(pixel_format),
        "AcquisitionTime": acquisition_time(source=source, timezone_name=timezone_name),
    }
    return suffix, {key: value for key, value in sidecar.items() if value is not None}


def iso_duration(*, start: datetime.date, end: datetime.date) -> str:
    """Calendar ISO 8601 duration from *start* to *end*, as NWB and DANDI expect for ``age``."""

    years = end.year - start.year
    months = end.month - start.month
    days = end.day - start.day
    if days < 0:
        months -= 1
        days += (end.replace(day=1) - datetime.timedelta(days=1)).day
    if months < 0:
        years -= 1
        months += 12
    parts = "".join(f"{value}{unit}" for value, unit in ((years, "Y"), (months, "M"), (days, "D")) if value)
    duration = f"P{parts or '0D'}"
    return duration


def age_range(*, birth_dates: list[datetime.date], on: datetime.date) -> str:
    """The age of a group as ``youngest/oldest``, or a single age when every birth date agrees."""

    youngest = iso_duration(start=max(birth_dates), end=on)
    oldest = iso_duration(start=min(birth_dates), end=on)
    age = youngest if youngest == oldest else f"{youngest}/{oldest}"
    return age


def experimenter_name(name: str, /) -> str:
    """``Last, First`` as NWB recommends, from a name written ``First Last``."""

    parts = name.split()
    if "," in name or len(parts) < 2:
        return name
    formatted = f"{parts[-1]}, {' '.join(parts[:-1])}"
    return formatted


def decode_text(value: Any, /) -> Any:
    if isinstance(value, bytes):
        return value.decode("utf-8")
    if isinstance(value, numpy.ndarray):
        return [decode_text(item) for item in value.tolist()]
    return value


def read_text(*, file: h5py.File, path: str) -> Any:
    if path not in file:
        return None
    value = decode_text(file[path][()])
    return value


def nwb_version(file: h5py.File, /) -> tuple[int, ...]:
    version = tuple(int(part) for part in re.findall(r"\d+", str(decode_text(file.attrs.get("nwb_version", "2.0.0")))))
    return version[:3]


def stable_object_id(*, identifier: str, path: str) -> str:
    """A deterministic ``object_id`` so that reruns over the same lab file write the same output."""

    object_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{identifier}{path}"))
    return object_id


def ensure_typed_group(*, file: h5py.File, path: str, neurodata_type: str, identifier: str) -> h5py.Group:
    group = file.require_group(path)
    if "neurodata_type" not in group.attrs:
        group.attrs["namespace"] = "core"
        group.attrs["neurodata_type"] = neurodata_type
        group.attrs["object_id"] = stable_object_id(identifier=identifier, path=group.name)
    return group


def write_text(*, file: h5py.File, path: str, value: str | list[str], attributes: dict[str, str] | None = None) -> None:
    """Replace a text dataset, keeping the attributes the lab's dataset carried."""

    kept = dict(file[path].attrs) if path in file else {}
    if path in file:
        del file[path]
    dataset = file.create_dataset(path, data=value, dtype=NWB_TEXT)
    for name, attribute in {**(attributes or {}), **kept}.items():
        dataset.attrs[name] = attribute


@dataclasses.dataclass(frozen=True)
class LabNwbMetadata:
    """What the standardized copy of a lab-built NWB takes from this conversion rather than from the lab file."""

    subject_id: str
    session_id: str
    species: str
    sex: str
    birth_dates: tuple[datetime.date, ...]
    subject_note: str
    institution: str
    lab: str
    experimenters: tuple[str, ...]
    experiment_description: str
    timezone: str
    camera_manufacturer: str | None
    camera_models: dict[str, str]
    external_files: dict[str, str]
    note: str


def _start_time(*, value: str, timezone_name: str) -> str:
    moment = datetime.datetime.fromisoformat(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=zoneinfo.ZoneInfo(timezone_name))
    return moment.isoformat()


def plan_lab_nwb(*, source: h5py.File, metadata: LabNwbMetadata) -> dict[str, Any]:
    """Every text field the standardized copy writes, keyed by HDF5 path.

    Identity fields follow the BIDS tree and subject fields follow SubjectRecord.csv, so they replace the lab's
    values. Descriptive fields the lab left empty are filled in. The lab's own notes are kept and extended.
    """

    start_time = _start_time(value=read_text(file=source, path="session_start_time"), timezone_name=metadata.timezone)
    reference_time = read_text(file=source, path="timestamps_reference_time")
    session_date = datetime.datetime.fromisoformat(start_time).date()
    lab_subject_note = read_text(file=source, path="general/subject/description")
    planned: dict[str, Any] = {
        "session_start_time": start_time,
        "timestamps_reference_time": (
            start_time if reference_time is None else _start_time(value=reference_time, timezone_name=metadata.timezone)
        ),
        "general/session_id": metadata.session_id,
        "general/institution": metadata.institution,
        "general/lab": metadata.lab,
        "general/subject/subject_id": metadata.subject_id,
        "general/subject/species": metadata.species,
        "general/subject/sex": metadata.sex,
        "general/subject/age": age_range(birth_dates=list(metadata.birth_dates), on=session_date),
        "general/subject/description": " ".join(part for part in (lab_subject_note, metadata.subject_note) if part),
    }
    for path, value in (
        ("general/experimenter", list(metadata.experimenters)),
        ("general/experiment_description", metadata.experiment_description),
        ("session_description", metadata.experiment_description),
    ):
        if not read_text(file=source, path=path):
            planned[path] = value
    return planned


def standardize_lab_nwb(*, source: Path, output: Path, metadata: LabNwbMetadata) -> list[dict[str, Any]]:
    """Copy a lab-built NWB whole and fill in what DANDI needs, returning each field changed with its old value.

    Nothing the lab wrote is removed. Its text fields that change are listed in the returned record and in the
    appended notes, and every group and dataset is kept.
    """

    with h5py.File(source, "r") as lab_file:
        identifier = str(read_text(file=lab_file, path="identifier"))
        version = nwb_version(lab_file)
        planned = plan_lab_nwb(source=lab_file, metadata=metadata)
        object_names: list[str] = []
        lab_file.visit(object_names.append)
        linked = {name: decode_text(lab_file[name][()]) for name in object_names if name.endswith("/external_file")}
        missing = sorted(
            Path(name).name
            for names in linked.values()
            for name in names
            if Path(name).name not in metadata.external_files
        )
        if missing:
            raise ValueError(f"{source.name} links videos not in its session folder: {', '.join(missing)}")
        originals = {path: read_text(file=lab_file, path=path) for path in planned}
        lab_notes = read_text(file=lab_file, path="general/notes") or ""
        devices = (
            {
                name: decode_text(group.attrs.get("serial_number"))
                for name, group in lab_file["general/devices"].items()
                if isinstance(group, h5py.Group) and "neurodata_type" in group.attrs
            }
            if "general/devices" in lab_file
            else {}
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, output)
    changes: list[dict[str, Any]] = []
    with h5py.File(output, "r+") as nwb:
        if "general/subject" not in nwb:
            ensure_typed_group(file=nwb, path="general/subject", neurodata_type="Subject", identifier=identifier)
        for path, value in planned.items():
            if originals[path] == value:
                continue
            attributes = {"reference": "birth"} if path.endswith("/age") and version >= (2, 6) else None
            write_text(file=nwb, path=path, value=value, attributes=attributes)
            changes.append({"Field": path, "Original": originals[path], "Standardized": value})

        for name, files in linked.items():
            relinked = [metadata.external_files[Path(file_name).name] for file_name in files]
            write_text(file=nwb, path=name, value=relinked)
            changes.append({"Field": name, "Original": files, "Standardized": relinked})

        for name, serial in sorted(devices.items()):
            model = metadata.camera_models.get(str(serial))
            device = nwb[f"general/devices/{name}"]
            if model is None or metadata.camera_manufacturer is None or "model" in device:
                continue
            if version >= (2, 9):
                model_group = nwb.require_group("general/devices/models").get(model)
                if model_group is None:
                    model_group = ensure_typed_group(
                        file=nwb,
                        path=f"general/devices/models/{model}",
                        neurodata_type="DeviceModel",
                        identifier=identifier,
                    )
                    model_group.attrs["manufacturer"] = metadata.camera_manufacturer
                    model_group.attrs["description"] = f"{metadata.camera_manufacturer} {model} camera."
                device["model"] = h5py.SoftLink(model_group.name)
            else:
                device.attrs["manufacturer"] = metadata.camera_manufacturer
                device.attrs["model_name"] = model
            changes.append(
                {
                    "Field": f"general/devices/{name}/model",
                    "Original": None,
                    "Standardized": f"{metadata.camera_manufacturer} {model}",
                }
            )

        summary = "; ".join(
            f"{change['Field']}: {json.dumps(change['Original'], ensure_ascii=False)} -> "
            f"{json.dumps(change['Standardized'], ensure_ascii=False)}"
            for change in changes
        )
        notes = "\n\n".join(part for part in (lab_notes, f"{metadata.note} Changed fields: {summary}.") if part)
        write_text(file=nwb, path="general/notes", value=notes)
    return changes


def video_start_times(acquisition_times: dict[str, str], /) -> dict[str, float]:
    """BEP047 ``StartTime`` per recording: its offset from the run's earliest acquisition time.

    ``acq_time`` minus ``StartTime`` is then the same moment for every video of the run, as BEP047 requires.
    """

    parsed = {
        label: datetime.datetime.fromisoformat(value) for label, value in acquisition_times.items() if value != "n/a"
    }
    zero = min(parsed.values(), default=None)
    start_times = {
        label: (parsed[label] - zero).total_seconds() if label in parsed and zero is not None else 0.0
        for label in acquisition_times
    }
    return start_times


class Converter:
    def __init__(
        self,
        *,
        raw_dir: Path,
        output_dir: Path,
        config_path: Path,
        ffprobe_bin: str = "ffprobe",
        overwrite: bool = False,
        results_path: Path | None = None,
    ) -> None:
        self.raw_dir = raw_dir
        self.output_dir = output_dir
        self.config_path = config_path
        self.ffprobe_bin = ffprobe_bin
        self.overwrite = overwrite
        self.results_path = results_path
        self.config = load_config(config_path)
        self.project = self.config["project"]
        self.bids_config = self.config["bids"]
        self.bids_dir = output_dir / self.bids_config["output_subdirectory"]
        self.normalized_raw_dir = output_dir / self.bids_config["normalized_participants_subdirectory"]
        self.converted = 0
        self.skipped = 0
        self.ignored: list[Path] = []
        self.pending: dict[str, str] = {}
        self.failed: dict[str, str] = {}
        cameras = self.config.get("cameras", {})
        self.serial_cameras = {
            str(serial): int(camera) for serial, camera in (cameras.get("serial_numbers") or {}).items()
        }
        self.camera_manufacturer = cameras.get("manufacturer")
        self.camera_models = {str(serial): str(model) for serial, model in (cameras.get("models") or {}).items()}
        self.tracking = self.config.get("tracking", {})
        self.derivative_dir = (
            output_dir / "derivatives" / f"pipeline-{sanitize_label(self.tracking.get('pipeline', 'lab'))}"
        )
        self.participants: dict[str, Participant] = {}
        self.unconverted: dict[Path, str] = {}
        self.lab_nwb_outputs: list[Path] = []

    def run(self) -> int:
        if not self.raw_dir.is_dir():
            print(f"Input directory does not exist; nothing to convert: {self.raw_dir}")
            self._write_results()
            return 0

        participants, cohorts, participant_source = load_participants(self.raw_dir)
        sessions, self.failed = discover_sessions(
            raw_dir=self.raw_dir,
            cohorts=cohorts,
            default_task=self.project["default_task"],
        )
        if not sessions and not self.failed:
            print(f"No session directories found under {self.raw_dir}; nothing to convert")
            self._write_results()
            return 0
        if participant_source is None:
            print(f"ERROR: no SubjectRecord.csv or participants.tsv under {self.raw_dir}", file=sys.stderr)

        self.participants = participants
        converted_sessions: list[Session] = []
        if sessions:
            self._write_dataset_files(participants=participants, cohorts=cohorts)
            for session in tqdm.tqdm(sessions, desc="Chang sessions", unit="session"):
                folders = [path.name for path in session.source_paths]
                try:
                    produced = self._convert_session(session)
                except (OSError, ValueError, json.JSONDecodeError, subprocess.CalledProcessError) as error:
                    self.failed.update(dict.fromkeys(folders, str(error)))
                    continue
                if produced:
                    converted_sessions.append(session)
                else:
                    files = ", ".join(path.name for path in session_files(session)) or "none"
                    reason = f"no convertible video or behavioral JSON yet (files: {files})"
                    self.pending.update(dict.fromkeys(folders, reason))
            self._write_session_tables(converted_sessions)
            self._write_scans_tables()
            self._write_study_files()
        self._report_ignored(participant_source=participant_source, sessions=sessions)
        self._write_results()

        for folder, reason in sorted(self.pending.items()):
            print(f"PENDING: {folder}: {reason}")
        for folder, reason in sorted(self.failed.items()):
            print(f"ERROR: {folder}: {reason}", file=sys.stderr)
        print(
            f"Discovered {len(sessions)} session/task group(s); converted {len(converted_sessions)}, "
            f"wrote {self.converted} file(s), skipped {self.skipped} existing file(s), "
            f"reported {len(self.ignored)} ignored file(s)."
        )
        if self.failed:
            return 1
        if not converted_sessions:
            print(f"ERROR: session directories found but nothing converted under {self.raw_dir}", file=sys.stderr)
            return 1
        return 0

    def _write_results(self) -> None:
        if self.results_path is None:
            return
        write_json(path=self.results_path, data={"pending": self.pending, "failed": self.failed})

    def _write_dataset_files(self, *, participants: dict[str, Participant], cohorts: list[Cohort]) -> None:
        dataset_description = {
            "Name": self.project["name"],
            "BIDSVersion": self.bids_config["version"],
            "DatasetType": "raw",
            "Authors": [self.project["principal_investigator"], *self.project["experimenters"]],
            "Funding": [self.project["grant_award_number"]],
            "GeneratedBy": [
                {
                    "Name": Path(__file__).name,
                    "Version": VERSION,
                    "Description": "Converts partial dyadic video and behavioral-event sessions to BIDS BEP047.",
                }
            ],
            "ReferencesAndLinks": [
                "https://github.com/bids-standard/bids-specification/pull/2231",
                "https://github.com/bids-standard/bids-examples/pull/523",
            ],
        }
        write_json(path=self.bids_dir / "dataset_description.json", data=dataset_description)
        readme = (
            "# Chang lab BEP047 dataset\n\n"
            "Partial-friendly standardization of dyadic marmoset video and behavioral records. "
            "Each session may contain video, events, or both; later uploads add missing modalities under the same "
            "cohort/session identity.\n"
        )
        (self.bids_dir / "README").parent.mkdir(parents=True, exist_ok=True)
        (self.bids_dir / "README").write_text(readme, encoding="utf-8")

        bids_rows = [
            {
                "participant_id": f"sub-{cohort.cohort_id}",
                "participant_ids": ",".join(cohort.participant_ids),
                "species": self.project["species"],
            }
            for cohort in cohorts
        ]
        write_tsv(
            path=self.bids_dir / "participants.tsv",
            fieldnames=["participant_id", "participant_ids", "species"],
            rows=bids_rows,
        )
        write_json(
            path=self.bids_dir / "participants.json",
            data={
                "participant_id": {"Description": "Cohort identifier used as the BIDS subject entity."},
                "participant_ids": {
                    "Description": "Comma-separated individual IDs matching sourcedata/raw/participants.tsv."
                },
                "species": {
                    "Description": "Latin binomial. PROVISIONAL Q2: Callithrix jacchus pending species confirmation."
                },
            },
        )

        normalized_rows: list[dict[str, Any]] = []
        for cohort in cohorts:
            for participant_id in cohort.participant_ids:
                participant = participants[participant_id]
                normalized_rows.append(
                    {
                        "participant_id": participant.participant_id,
                        "sex": participant.sex,
                        "date_of_birth": participant.date_of_birth,
                        "species": self.project["species"],
                        "cohort_id": cohort.cohort_id,
                        "relationship": cohort.relationship,
                    }
                )
        write_tsv(
            path=self.normalized_raw_dir / "participants.tsv",
            fieldnames=[
                "participant_id",
                "sex",
                "date_of_birth",
                "species",
                "cohort_id",
                "relationship",
            ],
            rows=normalized_rows,
        )
        write_json(
            path=self.normalized_raw_dir / "participants.json",
            data={
                "Description": (
                    "Semi-standardized individual-level metadata retained outside the cohort-level BIDS tree."
                ),
                "Source": "Incoming sourcedata/raw/participants.tsv or legacy SubjectRecord.csv.",
                "species": {"Provisional": True, "Question": "Q2"},
            },
        )

    def _convert_session(self, session: Session, /) -> bool:
        """Write the session's media and events, returning whether it had anything to convert."""

        files = session_files(session)
        videos = [path for path in files if path.suffix.lower() == ".avi"]
        json_files = [path for path in files if path.suffix.lower() == ".json"]
        recognized_json = [path for path in json_files if classify_json(path) is not None]
        beh_dir = self.bids_dir / f"sub-{session.subject_label}" / f"ses-{session.session_label}" / "beh"

        labels: dict[str, tuple[Path, str]] = {}
        video_outputs: dict[str, Path] = {}
        for index, source in enumerate(videos, start=1):
            label, serial = recording_label(source=source, index=index, serial_cameras=self.serial_cameras)
            if label in labels:
                raise ValueError(
                    f"{source.name} and {labels[label][0].name} both map to recording-{label}. "
                    "Map their serials under cameras.serial_numbers in config.yaml"
                )
            labels[label] = (source, serial)

        if videos or recognized_json:
            beh_dir.mkdir(parents=True, exist_ok=True)
        probes = {
            label: probe_video(source=source, ffprobe_bin=self.ffprobe_bin, timezone_name=self.project["timezone"])
            for label, (source, _serial) in labels.items()
        }
        start_times = video_start_times(
            {label: sidecar.get("AcquisitionTime", "n/a") for label, (_suffix, sidecar) in probes.items()}
        )
        for label, (source, serial) in labels.items():
            suffix, sidecar = probes[label]
            output_name = f"{session.prefix}_recording-{label}_{suffix}.avi"
            output_media = beh_dir / output_name
            video_outputs[source.name] = output_media
            source_stat = source.stat()
            output_is_current = False
            if output_media.exists():
                output_stat = output_media.stat()
                output_is_current = (
                    output_stat.st_size == source_stat.st_size and output_stat.st_mtime_ns == source_stat.st_mtime_ns
                )
            if output_is_current and not self.overwrite:
                self.skipped += 1
            else:
                shutil.copy2(source, output_media)
                self.converted += 1
            sidecar.update(
                {
                    "DeviceSerialNumber": serial,
                    "RecordedParticipants": list(session.cohort.participant_ids),
                    "TaskName": session.task_label,
                    "DeviceManufacturer": (
                        f"PROVISIONAL Q6: {self.camera_manufacturer}"
                        if self.camera_manufacturer
                        else "PROVISIONAL Q6: unknown"
                    ),
                    "SourceFile": source.name,
                    "StartTime": start_times[label],
                    "StartTimeSource": (
                        "Seconds from the earliest AcquisitionTime among this run's videos, all read from the "
                        "acquisition software's filename timestamps. Videos of one take share it and start at 0."
                    ),
                }
            )
            if serial in self.camera_models:
                sidecar["ManufacturersModelName"] = f"PROVISIONAL Q6: {self.camera_models[serial]}"
            write_json(path=output_media.with_suffix(".json"), data=sidecar)

        if recognized_json:
            events, sidecar, ignored_json = build_events(session=session, json_files=json_files)
            events_path = beh_dir / f"{session.prefix}_events.tsv"
            write_tsv(path=events_path, fieldnames=EVENT_COLUMNS, rows=events)
            write_json(path=events_path.with_suffix(".json"), data=sidecar)
            self.converted += 2
            self.ignored.extend(ignored_json)
        else:
            self.ignored.extend(json_files)

        lab_nwbs: list[Path] = []
        for source in (path for path in files if path.suffix.lower() == ".nwb"):
            try:
                self._convert_lab_nwb(session=session, source=source, video_outputs=video_outputs)
            except ValueError as error:
                self.unconverted[source] = str(error)
            else:
                lab_nwbs.append(source)

        supported = set(videos) | set(recognized_json) | set(lab_nwbs)
        self.ignored.extend(path for path in files if path not in supported and path not in self.ignored)
        produced = bool(supported)
        return produced

    def _convert_lab_nwb(self, *, session: Session, source: Path, video_outputs: dict[str, Path]) -> None:
        """Write the standardized copy of a lab-built NWB into the tracking derivative (Q8)."""

        subject = session.subject_label
        session_dir = self.derivative_dir / f"sub-{subject}" / f"ses-{session.session_label}"
        output = session_dir / f"sub-{subject}_ses-{session.session_label}_{self.tracking['modalities']}.nwb"
        if output in self.lab_nwb_outputs:
            raise ValueError(f"a second lab NWB in session {session.session_label} would overwrite {output.name}")
        members = [self.participants[participant_id] for participant_id in session.cohort.participant_ids]
        sexes = {member.sex for member in members}
        individuals = ", ".join(
            f"{member.participant_id} ({member.sex}, born {member.date_of_birth})" for member in members
        )
        metadata = LabNwbMetadata(
            subject_id=subject,
            session_id=session.session_label,
            species=self.project["species"],
            sex=sexes.pop() if len(sexes) == 1 else "O",
            birth_dates=tuple(datetime.date.fromisoformat(member.date_of_birth) for member in members),
            subject_note=(
                f"Standardized subject {subject} is the cohort {individuals}, relationship "
                f"{session.cohort.relationship}, from the lab's subject record. Age is the youngest/oldest range."
            ),
            institution=self.project["institution"],
            lab=self.project["lab"],
            experimenters=tuple(experimenter_name(name) for name in self.project["experimenters"]),
            experiment_description=self.project["name"],
            timezone=self.project["timezone"],
            camera_manufacturer=self.camera_manufacturer,
            camera_models=self.camera_models,
            external_files={
                name: Path(os.path.relpath(path, session_dir)).as_posix() for name, path in video_outputs.items()
            },
            note=(
                f"Standardized by {Path(__file__).name} {VERSION} (bbqs-ash, labs/chang) from {source.name}. "
                "Identity fields follow the BIDS tree in sourcedata/rawbids, subject fields follow the subject record, "
                "and external files point at the BEP047 videos. The SubjectsTable identities are the lab's, unmapped."
            ),
        )
        changes = standardize_lab_nwb(source=source, output=output, metadata=metadata)
        rawbids = Path(self.bids_config["output_subdirectory"])
        sidecar = {
            "Description": self.tracking.get("description", "Lab-built NWB file."),
            "SourceFile": source.relative_to(self.raw_dir).as_posix(),
            "Sources": [
                f"bids:rawbids:{path.relative_to(self.bids_dir).as_posix()}"
                for _name, path in sorted(video_outputs.items(), key=lambda item: item[1].name)
            ],
            "ParticipantIDs": list(session.cohort.participant_ids),
            "AnimalIdentities": self.tracking.get("identities", "Unmapped lab identities."),
            "VideoLinks": f"external_file paths are relative to this file and resolve into {rawbids.as_posix()}.",
            "StandardizedFields": changes,
        }
        write_json(path=output.with_suffix(".json"), data=sidecar)
        self.lab_nwb_outputs.append(output)
        self.converted += 1

    def _write_study_files(self) -> None:
        """The BIDS study root, and the tracking derivative's dataset files once a derivative exists.

        The study root keeps DANDI from validating sourcedata/rawbids as a dataset of its own against the released
        BIDS schema, which has no BEP047 rules yet.
        """

        generated_by = {
            "Name": Path(__file__).name,
            "Version": VERSION,
            "CodeURL": "https://github.com/brain-bbqs/bbqs-ash/tree/main/labs/chang",
        }
        authors = [self.project["principal_investigator"], *self.project["experimenters"]]
        rawbids = self.bids_config["output_subdirectory"]
        write_json(
            path=self.output_dir / "dataset_description.json",
            data={
                "Name": self.project["name"],
                "BIDSVersion": self.bids_config["version"],
                "DatasetType": "study",
                "Authors": authors,
                "Funding": [self.project["grant_award_number"]],
                "GeneratedBy": [generated_by],
            },
        )
        (self.output_dir / "README").write_text(
            f"# {self.project['name']}\n\n"
            "BIDS study dataset of dyadic marmoset sessions.\n\n"
            f"- {rawbids}/ holds the BEP047 videos and behavioral events, with one subject per cohort.\n"
            "- sourcedata/raw/participants.tsv lists the individual animals.\n"
            f"- {self.derivative_dir.relative_to(self.output_dir).as_posix()}/ holds the lab-built NWB files, where "
            "the lab supplied them, with camera calibration, SAM mask tracks and the centre of mass of both animals.\n",
            encoding="utf-8",
        )
        (self.output_dir / ".bidsignore").write_text("dandiset.yaml\n", encoding="utf-8")
        if not self.derivative_dir.is_dir():
            return
        lab_pipeline = self.tracking.get("generated_by", {})
        write_json(
            path=self.derivative_dir / "dataset_description.json",
            data={
                "Name": f"{self.project['name']}: {self.tracking.get('name', 'tracking')}",
                "BIDSVersion": self.bids_config["version"],
                "DatasetType": "derivative",
                "Authors": authors,
                "GeneratedBy": [
                    {"Name": lab_pipeline.get("name", "lab"), "Description": lab_pipeline.get("description", "")},
                    generated_by,
                ],
                "SourceDatasets": [{"URL": f"../../{rawbids}/"}],
                "DatasetLinks": {"rawbids": f"../../{rawbids}"},
            },
        )
        (self.derivative_dir / "README").write_text(
            f"# {self.tracking.get('name', 'Tracking')}\n\n"
            f"{self.tracking.get('description', '')}\n\n"
            "Each NWB file is the lab's own file with every group kept. The converter fills in subject, session and "
            "device metadata and points its external video links at the raw BIDS dataset. Each JSON sidecar lists "
            "the fields it changed and their original values.\n\n"
            f"{self.tracking.get('identities', '')}\n\n"
            "NWB files and their sidecars are not BIDS files, so the .bidsignore here lists them.\n",
            encoding="utf-8",
        )
        (self.derivative_dir / ".bidsignore").write_text(
            f"*_{self.tracking['modalities']}.nwb\n*_{self.tracking['modalities']}.json\n", encoding="utf-8"
        )

    def _write_session_tables(self, sessions: list[Session], /) -> None:
        grouped: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
        for session in sessions:
            entry = grouped[session.subject_label].setdefault(
                session.session_label,
                {
                    "session_id": f"ses-{session.session_label}",
                    "participant_ids": ",".join(session.cohort.participant_ids),
                    "tasks": set(),
                    "modalities": set(),
                },
            )
            entry["tasks"].add(session.task_label)
            files = session_files(session)
            if any(path.suffix.lower() == ".avi" for path in files):
                entry["modalities"].add("video")
            if any(path.suffix.lower() == ".json" and classify_json(path) is not None for path in files):
                entry["modalities"].add("events")

        for subject_label, by_session in grouped.items():
            subject_dir = self.bids_dir / f"sub-{subject_label}"
            stem = f"sub-{subject_label}_sessions"
            tsv_path = subject_dir / f"{stem}.tsv"
            # A one-session dispatch run starts from the published table (its seed), so earlier rows stay.
            rows_by_id = {
                row["session_id"]: row
                for row in (read_rows(path=tsv_path, delimiter="\t") if tsv_path.exists() else [])
            }
            for entry in by_session.values():
                previous = rows_by_id.get(entry["session_id"], {})
                rows_by_id[entry["session_id"]] = {
                    "session_id": entry["session_id"],
                    "participant_ids": entry["participant_ids"],
                    "tasks": ",".join(sorted(entry["tasks"] | split_listing(previous.get("tasks")))),
                    "modalities": ",".join(sorted(entry["modalities"] | split_listing(previous.get("modalities")))),
                }
            rows = [rows_by_id[session_id] for session_id in sorted(rows_by_id)]
            write_tsv(
                path=tsv_path,
                fieldnames=["session_id", "participant_ids", "tasks", "modalities"],
                rows=rows,
            )
            write_json(
                path=subject_dir / f"{stem}.json",
                data={
                    "participant_ids": {"Description": "Comma-separated individuals in the cohort."},
                    "tasks": {"Description": "Comma-separated task labels currently available for the session."},
                    "modalities": {"Description": "Modalities currently available; later uploads may add values."},
                },
            )

    def _write_scans_tables(self) -> None:
        for session_dir in sorted(self.bids_dir.glob("sub-*/ses-*")):
            media = sorted((session_dir / "beh").glob("*.avi"))
            if not media:
                continue
            subject_dir = session_dir.parent
            rows = []
            for path in media:
                sidecar_path = path.with_suffix(".json")
                sidecar = load_json(sidecar_path) if sidecar_path.exists() else {}
                rows.append(
                    {
                        "filename": path.relative_to(session_dir).as_posix(),
                        "acq_time": sidecar.get("AcquisitionTime", "n/a"),
                    }
                )
            prefix = f"{subject_dir.name}_{session_dir.name}_scans"
            write_tsv(
                path=session_dir / f"{prefix}.tsv",
                fieldnames=["filename", "acq_time"],
                rows=rows,
            )
            write_json(
                path=session_dir / f"{prefix}.json",
                data={
                    "filename": {"Description": "Media path relative to the session directory containing scans.tsv."},
                    "acq_time": {
                        "Description": (
                            "ISO 8601 acquisition time derived from the source filename; timezone PROVISIONAL Q6."
                        )
                    },
                },
            )

    def _report_ignored(self, *, participant_source: Path | None, sessions: list[Session]) -> None:
        session_paths = {path for session in sessions for path in session.source_paths}
        for path in self.raw_dir.rglob("*"):
            if not path.is_file() or path == participant_source:
                continue
            if any(parent in session_paths for parent in path.parents):
                continue
            self.ignored.append(path)
        unique = sorted(set(self.ignored) | set(self.unconverted))
        self.ignored = unique
        for path in unique:
            reason = self.unconverted.get(path)
            if reason is None:
                print(f"IGNORED: {path.relative_to(self.raw_dir)}")
            else:
                print(f"UNCONVERTED ({reason}): {path.relative_to(self.raw_dir)}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Incoming sourcedata/raw directory.")
    parser.add_argument("--output", type=Path, required=True, help="Standardized Dandiset directory.")
    parser.add_argument("--config", type=Path, required=True, help="Project YAML configuration.")
    parser.add_argument("--ffprobe", default="ffprobe", help="ffprobe executable.")
    parser.add_argument("--overwrite", action="store_true", help="Replace existing media outputs.")
    parser.add_argument(
        "--results", type=Path, default=None, help="Write the session folders left unconverted to this JSON file."
    )
    return parser


def main(argv: list[str] | None = None, /) -> int:
    args = build_parser().parse_args(argv)
    converter = Converter(
        raw_dir=args.input,
        output_dir=args.output,
        config_path=args.config,
        ffprobe_bin=args.ffprobe,
        overwrite=args.overwrite,
        results_path=args.results,
    )
    try:
        return converter.run()
    except (OSError, ValueError, json.JSONDecodeError, subprocess.CalledProcessError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
