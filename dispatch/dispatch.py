#!/usr/bin/env python3
"""Cron entrypoint that drives one pass of the ingest pipeline for every
registered project (see projects.json), one session at a time:

  1. List the incoming dandiset's assets through the archive API and find
     its sessions there (dispatch/sessions.json's globs), each with the
     inputs its conversion reads (its folder plus any ``context`` globs).
  2. Load the project's manifest from the tracking dataset. With none, as on
     a fresh runner, rebuild it from the standardized dandiset's listing:
     sessions matching an ``outputs`` rule are already published.
  3. Pick the sessions never converted, then those converted by different
     code, each oldest recording first, skipping ones left pending or failed whose inputs
     and code are unchanged. ``--limit`` caps how many.
  4. Per session: download only its inputs, run the lab's conversion command
     over that one-session tree (inside the project's container_image when
     it names one), ``dandi upload`` the output, and delete both local
     copies before the next session. The manifest marks a session's upload
     pending before it starts and clears the mark only once it succeeds.
     Each upload is tried --attempts times, --backoff minutes apart. One
     that still fails keeps its output on disk and the project carries on:
     the next session's upload sends it too, the project tries once more at
     its end, and the next run retries whatever is still pending first.

--skip-download keeps the older mode for a full local copy: sessions found
on disk, converted in one invocation, and uploaded once.

  1. ``dandi download`` the incoming dandiset into ``<incoming-root>/<id>``.
  2. Diff its sessions (dispatch/sessions.json's spec for the project)
     against the project's manifest to find sessions that haven't been
     converted yet with the current script. Projects that opt into source
     tracking also revisit known sessions whose files changed.
  3. If there's new work (or the conversion script itself changed), run the
     lab's conversion command, writing into ``<standardized-root>/<id>``.
     If the project names a container_image, the command runs inside it
     (via Apptainer) rather than directly on the runner host -- the image
     holds only the lab's runtime environment (e.g. ffmpeg), not the code
     or data, which are bind-mounted in at the same host paths.
  4. ``dandi upload`` the standardized directory (first fetching just its
     dandiset.yaml, since ``dandi upload`` needs one already on disk to
     know which dandiset it's uploading to). Skipped entirely when step 3
     had nothing to do -- upload's no-op check still re-checksums the whole
     local dandiset every pass (DANDI_CACHE=ignore), which is not free.
Every external tool this script drives -- dandi and each lab's own
conversion script -- runs inside an Apptainer container, not directly on
the runner host: downloads and uploads in --dandi-image (default: this repo's
published dandi-cli image), and conversions in the project's own
container_image. Images are pulled from their registries as .sif files into
the tracking dataset (--tracking, see tracking.py), pinned to the digest
their tag points at, and conversions and uploads run through ``datalad
containers-run`` under con-duct there, so each conversion and upload
becomes one commit holding its logs, resource usage, and output manifest.
The runner host itself needs `python3` (to run this orchestrator),
`apptainer`, `git-annex`, `datalad`, `datalad-container`, and `con-duct`.

Intended to run unattended on a self-hosted runner via cron
(see ash-runner's .github/workflows/scheduled_ingest.yml), which calls it
once per project with --only and --exact, and runs different projects at the same time.
Every side effect (download/convert/upload/state write/tracking commit) is
skippable with --dry-run, and any project or lab can be excluded/selected
with --only.

Projects running at the same time stay out of each other's way: a dandiset
several projects use gets a local copy per project (work_dir), downloads
claim their disk space first (DiskBudget), and image updates happen in a
separate --images call, so each project's own call can run --pinned in its
own worktree of the tracking dataset.

--incoming-root/--standardized-root/--tracking default to 'ember-incoming'/
'ember-standardized'/'ember-tracking' siblings of --repo-root -- no
caller-supplied path required for the common case. Whatever is supplied or
defaulted is always resolved to an absolute path before use, since a
relative one would reach APPTAINER_BIND as a relative host path.

Credentials: this script does not manage DANDI or container-registry auth
itself. `dandi` runs only inside --dandi-image; its credentials come from
EMBER_DANDI_API_KEY in this process's own environment. That name is
dandi-cli's own convention, not this script's: the instance name, upper-
cased, '-' -> '_', suffixed '_API_KEY'. Every container this script starts
receives that variable through the environment (APPTAINERENV_<name>, which
survives --cleanenv), never as a literal value on an argv, so it never
lands in a logged command or a tracking-dataset run record. Images are
resolved anonymously, so only public images are supported for now.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import prune_assets
from commands import probe, run
from registry import DEFAULT_UPLOAD_VALIDATION, Project, load_registry
from remote import (
    DANDI_API_KEY_ENV_VAR,
    OutputRule,
    RemoteAsset,
    RemoteSession,
    discover_remote_sessions,
    download_url,
    list_assets,
    match_glob,
    natural_key,
    published_sessions,
    recorded_at,
)
from sessions import SessionSpec, discover_sessions, load_session_specs
from state import IngestState, fingerprint_tree, hash_file, manifest_filename, state_filename
from tracking import TrackedImage, TrackingDataset, TrackingError

log = logging.getLogger("dispatch")

DEFAULT_DANDI_IMAGE = "ghcr.io/brain-bbqs/dandi-cli:latest"

# Every dandiset this pipeline touches, incoming and standardized alike,
# lives on the EMBER archive, so the instance is fixed here rather than
# configured per project. Its key env var is named by dandi-cli's own
# convention, spelled out in this module's docstring.
DANDI_INSTANCE = "ember-dandi"

RECORD_RUN_SCRIPT = Path("dispatch") / "record_run.py"
# Where a convert_command's {results} placeholder points, inside the run's record.
RESULTS_FILENAME = "results.json"

# dandiset_metadata.CHANGES_PENDING_EXIT. Dispatch cannot import that module, which needs PyYAML.
METADATA_CHANGES_PENDING_EXIT = 3
DANDISET_METADATA_SCRIPT = Path("dispatch") / "dandiset_metadata.py"

# dandi upload makes live metadata lookups (such as ontobee.org for species)
# that fail transiently, with a 500 or a read timeout, and recover later.
DEFAULT_UPLOAD_ATTEMPTS = 3
DEFAULT_UPLOAD_BACKOFF_MINUTES = (1.0, 5.0, 15.0)


@dataclass(frozen=True)
class UploadRetry:
    """How many times to try each ``dandi upload``, and how many minutes to
    wait after each failed attempt. The last wait repeats when there are more
    attempts than waits."""

    attempts: int = DEFAULT_UPLOAD_ATTEMPTS
    backoff_minutes: tuple[float, ...] = DEFAULT_UPLOAD_BACKOFF_MINUTES

    def __post_init__(self) -> None:
        if self.attempts < 1:
            raise ValueError(f"upload attempts must be at least 1, got {self.attempts}")
        if any(minutes < 0 for minutes in self.backoff_minutes):
            raise ValueError(f"upload backoff must not be negative, got {self.backoff_minutes}")

    def wait_after(self, attempt: int, /) -> float:
        """Seconds to wait after failed attempt *attempt* (counted from 1)."""
        if not self.backoff_minutes:
            return 0.0
        minutes = self.backoff_minutes[min(attempt, len(self.backoff_minutes)) - 1]
        seconds = minutes * 60
        return seconds


DEFAULT_UPLOAD_RETRY = UploadRetry()


class UploadFailed(RuntimeError):
    """An upload never succeeded this run. Its output stays pending for the next run."""


def wait(seconds: float, /) -> None:
    time.sleep(seconds)


def annotate(*, level: str, title: str, message: str) -> None:
    """A GitHub Actions annotation, printed only when running in Actions."""
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::{level} title={title}::{message}", flush=True)


def upload_step(attempt: int, /) -> str:
    step = f"upload-attempt-{attempt}"
    return step


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def apptainer_env(
    *,
    binds: dict[Path, str],
    workdir: Path | None = None,
    forward_env: tuple[str, ...] = (),
    literal_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """The environment for an Apptainer call, carrying everything that
    differs between steps so the command line itself stays the same: bind
    host paths at identical container paths (binds maps host path -> "" for
    read-write or ":ro"), set a working directory, and pass variables
    through --cleanenv. A forwarded variable's value only ever travels in
    the environment, never on an argv, where `ps`, a log line, or a DataLad
    run record could capture it."""
    env = dict(os.environ)
    env["APPTAINER_BIND"] = ",".join(f"{path}:{path}{mode}" for path, mode in binds.items())
    if workdir is not None:
        env["APPTAINER_PWD"] = str(workdir)
    for var in forward_env:
        if var in os.environ:
            env[f"APPTAINERENV_{var}"] = os.environ[var]
    for key, value in (literal_env or {}).items():
        env[f"APPTAINERENV_{key}"] = value
    return env


def git_head(repo_root: Path, /) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"], capture_output=True, text=True, check=False
        )
    except FileNotFoundError:
        return None
    commit = result.stdout.strip() if result.returncode == 0 else None
    return commit


# dandi-cli caches file checksums on disk (fscacher, keyed by DANDI_CACHE)
# to avoid rehashing unchanged files across runs -- a benefit this script
# never gets anyway, since every dandi container starts from a fresh
# environment. Worse, a checksum computed in a fresh cache dir has a known
# joblib race (JobLibCollisionWarning between two identically named
# get_digest functions) that can fail an upload outright ("failed to
# compute digest: ... func_code.py"). Disabling it costs nothing here and
# sidesteps that race, so every dandi invocation sets DANDI_CACHE=ignore.
DANDI_CACHE_ENV = {"DANDI_CACHE": "ignore"}


def clear_dir(directory: Path, /, *, keep_hidden: bool) -> None:
    """Delete everything under *directory*, except hidden entries at its top when *keep_hidden*."""
    if not directory.is_dir():
        return
    for entry in directory.iterdir():
        if keep_hidden and entry.name.startswith("."):
            continue
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def has_output(standardized_dir: Path, /) -> bool:
    """Whether *standardized_dir* holds anything ``dandi upload`` would send."""
    found = standardized_dir.is_dir() and any(
        not entry.name.startswith(".") and entry.name != "dandiset.yaml" for entry in standardized_dir.iterdir()
    )
    return found


def session_has_output(standardized_dir: Path, /, *, session_id: str, outputs: list[OutputRule]) -> bool:
    """Whether *standardized_dir* holds output of *session_id*: a file matching one of the ``outputs`` rules
    naming the session, or, when no rule names it, anything ``dandi upload`` would send."""
    globs = [pattern for pattern in (rule.output_glob(session_id) for rule in outputs) if pattern is not None]
    if not globs:
        return has_output(standardized_dir)
    paths = (
        path.relative_to(standardized_dir).as_posix()
        for path in (standardized_dir.rglob("*") if standardized_dir.is_dir() else [])
        if path.is_file()
    )
    found = any(match_glob(pattern=pattern, path=path) for path in paths for pattern in globs)
    return found


def free_bytes(path: Path, /) -> int:
    free = shutil.disk_usage(path).free
    return free


CLAIMS_DIRNAME = ".claims"
# Older than the longest job GitHub lets a self-hosted runner run (5 days), so
# a claim this old was left by a job that was killed.
STALE_CLAIM_SECONDS = 6 * 24 * 3600


@dataclass(frozen=True)
class DiskBudget:
    """Space a download must leave free, shared by every dispatch writing under one root.

    Each project claims the bytes of the session it is about to download in ``<root>/.claims/<project>``
    and drops the claim once the session is done. A download goes ahead only when the free space, less the
    other projects' claims and *reserve_bytes*, still holds it. The claims count what concurrent jobs are
    about to write, and the reserve leaves room for conversion output, which no claim can predict.
    """

    root: Path
    reserve_bytes: int = 0

    @property
    def claims_dir(self) -> Path:
        return self.root / CLAIMS_DIRNAME

    def claim(self, *, project_key: str, size: int) -> str | None:
        """Claim *size* bytes for *project_key*. Returns why not when they do not fit, else None."""
        self.claims_dir.mkdir(parents=True, exist_ok=True)
        own = self.claims_dir / state_filename(project_key)
        with open(self.claims_dir / ".lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            claimed = self.claimed_by_others(own=own)
            free = free_bytes(self.root)
            available = free - claimed - self.reserve_bytes
            if available < size:
                reason = (
                    f"needs {size / 1e9:.1f} GB of disk, {free / 1e9:.1f} GB free, "
                    f"{claimed / 1e9:.1f} GB claimed by other projects, {self.reserve_bytes / 1e9:.1f} GB reserved"
                )
                return reason
            own.write_text(f"{size}\n")
        return None

    def release(self, *, project_key: str) -> None:
        (self.claims_dir / state_filename(project_key)).unlink(missing_ok=True)

    def claimed_by_others(self, *, own: Path) -> int:
        total = 0
        now = time.time()
        for path in self.claims_dir.glob("*.json"):
            if path == own:
                continue
            try:
                if now - path.stat().st_mtime > STALE_CLAIM_SECONDS:
                    continue
                total += int(path.read_text().strip() or 0)
            except (FileNotFoundError, ValueError):
                continue
        return total


def work_dir(root: Path, /, *, project: Project, dandiset_id: str, shared: bool) -> Path:
    """Where a project keeps its local copy of *dandiset_id*: ``<root>/<id>``, or, for a dandiset other
    projects also use, ``<root>/<project>/<id>``, since a lazy run empties its copy between sessions and
    projects may run at the same time."""
    base = root / state_filename(project.key).removesuffix(".json") if shared else root
    directory = base / dandiset_id
    return directory


def dandi_download_paths(
    *, dandiset_id: str, root: Path, paths: list[str], tracking: TrackingDataset, dandi_image: str, dry_run: bool
) -> None:
    """Download just *paths* (folders end with ``/``) of a dandiset into ``<root>/<dandiset_id>``, keeping their
    place in its tree."""
    if not dry_run:
        root.mkdir(parents=True, exist_ok=True)
    image = tracking.image(image=dandi_image, dry_run=dry_run)
    env = apptainer_env(
        binds={root: ""},
        forward_env=(DANDI_API_KEY_ENV_VAR,),
        literal_env=DANDI_CACHE_ENV,
    )
    urls = [download_url(instance=DANDI_INSTANCE, dandiset_id=dandiset_id, path=path) for path in paths]
    cmd = ["apptainer", "exec", "--cleanenv", str(image.path)]
    cmd += ["dandi", "download", "-o", str(root), "-e", "refresh", "--preserve-tree", *urls]
    run(cmd, env=env, dry_run=dry_run)


def record_validation(
    project: Project, *, tracking: TrackingDataset, image: TrackedImage, env: dict[str, str], dry_run: bool
) -> None:
    """Keep the full ``dandi validate`` report beside an upload that validation does not gate.

    ``dandi upload`` names only which files failed and writes the reasons to a log inside the container, so
    without this record nothing kept says why. Problems are a warning: the project chose to upload anyway.
    """
    record_dir = tracking.new_record_dir(project_key=project.key, step="validate")
    try:
        tracking.record(
            cmd=["dandi", "validate", "."],
            container=image.name,
            record_dir=record_dir,
            context={
                "project": project.key,
                "step": "validate",
                "standardized_dandiset_id": project.standardized_dandiset_id,
                "image": image.url,
            },
            message=f"[{project.key}] Validate {project.standardized_dandiset_id}",
            env=env,
            dry_run=dry_run,
        )
    except subprocess.CalledProcessError:
        relative = record_dir.relative_to(tracking.root)
        summary = f"validation found problems, uploading anyway (upload_validation={project.upload_validation})"
        log.warning("[%s] %s. Report: %s", project.key, summary, relative)
        print(f"::warning title={project.key}::{summary}. Report: {relative}/stdout", flush=True)


def dandi_upload(
    project: Project,
    standardized_dir: Path,
    *,
    tracking: TrackingDataset,
    dandi_image: str,
    dry_run: bool,
    attempt: int = 1,
    record_dir: Path | None = None,
) -> None:
    """Upload *standardized_dir* as one recorded step, at *record_dir* or a new
    ``upload-attempt-<attempt>`` record. A retry skips the validation record,
    since the output it would validate has not changed."""
    if not dry_run and not standardized_dir.is_dir():
        log.info("[%s] no standardized output yet at %s, skipping upload", project.key, standardized_dir)
        return
    image = tracking.image(image=dandi_image, dry_run=dry_run)
    forward_env = (DANDI_API_KEY_ENV_VAR,)
    # `dandi upload` identifies its target dandiset from a dandiset.yaml it
    # walks up from cwd to find -- one only ever lands here via a prior
    # `dandi download` of standardized_dandiset_id, which never happens on
    # its own when standardized_dandiset_id differs from incoming_dandiset_id
    # (the only one dispatch downloads). Fetch just that file -- not the
    # whole dandiset -- so upload works before any such download has.
    url = f"dandi://{DANDI_INSTANCE}/{project.standardized_dandiset_id}"
    fetch_env = apptainer_env(
        binds={standardized_dir.parent: ""},
        forward_env=forward_env,
        literal_env=DANDI_CACHE_ENV,
    )
    fetch_dandiset_yaml_cmd = ["apptainer", "exec", "--cleanenv", str(image.path)]
    fetch_dandiset_yaml_cmd += ["dandi", "download", "-o", str(standardized_dir.parent), "-e", "refresh"]
    fetch_dandiset_yaml_cmd += ["--download", "dandiset.yaml", url]
    run(fetch_dandiset_yaml_cmd, env=fetch_env, dry_run=dry_run)

    cmd = ["dandi", "upload", "-i", DANDI_INSTANCE, "--existing", "refresh"]
    # Only named when the project departs from dandi's own default, so the
    # flag's presence in the logged command is the signal that this project
    # uploads without validation gating it.
    if project.upload_validation != DEFAULT_UPLOAD_VALIDATION:
        cmd += ["--validation", project.upload_validation]
    upload_env = apptainer_env(
        binds={standardized_dir: ""},
        workdir=standardized_dir,
        forward_env=forward_env,
        literal_env=DANDI_CACHE_ENV,
    )
    if project.upload_validation != DEFAULT_UPLOAD_VALIDATION and attempt == 1:
        record_validation(project, tracking=tracking, image=image, env=upload_env, dry_run=dry_run)
    message = f"[{project.key}] Upload {standardized_dir.name} to {DANDI_INSTANCE}"
    if attempt > 1:
        message += f" (attempt {attempt})"
    tracking.record(
        cmd=cmd,
        container=image.name,
        record_dir=record_dir or tracking.new_record_dir(project_key=project.key, step=upload_step(attempt)),
        context={
            "project": project.key,
            "step": "upload",
            "attempt": attempt,
            "standardized_dandiset_id": project.standardized_dandiset_id,
            "image": image.url,
        },
        message=message,
        env=upload_env,
        dry_run=dry_run,
    )


class MetadataSyncFailed(RuntimeError):
    pass


def sync_dandiset_metadata(
    project: Project, /, *, repo_root: Path, tracking: TrackingDataset, dandi_image: str, dry_run: bool
) -> None:
    """Apply the project's ``dandiset_metadata`` file to its standardized dandiset, when the draft differs.

    Both steps run in the dandi image, which has the PyYAML dispatch goes without. Only an apply is recorded,
    so a run that finds the metadata unchanged leaves no commit."""
    metadata_file = repo_root / project.dandiset_metadata
    if not metadata_file.is_file():
        raise MetadataSyncFailed(f"dandiset_metadata {project.dandiset_metadata} does not exist")
    image = tracking.image(image=dandi_image, dry_run=dry_run)
    tool = [str(repo_root / DANDISET_METADATA_SCRIPT), str(metadata_file), "--only", project.standardized_dandiset_id]
    env = apptainer_env(binds={repo_root: ":ro"}, forward_env=(DANDI_API_KEY_ENV_VAR,))
    status = probe(
        ["apptainer", "exec", "--cleanenv", str(image.path), "python3", *tool, "--check"], env=env, dry_run=dry_run
    )
    if status == 0:
        log.info("[%s] the metadata of %s is up to date", project.key, project.standardized_dandiset_id)
        return
    if status is not None and status != METADATA_CHANGES_PENDING_EXIT:
        raise MetadataSyncFailed(
            f"checking {project.dandiset_metadata} against {project.standardized_dandiset_id} exited {status}"
        )
    record_dir = tracking.new_record_dir(project_key=project.key, step="metadata")
    try:
        tracking.record(
            cmd=["python3", *tool, "--apply"],
            container=image.name,
            record_dir=record_dir,
            context={
                "project": project.key,
                "step": "metadata",
                "standardized_dandiset_id": project.standardized_dandiset_id,
                "dandiset_metadata": project.dandiset_metadata,
                "image": image.url,
            },
            message=f"[{project.key}] Set the metadata of {project.standardized_dandiset_id}",
            env=env,
            dry_run=dry_run,
        )
    except subprocess.CalledProcessError as error:
        where = record_location(record_dir, tracking=tracking)
        raise MetadataSyncFailed(
            f"applying {project.dandiset_metadata} to {project.standardized_dandiset_id} exited "
            f"{error.returncode}. Record: {where}"
        ) from error


class PruneFailed(RuntimeError):
    pass


def parse_time(text: str, /) -> datetime:
    """An ISO 8601 time from the manifest or the archive. Before Python 3.11, fromisoformat reads no Z."""
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return parsed


def current_code_since(state: IngestState, /, *, current_hash: str) -> datetime | None:
    """When the current code first converted a session, as far as the manifest records."""
    times = [
        parse_time(entry["converted_at"])
        for entry in state.converted_sessions.values()
        if entry.get("script_sha256") == current_hash and entry.get("converted_at")
    ]
    earliest = min(times, default=None)
    return earliest


def prune_retired(
    project: Project,
    /,
    *,
    state: IngestState,
    sessions: list[RemoteSession],
    globs: list[str],
    current_hash: str | None,
    tracking: TrackingDataset,
    dry_run: bool,
) -> None:
    """Delete the standardized assets the ``retired`` globs match, once the current code has converted and
    uploaded every session.

    An asset uploaded since the current code first converted a session may be its output. A glob matching
    one stops the deletion, and the project fails, since the globs need fixing."""
    if current_hash is None:
        return
    remaining = [s.session_id for s in sessions if state.needs_conversion(s.session_id, conversion_hash=current_hash)]
    if remaining or state.upload_pending:
        log.info(
            "[%s] retired files stay until the current code has converted and uploaded every session "
            "(%d left to convert, upload pending: %s)",
            project.key,
            len(remaining),
            state.upload_pending,
        )
        return
    since = current_code_since(state, current_hash=current_hash)
    if since is None:
        log.warning(
            "[%s] the manifest records no conversion by the current code, so retired files cannot be told "
            "from its output. Leaving them.",
            project.key,
        )
        return
    records = prune_assets.list_asset_records(project.standardized_dandiset_id)
    matched, _ = prune_assets.plan_prune(records=records, globs=globs)
    if not matched:
        return
    recent = [record["path"] for record in matched if parse_time(record["modified"]) >= since]
    if recent:
        raise PruneFailed(
            f"{len(recent)} asset(s) matching 'retired' were uploaded since the current code first converted "
            f"a session, so the globs match current output. Nothing was deleted. First: {', '.join(recent[:3])}"
        )
    log.info("[%s] deleting %d retired asset(s) from %s", project.key, len(matched), project.standardized_dandiset_id)
    if dry_run:
        for record in matched:
            log.info("[%s] [dry-run] would delete %s", project.key, record["path"])
        return
    failed = prune_assets.delete_assets(dandiset_id=project.standardized_dandiset_id, records=matched)
    rows = ["path\tsize\tblob\tdeleted"] + [
        f"{record['path']}\t{record['size']}\t{record.get('blob') or record.get('zarr')}\t"
        f"{'no: ' + failed[record['path']] if record['path'] in failed else 'yes'}"
        for record in matched
    ]
    context = {
        "project": project.key,
        "step": "prune",
        "standardized_dandiset_id": project.standardized_dandiset_id,
        "retired": globs,
        "current_code_since": since.isoformat(),
        "conversion_hash": current_hash,
    }
    tracking.save_record(
        record_dir=tracking.new_record_dir(project_key=project.key, step="prune"),
        files={
            "context.json": json.dumps(context, indent=2, sort_keys=True) + "\n",
            "assets.tsv": "\n".join(rows) + "\n",
        },
        message=(
            f"[{project.key}] Delete {len(matched) - len(failed)} retired asset(s) "
            f"from {project.standardized_dandiset_id}"
        ),
        dry_run=False,
    )
    if failed:
        raise PruneFailed(f"{len(failed)} of {len(matched)} retired asset(s) could not be deleted, retried next run")


def record_location(record_dir: Path, /, *, tracking: TrackingDataset) -> str:
    """Where a failed upload's stderr is kept, relative to the tracking dataset."""
    if not record_dir.is_dir():
        return "none, it failed fetching dandiset.yaml before the upload step started"
    location = f"{record_dir.relative_to(tracking.root)}/stderr"
    return location


