"""The lazy path: sessions found on the archive, converted one at a time."""

import json
import sys
import types
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # dispatch/

from registry import Project  # noqa: E402
from remote import OutputRule, RemoteAsset  # noqa: E402
from sessions import SessionSpec  # noqa: E402
from state import IngestState  # noqa: E402
from tracking import TrackedImage, TrackingDataset  # noqa: E402

import dispatch  # noqa: E402

pytestmark = pytest.mark.ai_generated

DANDI_IMAGE = "ghcr.io/example/dandi-cli:test"
SPEC = SessionSpec(include=["raw/*"])


def asset(path: str, *, modified: str = "2026-01-01T00:00:00Z", size: int = 1) -> RemoteAsset:
    return RemoteAsset(path=path, size=size, modified=modified)


def fake_image(self, *, image: str, dry_run: bool) -> TrackedImage:
    name = image.rsplit("/", 1)[-1].split(":")[0]
    return TrackedImage(name=name, path=self.root / "envs" / f"{name}.sif", url=f"docker://{image}@sha256:abc")


def make_project(**overrides) -> Project:
    defaults = dict(
        lab="test-lab",
        incoming_dandiset_id="000001",
        standardized_dandiset_id="000002",
        script_path="labs/test-lab/code/convert.py",
        convert_command=[
            "python3",
            "{repo_root}/labs/test-lab/code/convert.py",
            "{incoming_dir}",
            "{standardized_dir}",
            "--results",
            "{results}",
        ],
        overwrite_flag="--overwrite",
    )
    defaults.update(overrides)
    return Project(**defaults)


def files_under(root: Path, /) -> list[str]:
    found = sorted(
        str(path.relative_to(root))
        for path in root.rglob("*")
        if path.is_file() and not any(part.startswith(".") for part in path.relative_to(root).parts)
    )
    return found


class Runner:
    """Stands in for every external command: downloads create the files their URLs name, a conversion
    writes one output per session it sees (or the results it is told to), and uploads are logged."""

    def __init__(self, tmp_path: Path):
        self.tmp_path = tmp_path
        self.events: list[tuple] = []
        self.results: dict[str, dict] = {}
        self.fail_uploads = 0
        self.metadata_check_status = 0

    def __call__(self, cmd, **kwargs):
        if cmd[:2] == ["apptainer", "exec"] and "--check" in cmd:
            self.events.append(("metadata-check", cmd[cmd.index("--only") + 1]))
            return types.SimpleNamespace(returncode=self.metadata_check_status)
        if cmd[:2] == ["datalad", "containers-run"] and "--apply" in cmd:
            self.events.append(("metadata-apply", cmd[cmd.index("--only") + 1]))
            return None
        if "download" in cmd and "dandi" in cmd:
            root = Path(cmd[cmd.index("-o") + 1])
            for url in (token for token in cmd if token.startswith("dandi://")):
                parts = url.split("/", 4)
                if len(parts) < 5:
                    continue  # the dandiset.yaml fetch ahead of an upload
                dandiset_id, path = parts[3], parts[4]
                path = urllib.parse.unquote(path)
                target = root / dandiset_id / path
                target = target / "data.bin" if path.endswith("/") else target
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("x")
                self.events.append(("download", dandiset_id, path))
        elif cmd[:2] == ["datalad", "run"]:
            script_index = next(i for i, token in enumerate(cmd) if token.endswith("convert.py"))
            incoming, standardized = Path(cmd[script_index + 1]), Path(cmd[script_index + 2])
            results_path = Path(cmd[cmd.index("--results") + 1])
            seen = files_under(incoming)
            self.events.append(("convert", tuple(seen), "--overwrite" in cmd))
            sessions = sorted({Path(path).parts[1] for path in seen if path.startswith("raw/")})
            results = {"pending": {}, "failed": {}}
            for session in sessions:
                kind = self.results.get(session)
                if kind == "silent":
                    continue  # exits 0 having written nothing, as Chang's converter once did
                if kind:
                    results[kind][session] = f"{kind} reason"
                else:
                    (standardized / f"sub-{session}.nwb").parent.mkdir(parents=True, exist_ok=True)
                    (standardized / f"sub-{session}.nwb").write_text("nwb")
            results_path.parent.mkdir(parents=True, exist_ok=True)
            results_path.write_text(json.dumps(results))
            if results["pending"] or results["failed"]:
                raise dispatch.subprocess.CalledProcessError(1, cmd)
        elif cmd[:2] == ["datalad", "containers-run"] and "upload" in cmd:
            standardized = Path(kwargs["env"]["APPTAINER_PWD"])
            self.events.append(("upload", tuple(files_under(standardized))))
            if self.fail_uploads:
                self.fail_uploads -= 1
                raise dispatch.subprocess.CalledProcessError(1, cmd)

    def kinds(self) -> list[str]:
        return [event[0] for event in self.events]


