"""Outline of a converted session's NWB file, shared by the fixture generator and the tests.

HDF5 is not byte-stable across library versions and NWB mints random object IDs, so the golden fixture is
this JSON outline of each file as read back: its metadata, every container with its links and descriptions,
and the shape, type and a digest of every array.

The series of one container differ only in the body part they hold, so they are outlined once, with their
names in order and one digest over all of their data.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import hdmf.common
import ndx_pose
import numpy
import pynwb


def _digest(arrays: list[Any], /) -> str:
    digest = hashlib.sha256()
    for array in arrays:
        digest.update(numpy.ascontiguousarray(array).tobytes())
    return digest.hexdigest()


def _array(data: Any, /) -> dict[str, Any]:
    values = numpy.asarray(data[:])
    outline = {"shape": list(values.shape), "dtype": str(values.dtype), "sha256": _digest([values])}
    return outline


def _one(values: list[Any], /) -> Any:
    """The value a container's series all share. A list of them, in order, if they do not."""
    shared = values[0] if all(value == values[0] for value in values) else values
    return shared


def _series_set(series: dict[str, ndx_pose.PoseEstimationSeries], /) -> dict[str, Any] | None:
    if not series:
        return None
    names = list(series)
    members = [series[name] for name in names]
    outline = {
        "names": names,
        "description": _one([member.description.replace(member.name, "{node}", 1) for member in members]),
        "shape": _one([list(member.data.shape) for member in members]),
        "dtype": _one([str(member.data.dtype) for member in members]),
        "chunks": _one([member.data.chunks for member in members]),
        "compression": _one([member.data.compression for member in members]),
        "unit": _one([member.unit for member in members]),
        "reference_frame": _one([member.reference_frame for member in members]),
        "rate": _one([member.rate for member in members]),
        "starting_time": _one([member.starting_time for member in members]),
        "data_sha256": _digest([member.data[:] for member in members]),
        "confidence": None,
    }
    if members[0].confidence is not None:
        outline["confidence"] = {
            "shape": _one([list(member.confidence.shape) for member in members]),
            "dtype": _one([str(member.confidence.dtype) for member in members]),
            "definition": _one([member.confidence_definition for member in members]),
            "sha256": _digest([member.confidence[:] for member in members]),
        }
    return outline


def _pose_estimation(container: ndx_pose.PoseEstimation, /) -> dict[str, Any]:
    outline = {
        "type": "PoseEstimation",
        "description": container.description,
        "device": container.device.name,
        "source_video": container.source_video.name,
        "skeleton": container.skeleton.name,
        "source_software": container.source_software,
        "source_software_version": container.source_software_version,
        "scorer": container.scorer,
        "series": _series_set(container.pose_estimation_series),
    }
    return outline


def _container(container: Any, /) -> dict[str, Any]:
    if isinstance(container, ndx_pose.Skeletons):
        outline = {
            "type": "Skeletons",
            "skeletons": {
                name: {"nodes": list(skeleton.nodes[:]), "edges": numpy.asarray(skeleton.edges[:]).tolist()}
                for name, skeleton in container.skeletons.items()
            },
        }
    elif isinstance(container, ndx_pose.MultiCameraPoseEstimation):
        outline = {
            "type": "MultiCameraPoseEstimation",
            "description": container.description,
            "skeleton": container.skeleton.name,
            "source_software": container.source_software,
            "series": _series_set(container.pose_estimation_series),
            "pose_estimations": {
                name: _pose_estimation(view) for name, view in sorted(container.pose_estimations.items())
            },
        }
    elif isinstance(container, ndx_pose.PoseEstimation):
        outline = _pose_estimation(container)
    elif isinstance(container, hdmf.common.DynamicTable):
        outline = {
            "type": "DynamicTable",
            "description": container.description,
            "columns": {
                name: {"description": container[name].description, **_array(container[name].data)}
                for name in container.colnames
            },
        }
    elif isinstance(container, pynwb.TimeSeries):
        outline = {
            "type": "TimeSeries",
            "description": container.description,
            "unit": container.unit,
            "rate": container.rate,
            "starting_time": container.starting_time,
            "chunks": container.data.chunks,
            "compression": container.data.compression,
            **_array(container.data),
        }
    else:
        raise TypeError(f"No outline for {type(container).__name__} {container.name!r}")
    return outline


def _camera(device: ndx_pose.CalibratedCamera, /) -> dict[str, Any]:
    outline = {
        "type": type(device).__name__,
        "description": device.description,
        "model": device.model.name,
        "serial_number": device.serial_number,
        **{
            name: {
                "dtype": str(numpy.asarray(getattr(device, name)[:]).dtype),
                "values": numpy.asarray(getattr(device, name)[:]).tolist(),
            }
            for name in ("intrinsic_matrix", "distortion_coefficients", "rotation_matrix", "translation_vector")
        },
    }
    return outline


def _video(series: pynwb.image.ImageSeries, /) -> dict[str, Any]:
    outline = {
        "type": type(series).__name__,
        "description": series.description,
        "format": series.format,
        "external_file": list(series.external_file[:]),
        "starting_frame": numpy.asarray(series.starting_frame[:]).tolist(),
        "num_samples": int(series.num_samples),
        "dimension": numpy.asarray(series.dimension[:]).tolist(),
        "rate": series.rate,
        "starting_time": series.starting_time,
        "device": series.device.name,
    }
    return outline


def summarize_nwb(path: Path, /) -> dict[str, Any]:
    with pynwb.NWBHDF5IO(str(path), "r") as io:
        nwbfile = io.read()
        subject, behavior = nwbfile.subject, nwbfile.processing["behavior"]
        summary = {
            "identifier": nwbfile.identifier,
            "session_id": nwbfile.session_id,
            "session_start_time": nwbfile.session_start_time.isoformat(),
            "timestamps_reference_time": nwbfile.timestamps_reference_time.isoformat(),
            "session_description": nwbfile.session_description,
            "experiment_description": nwbfile.experiment_description,
            "experimenter": list(nwbfile.experimenter),
            "institution": nwbfile.institution,
            "lab": nwbfile.lab,
            "keywords": list(nwbfile.keywords[:]),
            "related_publications": list(nwbfile.related_publications),
            "notes": nwbfile.notes,
            "source_script_file_name": nwbfile.source_script_file_name,
            "subject": {
                "type": type(subject).__name__,
                **{
                    name: getattr(subject, name)
                    for name in ("subject_id", "species", "sex", "age", "strain", "description")
                },
            },
            "device_models": {
                name: {"manufacturer": model.manufacturer, "description": model.description}
                for name, model in sorted(nwbfile.device_models.items())
            },
            "devices": {name: _camera(device) for name, device in sorted(nwbfile.devices.items())},
            "acquisition": {name: _video(series) for name, series in sorted(nwbfile.acquisition.items())},
            "behavior": {
                "description": behavior.description,
                "containers": {name: _container(item) for name, item in sorted(behavior.data_interfaces.items())},
            },
        }
    return summary


def summarize_output_tree(output_dir: Path, /) -> dict[str, Any]:
    """The outline of every NWB file below a directory, keyed by its path relative to it."""
    output_dir = Path(output_dir)
    summaries = {
        path.relative_to(output_dir).as_posix(): summarize_nwb(path) for path in sorted(output_dir.rglob("*.nwb"))
    }
    return summaries