def upload_pending_output(
    *,
    project: Project,
    state: IngestState,
    standardized_dir: Path,
    tracking: TrackingDataset,
    dandi_image: str,
    dry_run: bool,
    retry: UploadRetry = DEFAULT_UPLOAD_RETRY,
) -> bool:
    """Upload, retrying with backoff, then clear the manifest's pending mark.

    Each attempt is its own record. Returns False once every attempt failed, with the mark still set, so a
    later upload or the next run retries it.
    """
    for attempt in range(1, retry.attempts + 1):
        record_dir = tracking.new_record_dir(project_key=project.key, step=upload_step(attempt))
        try:
            dandi_upload(
                project,
                standardized_dir,
                tracking=tracking,
                dandi_image=dandi_image,
                dry_run=dry_run,
                attempt=attempt,
                record_dir=record_dir,
            )
        except subprocess.CalledProcessError as error:
            where = record_location(record_dir, tracking=tracking)
            if attempt == retry.attempts:
                summary = (
                    f"upload to {project.standardized_dandiset_id} failed after {attempt} attempt(s), "
                    "its output stays pending and is retried later"
                )
                log.error("[%s] %s. Last record: %s", project.key, summary, where)
                annotate(level="error", title=project.key, message=f"{summary}. Last record: {where}")
                return False
            delay = retry.wait_after(attempt)
            summary = (
                f"upload attempt {attempt}/{retry.attempts} failed (exit {error.returncode}), "
                f"retrying in {delay / 60:g} min"
            )
            log.warning("[%s] %s. Record: %s", project.key, summary, where)
            annotate(level="warning", title=project.key, message=f"{summary}. Record: {where}")
            wait(delay)
            continue
        if attempt > 1:
            log.info("[%s] upload succeeded on attempt %d/%d", project.key, attempt, retry.attempts)
        state.mark_uploaded()
        tracking.save_state(state=state, project_key=project.key, dry_run=dry_run)
        return True
    return False