@pytest.fixture
def setup(tmp_path, monkeypatch, archive):
    monkeypatch.setattr(TrackingDataset, "image", fake_image)
    monkeypatch.setattr(dispatch, "free_bytes", lambda path: 10**15)
    repo_root = tmp_path / "repo"
    script = repo_root / "labs" / "test-lab" / "code" / "convert.py"
    script.parent.mkdir(parents=True)
    script.write_text("# v1\n")
    runner = Runner(tmp_path)
    monkeypatch.setattr(dispatch.subprocess, "run", runner)
    tracking = TrackingDataset(root=tmp_path / "tracking")
    archive["000001"] = [
        asset("raw/ses-old/a.bin", modified="2026-01-01T00:00:00Z"),
        asset("raw/ses-new/a.bin", modified="2026-03-01T00:00:00Z"),
    ]

    def run(*, project=None, spec=SPEC, skip_upload=False, dry_run=False, max_sessions=None):
        dispatch.process_project(
            project or make_project(),
            repo_root=repo_root,
            incoming_root=tmp_path / "incoming",
            standardized_root=tmp_path / "standardized",
            session_spec=spec,
            tracking=tracking,
            dandi_image=DANDI_IMAGE,
            skip_download=False,
            skip_upload=skip_upload,
            dry_run=dry_run,
            max_sessions=max_sessions,
        )

    return run, runner, tracking, tmp_path, archive


def test_sessions_are_converted_one_at_a_time(setup):
    run, runner, tracking, tmp_path, _ = setup

    run()

    assert runner.events == [
        ("download", "000001", "raw/ses-new/"),
        ("convert", ("raw/ses-new/data.bin",), False),
        ("upload", ("sub-ses-new.nwb",)),
        ("download", "000001", "raw/ses-old/"),
        ("convert", ("raw/ses-old/data.bin",), False),
        ("upload", ("sub-ses-old.nwb",)),
    ]
    assert files_under(tmp_path / "incoming") == []
    assert files_under(tmp_path / "standardized") == []
    state = tracking.load_state("test-lab")
    assert set(state.converted_sessions) == {"ses-new", "ses-old"}
    assert all(entry["uploaded"] for entry in state.converted_sessions.values())
    assert state.upload_pending is False


def test_sessions_are_queued_by_recording_date_not_upload_time(setup):
    run, runner, _, _, archive = setup
    archive["000001"] = [
        asset("raw/pairB/a_20260310_090000.rec/x.rec", modified="2026-01-01T00:00:00Z"),
        asset("raw/pairA/a_20260306_114321.rec/x.rec", modified="2026-06-01T00:00:00Z"),
        asset("raw/pairA/a_20260306_093000.rec/x.rec", modified="2026-06-01T00:00:00Z"),
    ]

    run(spec=SessionSpec(include=["raw/*/*.rec"]))

    assert [event[2] for event in runner.events if event[0] == "download"] == [
        "raw/pairA/a_20260306_093000.rec/",
        "raw/pairA/a_20260306_114321.rec/",
        "raw/pairB/a_20260310_090000.rec/",
    ]


def test_a_second_run_converts_nothing(setup):
    run, runner, _, _, _ = setup
    run()
    runner.events.clear()

    run()

    assert runner.events == []


def test_limit_converts_only_the_first_sessions_in_the_queue(setup):
    run, runner, tracking, _, _ = setup

    run(max_sessions=1)

    assert [event for event in runner.events if event[0] == "download"] == [("download", "000001", "raw/ses-new/")]
    assert set(tracking.load_state("test-lab").converted_sessions) == {"ses-new"}


