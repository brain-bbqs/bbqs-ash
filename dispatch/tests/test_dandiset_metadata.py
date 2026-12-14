import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # dispatch/

import dandiset_metadata  # noqa: E402

import dispatch  # noqa: E402

pytestmark = pytest.mark.ai_generated

REPO_ROOT = Path(__file__).resolve().parents[2]
DRAFT = {
    "name": "Standardized: Example",
    "citation": "computed by the archive",
    "license": [],
    "about": [],
    "contributor": [{"schemaKey": "Organization", "name": "NIH", "roleName": ["dcite:Funder"]}],
}


@pytest.fixture
def archive(monkeypatch) -> list[tuple[str, str, object]]:
    """Every call the tool makes to the archive API, answered from DRAFT."""
    calls: list[tuple[str, str, object]] = []

    def fake_request(*, path, method="GET", body=None):
        calls.append((method, path, body))
        if path.endswith("/info/"):
            return {"status": "Valid", "version_validation_errors": []}
        if method == "GET":
            return json.loads(json.dumps(DRAFT))
        return None

    monkeypatch.setattr(dandiset_metadata.remote, "api_request", fake_request)
    return calls


def write_yaml(tmp_path: Path, text: str, /) -> Path:
    path = tmp_path / "dandiset_metadata.yaml"
    path.write_text(text)
    return path


def test_load_targets_resolves_anchors_and_merge_keys(tmp_path):
    path = write_yaml(
        tmp_path,
        """
people:
  - &ann {schemaKey: Person, name: "Doe, Ann", roleName: ["dcite:Author"]}
dandisets:
  "000001":
    contributor:
      - <<: *ann
        roleName: ["dcite:Author", "dcite:DataCollector"]
  "000002":
    contributor: [*ann]
""",
    )

    targets = dandiset_metadata.load_targets(path)

    assert targets["000001"]["contributor"] == [
        {"schemaKey": "Person", "name": "Doe, Ann", "roleName": ["dcite:Author", "dcite:DataCollector"]}
    ]
    assert targets["000002"]["contributor"] == [
        {"schemaKey": "Person", "name": "Doe, Ann", "roleName": ["dcite:Author"]}
    ]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("dandisets:\n  '000001':\n    citation: x\n", "computes"),
        ("dandisets:\n  '000001':\n    access: []\n", "computes"),
        ("dandisets:\n  '1':\n    license: []\n", "six-digit"),
        ("dandisets:\n  '000001': {}\n", "no fields"),
        ("license: []\n", "dandisets"),
    ],
)
def test_load_targets_refuses_malformed_files(tmp_path, text, message):
    path = write_yaml(tmp_path, text)

    with pytest.raises(ValueError, match=message):
        dandiset_metadata.load_targets(path)


def test_dry_run_reports_changed_fields_and_saves_nothing(tmp_path, archive, capsys):
    path = write_yaml(
        tmp_path,
        """
dandisets:
  "000001":
    license: ["spdx:CC-BY-4.0"]
    contributor: [{schemaKey: Organization, name: NIH, roleName: ["dcite:Funder"]}]
""",
    )

    exit_code = dandiset_metadata.main([str(path)])

    assert exit_code == 0
    assert [method for method, _, _ in archive] == ["GET"]
    output = capsys.readouterr().out
    assert "1 field(s) to change" in output
    assert '+  "spdx:CC-BY-4.0"' in output


def test_apply_saves_the_draft_with_only_the_given_fields_replaced(tmp_path, archive):
    path = write_yaml(tmp_path, 'dandisets:\n  "000001":\n    license: ["spdx:CC-BY-4.0"]\n')

    exit_code = dandiset_metadata.main([str(path), "--apply"])

    assert exit_code == 0
    puts = [(path, body) for method, path, body in archive if method == "PUT"]
    assert puts == [
        (
            "dandisets/000001/versions/draft/",
            {"name": DRAFT["name"], "metadata": {**DRAFT, "license": ["spdx:CC-BY-4.0"]}},
        )
    ]


def test_apply_fails_when_the_archive_finds_the_metadata_invalid(tmp_path, monkeypatch, capsys):
    def fake_request(*, path, method="GET", body=None):
        if path.endswith("/info/"):
            return {"status": "Invalid", "version_validation_errors": [{"field": "license", "message": "bad"}]}
        return json.loads(json.dumps(DRAFT)) if method == "GET" else None

    monkeypatch.setattr(dandiset_metadata.remote, "api_request", fake_request)
    path = write_yaml(tmp_path, 'dandisets:\n  "000001":\n    license: ["spdx:CC-BY-4.0"]\n')

    exit_code = dandiset_metadata.main([str(path), "--apply"])

    assert exit_code == 1
    assert "invalid: license: bad" in capsys.readouterr().out


@pytest.mark.parametrize(("license_", "expected"), [(["spdx:CC-BY-4.0"], 3), ([], 0)])
def test_check_exits_3_when_the_draft_differs_and_saves_nothing(tmp_path, archive, license_, expected):
    path = write_yaml(tmp_path, f'dandisets:\n  "000001":\n    license: {json.dumps(license_)}\n')

    exit_code = dandiset_metadata.main([str(path), "--check"])

    assert exit_code == expected
    assert [method for method, _, _ in archive] == ["GET"]


def test_dispatch_reads_the_same_changes_pending_exit_code():
    assert dispatch.METADATA_CHANGES_PENDING_EXIT == dandiset_metadata.CHANGES_PENDING_EXIT


def test_only_must_name_a_dandiset_of_the_file(tmp_path, archive):
    path = write_yaml(tmp_path, 'dandisets:\n  "000001":\n    license: ["spdx:CC-BY-4.0"]\n')

    exit_code = dandiset_metadata.main([str(path), "--only", "000002"])

    assert exit_code == 2
    assert archive == []


def test_committed_metadata_files_name_standardized_dandisets_of_their_lab():
    projects = json.loads((REPO_ROOT / "dispatch" / "projects.json").read_text())["projects"]
    for path in sorted(REPO_ROOT.glob("labs/*/code/dandiset_metadata.yaml")):
        lab = path.parts[-3]
        standardized = {project["standardized_dandiset_id"] for project in projects if project["lab"] == lab}

        targets = dandiset_metadata.load_targets(path)

        assert set(targets) <= standardized, path
