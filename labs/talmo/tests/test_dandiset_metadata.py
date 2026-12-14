"""The dandiset metadata in ``code/dandiset_metadata.yaml`` agrees with the BIDS metadata in ``code/config.yaml``."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.ai_generated

CODE = Path(__file__).resolve().parents[1] / "code"
CONFIG = yaml.safe_load((CODE / "config.yaml").read_text())
DANDISETS = yaml.safe_load((CODE / "dandiset_metadata.yaml").read_text())["dandisets"]


def citation_name(name: str, /) -> str:
    """``Eric J. Leonardis`` becomes ``Leonardis, Eric J.``."""
    *given, family = name.split()
    converted = f"{family}, {' '.join(given)}"
    return converted


@pytest.mark.parametrize("dandiset_id", sorted(DANDISETS))
def test_authors_match_the_bids_authors_in_order(dandiset_id):
    contributors = DANDISETS[dandiset_id]["contributor"]

    authors = [entry["name"] for entry in contributors if "dcite:Author" in entry.get("roleName", [])]

    assert authors == [citation_name(name) for name in CONFIG["authors"]]


@pytest.mark.parametrize("dandiset_id", sorted(DANDISETS))
def test_license_matches_the_bids_license(dandiset_id):
    assert DANDISETS[dandiset_id]["license"] == [f"spdx:{CONFIG['license']}"]