def test_a_fresh_runner_skips_sessions_the_standardized_dandiset_already_publishes(setup):
    run, runner, tracking, _, archive = setup
    archive["000002"] = [asset("sub-ses-old.nwb")]
    spec = SessionSpec(
        include=["raw/*"], outputs=[OutputRule(pattern=r"^ses-(?P<label>\w+)$", glob="sub-ses-{label}.nwb")]
    )

    run(spec=spec)

    assert [event for event in runner.events if event[0] == "download"] == [("download", "000001", "raw/ses-new/")]
    entry = tracking.load_state("test-lab").converted_sessions["ses-old"]
    assert entry["uploaded"] is True
    assert entry["script_sha256"] == tracking.load_state("test-lab").script_sha256


def test_context_downloads_the_siblings_a_converter_reads(setup):
    run, runner, _, _, archive = setup
    archive["000001"] = [
        asset("raw/day1/rec1.rec/rec1.rec"),
        asset("raw/day1/Videos/cam1.avi"),
        asset("raw/day2/rec2.rec/rec2.rec", modified="2025-01-01T00:00:00Z"),
        asset("raw/day2/Videos/cam1.avi", modified="2025-01-01T00:00:00Z"),
    ]
    spec = SessionSpec(include=["raw/*/*.rec"], context=["../Videos"])

    run(spec=spec, max_sessions=1)

    downloads = [event[2] for event in runner.events if event[0] == "download"]
    assert downloads == ["raw/day1/Videos/", "raw/day1/rec1.rec/"]


def test_seed_fetches_merged_standardized_files_before_converting(setup):
    run, runner, _, _, archive = setup
    archive["000002"] = [asset("rawbids/participants.tsv"), asset("rawbids/sub-a/sub-a_ses-1.mp4")]
    spec = SessionSpec(include=["raw/*"], seed=["rawbids/participants.tsv"])

    run(spec=spec, max_sessions=1)

    assert runner.events[:2] == [
        ("download", "000001", "raw/ses-new/"),
        ("download", "000002", "rawbids/participants.tsv"),
    ]


def test_a_pending_session_is_retried_only_once_its_inputs_change(setup):
    run, runner, tracking, _, archive = setup
    runner.results["ses-new"] = "pending"

    run()

    state = tracking.load_state("test-lab")
    assert set(state.converted_sessions) == {"ses-old"}
    assert state.unconverted["ses-new"]["kind"] == "pending"

    runner.events.clear()
    run()
    assert runner.events == []  # inputs and code unchanged: not downloaded again

    archive["000001"].append(asset("raw/ses-new/merged.rec", modified="2026-04-01T00:00:00Z"))
    del runner.results["ses-new"]
    run()
    assert [event[2] for event in runner.events if event[0] == "download"] == ["raw/ses-new/"]
    assert "ses-new" not in tracking.load_state("test-lab").unconverted


def test_a_failed_session_fails_the_project_after_the_rest_convert(setup):
    run, runner, tracking, _, _ = setup
    runner.results["ses-new"] = "failed"

    with pytest.raises(dispatch.ConversionIncomplete, match="ses-new: failed reason"):
        run()
    assert set(tracking.load_state("test-lab").converted_sessions) == {"ses-old"}

    runner.events.clear()
    with pytest.raises(dispatch.ConversionIncomplete, match="ses-new"):
        run()  # still reported, without downloading it again
    assert runner.events == []


def test_a_conversion_that_exits_0_without_output_fails_the_session(setup):
    run, runner, tracking, _, _ = setup
    runner.results["ses-new"] = "silent"

    with pytest.raises(dispatch.ConversionIncomplete, match="ses-new: the conversion exited 0 but wrote no output"):
        run()

    state = tracking.load_state("test-lab")
    assert set(state.converted_sessions) == {"ses-old"}
    assert state.unconverted["ses-new"]["kind"] == "failed"
    assert ("upload", ("sub-ses-old.nwb",)) in runner.events


def test_output_left_by_an_earlier_session_does_not_count_for_a_silent_one(setup):
    run, runner, tracking, _, archive = setup
    archive["000001"] = [asset("raw/ses-20250101/a.bin"), asset("raw/ses-20250201/a.bin")]
    runner.results["ses-20250201"] = "silent"  # recorded later, so converted after ses-20250101
    runner.fail_uploads = 3  # ses-20250101's output stays on disk, pending
    spec = SessionSpec(
        include=["raw/*"], outputs=[OutputRule(pattern=r"^ses-(?P<label>\w+)$", glob="sub-ses-{label}.nwb")]
    )

    with pytest.raises(dispatch.ConversionIncomplete, match="ses-20250201"):
        run(spec=spec)

    state = tracking.load_state("test-lab")
    assert set(state.unconverted) == {"ses-20250201"}
    assert set(state.converted_sessions) == {"ses-20250101"}


