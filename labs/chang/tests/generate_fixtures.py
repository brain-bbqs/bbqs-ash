#!/usr/bin/env python3
"""Regenerate the committed partial-session input and golden BIDS output."""

from __future__ import annotations

import datetime
import json
import shutil
import subprocess
import sys
import zoneinfo
from pathlib import Path

import hdmf.common
import numpy
import pynwb

TESTS = Path(__file__).resolve().parent
LAB = TESTS.parent
EXAMPLE_RAW = TESTS / "example_raw"
EXPECTED_OUTPUT = TESTS / "expected_output"
CONFIG = LAB / "code" / "config.yaml"
sys.path.insert(0, str(LAB / "code"))

import convert_raw_to_bids as conversion  # noqa: E402
from nwb_summary import summarize_output_tree  # noqa: E402

EXPECTED_NWB = TESTS / "expected_nwb.json"
LAB_NWB_VIDEOS = {
    "cam2": "Take_2026-11-05_11.11.11_AM-Camera_5_M122963.avi",
    "cam3": "Take_2026-11-05_11.11.11_AM-Camera_5_M122856.avi",
    "cam7": "Take_2026-11-05_11.11.11_AM-Camera_4_M128567.avi",
}


def write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def write_video(path: Path, /) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=64x48:rate=10:duration=0.2",
            "-c:v",
            "mjpeg",
            "-y",
            str(path),
        ],
        check=True,
    )


def write_lab_nwb(path: Path, /) -> None:
    """A few-frame stand-in for the lab's 20261105 NWB, with the same shape of contents and the same gaps."""

    start = datetime.datetime(2026, 11, 5, 11, 11, 11, tzinfo=zoneinfo.ZoneInfo("America/New_York"))
    nwbfile = pynwb.NWBFile(
        session_description="Yale rig, Mew and Mele (dyad 1), spontaneous behaviour; 3 calibrated cameras.",
        identifier="6b0b74ce-1e98-4db8-958a-1c5d76d88313",
        session_start_time=start,
        session_id="20261105T111111",
        institution="Yale University",
        lab="Saxena lab",
        keywords=["marmoset", "center of mass"],
        notes="Animal identity PROVISIONAL (obj0/obj1). Experimenter, institution and lab need confirmation.",
        subject=pynwb.file.Subject(
            subject_id="dyad1",
            species="Callithrix jacchus",
            sex="F",
            age="P3Y/P7Y",
            description="The pair Mew and Mele; per-animal metadata in behavior/SubjectsTable.",
        ),
    )
    for name, video in LAB_NWB_VIDEOS.items():
        serial = video.removesuffix(".avi").rsplit("_", 1)[-1]
        device = nwbfile.create_device(name=name, description=f"OptiTrack camera {name}", serial_number=serial)
        nwbfile.add_acquisition(
            pynwb.image.ImageSeries(
                name=f"video_{name}",
                description=f"Raw Motive AVI of {name}, linked by bare file name.",
                external_file=[video],
                starting_frame=[0],
                format="external",
                num_samples=2,
                rate=10.0,
                device=device,
            )
        )
    nwbfile.add_acquisition(
        pynwb.image.ImageSeries(
            name="preview_cam7",
            description="Embedded low-resolution preview of video_cam7.",
            data=numpy.zeros((6, 4, 3), dtype="uint8"),
            unit="n/a",
            rate=5.0,
        )
    )
    behavior = nwbfile.create_processing_module(name="behavior", description="SAM masks and 3D centre of mass.")
    position = pynwb.behavior.Position(name="com3d")
    for animal in ("obj0", "obj1"):
        position.create_spatial_series(
            name=f"com3d_{animal}",
            description=f"3D centre of mass of {animal}.",
            data=numpy.arange(12, dtype="float32").reshape(4, 3),
            reference_frame="Gravity-aligned world frame, metres, Z up.",
            rate=5.0,
            unit="meters",
        )
    behavior.add(position)
    subjects = hdmf.common.DynamicTable(name="SubjectsTable", description="The two animals as SAM objects.")
    subjects.add_column(name="subject_id", description="SAM object id.")
    for animal in ("obj0", "obj1"):
        subjects.add_row(subject_id=animal)
    behavior.add(subjects)
    with pynwb.NWBHDF5IO(path, "w") as io:
        io.write(nwbfile)


