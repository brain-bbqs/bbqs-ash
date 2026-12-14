"""What the NWB file of a session holds, checked against the source files it was written from.

``tests/test_conversion.py`` compares each file's outline with the golden one. These tests read the mock
deposit themselves, so they also hold when the golden outline is regenerated: every array must come back
bit for bit, as float64, under the name the approved plan gives it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import h5py
import numpy
import nwbinspector
import pynwb
import pytest
import sleap_io

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent / "code"))

import convert_luc3d_to_bids as conv  # noqa: E402

pytestmark = pytest.mark.ai_generated

EXAMPLE_RAW = TESTS / "example_raw"
SHIM = TESTS / "ffprobe_shim.py"
CONFIG = TESTS.parent / "code" / "config.yaml"
TABLES = sorted((TESTS / "tables").glob("*.tsv"))
DYAD_RAW = EXAMPLE_RAW / "sourcedata/raw/luc3d/MouseDyad-10M/sessions"
SLAP_RAW = EXAMPLE_RAW / "sourcedata/raw/luc3d/SLAP-2M/sessions/2022-10-07/10072022120554"
DERIVATIVE = "derivatives/pipeline-luc3d"
NWB_FILES = {
    name: f"{DERIVATIVE}/sub-{subject}/ses-{session}/sub-{subject}_ses-{session}_behavior+image.nwb"
    for name, subject, session in (
        ("dyad", "181313x181321", "20250827141755"),
        ("fragmented", "164332x181321", "20250908152229"),
        ("slap", "cohortW0A0B1", "20221007120554"),
    )
}
DATASET_OF = {"dyad": "mouse-dyad-10m", "fragmented": "mouse-dyad-10m", "slap": "slap-2m"}
NODES = ["Nose", "Head", "TTI"]


def convert(*, dataset: str, output: Path, incoming: Path = EXAMPLE_RAW, **options) -> int:
    exit_code = conv.convert_dataset(
        incoming_dir=incoming,
        standardized_dir=output,
        config_path=CONFIG,
        dataset_key=dataset,
        ffprobe_bin=str(SHIM),
        **{"table_paths": TABLES, **options},
    )
    return exit_code


@pytest.fixture(scope="module")
def converted(tmp_path_factory) -> dict[str, Path]:
    """Both datasets converted once. Maps each to its study root."""
    roots = {}
    for dataset in sorted(set(DATASET_OF.values())):
        roots[dataset] = tmp_path_factory.mktemp(dataset)
        assert convert(dataset=dataset, output=roots[dataset]) == 0
    return roots


@pytest.fixture(scope="module")
def nwb_paths(converted) -> dict[str, Path]:
    paths = {name: converted[DATASET_OF[name]] / relative for name, relative in NWB_FILES.items()}
    return paths


@pytest.fixture(scope="module")
def nwb(nwb_paths):
    """The three NWB files, open for reading."""
    ios = {name: pynwb.NWBHDF5IO(str(path), "r") for name, path in nwb_paths.items()}
    yield {name: io.read() for name, io in ios.items()}
    for io in ios.values():
        io.close()


def same(*, actual, expected) -> bool:
    """Bit-for-bit equality of two float64 arrays, NaN included."""
    actual, expected = numpy.asarray(actual), numpy.asarray(expected)
    equal = actual.dtype == numpy.float64 and actual.shape == expected.shape
    equal = equal and numpy.array_equal(actual, expected.astype(numpy.float64), equal_nan=True)
    return bool(equal)


def read_analysis(path: Path, /) -> dict[str, numpy.ndarray]:
    with h5py.File(path, "r") as file:
        arrays = {name: file[name][()] for name in ("tracks", "point_scores", "instance_scores", "tracking_scores")}
        arrays["track_occupancy"] = file["track_occupancy"][()]
    return arrays


def assert_view_matches(*, view, scores, source: dict[str, numpy.ndarray], track: int, frames: slice = slice(None)):
    """One track of a SLEAP analysis file against the PoseEstimation and TrackScores written from it."""
    for index, node in enumerate(NODES):
        series = view.pose_estimation_series[node]
        assert same(actual=series.data[:], expected=source["tracks"][track, :, index, frames].T), node
        assert same(actual=series.confidence[:], expected=source["point_scores"][track, index, frames]), node
    expected = numpy.column_stack(
        [
            source["instance_scores"][track, frames],
            source["tracking_scores"][track, frames],
            source["track_occupancy"][frames, track],
        ]
    )
    assert same(actual=scores.data[:], expected=expected)


@pytest.mark.parametrize(("track", "animal"), [(0, "181321"), (1, "181313")])
def test_each_animal_holds_its_3d_and_its_2d_of_every_camera(nwb, track, animal):
    session = DYAD_RAW / "20250827_141755"
    behavior = nwb["dyad"].processing["behavior"]
    container = behavior[f"MultiCameraPoseEstimation_{animal}"]

    with h5py.File(session / "20250827141804_points3d_translated_rotated_metric.h5", "r") as file:
        points3d = file["tracks"][()]
    for index, node in enumerate(NODES):
        series = container.pose_estimation_series[node]
        assert same(actual=series.data[:], expected=points3d[:, track, index, :]), node
        assert (series.unit, series.rate, series.starting_time) == ("meters", 150.1054, 0.0)
        assert series.confidence is None

    assert sorted(container.pose_estimations) == ["PoseEstimation_21241563", "PoseEstimation_22085397"]
    for camera in ("21241563", "22085397"):
        view = container.pose_estimations[f"PoseEstimation_{camera}"]
        assert_view_matches(
            view=view,
            scores=behavior[f"TrackScores_{animal}_{camera}"],
            source=read_analysis(session / camera / f"{camera}-20250827141804.analysis.h5"),
            track=track,
        )
        assert view.device is nwb["dyad"].devices[f"camera_{camera}"]
        assert view.source_video is nwb["dyad"].acquisition[f"video_{camera}"]
        assert view.skeleton is behavior["Skeletons"].skeletons["mouse"]
        assert (view.source_software, view.source_software_version) == ("SLEAP", "1.3.3")
        assert view.scorer == "250505_195550.centroid_N=39644 and 250505_195550.centered_instance_N=39644"


def test_mock_points_cannot_be_held_as_float32():
    """Otherwise the bit-for-bit comparisons above would not show a lost float64."""
    source = read_analysis(DYAD_RAW / "20250827_141755/21241563/21241563-20250827141804.analysis.h5")
    points = source["tracks"][~numpy.isnan(source["tracks"])]

    assert not numpy.array_equal(points, points.astype(numpy.float32).astype(numpy.float64))
    assert numpy.nanmax(source["point_scores"]) > 1


def track_of(*, first: int, frames: int) -> conv.Track2D:
    track = conv.Track2D(
        points=numpy.zeros((frames, 1, 2)),
        confidence=numpy.zeros((frames, 1)),
        scores=numpy.zeros((frames, 2)),
        first_frame=first,
    )
    return track


@pytest.mark.parametrize(
    ("spans", "expected"),
    [
        pytest.param([(0, 3), (3, 2)], [0, 0], id="a track that starts when another has ended takes its slot"),
        pytest.param([(0, 3), (2, 2)], [0, 1], id="a track that starts in another's last frame does not"),
        pytest.param([(0, 3), (3, 2), (1, 3)], [0, 0, 1], id="tracks are placed by first frame, not by number"),
        pytest.param([(0, 2), (0, 2)], [0, 1], id="the lower number goes first among equal first frames"),
        pytest.param([(0, 9), (0, 2), (5, 1)], [0, 1, 1], id="the lowest free slot is taken"),
        pytest.param([None, (4, 1), None], [None, 0, None], id="an empty track takes none"),
        pytest.param([], [], id="no tracks"),
    ],
)
def test_assign_slots(spans, expected):
    tracks = [None if span is None else track_of(first=span[0], frames=span[1]) for span in spans]

    slots = conv.assign_slots(tracks)

    assert slots == expected


@pytest.mark.parametrize(("slot", "members"), [(0, [(0, 0, 1), (2, 3, 4)]), (1, [(1, 0, 4)])])
def test_tracks_of_a_camera_with_more_tracks_than_animals_share_slots_beside_the_animals(nwb, slot, members):
    """Track 2 starts after track 0 has ended, so one slot holds both. Track 1 runs beside them in another.

    ``members`` gives each track of the slot with its first and last frame. No track holds frame 2 of slot 0."""
    behavior = nwb["fragmented"].processing["behavior"]
    source = read_analysis(DYAD_RAW / "20250908_152229/21241563/21241563-20250908152238.analysis.h5")
    view = behavior[f"PoseEstimation_21241563_slot{slot}"]
    points = numpy.full((5, len(NODES), 2), numpy.nan)
    confidence = numpy.full((5, len(NODES)), numpy.nan)
    scores = numpy.full((5, 4), numpy.nan)
    for track, first, last in members:
        rows = slice(first, last + 1)
        points[rows] = numpy.transpose(source["tracks"][track, :, :, rows], (2, 1, 0))
        confidence[rows] = source["point_scores"][track, :, rows].T
        scores[rows, 0] = source["instance_scores"][track, rows]
        scores[rows, 1] = source["tracking_scores"][track, rows]
        scores[rows, 2] = source["track_occupancy"][rows, track]
        scores[rows, 3] = track

    for index, node in enumerate(NODES):
        series = view.pose_estimation_series[node]
        assert same(actual=series.data[:], expected=points[:, index]), node
        assert same(actual=series.confidence[:], expected=confidence[:, index]), node
        assert series.starting_time == 0.0
    assert same(actual=behavior[f"TrackScores_slot{slot}_21241563"].data[:], expected=scores)
    assert "The file holds 3 tracks, and the largest number alive at once is 2" in view.description
    assert f"This slot holds {'2 tracks, one after another' if slot == 0 else '1 track'}." in view.description
    assert sorted(name for name in behavior.data_interfaces if "21241563" in name) == [
        "PoseEstimation_21241563_slot0",
        "PoseEstimation_21241563_slot1",
        "TrackScores_slot0_21241563",
        "TrackScores_slot1_21241563",
    ]
    for animal in ("181321", "164332"):
        container = behavior[f"MultiCameraPoseEstimation_{animal}"]
        assert len(container.pose_estimations) == 0
        assert len(container.pose_estimation_series) == len(NODES)


def test_slap_animal_holds_arena_3d_proofread_2d_and_reprojections(nwb):
    behavior = nwb["slap"].processing["behavior"]
    container = behavior["MultiCameraPoseEstimation_track0"]
    prefix = "back-10072022120551-0000_h265_CRF30_denoised.mp4"

    with h5py.File(SLAP_RAW / "aligned_points3d.h5", "r") as file:
        arena = file["tracks"][()]
    with h5py.File(SLAP_RAW / "reprojections.h5", "r") as file:
        reprojected = {camera: file[camera][()] for camera in file}
    for index, node in enumerate(NODES):
        series = container.pose_estimation_series[node]
        assert same(actual=series.data[:], expected=arena[:, 0, index, :]), node
        assert (series.unit, series.rate) == ("millimeters", 30.0)
        assert "R (p - t)" in series.reference_frame
    assert sorted(container.pose_estimations) == [
        "PoseEstimation_back",
        "PoseEstimation_back_reprojection",
        "PoseEstimation_side_reprojection",
    ]
    assert_view_matches(
        view=container.pose_estimations["PoseEstimation_back"],
        scores=behavior["TrackScores_track0_back"],
        source=read_analysis(SLAP_RAW / "back" / f"{prefix}.predictions.proofread.slp.analysis.h5"),
        track=0,
    )
    for camera, own in (("back", prefix), ("side", "side-10072022120559-0000_h265_CRF30_denoised.mp4")):
        view = container.pose_estimations[f"PoseEstimation_{camera}_reprojection"]
        scored = read_analysis(SLAP_RAW / camera / f"{own}.reprojections.slp.h5")
        # The points are those of reprojections.h5, which has the one its camera's own file leaves out.
        for index, node in enumerate(NODES):
            series = view.pose_estimation_series[node]
            assert same(actual=series.data[:], expected=reprojected[camera][:, 0, index, :]), node
            assert not numpy.isnan(series.data[:]).any()
            assert same(actual=series.confidence[:], expected=scored["point_scores"][0, index]), node
        assert numpy.isnan(scored["tracks"]).any()
        expected = numpy.column_stack(
            [scored["instance_scores"][0], scored["tracking_scores"][0], scored["track_occupancy"][:, 0]]
        )
        assert same(actual=behavior[f"TrackScores_track0_{camera}_reprojection"].data[:], expected=expected)
        assert view.device is nwb["slap"].devices[f"camera_{camera}"]


def test_slap_calibration_frame_3d_and_landmarks(nwb):
    behavior = nwb["slap"].processing["behavior"]
    container = behavior["MultiCameraPoseEstimation_track0_calibrationframe"]

    with h5py.File(SLAP_RAW / "points3d.h5", "r") as file:
        calibration_frame = file["tracks"][()]
    with h5py.File(SLAP_RAW / "aligned_cage_points3d.h5", "r") as file:
        landmarks = file["tracks"][()]
    for index, node in enumerate(NODES):
        assert same(
            actual=container.pose_estimation_series[node].data[:], expected=calibration_frame[:, 0, index, :]
        ), node
    assert len(container.pose_estimations) == 0
    table = behavior["ArenaLandmarks"]
    assert table.colnames == ("x", "y", "z")
    for axis, name in enumerate("xyz"):
        assert same(actual=table[name].data[:], expected=landmarks[0, 0, :, axis]), name


def test_side_camera_tracks_share_a_slot_and_keep_the_float64_of_their_file(nwb):
    """sleap-io's whole-file array is float32. The instances it reads hold the file's float64.

    Track 0 runs from frame 0 to frame 2, without an instance in frame 1. Track 1 follows in frames 3 and 4,
    so one slot holds both."""
    behavior = nwb["slap"].processing["behavior"]
    view = behavior["PoseEstimation_side_slot0"]
    labels = sleap_io.load_slp(
        str(SLAP_RAW / "side/side-10072022120559-0000_h265_CRF12_denoised.mp4.predictions.slp"), open_videos=False
    )
    points = numpy.full((5, len(NODES), 2), numpy.nan)
    confidence = numpy.full((5, len(NODES)), numpy.nan)
    scores = numpy.full((5, 3), numpy.nan)
    scores[0:3, 2], scores[3:5, 2] = 0, 1
    found: dict[int, list[int]] = {0: [], 1: []}
    for frame in labels.labeled_frames:
        for instance in frame.instances:
            track = 0 if instance.track is labels.tracks[0] else 1
            found[track].append(frame.frame_idx)
            points[frame.frame_idx] = instance.numpy()
            confidence[frame.frame_idx] = instance.points["score"]
            scores[frame.frame_idx, :2] = (instance.score, instance.tracking_score)

    assert found == {0: [0, 2], 1: [3, 4]}
    for index, node in enumerate(NODES):
        series = view.pose_estimation_series[node]
        assert same(actual=series.data[:], expected=points[:, index]), node
        assert same(actual=series.confidence[:], expected=confidence[:, index]), node
        assert series.starting_time == 0.0
    assert same(actual=behavior["TrackScores_slot0_side"].data[:], expected=scores)
    assert sorted(name for name in behavior.data_interfaces if name.endswith(("_side", "_side_slot0"))) == [
        "PoseEstimation_side_slot0",
        "TrackScores_slot0_side",
    ]
    assert (view.source_software, view.source_software_version) == ("sleap-nn", "0.2.0")
    assert view.scorer == "260321_155949.bottomup.n=3558"
    assert "not proofread" in view.description and "not used by the 3D pose" in view.description
    assert "This slot holds 2 tracks, one after another." in view.description


def test_side_camera_points_are_not_rounded_to_float32(nwb):
    data = nwb["slap"].processing["behavior"]["PoseEstimation_side_slot0"].pose_estimation_series["Nose"].data[:]

    assert data[0, 0] == 600.6
    assert numpy.float64(numpy.float32(600.6)) != 600.6


@pytest.mark.parametrize("name", sorted(NWB_FILES))
def test_cameras_carry_their_calibration_and_link_their_video(nwb, nwb_paths, name):
    nwbfile = nwb[name]
    assert list(nwbfile.device_models) == ["Blackfly S"]
    assert nwbfile.device_models["Blackfly S"].manufacturer == "FLIR"
    for device_name, device in nwbfile.devices.items():
        label = device_name.removeprefix("camera_")
        video = nwbfile.acquisition[f"video_{label}"]
        rotation = numpy.asarray(device.rotation_matrix[:])

        assert type(device).__name__ == "CalibratedCamera"
        assert device.model is nwbfile.device_models["Blackfly S"]
        for field in ("intrinsic_matrix", "distortion_coefficients", "rotation_matrix", "translation_vector"):
            assert numpy.asarray(getattr(device, field)[:]).dtype == numpy.float64, field
        assert numpy.allclose(rotation @ rotation.T, numpy.eye(3), atol=1e-12)
        assert video.device is device
        assert (video.format, int(video.num_samples), video.starting_time) == ("external", 5, 0.0)
        assert (nwb_paths[name].parent / video.external_file[0]).is_file()
    serials = {device.serial_number for device in nwbfile.devices.values()}
    assert serials == ({None} if name == "slap" else {name.removeprefix("camera_") for name in nwbfile.devices})


@pytest.mark.parametrize("name", sorted(NWB_FILES))
def test_nwb_validates_and_the_inspector_flags_nothing(nwb_paths, name):
    """NWB Inspector under DANDI's configuration."""
    errors = pynwb.validate(path=str(nwb_paths[name]))
    errors = errors[0] if isinstance(errors, tuple) else errors
    config = nwbinspector.load_config(filepath_or_keyword="dandi")

    messages = list(nwbinspector.inspect_nwbfile(nwbfile_path=str(nwb_paths[name]), config=config))

    assert errors == []
    assert [(message.check_function_name, message.location) for message in messages] == []