def test_an_unexplained_conversion_failure_stops_the_project(setup, monkeypatch):
    run, runner, tracking, tmp_path, _ = setup

    def broken(cmd, **kwargs):
        runner(cmd, **kwargs)
        if cmd[:2] == ["datalad", "run"]:
            raise dispatch.subprocess.CalledProcessError(2, cmd)

    monkeypatch.setattr(dispatch.subprocess, "run", broken)

    with pytest.raises(dispatch.subprocess.CalledProcessError):
        run()
    assert runner.kinds() == ["download", "convert"]
    assert files_under(tmp_path / "incoming") == []


def test_a_conversion_code_change_reconverts_each_session_with_overwrite(setup):
    run, runner, tracking, _, _ = setup
    run()
    state = tracking.load_state("test-lab")
    for entry in state.converted_sessions.values():
        entry["script_sha256"] = "old-code"
    tracking.save_state(state=state, project_key="test-lab", dry_run=False)
    runner.events.clear()

    run(max_sessions=1)

    converts = [event for event in runner.events if event[0] == "convert"]
    assert converts == [("convert", ("raw/ses-new/data.bin",), True)]
    hashes = {sid: entry["script_sha256"] for sid, entry in tracking.load_state("test-lab").converted_sessions.items()}
    assert hashes["ses-old"] == "old-code"  # left for the next run
    assert hashes["ses-new"] != "old-code"


def test_a_failed_upload_keeps_the_output_and_is_retried_first(setup):
    run, runner, tracking, tmp_path, _ = setup
    runner.fail_uploads = dispatch.DEFAULT_UPLOAD_ATTEMPTS

    with pytest.raises(dispatch.UploadFailed):
        run(max_sessions=1)
    assert files_under(tmp_path / "standardized" / "000002") == ["sub-ses-new.nwb"]
    assert tracking.load_state("test-lab").upload_pending is True

    runner.events.clear()
    run(max_sessions=1)

    assert runner.events[0] == ("upload", ("sub-ses-new.nwb",))
    assert [event[2] for event in runner.events if event[0] == "download"] == ["raw/ses-old/"]
    state = tracking.load_state("test-lab")
    assert all(entry["uploaded"] for entry in state.converted_sessions.values())


def test_output_that_never_reached_the_archive_is_converted_again_when_gone(setup):
    run, runner, tracking, tmp_path, _ = setup
    run(skip_upload=True, max_sessions=1)
    assert tracking.load_state("test-lab").upload_pending is True
    dispatch.clear_dir(tmp_path / "standardized" / "000002", keep_hidden=True)  # a fresh runner
    runner.events.clear()

    run(max_sessions=1)

    assert [event[2] for event in runner.events if event[0] == "download"] == ["raw/ses-new/"]
    assert tracking.load_state("test-lab").converted_sessions["ses-new"]["uploaded"] is True


def test_a_session_too_big_for_the_disk_is_not_downloaded(setup, monkeypatch):
    run, runner, tracking, _, _ = setup
    monkeypatch.setattr(dispatch, "free_bytes", lambda path: 0)

    with pytest.raises(dispatch.ConversionIncomplete, match="GB of disk"):
        run()
    assert runner.events == []
    assert tracking.load_state("test-lab").unconverted == {}  # retried next run


def test_dry_run_downloads_converts_and_records_nothing(setup):
    run, runner, tracking, tmp_path, _ = setup

    run(dry_run=True)

    assert runner.events == []
    assert not (tmp_path / "incoming").exists()
    assert not (tmp_path / "standardized").exists()
    assert not tracking.has_state("test-lab")


def test_an_older_manifest_beside_the_output_is_adopted(setup):
    run, runner, tracking, tmp_path, _ = setup
    project = make_project()
    legacy = IngestState(script_sha256=dispatch.conversion_hash(project, repo_root=tmp_path / "repo"))
    legacy.mark_converted(
        "ses-new", source_path="x", converted_at="t", script_sha256=legacy.script_sha256, uploaded=True
    )
    legacy.save(tmp_path / "standardized" / "000002")

    run()

    assert [event[2] for event in runner.events if event[0] == "download"] == ["raw/ses-old/"]
    assert set(tracking.load_state("test-lab").converted_sessions) == {"ses-new", "ses-old"}


