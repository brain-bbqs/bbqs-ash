"""Check that the committed expected output is valid BIDS under the BEP047 schema.

The BIDS validator runs on every dataset found below each study root: the study itself, the raw dataset in
``sourcedata/rawbids/`` and each derivative. Each is validated from its own root. The validator's own
``--recursive`` flag is not used, because it only descends into ``derivatives/``, never ``sourcedata/``, and
does not apply a derivative's ``.bidsignore``.

BEP047 is not in a released BIDS schema, so the schema comes from the preview build of its pull request,
the way ``bids-examples`` validates datasets for in-development proposals. Set ``BIDS_SCHEMA`` to use
another schema, such as a local export where that preview host cannot be reached.

The committed tree holds the outline of each session's NWB file, not the file. An empty file stands in at
each NWB path, so that the derivative's ``.bidsignore`` is checked against the names the converter writes.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.ai_generated

EXPECTED_OUTPUT = Path(__file__).resolve().parent / "expected_output"
EXPECTED_NWB = Path(__file__).resolve().parent / "expected_nwb.json"
BEP047_PULL_REQUEST = 2231
BEP047_SCHEMA = (
    f"https://bids-specification--{BEP047_PULL_REQUEST}.org.readthedocs.build/en/{BEP047_PULL_REQUEST}/schema.json"
)
DATASET_ROOTS = sorted(
    path.parent.relative_to(EXPECTED_OUTPUT).as_posix() for path in EXPECTED_OUTPUT.rglob("dataset_description.json")
)


def find_validator() -> str:
    beside_python = Path(sys.executable).with_name("bids-validator-deno")
    validator = shutil.which("bids-validator-deno") or str(beside_python)
    return validator


@pytest.fixture(scope="module")
def output_with_nwb_files(tmp_path_factory) -> Path:
    """A copy of the expected output with a stand-in at every NWB path."""
    root = tmp_path_factory.mktemp("expected_output")
    shutil.copytree(EXPECTED_OUTPUT, root, dirs_exist_ok=True)
    for dataset, outlines in json.loads(EXPECTED_NWB.read_text()).items():
        for relative in outlines:
            (root / dataset / relative).touch()
    return root


@pytest.mark.parametrize("dataset_root", DATASET_ROOTS)
def test_expected_output_is_valid_bids(dataset_root, output_with_nwb_files):
    schema = os.environ.get("BIDS_SCHEMA", BEP047_SCHEMA)
    command = [find_validator(), str(output_with_nwb_files / dataset_root), "--schema", schema, "--format", "json"]

    completed = subprocess.run(command, capture_output=True, text=True, check=False)

    assert completed.stdout, f"The validator printed nothing. stderr: {completed.stderr}"
    issues = json.loads(completed.stdout)["issues"]["issues"]
    errors = sorted({(issue["code"], issue.get("location", "")) for issue in issues if issue["severity"] == "error"})
    assert errors == []