def report_outcome(
    project: Project, /, *, pending: dict[str, str], failed: dict[str, str], upload_failed: bool
) -> None:
    """Report unconverted sessions, and fail the project when they include failures or an upload never
    succeeded."""
    upload_error = (
        f"upload to {project.standardized_dandiset_id} never succeeded this run, "
        "its output stays pending for the next run"
    )
    try:
        report_unconverted(project, pending=pending, failed=failed)
    except ConversionIncomplete as error:
        if upload_failed:
            raise ConversionIncomplete(f"{error}. Also, {upload_error}") from error
        raise
    if upload_failed:
        raise UploadFailed(upload_error)


def convert(
    project: Project,
    *,
    repo_root: Path,
    incoming_dir: Path,
    standardized_dir: Path,
    tracking: TrackingDataset,
    sessions: list[str],
    script_sha256: str | None,
    ash_commit: str | None,
    force_overwrite: bool,
    dry_run: bool,
    downloaded: list[str] | None = None,
) -> dict[str, dict[str, str]]:
    """Run the conversion. Returns the sessions it left unconverted, as
    ``{"pending": {id: reason}, "failed": {id: reason}}``.

    A command that writes the ``{results}`` file may fail for some sessions
    without failing the step: those sessions are returned rather than
    raised, so the rest are still recorded and uploaded.
    """
    record_dir = tracking.new_record_dir(project_key=project.key, step="convert")
    results_path = record_dir / RESULTS_FILENAME
    cmd = [
        token.format(
            repo_root=repo_root,
            incoming_dir=incoming_dir,
            standardized_dir=standardized_dir,
            results=results_path,
            **project.metadata,
        )
        for token in project.convert_command
    ]
    # Every metadata entry becomes a --<key> <value> flag automatically, so
    # convert_command doesn't need to name each one -- a project only has to
    # declare e.g. {"species": "Ovis aries"} once, in metadata, not also
    # spell out "--species" in its own command template.
    for key, value in project.metadata.items():
        cmd += [f"--{key.replace('_', '-')}", value]
    if force_overwrite and project.overwrite_flag:
        cmd.append(project.overwrite_flag)
    if not dry_run:
        standardized_dir.mkdir(parents=True, exist_ok=True)

    # Runs under the image's own python3 when containerized, so the manifest
    # of what the conversion wrote is produced inside the recorded run.
    recorded_cmd = [
        "python3",
        str(repo_root / RECORD_RUN_SCRIPT),
        "--cwd",
        str(repo_root),
        "--root",
        str(standardized_dir),
        "--manifest",
        str(record_dir / "manifest.json"),
        "--",
    ] + cmd
    context = {
        "project": project.key,
        "step": "convert",
        "incoming_dandiset_id": project.incoming_dandiset_id,
        "standardized_dandiset_id": project.standardized_dandiset_id,
        "ash_commit": ash_commit,
        "script_path": project.script_path,
        "script_sha256": script_sha256,
        "force_overwrite": force_overwrite,
        "sessions": sessions,
    }
    if downloaded is not None:
        context["downloaded"] = downloaded
    message = f"[{project.key}] Convert {len(sessions)} session(s)"
    if project.container_image:
        image = tracking.image(image=project.container_image, dry_run=dry_run)
        context["image"] = image.url
        # The DANDI API key is forwarded too, in case the conversion script
        # itself needs to talk to DANDI.
        env = apptainer_env(
            binds={repo_root: ":ro", incoming_dir: "", standardized_dir: "", record_dir: ""},
            forward_env=(DANDI_API_KEY_ENV_VAR,),
        )
        container = image.name
    else:
        env = dict(os.environ)
        container = None
    try:
        tracking.record(
            cmd=recorded_cmd,
            container=container,
            record_dir=record_dir,
            context=context,
            message=message,
            env=env,
            dry_run=dry_run,
        )
    except subprocess.CalledProcessError:
        unconverted = read_results(results_path, sessions=sessions)
        if unconverted is None:
            raise
        return unconverted
    unconverted = read_results(results_path, sessions=sessions) or {"pending": {}, "failed": {}}
    return unconverted