def test_a_project_converting_in_place_is_refused(setup):
    run, runner, _, _, _ = setup

    with pytest.raises(ValueError, match="distinct"):
        run(project=make_project(standardized_dandiset_id="000001"))
    assert runner.events == []


def uploads(runner: Runner, /) -> list[tuple]:
    found = [event for event in runner.events if event[0] == "upload"]
    return found


@pytest.mark.parametrize(
    ("failures", "expected_uploads", "expected_waits"),
    [(0, 1, []), (1, 2, [60.0]), (2, 3, [60.0, 300.0])],
)
def test_a_failing_upload_is_retried_with_backoff(setup, waits, failures, expected_uploads, expected_waits):
    run, runner, tracking, _, _ = setup
    runner.fail_uploads = failures

    run(max_sessions=1)

    assert len(uploads(runner)) == expected_uploads
    assert waits == expected_waits
    assert tracking.load_state("test-lab").upload_pending is False


def test_each_upload_attempt_is_its_own_record(setup, monkeypatch):
    run, runner, tracking, _, _ = setup
    runner.fail_uploads = 2
    commands = []

    def recording(cmd, **kwargs):
        commands.append(list(cmd))
        return runner(cmd, **kwargs)

    monkeypatch.setattr(dispatch.subprocess, "run", recording)

    run(max_sessions=1)

    records = sorted(
        path for path in (tracking.root / "records" / "test-lab").iterdir() if "-upload-attempt-" in path.name
    )
    actual_steps = [path.name.split("-", 1)[1] for path in records]
    assert actual_steps == ["upload-attempt-1", "upload-attempt-2", "upload-attempt-3"]
    actual_attempts = [json.loads((path / "context.json").read_text())["attempt"] for path in records]
    assert actual_attempts == [1, 2, 3]
    relative = [str(path.relative_to(tracking.root)) for path in records]
    runs = [cmd[cmd.index("--output") + 1] for cmd in commands if cmd[:2] == ["datalad", "containers-run"]]
    assert [output for output in runs if "-upload-" in output] == relative
    saved_failures = [cmd[-1] for cmd in commands if cmd[:2] == ["datalad", "save"]]
    assert saved_failures == relative[:2]


def test_retries_and_a_final_failure_are_logged_and_annotated(setup, monkeypatch, capsys, caplog):
    run, runner, _, _, _ = setup
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    runner.fail_uploads = dispatch.DEFAULT_UPLOAD_ATTEMPTS

    with pytest.raises(dispatch.UploadFailed):
        run(max_sessions=1)

    annotations = [line for line in capsys.readouterr().out.splitlines() if line.startswith("::")]
    assert [line.split("::")[1] for line in annotations] == [
        "warning title=test-lab",
        "warning title=test-lab",
        "error title=test-lab",
    ]
    assert "upload attempt 1/3 failed (exit 1), retrying in 1 min" in annotations[0]
    assert "upload attempt 2/3 failed (exit 1), retrying in 5 min" in annotations[1]
    assert "failed after 3 attempt(s)" in annotations[2]
    assert "Last record: records/test-lab/" in annotations[2]
    assert annotations[2].endswith("-upload-attempt-3/stderr")
    levels = [
        record.levelname
        for record in caplog.records
        if "upload" in record.getMessage() and "attempt" in record.getMessage()
    ]
    assert levels == ["WARNING", "WARNING", "ERROR"]


def test_a_failed_upload_does_not_stop_the_later_sessions(setup, tmp_path):
    run, runner, tracking, _, _ = setup
    runner.fail_uploads = dispatch.DEFAULT_UPLOAD_ATTEMPTS

    run()

    assert [event[2] for event in runner.events if event[0] == "download"] == ["raw/ses-new/", "raw/ses-old/"]
    assert uploads(runner)[-1] == ("upload", ("sub-ses-new.nwb", "sub-ses-old.nwb"))
    state = tracking.load_state("test-lab")
    assert state.upload_pending is False
    assert all(entry["uploaded"] for entry in state.converted_sessions.values())
    assert files_under(tmp_path / "standardized") == []


