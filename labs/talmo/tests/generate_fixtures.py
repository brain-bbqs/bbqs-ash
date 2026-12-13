#!/usr/bin/env python3
"""(Re)generate the integration-test fixtures.

Builds a small mock of dandiset 000641 under ``tests/example_raw/`` with one MouseDyad-10M collection
(two sessions) and one SLAP-2M collection (one session), then runs the converter to rebuild the golden
trees under ``tests/expected_output/`` and the outline of each NWB file in ``tests/expected_nwb.json``.

The mock is generated, not lab data. File names, folder layout, HDF5 dataset names and the text formats
follow the real deposit. Camera counts, the skeleton and array sizes are cut down so the fixtures stay
small. Pose values are ramps of distinct numbers that float32 cannot hold, with the gaps real files have:
a frame without the animal, a node SLEAP did not place, and scores above 1.

Videos are made with the ``ffmpeg`` binary bundled by ``imageio-ffmpeg`` and probed through the
PyAV-backed ``tests/ffprobe_shim.py``, so the golden output is reproducible wherever the ``dev`` extra
is installed.

Run from ``labs/talmo/``::

    python3 tests/generate_fixtures.py

Only run this when you intend to update the committed fixtures.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import h5py
import imageio_ffmpeg
import numpy
import sleap_io

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent / "code"))
sys.path.insert(0, str(TESTS))

import convert_luc3d_to_bids as conv  # noqa: E402
from nwb_summary import summarize_output_tree  # noqa: E402

EXAMPLE_RAW = TESTS / "example_raw"
EXPECTED_OUTPUT = TESTS / "expected_output"
EXPECTED_NWB = TESTS / "expected_nwb.json"
SHIM = TESTS / "ffprobe_shim.py"
CONFIG = TESTS.parent / "code" / "config.yaml"
# Cut-down copies of the lab tables in code/, holding only the rows the mock sessions need.
TABLES = sorted((TESTS / "tables").glob("*.tsv"))
DATASETS = ("mouse-dyad-10m", "slap-2m")

# Three of the real skeleton's fifteen nodes.
NODES = ["Nose", "Head", "TTI"]
SKELETON_TOML = (
    "nodes = [ " + ", ".join(f'"{node}"' for node in NODES) + ",]\n"
    'edges = [ [ "TTI", "Head",], [ "Head", "Nose",],]\n'
    "edge_idxs = [ [ 2, 1,], [ 1, 0,],]\n"
)
FRAMES = 5
# The real cage file holds 24 landmarks.
LANDMARKS = 4


def ramp(*, shape: tuple[int, ...], start: float, step: float = 0.37) -> numpy.ndarray:
    """Distinct float64 values in C order, so that a swapped axis or track cannot go unnoticed."""
    values = start + step * numpy.arange(int(numpy.prod(shape)), dtype=numpy.float64).reshape(shape)
    return values


def write_video(*, path: Path, rate: str, pixel_format: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=size=64x48:rate={rate}",
        "-frames:v",
        str(FRAMES),
        "-c:v",
        "libx264",
        "-profile:v",
        "high",
        "-pix_fmt",
        pixel_format,
        "-bitexact",
        "-y",
        str(path),
    ]
    subprocess.run(command, check=True)


def camera_table(*, index: int, name: str) -> str:
    table = (
        f"[cam_{index}]\n"
        f'name = "{name}"\n'
        "size = [ 64, 48,]\n"
        f"matrix = [ [ {100.5 + index}, 0.0, 31.5,], [ 0.0, {100.5 + index}, 23.5,], [ 0.0, 0.0, 1.0,],]\n"
        "distortions = [ -0.2, 0.0, 0.0, 0.0, 0.0,]\n"
        f"rotation = [ 0.1, {0.2 * index}, 0.3,]\n"
        f"translation = [ {10.0 * index}, 20.0, 30.0,]\n\n"
    )
    return table


def write_calibration(*, path: Path, cameras: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(camera_table(index=index, name=name) for index, name in enumerate(cameras))
    path.write_text(text + "[metadata]\nadjusted = false\nerror = 0.5\n")


def write_slp(*, path: Path, video_name: str, tracks: list[str], provenance: dict) -> None:
    """A stand-in for a .slp the converter does not read, since its analysis file holds the same."""
    path.parent.mkdir(parents=True, exist_ok=True)
    metadata = {"version": "2.0.0", "skeletons": [], "nodes": [], "provenance": provenance}
    frame_type = numpy.dtype([("frame_id", "<u8"), ("video", "<u4"), ("frame_idx", "<u8")])
    with h5py.File(path, "w") as file:
        file.create_group("metadata").attrs["json"] = numpy.bytes_(json.dumps(metadata))
        videos = [json.dumps({"backend": {"filename": video_name, "grayscale": True}})]
        file.create_dataset("videos_json", data=numpy.array(videos, dtype="S"))
        file.create_dataset("tracks_json", data=numpy.array([json.dumps([0, name]) for name in tracks], dtype="S"))
        file.create_dataset("frames", data=numpy.zeros(FRAMES, dtype=frame_type))
        file.create_dataset("instances", data=numpy.zeros(FRAMES * len(tracks), dtype=[("instance_id", "<i8")]))


def write_side_predictions(*, path: Path, video_name: str, start: float) -> None:
    """A real SLEAP labels file, as the side-camera model writes it: two tracks that are fragments.

    Track 0 has instances in frames 0 and 2, with one node not placed. Track 1 covers frames 3 and 4, so
    the two are never alive together."""
    path.parent.mkdir(parents=True, exist_ok=True)
    skeleton = sleap_io.Skeleton(nodes=list(NODES), edges=[("TTI", "Head"), ("Head", "Nose")])
    video = sleap_io.Video(filename=video_name, open_backend=False)
    tracks = [sleap_io.Track(name=f"track_{index}") for index in range(2)]
    frames: dict[int, list[sleap_io.PredictedInstance]] = {}
    for track, frame_indices in ((0, (0, 2)), (1, (3, 4))):
        for frame in frame_indices:
            points = ramp(shape=(len(NODES), 2), start=start + 100 * track + 10 * frame)
            scores = ramp(shape=(len(NODES),), start=0.35 + 0.1 * frame, step=0.37)
            if (track, frame) == (0, 2):
                points[1], scores[1] = numpy.nan, numpy.nan
            frames.setdefault(frame, []).append(
                sleap_io.PredictedInstance.from_numpy(
                    points,
                    skeleton=skeleton,
                    point_scores=scores,
                    score=2.5 + frame,
                    tracking_score=0.9 - 0.1 * frame,
                    track=tracks[track],
                )
            )
    labels = sleap_io.Labels(
        labeled_frames=[
            sleap_io.LabeledFrame(video=video, frame_idx=frame, instances=instances)
            for frame, instances in sorted(frames.items())
        ],
        videos=[video],
        skeletons=[skeleton],
        tracks=tracks,
    )
    labels.provenance = {
        "sleap_nn_version": "0.2.0",
        "model_type": "bottom_up",
        "model_paths": ["/root/vast/eric/slap-side-model/260321_155949.bottomup.n=3558"],
    }
    sleap_io.save_slp(labels, str(path))


def write_analysis(
    *,
    path: Path,
    video_name: str,
    start: float,
    present: list[range],
    provenance: dict | None = None,
    points: numpy.ndarray | None = None,
    constant_score: float | None = None,
) -> None:
    """A SLEAP analysis file, with arrays shaped as SLEAP exports them.

    ``present`` gives the frames each track has an instance in. Track 0 also has one node SLEAP did not
    place, in its last frame. ``points``, shaped (frames, tracks, nodes, xy), replaces the ramp."""
    path.parent.mkdir(parents=True, exist_ok=True)
    count = len(present)
    tracks = ramp(shape=(count, 2, len(NODES), FRAMES), start=start)
    if points is not None:
        tracks = numpy.ascontiguousarray(numpy.transpose(points, (1, 3, 2, 0)))
    # The ramp passes 1, as SLEAP's point scores do.
    point_scores = ramp(shape=(count, len(NODES), FRAMES), start=0.35, step=0.07)
    instance_scores = ramp(shape=(count, FRAMES), start=0.41, step=0.05)
    tracking_scores = ramp(shape=(count, FRAMES), start=0.11, step=0.03)
    if constant_score is not None:
        point_scores[:], instance_scores[:], tracking_scores[:] = constant_score, constant_score, 0.0
    occupancy = numpy.zeros((FRAMES, count), dtype=numpy.uint8)
    for track, frames in enumerate(present):
        occupancy[list(frames), track] = 1
        absent = [frame for frame in range(FRAMES) if frame not in frames]
        tracks[track, :, :, absent] = numpy.nan
        point_scores[track, :, absent] = numpy.nan
        instance_scores[track, absent] = numpy.nan
        tracking_scores[track, absent] = numpy.nan
    last = present[0][-1]
    tracks[0, :, 1, last], point_scores[0, 1, last] = numpy.nan, 0.0
    with h5py.File(path, "w") as file:
        file.create_dataset("tracks", data=tracks)
        file.create_dataset("point_scores", data=point_scores)
        file.create_dataset("instance_scores", data=instance_scores)
        file.create_dataset("tracking_scores", data=tracking_scores)
        file.create_dataset("track_occupancy", data=occupancy)
        file.create_dataset("node_names", data=numpy.array(NODES, dtype="S"))
        file.create_dataset("track_names", data=numpy.array([f"track_{index}" for index in range(count)], dtype="S"))
        file.create_dataset("video_path", data=video_name)
        file.create_dataset("provenance", data=json.dumps(provenance or {}))


def write_points(*, path: Path, points: numpy.ndarray, description: str | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with h5py.File(path, "w") as file:
        dataset = file.create_dataset("tracks", data=points)
        if description:
            dataset.attrs["Description"] = description


def build_dyad_session(
    *,
    root: Path,
    folder: str,
    timestamp: str,
    calibration: str,
    cameras: dict[str, list[range]],
    tracks: list[str],
    full: bool,
    start: float,
) -> None:
    """One session. ``cameras`` maps each camera to the frames its 2D tracks have an instance in."""
    session = root / "sessions" / folder
    session.mkdir(parents=True, exist_ok=True)
    with h5py.File(session / f"{timestamp}_points3d_translated_rotated_metric.h5", "w") as file:
        file.create_dataset("tracks", data=ramp(shape=(FRAMES, 2, len(NODES), 3), start=start, step=0.0037))
        file.create_dataset("node_names", data=numpy.array(NODES, dtype=object), dtype=h5py.string_dtype())
        file.create_dataset("track_names", data=numpy.array(tracks, dtype=object), dtype=h5py.string_dtype())
        file.create_dataset("recording_frame_rate", data=150.1054)
        file.create_dataset("experimental_code", data="ACL2MSFSd")
    write_calibration(path=session / "calibration" / f"{calibration}_calibration.toml", cameras=list(cameras))
    if full:
        (session / "calibration" / f"{calibration}_cboard.toml").write_text(
            "board_x = 8\nboard_y = 11\nsquare_length = 24\nmarker_length = 18.75\nmarker_bits = 4\ndict_size = 1000\n"
        )
        with h5py.File(session / "calibration" / f"{calibration}_calibration.metadata.h5", "w") as file:
            corners = file.create_dataset("detected_corners", data=numpy.zeros((len(cameras), 3, 4, 2)))
            corners.attrs["Description"] = f"Shape: (n_cams, n_frames, n_corners, 2). View order: {list(cameras)}."
    models = "/mnt/cup/labs/falkner/Bartul/SLEAP/models"
    provenance = {
        "sleap_version": "1.3.3",
        "predictor": "TopDownPredictor",
        "model_paths": [
            f"{models}/250505_195550.centroid_N=39644/training_config.json",
            f"{models}/250505_195550.centered_instance_N=39644/training_config.json",
        ],
    }
    for index, (camera, present) in enumerate(cameras.items()):
        stem = f"{camera}-{timestamp}"
        write_video(path=session / camera / f"{stem}.mp4", rate="150", pixel_format="yuv420p")
        write_slp(
            path=session / camera / f"{stem}.slp",
            video_name=f"F:/Data/{folder}/{stem}.mp4",
            tracks=[f"track_{track}" for track in range(len(present))],
            provenance=provenance,
        )
        write_analysis(
            path=session / camera / f"{stem}.analysis.h5",
            video_name=f"{stem}.mp4",
            start=start + 1000 * (index + 1),
            present=present,
            provenance=provenance,
        )


def build_dyad(root: Path, /) -> None:
    session = root / "sessions"
    everywhere = range(FRAMES)
    # One track per animal in each camera. The female is missing from the first frame of both.
    build_dyad_session(
        root=root,
        folder="20250827_141755",
        timestamp="20250827141804",
        calibration="20250821100634",
        cameras={"21241563": [everywhere, range(1, FRAMES)], "22085397": [everywhere, range(1, FRAMES)]},
        tracks=["181321_0", "181313_3"],
        full=True,
        start=0.1,
    )
    # Mirrors the 2025-09-08 sessions, which lack the board and detections files, and the camera of session
    # 20250904_140306 whose 2D broke into more tracks than there are animals. Track 2 starts after track 0 has
    # ended, with a frame between them, and track 1 runs beside both.
    build_dyad_session(
        root=root,
        folder="20250908_152229",
        timestamp="20250908152238",
        calibration="20250904115349",
        cameras={"21241563": [range(0, 2), everywhere, range(3, FRAMES)]},
        tracks=["181321_0", "164332_1"],
        full=False,
        start=0.2,
    )
    (session / "20250908_152229" / "notes.txt").write_text("A file no mapping rule covers.\n")
    (root / "README.md").write_text("# MouseDyad-10M\n\nMock of the lab README for the integration test.\n")
    (root / "manifest.csv").write_text("path,size_bytes,category\nREADME.md,1,metadata\n")
    # The real tables end in an issues column that is empty in every row.
    (root / "qc_sessions.csv").write_text("session,track_names,issues\n20250827_141755,181321_0|181313_3,\n")
    # One count is wrong on purpose, to exercise the frame-count cross-check.
    (root / "qc_views.csv").write_text(
        "session,camera,video_nb_frames\n"
        f"20250827_141755,21241563,{FRAMES}\n"
        f"20250827_141755,22085397,{FRAMES + 1}\n"
        f"20250908_152229,21241563,{FRAMES}\n"
    )
    (root / "mouse_skeleton.toml").write_text(SKELETON_TOML)
    model = root / "models" / "sleap-nn" / "250505_195550.centroid_N_39644"
    model.mkdir(parents=True)
    (model / "training_config.yaml").write_text("model: mock\n")


def build_slap(root: Path, /) -> None:
    folder, date = "10072022120554", "2022-10-07"
    session = root / "sessions" / date / folder
    cameras = {"back": "10072022120551", "side": "10072022120559"}
    session.mkdir(parents=True)
    write_calibration(path=session / "calibration.toml", cameras=list(cameras))
    # A quarter turn about z and a shift, written as strings like the real file.
    rotation = numpy.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    translation = numpy.array([1.5, -2.0, 10.0])
    rows = ", ".join("[ " + ", ".join(f'"{value}"' for value in row) + ",]" for row in rotation.tolist())
    (session / "alignment.toml").write_text(
        f"rotation = [ {rows},]\n"
        "translation = [ " + ", ".join(f'"{value}"' for value in translation.tolist()) + ",]\n"
        'data_path = "cage_data/2022-10-07/10072022120554/cage_points3d.h5"\n'
    )
    shape_note = "Shape: (n_frames, n_tracks, n_nodes, 3)."
    camera_frame = ramp(shape=(FRAMES, 1, len(NODES), 3), start=300.3)
    write_points(path=session / "points3d.h5", points=camera_frame, description=shape_note)
    write_points(
        path=session / "aligned_points3d.h5", points=(camera_frame - translation) @ rotation.T, description=shape_note
    )
    write_points(
        path=session / "aligned_cage_points3d.h5",
        points=ramp(shape=(1, 1, LANDMARKS, 3), start=-50.5, step=7.3),
        description=shape_note,
    )
    reprojected = {
        camera: ramp(shape=(FRAMES, 1, len(NODES), 2), start=400.4 + 100 * index)
        for index, camera in enumerate(cameras)
    }
    with h5py.File(session / "reprojections.h5", "w") as file:
        for camera, points in reprojected.items():
            file.create_dataset(camera, data=points)

    everywhere = range(FRAMES)
    for camera, timestamp in cameras.items():
        directory = session / camera
        prefix = f"{camera}-{timestamp}-0000"
        video_name = f"{prefix}_h264_CRF20_denoised.mp4"
        write_video(path=directory / video_name, rate="30", pixel_format="yuvj420p")
        old = f"{prefix}_h265_CRF30_denoised.mp4"
        write_slp(path=directory / f"{old}.reprojections.slp", video_name=video_name, tracks=["track_0"], provenance={})
        # The camera's own reprojection file repeats reprojections.h5, leaves out one point, and scores each.
        write_analysis(
            path=directory / f"{old}.reprojections.slp.h5",
            video_name=video_name,
            start=0.0,
            present=[everywhere],
            points=reprojected[camera],
            constant_score=0.5 if camera == "side" else None,
        )
        if camera == "side":
            write_side_predictions(
                path=directory / f"{prefix}_h265_CRF12_denoised.mp4.predictions.slp", video_name=video_name, start=600.6
            )
        else:
            proofread = directory / f"{old}.predictions.proofread.slp"
            write_slp(path=proofread, video_name=video_name, tracks=["track_0"], provenance={})
            write_analysis(
                path=Path(f"{proofread}.analysis.h5"), video_name=video_name, start=500.5, present=[range(1, FRAMES)]
            )
            # The real deposit has three such strays, which no mapping rule covers.
            stray = directory / f"{prefix}_h265_CRF12_denoised.mp4.predictions.proofread.slpanalysis.h5"
            write_analysis(path=stray, video_name=video_name, start=500.5, present=[range(1, FRAMES)])

    header = "\tsession\tsession_path\twhite_mice\tagouti_mice\tblack_mice\tanimals\tobstacle_rating\tbedding\tframes"
    header += "\tduration\tdifficulty\n"
    row = f"0\t{folder}\t{date}/{folder}\t0\t0\t1\t1\t0\tblack\t{FRAMES}\t\t1\n"
    (root / "master_sheet.tsv").write_text(header + row)
    (root / "master_sheet_side_model.tsv").write_text(header + row)
    (root / "README.md").write_text("# SLAP-2M\n\nMock of the lab README for the integration test.\n")
    (root / "manifest.csv").write_text("path,size_bytes,category\nREADME.md,1,metadata\n")
    (root / "qc_sessions.csv").write_text(f"idx,session,issues\n0,{folder},\n")
    (root / "qc_views.csv").write_text(
        f"idx,session,camera,video_nb_frames\n0,{folder},back,{FRAMES}\n1,{folder},side,{FRAMES}\n"
    )
    (root / "mouse_skeleton.toml").write_text(SKELETON_TOML)
    model = root / "models" / "sleap-legacy" / "221106_013736.centroid.n_9068"
    model.mkdir(parents=True)
    (model / "training_config.json").write_text('{"model": "mock"}\n')


def build_example_raw() -> None:
    if EXAMPLE_RAW.exists():
        shutil.rmtree(EXAMPLE_RAW)
    raw = EXAMPLE_RAW / "sourcedata" / "raw"
    build_dyad(raw / "luc3d" / "MouseDyad-10M")
    build_slap(raw / "luc3d" / "SLAP-2M")
    (raw / ".transfer").mkdir()
    (raw / ".transfer" / "transfer-mock.json").write_text('{"schemaVersion": "1.0.0"}\n')


def build_expected_output() -> None:
    """The golden trees, with the outline of each NWB file in place of the file itself."""
    if EXPECTED_OUTPUT.exists():
        shutil.rmtree(EXPECTED_OUTPUT)
    outlines = {}
    for dataset in DATASETS:
        conv.convert_dataset(
            incoming_dir=EXAMPLE_RAW,
            standardized_dir=EXPECTED_OUTPUT / dataset,
            config_path=CONFIG,
            dataset_key=dataset,
            ffprobe_bin=str(SHIM),
            table_paths=TABLES,
        )
        outlines[dataset] = summarize_output_tree(EXPECTED_OUTPUT / dataset)
        for path in (EXPECTED_OUTPUT / dataset).rglob("*.nwb"):
            path.unlink()
    EXPECTED_NWB.write_text(json.dumps(outlines, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    build_example_raw()
    build_expected_output()
    print(f"\nFixtures written:\n  {EXAMPLE_RAW}\n  {EXPECTED_OUTPUT}\n  {EXPECTED_NWB}")