def build_example_raw() -> None:
    if EXAMPLE_RAW.exists():
        shutil.rmtree(EXAMPLE_RAW)
    video_session = EXAMPLE_RAW / "20260623_Mew_Mele"
    event_session = EXAMPLE_RAW / "01_-_Self_Reward" / "20260924_Mele_Mew"
    video_session.mkdir(parents=True)
    event_session.mkdir(parents=True)

    (EXAMPLE_RAW / "SubjectRecord.csv").write_text(
        "Dyad,Animal 1 Name,Animal 1 Sex,Animal 1 DOB,Animal 2 Name,Animal 2 Sex,Animal 2 DOB,Relationship\n"
        "1,Mele,F,5/1/2019,Mew,F,6/23/2023,Mother - Daughter\n",
        encoding="utf-8",
    )
    write_video(video_session / "Mew_Mele_2026-06-23_05.12.37_PM-Camera_1_M122969.avi")
    (video_session / "Calibration_Wanding.csv").write_text("calibration fixture\n", encoding="utf-8")

    # The 2026-12 upload layout: Take_ filenames, Motive numbers that repeat (two Camera_5) or moved
    # (the new overhead camera is Camera_4), and a lab-built NWB beside the videos.
    take_session = EXAMPLE_RAW / "20261105_Mele_Mew"
    take_session.mkdir()
    for camera_serial in ("5_M122963", "5_M122856", "4_M128567"):
        write_video(take_session / f"Take_2026-11-05_11.11.11_AM-Camera_{camera_serial}.avi")
    write_lab_nwb(take_session / "sub-dyad1_ses-20261105T111111_behavior_image.nwb")

    stem = "20260924_Mele_Mew"
    write_json(
        event_session / f"{stem}_TrialRecord_20260924_110427.json",
        [
            {
                "automated_lever_enabled_index": 0,
                "first_pull_id": 1,
                "first_pull_animal": "Mele",
                "pulltime_thres": 1.0,
                "rewarded": 2,
                "task_type": 1,
                "trial_number": 1,
                "trial_starttime": 2.0,
            },
            {
                "automated_lever_enabled_index": 0,
                "first_pull_id": 2,
                "first_pull_animal": "Mew",
                "pulltime_thres": 1.0,
                "rewarded": 2,
                "task_type": 1,
                "trial_number": 2,
                "trial_starttime": 4.5,
            },
        ],
    )
    write_json(
        event_session / f"{stem}_bhv_data_20260924_110427.json",
        [
            {"behavior_events": 0, "time_points": 0.0, "trial_number": 1},
            {"behavior_events": 1, "time_points": 2.0, "trial_number": 1},
            {"behavior_events": 5, "time_points": 2.0, "trial_number": 1},
            {"behavior_events": 9, "time_points": 3.0, "trial_number": 1},
            {"behavior_events": 0, "time_points": 0.0, "trial_number": 2},
            {"behavior_events": 2, "time_points": 1.5, "trial_number": 2},
            {"behavior_events": 6, "time_points": 1.5, "trial_number": 2},
            {"behavior_events": 9, "time_points": 2.5, "trial_number": 2},
        ],
    )
    write_json(
        event_session / f"{stem}_lever_reading_20260924_110427.json",
        [
            {
                "trial_number": 1,
                "readout_timepoint": 1.9,
                "strain_gauge": 1142,
                "potentiometer": 1423,
                "furthest_potentiometer": 1537,
                "lever_id": 1,
                "pull_or_release": 1,
            },
            {
                "trial_number": 2,
                "readout_timepoint": 1.4,
                "strain_gauge": 4095,
                "potentiometer": 2723,
                "furthest_potentiometer": 2624,
                "lever_id": 2,
                "pull_or_release": 1,
            },
        ],
    )
    write_json(
        event_session / f"{stem}_session_info_20260924_110427.json",
        [
            {
                "lever1_animal": "Mele",
                "lever2_animal": "Mew",
                "lever_animal_map": {"1": "Mele", "2": "Mew"},
                "levers_initial_force": 0,
                "levers_increased_force": 0,
                "experiment_date": "20260924",
                "task_type": 1,
                "pulltime_thres": 1.0,
                "first_pull_time": 2.0,
            },
            {
                "lever1_animal": "Mele",
                "lever2_animal": "Mew",
                "lever_animal_map": {"1": "Mele", "2": "Mew"},
                "levers_initial_force": 0,
                "levers_increased_force": 0,
                "experiment_date": "20260924",
                "task_type": 1,
                "pulltime_thres": 1.0,
                "first_pull_time": 4.5,
            },
        ],
    )
    write_json(
        event_session / f"{stem}_supp_data_20260924_110427.json",
        {
            "manual_reward_times": [{"pump": 1, "time_s": 0.5}],
            "teensy_port": "COM8",
            "pump_port": "COM4",
            "pump_system": 2,
        },
    )


def build_expected_output() -> None:
    if EXPECTED_OUTPUT.exists():
        shutil.rmtree(EXPECTED_OUTPUT)
    exit_code = conversion.Converter(
        raw_dir=EXAMPLE_RAW,
        output_dir=EXPECTED_OUTPUT,
        config_path=CONFIG,
    ).run()
    if exit_code != 0:
        raise SystemExit(f"fixture conversion failed with exit code {exit_code}")
    summaries = summarize_output_tree(EXPECTED_OUTPUT)["nwb"]
    EXPECTED_NWB.write_text(json.dumps(summaries, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for path in EXPECTED_OUTPUT.rglob("*.nwb"):
        path.unlink()


if __name__ == "__main__":
    build_example_raw()
    build_expected_output()
    print(f"Fixtures written under {TESTS}")