def test_an_upload_that_never_succeeds_stays_pending_and_fails_the_project(setup, tmp_path):
    run, runner, tracking, _, _ = setup
    runner.fail_uploads = 100

    with pytest.raises(dispatch.UploadFailed, match="never succeeded"):
        run()

    assert [event[0] for event in runner.events if event[0] == "convert"] == ["convert", "convert"]
    assert len(uploads(runner)) == 2 * dispatch.DEFAULT_UPLOAD_ATTEMPTS
    state = tracking.load_state("test-lab")
    assert state.upload_pending is True
    assert not any(entry["uploaded"] for entry in state.converted_sessions.values())
    assert files_under(tmp_path / "standardized" / "000002") == ["sub-ses-new.nwb", "sub-ses-old.nwb"]


def test_pending_output_is_uploaded_once_more_at_the_end_of_the_project(setup):
    run, runner, tracking, _, _ = setup
    runner.fail_uploads = dispatch.DEFAULT_UPLOAD_ATTEMPTS
    runner.results["ses-old"] = "pending"

    run()

    assert len(uploads(runner)) == dispatch.DEFAULT_UPLOAD_ATTEMPTS + 1
    assert runner.kinds()[-1] == "upload"
    assert tracking.load_state("test-lab").upload_pending is False


def test_a_pending_upload_failing_at_the_start_does_not_block_new_sessions(setup):
    run, runner, tracking, _, _ = setup
    run(skip_upload=True, max_sessions=1)
    runner.events.clear()
    runner.fail_uploads = dispatch.DEFAULT_UPLOAD_ATTEMPTS

    run()

    attempts = dispatch.DEFAULT_UPLOAD_ATTEMPTS
    assert runner.events[:attempts] == [("upload", ("sub-ses-new.nwb",))] * attempts
    assert runner.events[attempts:] == [
        ("download", "000001", "raw/ses-old/"),
        ("convert", ("raw/ses-old/data.bin",), False),
        ("upload", ("sub-ses-new.nwb", "sub-ses-old.nwb")),
    ]
    assert tracking.load_state("test-lab").upload_pending is False


@pytest.mark.parametrize(
    ("backoff_minutes", "attempt", "expected_seconds"),
    [((1.0, 5.0, 15.0), 1, 60.0), ((1.0, 5.0, 15.0), 3, 900.0), ((1.0, 5.0, 15.0), 7, 900.0), ((), 1, 0.0)],
)
def test_upload_backoff_repeats_its_last_wait(backoff_minutes, attempt, expected_seconds):
    retry = dispatch.UploadRetry(attempts=10, backoff_minutes=backoff_minutes)

    actual = retry.wait_after(attempt)

    assert actual == expected_seconds


def test_attempts_and_backoff_flags_reach_the_retry_policy():
    args = dispatch.parse_args(["--attempts", "5", "--backoff", "0.5,2"])

    assert (args.attempts, args.backoff) == (5, (0.5, 2.0))
    assert dispatch.parse_args([]).backoff == dispatch.DEFAULT_UPLOAD_BACKOFF_MINUTES


@pytest.mark.parametrize(
    ("files", "outputs", "expected"),
    [
        ([], [], False),
        (["sub-a_ses-1.nwb"], [], True),
        ([".ingest_state.json", "dandiset.yaml"], [], False),
        (
            ["sub-a/sub-a_ses-1.nwb"],
            [OutputRule(pattern=r"^ses-(?P<label>\d+)$", glob="sub-*/sub-*_ses-{label}.nwb")],
            True,
        ),
        (
            ["sub-a/sub-a_ses-2.nwb"],
            [OutputRule(pattern=r"^ses-(?P<label>\d+)$", glob="sub-*/sub-*_ses-{label}.nwb")],
            False,
        ),
        (
            ["sub-a/sub-a_ses-2.nwb"],
            [OutputRule(pattern=r"^run-(?P<label>\d+)$", glob="sub-*/sub-*_ses-{label}.nwb")],
            True,
        ),
    ],
    ids=[
        "empty",
        "no-rule-any-file",
        "no-rule-bookkeeping-only",
        "rule-match",
        "rule-other-session",
        "rule-not-naming",
    ],
)
def test_session_has_output(tmp_path, files, outputs, expected):
    for relative in files:
        (tmp_path / relative).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / relative).write_text("x")

    found = dispatch.session_has_output(tmp_path, session_id="ses-1", outputs=outputs)

    assert found is expected