def read_results(path: Path, /, *, sessions: list[str]) -> dict[str, dict[str, str]] | None:
    """The unconverted sessions a conversion listed in its results file, or
    None when it wrote none (or one naming sessions it wasn't given), in
    which case a failed step stays a failure of the whole project."""
    if not path.is_file():
        return None
    payload = json.loads(path.read_text())
    unconverted = {kind: dict(payload.get(kind) or {}) for kind in ("pending", "failed")}
    listed = set(unconverted["pending"]) | set(unconverted["failed"])
    if not listed or not listed <= set(sessions):
        return None
    return unconverted


class ConversionIncomplete(RuntimeError):
    """Some sessions failed to convert. The rest were still recorded and uploaded."""


def conversion_inputs(project: Project, /, *, repo_root: Path) -> list[Path]:
    """The conversion script plus every repository file its convert_command
    names, such as a batch driver or a config. A change to any of them
    changes what the conversion writes."""
    named = []
    for token in project.convert_command:
        if not token.startswith("{repo_root}/"):
            continue
        path = Path(token.replace("{repo_root}", str(repo_root), 1))
        if path.is_file():
            named.append(path)
    script = project.script_abspath(repo_root)
    inputs = [script] + sorted({path for path in named if path != script})
    return inputs


def conversion_hash(project: Project, /, *, repo_root: Path) -> str:
    """sha256 identifying the conversion's code and config. With only the
    script to hash it is the script's own hash, so projects whose command
    names no other file keep the hash their manifests already record."""
    inputs = conversion_inputs(project, repo_root=repo_root)
    if len(inputs) == 1:
        return hash_file(inputs[0])
    digest = hashlib.sha256()
    for path in inputs:
        digest.update(f"{path.relative_to(repo_root)}\0{hash_file(path)}\n".encode())
    combined = digest.hexdigest()
    return combined


