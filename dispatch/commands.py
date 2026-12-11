"""The one place dispatch starts a subprocess, so --dry-run is honored the
same way for every external command."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

log = logging.getLogger("dispatch")


def run(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None, dry_run: bool) -> None:
    printable = " ".join(cmd)
    if dry_run:
        log.info("[dry-run] would run: %s%s", printable, f"  (cwd={cwd})" if cwd else "")
        return
    log.info("running: %s%s", printable, f"  (cwd={cwd})" if cwd else "")
    subprocess.run(cmd, cwd=cwd, env=env, check=True)


def probe(cmd: list[str], *, env: dict[str, str] | None = None, dry_run: bool) -> int | None:
    """Run a command whose exit code is its answer. Returns that code, or None under --dry-run."""
    printable = " ".join(cmd)
    if dry_run:
        log.info("[dry-run] would run: %s", printable)
        return None
    log.info("running: %s", printable)
    returncode = subprocess.run(cmd, env=env, check=False).returncode
    return returncode