def test_projects_sharing_a_dandiset_keep_their_local_copies_apart(setup, monkeypatch):
    run, runner, tracking, tmp_path, _ = setup
    seen = []
    original = dispatch.clear_dir

    def clear_and_note(directory, /, *, keep_hidden):
        seen.append(directory)
        original(directory, keep_hidden=keep_hidden)

    monkeypatch.setattr(dispatch, "clear_dir", clear_and_note)
    dispatch.process_project(
        make_project(project="one"),
        repo_root=tmp_path / "repo",
        incoming_root=tmp_path / "incoming",
        standardized_root=tmp_path / "standardized",
        session_spec=SPEC,
        tracking=tracking,
        dandi_image=DANDI_IMAGE,
        skip_download=False,
        skip_upload=False,
        dry_run=False,
        shared_incoming=True,
        shared_standardized=True,
        max_sessions=1,
    )

    assert set(seen) == {
        tmp_path / "incoming" / "test-lab__one" / "000001",
        tmp_path / "standardized" / "test-lab__one" / "000002",
    }
    assert ("download", "000001", "raw/ses-new/") in runner.events


@pytest.mark.parametrize(
    ("free", "others", "reserve", "fits"),
    [
        (100, [], 0, True),
        (100, [60], 0, False),  # another project is about to download 60
        (100, [], 60, False),  # the reserve is kept free
        (100, [30], 20, True),
    ],
)
def test_disk_budget_counts_other_projects_claims_and_the_reserve(tmp_path, monkeypatch, free, others, reserve, fits):
    monkeypatch.setattr(dispatch, "free_bytes", lambda path: free)
    budget = dispatch.DiskBudget(root=tmp_path, reserve_bytes=reserve)
    for index, size in enumerate(others):
        assert dispatch.DiskBudget(root=tmp_path).claim(project_key=f"other-{index}", size=0) is None
        (budget.claims_dir / f"other-{index}.json").write_text(f"{size}\n")

    reason = budget.claim(project_key="lab/project", size=50)

    assert (reason is None) == fits
    assert (budget.claims_dir / "lab__project.json").exists() == fits


def test_disk_budget_ignores_its_own_and_stale_claims_and_releases(tmp_path, monkeypatch):
    monkeypatch.setattr(dispatch, "free_bytes", lambda path: 100)
    budget = dispatch.DiskBudget(root=tmp_path)
    assert budget.claim(project_key="lab", size=90) is None
    stale = budget.claims_dir / "killed.json"
    stale.write_text("90\n")
    old = dispatch.time.time() - dispatch.STALE_CLAIM_SECONDS - 60
    dispatch.os.utime(stale, (old, old))

    assert budget.claim(project_key="lab", size=90) is None  # its own earlier claim and the stale one don't count
    budget.release(project_key="lab")

    assert not (budget.claims_dir / "lab.json").exists()


def write_metadata_file(repo_root: Path, /) -> str:
    path = repo_root / "labs" / "test-lab" / "code" / "dandiset_metadata.yaml"
    path.write_text('dandisets:\n  "000002":\n    license: ["spdx:CC-BY-4.0"]\n')
    relative = path.relative_to(repo_root).as_posix()
    return relative


@pytest.mark.parametrize(("check_status", "applied"), [(0, False), (dispatch.METADATA_CHANGES_PENDING_EXIT, True)])
def test_dandiset_metadata_is_applied_only_when_the_draft_differs(setup, check_status, applied):
    run, runner, _, tmp_path, _ = setup
    runner.metadata_check_status = check_status
    project = make_project(dandiset_metadata=write_metadata_file(tmp_path / "repo"))

    run(project=project)

    metadata_events = [event for event in runner.events if event[0].startswith("metadata")]
    expected = [("metadata-check", "000002")] + ([("metadata-apply", "000002")] if applied else [])
    assert metadata_events == expected
    assert runner.kinds()[: len(expected)] == [kind for kind, _ in expected]


def test_a_failed_metadata_check_fails_the_project_after_its_conversions(setup):
    run, runner, tracking, tmp_path, _ = setup
    runner.metadata_check_status = 1
    project = make_project(dandiset_metadata=write_metadata_file(tmp_path / "repo"))

    with pytest.raises(dispatch.MetadataSyncFailed, match="exited 1"):
        run(project=project)

    assert set(tracking.load_state("test-lab").converted_sessions) == {"ses-new", "ses-old"}