def load_state(
    project: Project, /, *, tracking: TrackingDataset, standardized_dir: Path, manifest_name: str
) -> IngestState | None:
    """The project's manifest from the tracking dataset, else from where older runs kept it, else None."""
    if tracking.has_state(project.key):
        state = tracking.load_state(project.key)
        return state
    if IngestState.exists(standardized_dir, manifest_name=manifest_name):
        log.info("[%s] adopting the manifest at %s", project.key, standardized_dir / manifest_name)
        state = IngestState.load(standardized_dir, manifest_name=manifest_name)
        return state
    return None


def rebuild_state(
    project: Project,
    /,
    *,
    sessions: list[RemoteSession],
    session_spec: SessionSpec,
    standardized_assets: list[RemoteAsset],
    current_hash: str | None,
) -> IngestState:
    """A manifest for a project with none, marking each session whose outputs the standardized dandiset
    already publishes as converted by the current code.

    Which code converted them is not recorded anywhere a fresh runner can read, and assuming any other
    code would reconvert everything already published.
    """
    state = IngestState(script_sha256=current_hash)
    session_ids = [session.session_id for session in sessions]
    published = set()
    for rule in session_spec.outputs:
        published |= published_sessions(session_ids, outputs=rule, assets=standardized_assets)
    for session in sessions:
        if session.session_id in published:
            state.mark_converted(
                session.session_id,
                source_path=session.path,
                converted_at=None,
                script_sha256=current_hash,
                uploaded=True,
            )
    if session_spec.outputs:
        log.info(
            "[%s] no manifest yet: %d of %d session(s) already published in %s",
            project.key,
            len(published),
            len(sessions),
            project.standardized_dandiset_id,
        )
    else:
        log.warning(
            "[%s] no manifest yet and no 'outputs' rule in sessions.json: every session counts as unconverted",
            project.key,
        )
    return state


def report_unconverted(project: Project, /, *, pending: dict[str, str], failed: dict[str, str]) -> None:
    """Warn about sessions waiting on inputs, and raise for the ones that failed."""
    if pending:
        # Waiting on inputs, not broken: a warning, so the run still passes.
        summary = f"{len(pending)} session(s) waiting on missing inputs, retried once they change"
        log.warning("[%s] %s:", project.key, summary)
        for session_id, reason in sorted(pending.items()):
            log.warning("[%s]   %s: %s", project.key, session_id, reason)
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print(f"::warning title={project.key}::{summary}: {', '.join(sorted(pending))}", flush=True)
    if failed:
        details = "; ".join(f"{session_id}: {reason}" for session_id, reason in sorted(failed.items()))
        raise ConversionIncomplete(f"{len(failed)} session(s) failed to convert: {details}")


def process_project(
    project: Project,
    *,
    repo_root: Path,
    incoming_root: Path,
    standardized_root: Path,
    session_spec: SessionSpec,
    tracking: TrackingDataset,
    dandi_image: str,
    skip_download: bool,
    skip_upload: bool,
    dry_run: bool,
    shared_standardized: bool = False,
    shared_incoming: bool = False,
    ash_commit: str | None = None,
    max_sessions: int | None = None,
    upload_retry: UploadRetry = DEFAULT_UPLOAD_RETRY,
    reserve_bytes: int = 0,
) -> None:
    if skip_download:
        incoming_dir = incoming_root / project.incoming_dandiset_id
        standardized_dir = standardized_root / project.standardized_dandiset_id
    else:
        incoming_dir = work_dir(
            incoming_root, project=project, dandiset_id=project.incoming_dandiset_id, shared=shared_incoming
        )
        standardized_dir = work_dir(
            standardized_root,
            project=project,
            dandiset_id=project.standardized_dandiset_id,
            shared=shared_standardized,
        )
    log.info("=== %s: %s -> %s ===", project.key, project.incoming_dandiset_id, project.standardized_dandiset_id)

    script_path = project.script_abspath(repo_root)
    current_hash = conversion_hash(project, repo_root=repo_root) if script_path.is_file() else None
    if current_hash is None:
        log.warning("[%s] conversion script not found at %s, cannot hash it", project.key, script_path)
    manifest_name = manifest_filename(project.key, shared=shared_standardized)
    state = load_state(project, tracking=tracking, standardized_dir=standardized_dir, manifest_name=manifest_name)
    # A metadata failure does not hold up the conversions. It fails the project once they are done.
    metadata_error = None
    if project.dandiset_metadata and not skip_upload:
        try:
            sync_dandiset_metadata(
                project, repo_root=repo_root, tracking=tracking, dandi_image=dandi_image, dry_run=dry_run
            )
        except MetadataSyncFailed as error:
            metadata_error = error
            log.error("[%s] %s", project.key, error)
            annotate(level="error", title=project.key, message=str(error))
    kwargs = dict(
        repo_root=repo_root,
        incoming_dir=incoming_dir,
        standardized_dir=standardized_dir,
        tracking=tracking,
        dandi_image=dandi_image,
        skip_upload=skip_upload,
        dry_run=dry_run,
        current_hash=current_hash,
        ash_commit=ash_commit,
        upload_retry=upload_retry,
    )
    if skip_download:
        log.info("[%s] --skip-download set, converting the local copy in one pass", project.key)
        process_local(project, state=state or IngestState(), session_spec=session_spec, **kwargs)
    else:
        disk = DiskBudget(root=incoming_root, reserve_bytes=reserve_bytes)
        process_lazily(project, state=state, session_spec=session_spec, max_sessions=max_sessions, disk=disk, **kwargs)
    if metadata_error is not None:
        raise metadata_error


