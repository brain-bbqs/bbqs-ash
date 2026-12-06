"""Structural summary of the standardized NWB files, shared by the fixture generator and the tests.

HDF5 is not byte-stable across library versions, so the golden fixture is this JSON summary of what each file holds
rather than the file itself.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import h5py
import numpy

TEXT_FIELDS = (
    "identifier",
    "session_description",
    "session_start_time",
    "timestamps_reference_time",
    "general/session_id",
    "general/experimenter",
    "general/experiment_description",
    "general/institution",
    "general/lab",
    "general/notes",
    "general/subject/subject_id",
    "general/subject/species",
    "general/subject/sex",
    "general/subject/age",
    "general/subject/description",
)


def _decode(value, /):
    if isinstance(value, bytes):
        return value.decode("utf-8")
    if isinstance(value, numpy.ndarray) and value.dtype.kind == "O":
        return [_decode(item) for item in value.tolist()]
    return value


def _describe(item, /):
    if isinstance(item, h5py.Dataset):
        if item.dtype.kind in "OSU":
            return {"text": _decode(item[()])}
        digest = hashlib.sha256(numpy.ascontiguousarray(item[()]).tobytes()).hexdigest()
        return {"shape": list(item.shape), "dtype": str(item.dtype), "sha256": digest}
    return {"neurodata_type": _decode(item.attrs.get("neurodata_type"))}


def summarize_nwb(path: Path, /) -> dict:
    with h5py.File(path, "r") as nwb:
        objects: dict[str, dict] = {}
        nwb.visititems(lambda name, item: objects.setdefault(name, _describe(item)))
        links = {
            f"{name}/{key}": link.path
            for name, group in [
                ("", nwb),
                *((name, nwb[name]) for name in objects if isinstance(nwb[name], h5py.Group)),
            ]
            for key in group
            if isinstance(link := group.get(key, getlink=True), h5py.SoftLink)
        }
        summary = {
            "fields": {field: _decode(nwb[field][()]) if field in nwb else None for field in TEXT_FIELDS},
            "devices": {
                name: {key: _decode(value) for key, value in sorted(group.attrs.items()) if key != "object_id"}
                for name, group in nwb["general/devices"].items()
                if name != "models"
            },
            "device_models": {
                name: _decode(group.attrs.get("manufacturer"))
                for name, group in nwb.get("general/devices/models", {}).items()
            },
            "links": dict(sorted(links.items())),
            "objects": {
                name: description
                for name, description in sorted(objects.items())
                if not name.startswith("specifications") and name != "file_create_date"
            },
        }
    return summary


def summarize_output_tree(output_dir: Path, /) -> dict:
    """Every NWB file's summary keyed by its path relative to *output_dir*."""

    output_dir = Path(output_dir)
    summaries = {
        path.relative_to(output_dir).as_posix(): summarize_nwb(path) for path in sorted(output_dir.rglob("*.nwb"))
    }
    tree = {"nwb": summaries}
    return tree