def test_skip_upload_leaves_the_dandiset_metadata_alone(setup):
    run, runner, _, tmp_path, _ = setup
    project = make_project(dandiset_metadata=write_metadata_file(tmp_path / "repo"))

    run(project=project, skip_upload=True)

    assert not [event for event in runner.events if event[0].startswith("metadata")]


RETIRED_SPEC = SessionSpec(include=["raw/*"], retired=["old/*.json"])


@pytest.fixture
def standardized_records(monkeypatch) -> dict[str, list]:
    """The standardized dandiset's asset records as prune_assets lists them, and the paths it deletes."""
    archive = {
        "records": [
            {"asset_id": "a1", "path": "old/a.json", "modified": "2026-01-01T00:00:00Z", "blob": "b1", "size": 2},
            {"asset_id": "a2", "path": "sub-ses-new.nwb", "modified": "2026-01-01T00:00:00Z", "blob": "b2", "size": 3},
        ],
        "deleted": [],
    }
    monkeypatch.setattr(dispatch.prune_assets, "list_asset_records", lambda dandiset_id: list(archive["records"]))

    def fake_delete(*, dandiset_id, records):
        archive["deleted"] += [record["path"] for record in records]
        return {}

    monkeypatch.setattr(dispatch.prune_assets, "delete_assets", fake_delete)
    return archive


def test_retired_assets_are_deleted_once_every_session_is_converted(setup, standardized_records):
    run, _, tracking, _, _ = setup

    run(spec=RETIRED_SPEC)

    assert standardized_records["deleted"] == ["old/a.json"]
    records = sorted((tracking.root / "records" / "test-lab").glob("*-prune/assets.tsv"))
    assert len(records) == 1
    assert records[0].read_text().splitlines()[1] == "old/a.json\t2\tb1\tyes"


def test_retired_assets_stay_while_sessions_remain_to_convert(setup, standardized_records):
    run, _, _, _, _ = setup

    run(spec=RETIRED_SPEC, max_sessions=1)

    assert standardized_records["deleted"] == []


def test_a_retired_glob_matching_output_of_the_current_code_deletes_nothing(setup, standardized_records):
    run, _, _, _, _ = setup
    standardized_records["records"][0]["modified"] = "2999-01-01T00:00:00Z"

    with pytest.raises(dispatch.PruneFailed, match="match current output"):
        run(spec=RETIRED_SPEC)

    assert standardized_records["deleted"] == []


def test_dry_run_deletes_no_retired_asset(setup, standardized_records):
    run, _, _, _, _ = setup

    run(spec=RETIRED_SPEC, dry_run=True)

    assert standardized_records["deleted"] == []


def remote_session(path: str, /) -> dispatch.RemoteSession:
    return dispatch.RemoteSession(session_id=path.rsplit("/", 1)[-1], path=path, assets=[asset(f"{path}/a.bin")])


def test_never_converted_sessions_come_first_then_reconversions_each_by_recording_date():
    sessions = [
        remote_session("raw/experiment_10"),
        remote_session("raw/20260102_b"),
        remote_session("raw/experiment_9"),
        remote_session("raw/20260101_a"),
        remote_session("raw/20250601_c"),
    ]
    state = IngestState()
    state.mark_converted("20250601_c", source_path="raw/20250601_c", converted_at=None, script_sha256="old-code")

    todo, _ = dispatch.select_sessions(sessions, state=state, current_hash="new-code")

    # Undated sessions follow the dated ones, numbers compared as numbers.
    assert [session.session_id for session in todo] == [
        "20260101_a",
        "20260102_b",
        "experiment_9",
        "experiment_10",
        "20250601_c",
    ]


def test_a_recorded_pattern_reads_dates_the_default_does_not():
    sessions = [remote_session("raw/07102026-Session1"), remote_session("raw/12312025-Session1")]

    todo, _ = dispatch.select_sessions(
        sessions,
        state=IngestState(),
        current_hash=None,
        recorded=r"^(?P<month>\d{2})(?P<day>\d{2})(?P<year>\d{4})-Session",
    )

    assert [session.session_id for session in todo] == ["12312025-Session1", "07102026-Session1"]