def test_identifier_follows_from_dataset_and_session(nwb):
    assert nwb["dyad"].identifier == conv.nwb_identifier(dataset_key="mouse-dyad-10m", session="20250827141755")
    assert nwb["dyad"].identifier == "aa8a5d76-4193-504e-93bf-30b9cd4e3b53"
    assert nwb["dyad"].identifier != nwb["fragmented"].identifier
    assert nwb["dyad"].session_start_time.isoformat() == "2025-08-27T14:18:04-04:00"


@pytest.mark.parametrize(
    ("vector", "expected"),
    [
        ([0.0, 0.0, 0.0], [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]),
        ([0.0, 0.0, numpy.pi / 2], [[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]),
        ([numpy.pi, 0.0, 0.0], [[1.0, 0.0, 0.0], [0.0, -1.0, 0.0], [0.0, 0.0, -1.0]]),
        # cv2.Rodrigues of cam_1 of the real session 20250827_141755, to the digits shown.
        (
            [-0.05926038746651639, 0.9734902252552207, 2.978847131278023],
            [[-0.99926, -0.01854, -0.03371], [-0.00495, -0.80706, 0.59045], [-0.03816, 0.59018, 0.80637]],
        ),
    ],
)
def test_rotation_matrix(vector, expected):
    matrix = conv.rotation_matrix(vector)

    assert numpy.allclose(matrix, numpy.array(expected), atol=1e-5)
    assert numpy.isclose(numpy.linalg.det(matrix), 1.0)


def chunk_layout(path: Path, /) -> tuple[dict[str, tuple], int, int]:
    """Chunk shape and filters of every chunked dataset, the last byte of the others, and the first chunk's."""
    chunked, contiguous_end, first_chunk = {}, 0, None

    def visit(name, item):
        nonlocal contiguous_end, first_chunk
        if not isinstance(item, h5py.Dataset) or name.startswith("specifications"):
            return
        if item.chunks is None:
            offset = item.id.get_offset()
            if offset is not None:
                contiguous_end = max(contiguous_end, offset + item.id.get_storage_size())
            return
        chunked[name] = (item.chunks, item.compression, item.shuffle)
        offsets = [item.id.get_chunk_info(index).byte_offset for index in range(item.id.get_num_chunks())]
        first_chunk = min([*offsets, *([] if first_chunk is None else [first_chunk])])

    with h5py.File(path, "r") as file:
        file.visititems(visit)
    return chunked, contiguous_end, first_chunk


def test_long_series_are_chunked_along_time_gzipped_and_written_last(tmp_path, monkeypatch, nwb_paths):
    """With the thresholds lowered to the mock's five frames, every pose and score array takes the path a
    real session's take: chunks along time, gzip, and a place after everything a reader needs to list the file."""
    monkeypatch.setattr(conv, "COMPRESS_FROM_FRAMES", 2)
    monkeypatch.setattr(conv, "CHUNK_FRAMES", 2)

    assert convert(dataset="mouse-dyad-10m", output=tmp_path) == 0
    chunked, contiguous_end, first_chunk = chunk_layout(tmp_path / NWB_FILES["dyad"])
    plain, _, _ = chunk_layout(nwb_paths["dyad"])

    behavior = "processing/behavior"
    nose = f"{behavior}/MultiCameraPoseEstimation_181321/PoseEstimation_21241563/Nose"
    assert plain == {}
    assert chunked[f"{nose}/data"] == ((2, 2), "gzip", True)
    assert chunked[f"{nose}/confidence"] == ((2,), "gzip", True)
    assert chunked[f"{behavior}/MultiCameraPoseEstimation_181321/Nose/data"] == ((2, 3), "gzip", True)
    assert chunked[f"{behavior}/TrackScores_181321_21241563/data"] == ((2, 3), "gzip", True)
    assert len(chunked) == 2 * (3 + 2 * 3 * 2) + 4
    assert first_chunk >= contiguous_end
    with h5py.File(tmp_path / NWB_FILES["dyad"], "r") as small, h5py.File(nwb_paths["dyad"], "r") as whole:
        for name in chunked:
            assert same(actual=small[name][()], expected=whole[name][()]), name


def test_failed_nwb_write_leaves_no_file_and_no_converted_session(tmp_path, monkeypatch):
    def refuse(self, *args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(pynwb.NWBHDF5IO, "write", refuse)
    results = tmp_path / "results.json"

    exit_code = convert(dataset="slap-2m", output=tmp_path / "out", results_path=results)

    assert exit_code == 1
    assert json.loads(results.read_text())["failed"] == {"10072022120554": "OSError: disk full"}
    assert list((tmp_path / "out").rglob("*.nwb*")) == []
    assert list((tmp_path / "out").rglob("*_scans.tsv")) == []


def test_reprojection_files_without_reprojections_h5_are_reported(tmp_path, capsys):
    incoming = tmp_path / "in"
    conv.shutil.copytree(EXAMPLE_RAW, incoming)
    (incoming / SLAP_RAW.relative_to(EXAMPLE_RAW) / "reprojections.h5").unlink()

    exit_code = convert(dataset="slap-2m", output=tmp_path / "out", incoming=incoming)

    report = capsys.readouterr().out
    assert exit_code == 0
    assert "No reprojections.h5, so the cameras' own reprojection files are not written" in report
    with pynwb.NWBHDF5IO(str(tmp_path / "out" / NWB_FILES["slap"]), "r") as io:
        container = io.read().processing["behavior"]["MultiCameraPoseEstimation_track0"]
        assert sorted(container.pose_estimations) == ["PoseEstimation_back"]


def test_side_camera_predictions_beyond_the_video_are_kept_and_reported(tmp_path, capsys):
    """The slots span the video. A prediction past its last frame lengthens them, so that nothing is dropped."""
    incoming = tmp_path / "in"
    conv.shutil.copytree(EXAMPLE_RAW, incoming)
    predictions = incoming / SLAP_RAW.relative_to(EXAMPLE_RAW)
    predictions = predictions / "side/side-10072022120559-0000_h265_CRF12_denoised.mp4.predictions.slp"
    labels = sleap_io.load_slp(str(predictions), open_videos=False)
    labels.labeled_frames[-1].frame_idx = 7
    sleap_io.save_slp(labels, str(predictions))

    exit_code = convert(dataset="slap-2m", output=tmp_path / "out", incoming=incoming)

    report = capsys.readouterr().out
    assert exit_code == 0
    assert "Camera side: the 2D predictions reach frame 7, the video has 5 frames" in report
    with pynwb.NWBHDF5IO(str(tmp_path / "out" / NWB_FILES["slap"]), "r") as io:
        behavior = io.read().processing["behavior"]
        nose = behavior["PoseEstimation_side_slot0"].pose_estimation_series["Nose"].data[:]
        tracks = behavior["TrackScores_slot0_side"].data[:, 2]
    assert nose.shape == (8, 2)
    assert same(actual=tracks, expected=numpy.array([0, 0, 0, 1, 1, 1, 1, 1], dtype=numpy.float64))
    assert same(actual=nose[7], expected=labels.labeled_frames[-1].instances[0].numpy()[0])
    assert numpy.isnan(nose[4:7]).all()


def test_slp_without_its_analysis_file_fails_the_session(tmp_path):
    """The NWB is written from the analysis file. A camera with only the .slp would lose its 2D silently."""
    incoming = tmp_path / "in"
    conv.shutil.copytree(EXAMPLE_RAW, incoming)
    session = incoming / "sourcedata/raw/luc3d/MouseDyad-10M/sessions/20250908_152229"
    (session / "21241563/21241563-20250908152238.analysis.h5").unlink()
    results = tmp_path / "results.json"

    exit_code = convert(dataset="mouse-dyad-10m", output=tmp_path / "out", incoming=incoming, results_path=results)

    assert exit_code == 1
    assert "without the .analysis.h5" in json.loads(results.read_text())["failed"]["20250908_152229"]
