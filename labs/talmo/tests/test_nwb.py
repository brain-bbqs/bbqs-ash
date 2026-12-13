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


@pytest.mark.parametrize(("track", "first", "last"), [(0, 0, 1), (1, 0, 4), (2, 2, 4)])
def test_tracks_of_a_camera_with_more_tracks_than_animals_sit_beside_the_animals(nwb, track, first, last):
    behavior = nwb["fragmented"].processing["behavior"]
    source = read_analysis(DYAD_RAW / "20250908_152229/21241563/21241563-20250908152238.analysis.h5")
    view = behavior[f"PoseEstimation_21241563_track{track}"]

    assert_view_matches(
        view=view,
        scores=behavior[f"TrackScores_track{track}_21241563"],
        source=source,
        track=track,
        frames=slice(first, last + 1),
    )
    for series in view.pose_estimation_series.values():
        assert series.starting_time == first / 150.1054
    assert f"frames {first} to {last} of the video" in view.description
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


@pytest.mark.parametrize(("track", "frames"), [(0, (0, 2)), (1, (3, 4))])
def test_side_camera_tracks_keep_the_float64_of_their_file(nwb, track, frames):
    """sleap-io's whole-file array is float32. The instances it reads hold the file's float64."""
    behavior = nwb["slap"].processing["behavior"]
    view = behavior[f"PoseEstimation_side_track{track}"]
    scores = behavior[f"TrackScores_track{track}_side"]
    labels = sleap_io.load_slp(
        str(SLAP_RAW / "side/side-10072022120559-0000_h265_CRF12_denoised.mp4.predictions.slp"), open_videos=False
    )
    instances = {
        frame.frame_idx: instance
        for frame in labels.labeled_frames
        for instance in frame.instances
        if instance.track is labels.tracks[track]
    }

    assert sorted(instances) == list(frames)
    span = frames[-1] - frames[0] + 1
    for index, node in enumerate(NODES):
        series = view.pose_estimation_series[node]
        expected = numpy.full((span, 2), numpy.nan)
        confidence = numpy.full(span, numpy.nan)
        for frame, instance in instances.items():
            expected[frame - frames[0]] = instance.numpy()[index]
            confidence[frame - frames[0]] = instance.points["score"][index]
        assert same(actual=series.data[:], expected=expected), node
        assert same(actual=series.confidence[:], expected=confidence), node
        assert series.starting_time == frames[0] / 30.0
    expected_scores = numpy.full((span, 2), numpy.nan)
    for frame, instance in instances.items():
        expected_scores[frame - frames[0]] = (instance.score, instance.tracking_score)
    assert same(actual=scores.data[:], expected=expected_scores)
    assert (view.source_software, view.source_software_version) == ("sleap-nn", "0.2.0")
    assert view.scorer == "260321_155949.bottomup.n=3558"
    assert "not proofread" in view.description and "not used by the 3D pose" in view.description


def test_side_camera_points_are_not_rounded_to_float32(nwb):
    data = nwb["slap"].processing["behavior"]["PoseEstimation_side_track0"].pose_estimation_series["Nose"].data[:]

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
def test_nwb_validates_and_only_short_tracks_trip_the_inspector(nwb_paths, name):
    """NWB Inspector under DANDI's configuration.

    Its orientation heuristic expects time to be the longest axis, which a track of one or two frames is
    not. Nothing else may be flagged."""
    errors = pynwb.validate(path=str(nwb_paths[name]))
    errors = errors[0] if isinstance(errors, tuple) else errors
    config = nwbinspector.load_config(filepath_or_keyword="dandi")

    messages = list(nwbinspector.inspect_nwbfile(nwbfile_path=str(nwb_paths[name]), config=config))

    assert errors == []
    assert {message.check_function_name for message in messages} <= {"check_data_orientation"}
    with h5py.File(nwb_paths[name], "r") as file:
        flagged = {tuple(file[f"{message.location.rstrip('/')}/data"].shape) for message in messages}
    assert all(shape[0] < shape[1] for shape in flagged)
    assert (len(messages) > 0) == (name == "fragmented")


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