def process_local(
    project: Project,
    /,
    *,
    state: IngestState,
    repo_root: Path,
    incoming_dir: Path,
    standardized_dir: Path,
    session_spec: SessionSpec,
    tracking: TrackingDataset,
    dandi_image: str,
    skip_upload: bool,
    dry_run: bool,
    current_hash: str | None,
    ash_commit: str | None,
    upload_retry: UploadRetry,
) -> None:
    """Convert every new session of an existing local copy of the incoming dandiset at once."""
    script_changed = current_hash is not None and current_hash != state.script_sha256

    discovered_paths = [] if dry_run and not incoming_dir.is_dir() else discover_sessions(incoming_dir, session_spec)
    session_paths_by_id = {p.name: p for p in discovered_paths}
    discovered = list(session_paths_by_id)
    new_sessions = state.new_sessions(discovered)
    source_fingerprints = (
        {session_id: fingerprint_tree(path) for session_id, path in session_paths_by_id.items()}
        if project.track_source_changes
        else {}
    )
    changed_sessions = (
        [
            session_id
            for session_id in discovered
            if session_id in state.converted_sessions
            and state.converted_sessions[session_id].get("source_fingerprint") != source_fingerprints[session_id]
        ]
        if project.track_source_changes
        else []
    )
    pending_sessions = [session_id for session_id in discovered if session_id in set(new_sessions + changed_sessions)]

    upload_kwargs = dict(
        project=project,
        state=state,
        standardized_dir=standardized_dir,
        tracking=tracking,
        dandi_image=dandi_image,
        dry_run=dry_run,
        retry=upload_retry,
    )
    if not pending_sessions and not script_changed:
        if not state.upload_pending or skip_upload:
            # No upload either: without a pending mark, the last upload
            # succeeded, and re-checking costs a full local re-checksum of the
            # dandiset (DANDI_CACHE=ignore) every pass.
            log.info(
                "[%s] nothing new (%d known sessions, script unchanged), skipping upload",
                project.key,
                len(discovered),
            )
            return
        log.info("[%s] nothing new to convert, retrying an upload that never succeeded", project.key)
        if not upload_pending_output(**upload_kwargs):
            raise UploadFailed(f"upload to {project.standardized_dandiset_id} never succeeded this run")
        return

    if script_changed:
        log.info(
            "[%s] conversion script or config changed (%s -> %s); reprocessing all %d discovered session(s)",
            project.key,
            state.script_sha256,
            current_hash,
            len(discovered),
        )
    else:
        if new_sessions:
            log.info("[%s] %d new session(s): %s", project.key, len(new_sessions), ", ".join(new_sessions))
        if changed_sessions:
            log.info(
                "[%s] %d source-changed session(s): %s",
                project.key,
                len(changed_sessions),
                ", ".join(changed_sessions),
            )

    touched = discovered if script_changed else pending_sessions
    unconverted = convert(
        project,
        repo_root=repo_root,
        incoming_dir=incoming_dir,
        standardized_dir=standardized_dir,
        tracking=tracking,
        sessions=touched,
        script_sha256=current_hash,
        ash_commit=ash_commit,
        force_overwrite=script_changed,
        dry_run=dry_run,
    )

    # Unconverted sessions stay out of the state, so the next run retries them.
    skipped = set(unconverted["pending"]) | set(unconverted["failed"])
    converted_at = now_iso()
    for session_id in (session for session in touched if session not in skipped):
        state.mark_converted(
            session_id,
            source_path=str(session_paths_by_id[session_id]),
            converted_at=converted_at,
            script_sha256=current_hash,
            source_fingerprint=(
                fingerprint_tree(session_paths_by_id[session_id]) if project.track_source_changes else None
            ),
        )
    if current_hash is not None:
        state.script_sha256 = current_hash
    state.last_run_at = converted_at
    # Saved as pending before the upload starts, so a run that dies mid-upload
    # still leaves the retry recorded.
    if not skipped >= set(touched):
        state.upload_pending = True
    tracking.save_state(state=state, project_key=project.key, dry_run=dry_run)

    upload_failed = False
    if skip_upload:
        pass
    elif not state.upload_pending:
        # Only retried sessions still waiting on inputs, and no earlier upload
        # left pending: nothing new to upload, and the upload's no-op check
        # re-checksums the whole dandiset.
        log.info("[%s] no session converted this run, skipping upload", project.key)
    else:
        upload_failed = not upload_pending_output(**upload_kwargs)

    report_outcome(project, pending=unconverted["pending"], failed=unconverted["failed"], upload_failed=upload_failed)


def select_sessions(
    sessions: list[RemoteSession], /, *, state: IngestState, current_hash: str | None, recorded: str | None = None
) -> tuple[list[RemoteSession], dict[str, dict]]:
    """The sessions to convert, never-converted ones first and oldest recording first within each group, plus
    the unconverted ones not worth retrying because neither their inputs nor the code changed since.

    Recording order keeps the queue the same from run to run, so a run cut short resumes where the last one
    stopped rather than at the newest upload. Sessions without a readable date follow, by name."""
    todo = []
    unchanged = {}
    for session in sessions:
        if not state.needs_conversion(session.session_id, conversion_hash=current_hash):
            continue
        record = state.unconverted.get(session.session_id)
        if record is not None and record.get("fingerprint") == session.fingerprint(conversion_hash=current_hash):
            unchanged[session.session_id] = record
            continue
        todo.append(session)

    def queue_position(session: RemoteSession) -> tuple:
        when = recorded_at(session, pattern=recorded)
        reconversion = session.session_id in state.converted_sessions
        position = (reconversion, when is None, when or datetime.min, natural_key(session.path))
        return position

    todo.sort(key=queue_position)
    return todo, unchanged


def process_lazily(
    project: Project,
    /,
    *,
    state: IngestState | None,
    repo_root: Path,
    incoming_dir: Path,
    standardized_dir: Path,
    session_spec: SessionSpec,
    tracking: TrackingDataset,
    dandi_image: str,
    skip_upload: bool,
    dry_run: bool,
    current_hash: str | None,
    ash_commit: str | None,
    max_sessions: int | None,
    upload_retry: UploadRetry,
    disk: DiskBudget | None = None,
) -> None:
    """Find sessions from the archive's asset listing, then download, convert, upload and delete one
    session at a time, so the runner never holds more than one session's data.

    A failed upload does not stop the project. Its output stays on disk and pending, so the next session's
    upload of the whole standardized directory sends it too. Should no later upload succeed, the project
    tries once more at its end and then fails."""
    if project.incoming_dandiset_id == project.standardized_dandiset_id:
        # Clearing one session's output would delete the next session's download.
        raise ValueError(f"[{project.key}] per-session runs need distinct incoming and standardized dandisets")
    sessions = discover_remote_sessions(
        list_assets(project.incoming_dandiset_id),
        include=session_spec.include,
        exclude=session_spec.exclude,
        context=session_spec.context,
    )
    standardized_assets: list[RemoteAsset] | None = None

    def published_assets() -> list[RemoteAsset]:
        nonlocal standardized_assets
        if standardized_assets is None:
            standardized_assets = list_assets(project.standardized_dandiset_id)
        return standardized_assets

    if state is None:
        state = rebuild_state(
            project,
            sessions=sessions,
            session_spec=session_spec,
            standardized_assets=published_assets(),
            current_hash=current_hash,
        )
        tracking.save_state(state=state, project_key=project.key, dry_run=dry_run)

    # Whether the latest upload gave up, and whether anything happened since,
    # which makes one more try at the end of the project worth it.
    upload_failed = False
    retry_at_end = False

    def upload() -> None:
        nonlocal upload_failed, retry_at_end
        uploaded = upload_pending_output(
            project=project,
            state=state,
            standardized_dir=standardized_dir,
            tracking=tracking,
            dandi_image=dandi_image,
            dry_run=dry_run,
            retry=upload_retry,
        )
        upload_failed = not uploaded
        retry_at_end = False
        if uploaded and not dry_run:
            clear_dir(standardized_dir, keep_hidden=True)
        elif not uploaded:
            log.info("[%s] continuing, the next upload sends this output too", project.key)

    if state.upload_pending and has_output(standardized_dir):
        if not skip_upload:
            log.info("[%s] retrying an upload that never succeeded", project.key)
            upload()
    elif state.upload_pending:
        forgotten = state.forget_unuploaded()
        log.warning(
            "[%s] the output of %d session(s) was never uploaded and is gone, converting again: %s",
            project.key,
            len(forgotten),
            ", ".join(forgotten),
        )
        tracking.save_state(state=state, project_key=project.key, dry_run=dry_run)

    todo, unchanged = select_sessions(sessions, state=state, current_hash=current_hash, recorded=session_spec.recorded)
    deferred = todo[max_sessions:] if max_sessions is not None else []
    todo = todo[:max_sessions] if max_sessions is not None else todo
    pending = {sid: record["reason"] for sid, record in unchanged.items() if record.get("kind") == "pending"}
    failed = {sid: record["reason"] for sid, record in unchanged.items() if record.get("kind") != "pending"}
    log.info(
        "[%s] %d session(s) on the archive, %d to convert now, %d deferred by --limit, "
        "%d left unconverted earlier with unchanged inputs",
        project.key,
        len(sessions),
        len(todo),
        len(deferred),
        len(unchanged),
    )

    for index, session in enumerate(todo, start=1):
        log.info(
            "[%s] session %d/%d: %s (%d asset(s), %.1f GB, last changed %s)",
            project.key,
            index,
            len(todo),
            session.session_id,
            len(session.assets),
            session.size / 1e9,
            session.modified,
        )
        outcome = convert_session(
            project,
            session=session,
            state=state,
            repo_root=repo_root,
            incoming_dir=incoming_dir,
            standardized_dir=standardized_dir,
            session_spec=session_spec,
            published_assets=published_assets,
            tracking=tracking,
            dandi_image=dandi_image,
            dry_run=dry_run,
            current_hash=current_hash,
            ash_commit=ash_commit,
            disk=disk or DiskBudget(root=incoming_dir.parent),
        )
        if outcome is not None:
            kind, reason = outcome
            (pending if kind == "pending" else failed)[session.session_id] = reason
            retry_at_end = upload_failed
        elif not skip_upload:
            upload()

    if retry_at_end and state.upload_pending and has_output(standardized_dir):
        log.info("[%s] trying the pending upload once more before finishing the project", project.key)
        upload()

    prune_error = None
    if session_spec.retired and not skip_upload:
        try:
            prune_retired(
                project,
                state=state,
                sessions=sessions,
                globs=session_spec.retired,
                current_hash=current_hash,
                tracking=tracking,
                dry_run=dry_run,
            )
        except PruneFailed as error:
            prune_error = error
            log.error("[%s] %s", project.key, error)
            annotate(level="error", title=project.key, message=str(error))
    report_outcome(project, pending=pending, failed=failed, upload_failed=upload_failed and state.upload_pending)
    if prune_error is not None:
        raise prune_error


def convert_session(
    project: Project,
    /,
    *,
    session: RemoteSession,
    state: IngestState,
    repo_root: Path,
    incoming_dir: Path,
    standardized_dir: Path,
    session_spec: SessionSpec,
    published_assets,
    tracking: TrackingDataset,
    dandi_image: str,
    dry_run: bool,
    current_hash: str | None,
    ash_commit: str | None,
    disk: DiskBudget,
) -> tuple[str, str] | None:
    """Download and convert one session, then delete its downloaded inputs. Its output is left for the
    caller to upload.

    Returns None once converted, or ``(kind, reason)`` for a session left pending or failed. An unexplained
    conversion failure raises, as a broken converter would fail every session alike. A conversion that exits
    0 without writing the session's output (``session_has_output``) has failed that session.
    """
    session_id = session.session_id
    if not dry_run:
        clear_dir(incoming_dir, keep_hidden=False)
        # Output a failed or skipped upload left here is sent with the next upload.
        if not state.upload_pending:
            clear_dir(standardized_dir, keep_hidden=True)
        incoming_dir.parent.mkdir(parents=True, exist_ok=True)
        reason = disk.claim(project_key=project.key, size=session.size)
        if reason is not None:
            log.error("[%s] skipping %s: %s", project.key, session_id, reason)
            return "failed", reason
    try:
        dandi_download_paths(
            dandiset_id=project.incoming_dandiset_id,
            root=incoming_dir.parent,
            paths=session.download_paths,
            tracking=tracking,
            dandi_image=dandi_image,
            dry_run=dry_run,
        )
        seed = sorted(
            asset.path
            for asset in (published_assets() if session_spec.seed else [])
            if any(match_glob(pattern=pattern, path=asset.path) for pattern in session_spec.seed)
        )
        if seed:
            dandi_download_paths(
                dandiset_id=project.standardized_dandiset_id,
                root=standardized_dir.parent,
                paths=seed,
                tracking=tracking,
                dandi_image=dandi_image,
                dry_run=dry_run,
            )
        unconverted = convert(
            project,
            repo_root=repo_root,
            incoming_dir=incoming_dir,
            standardized_dir=standardized_dir,
            tracking=tracking,
            sessions=[session_id],
            script_sha256=current_hash,
            ash_commit=ash_commit,
            force_overwrite=session_id in state.converted_sessions,
            dry_run=dry_run,
            downloaded=session.download_paths,
        )
        if not dry_run and not any(session_id in unconverted[kind] for kind in ("pending", "failed")):
            if not session_has_output(standardized_dir, session_id=session_id, outputs=session_spec.outputs):
                reason = "the conversion exited 0 but wrote no output for this session"
                log.error("[%s] %s: %s", project.key, session_id, reason)
                unconverted["failed"][session_id] = reason
        for kind in ("pending", "failed"):
            if session_id in unconverted[kind]:
                reason = unconverted[kind][session_id]
                state.unconverted[session_id] = {
                    "kind": kind,
                    "reason": reason,
                    "fingerprint": session.fingerprint(conversion_hash=current_hash),
                }
                tracking.save_state(state=state, project_key=project.key, dry_run=dry_run)
                return kind, reason

        converted_at = now_iso()
        state.mark_converted(
            session_id,
            source_path=session.path,
            converted_at=converted_at,
            script_sha256=current_hash,
            uploaded=False,
        )
        if current_hash is not None:
            state.script_sha256 = current_hash
        state.last_run_at = converted_at
        state.upload_pending = True
        tracking.save_state(state=state, project_key=project.key, dry_run=dry_run)
    finally:
        if not dry_run:
            clear_dir(incoming_dir, keep_hidden=False)
            disk.release(project_key=project.key)
    return None


def select_projects(projects: list[Project], *, wanted: list[str], exact: bool) -> tuple[list[Project], list[str]]:
    """The projects --only names, in registry order, and the names that match none.

    A name selects the project with that exact key, or every project of the lab it names unless ``exact``.
    """
    selected = [p for p in projects if p.key in wanted or (not exact and p.lab in wanted)]
    known = {p.key for p in projects} | (set() if exact else {p.lab for p in projects})
    unknown = sorted(set(wanted) - known)
    return selected, unknown


def refresh_images(projects: list[Project], *, tracking: TrackingDataset, dandi_image: str, dry_run: bool) -> int:
    """Bring every image *projects* run in up to date in the tracking dataset. Returns the exit status."""
    images = [dandi_image] + sorted({p.container_image for p in projects if p.container_image})
    failed = []
    for image in images:
        try:
            tracking.image(image=image, dry_run=dry_run)
        except Exception:
            log.exception("could not refresh %s", image)
            failed.append(image)
    if failed:
        log.error("failed image(s): %s", ", ".join(failed))
        return 1
    return 0


def parse_minutes(value: str, /) -> tuple[float, ...]:
    try:
        minutes = tuple(float(part) for part in value.split(",") if part.strip())
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"expected comma-separated minutes, got {value!r}") from error
    return minutes


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    default_repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=default_repo_root,
        help="Checkout of bbqs-ash (default: repo containing this script).",
    )
    parser.add_argument(
        "--registry",
        type=Path,
        default=None,
        help="Path to projects.json (default: <repo-root>/dispatch/projects.json).",
    )
    parser.add_argument(
        "--sessions",
        type=Path,
        default=None,
        help="Path to sessions.json (default: <repo-root>/dispatch/sessions.json).",
    )
    parser.add_argument(
        "--incoming-root",
        type=Path,
        default=None,
        help="Top-level 'ember-incoming' folder of local dandiset copies "
        "(default: an 'ember-incoming' sibling of --repo-root, created as needed).",
    )
    parser.add_argument(
        "--standardized-root",
        type=Path,
        default=None,
        help="Top-level 'ember-standardized' folder for converted output "
        "(default: an 'ember-standardized' sibling of --repo-root, created as needed).",
    )
    parser.add_argument(
        "--tracking",
        type=Path,
        default=None,
        help="Local clone of the data-ingest-runner-tracking DataLad dataset, which holds the container images "
        "and a record of every conversion and upload (default: an 'ember-tracking' sibling of --repo-root).",
    )
    parser.add_argument(
        "--dandi-image",
        default=DEFAULT_DANDI_IMAGE,
        help="Container image the dandi CLI (download/upload) runs inside.",
    )
    parser.add_argument(
        "--only",
        action="append",
        default=None,
        help="Restrict to these projects (repeatable). Takes a project key ('<lab>/<project>', or the lab "
        "name alone for a lab registered without a project name) or a lab name, which selects every project "
        "of that lab. Default: all registered projects.",
    )
    parser.add_argument(
        "--exact",
        action="store_true",
        help="Match --only against project keys alone, so a lab name selects only the project keyed by it. "
        "For callers that run one project per call, such as the runner.",
    )
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Don't download anything. Convert the full local copy already in --incoming-root in one pass.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Convert at most this many sessions per project this run, oldest recording first. Default: all.",
    )
    parser.add_argument("--skip-upload", action="store_true", help="Don't run 'dandi upload' after conversion.")
    parser.add_argument(
        "--attempts",
        type=int,
        default=DEFAULT_UPLOAD_ATTEMPTS,
        help=f"Times to try each 'dandi upload' before leaving it pending (default: {DEFAULT_UPLOAD_ATTEMPTS}).",
    )
    parser.add_argument(
        "--backoff",
        type=parse_minutes,
        default=DEFAULT_UPLOAD_BACKOFF_MINUTES,
        help="Comma-separated minutes to wait after each failed upload attempt, the last repeating "
        f"(default: {','.join(f'{minutes:g}' for minutes in DEFAULT_UPLOAD_BACKOFF_MINUTES)}).",
    )
    parser.add_argument(
        "--reserve",
        type=float,
        default=0.0,
        help="GB of disk to leave free under --incoming-root beyond what the projects running at the same time "
        "have claimed for their downloads, as room for conversion output (default: 0).",
    )
    parser.add_argument(
        "--images",
        action="store_true",
        help="Only bring the tracking dataset's images for the selected projects up to date, then exit.",
    )
    parser.add_argument(
        "--pinned",
        action="store_true",
        help="Use the images exactly as the tracking dataset records them, without checking their tags "
        "for a newer digest. For a tracking worktree whose images another step keeps current.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Log every action without downloading, converting, uploading, or writing state.",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Debug logging.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    log_level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(level=log_level, format="%(asctime)s %(levelname)s %(message)s")

    # Resolve to absolute paths unconditionally: relative --incoming-root/
    # --standardized-root/--repo-root values would otherwise reach
    # APPTAINER_BIND as relative host paths.
    args.repo_root = args.repo_root.resolve()
    args.incoming_root = (args.incoming_root or args.repo_root.parent / "ember-incoming").resolve()
    args.standardized_root = (args.standardized_root or args.repo_root.parent / "ember-standardized").resolve()
    args.tracking = (args.tracking or args.repo_root.parent / "ember-tracking").resolve()
    log.info("repo_root=%s", args.repo_root)
    log.info("incoming_root=%s", args.incoming_root)
    log.info("standardized_root=%s", args.standardized_root)
    log.info("tracking=%s", args.tracking)

    try:
        upload_retry = UploadRetry(attempts=args.attempts, backoff_minutes=args.backoff)
    except ValueError as error:
        log.error("%s", error)
        return 2

    tracking = TrackingDataset(root=args.tracking, refresh_images=not args.pinned)
    if not args.dry_run:
        try:
            tracking.check()
        except TrackingError as error:
            log.error("%s", error)
            return 2
    commit = git_head(args.repo_root)

    registry_path = args.registry or (args.repo_root / "dispatch" / "projects.json")
    sessions_path = args.sessions or (args.repo_root / "dispatch" / "sessions.json")
    projects = load_registry(registry_path)
    session_specs = load_session_specs(sessions_path)
    # Whether a project shares a dandiset with another decides its manifest
    # filename (state.manifest_filename) and where its local copies live
    # (work_dir), so it is counted over the whole registry, before --only.
    standardized_id_counts = Counter(p.standardized_dandiset_id for p in projects)
    incoming_id_counts = Counter(p.incoming_dandiset_id for p in projects)
    if args.only:
        projects, unknown = select_projects(projects, wanted=args.only, exact=args.exact)
        if unknown:
            log.error("--only named unknown project(s) or lab(s): %s", ", ".join(unknown))
            return 2

    if args.images:
        status = refresh_images(projects, tracking=tracking, dandi_image=args.dandi_image, dry_run=args.dry_run)
        return status

    failures = []
    for project in projects:
        spec = session_specs.get(project.key)
        if spec is None:
            log.error("[%s] no entry in %s; skipping", project.key, sessions_path)
            failures.append(project.key)
            continue
        try:
            process_project(
                project,
                repo_root=args.repo_root,
                incoming_root=args.incoming_root,
                standardized_root=args.standardized_root,
                session_spec=spec,
                tracking=tracking,
                dandi_image=args.dandi_image,
                skip_download=args.skip_download,
                skip_upload=args.skip_upload,
                dry_run=args.dry_run,
                shared_standardized=standardized_id_counts[project.standardized_dandiset_id] > 1,
                shared_incoming=incoming_id_counts[project.incoming_dandiset_id] > 1,
                ash_commit=commit,
                max_sessions=args.limit,
                upload_retry=upload_retry,
                reserve_bytes=int(args.reserve * 1e9),
            )
        except Exception:
            log.exception("[%s] failed; continuing with remaining projects", project.key)
            failures.append(project.key)

    if failures:
        log.error("failed project(s): %s", ", ".join(failures))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
