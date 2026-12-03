"""Read the three tokens emitted by ``python -m svuvm.config``.

Shared by the VCS and Xcelium drivers.  The call goes through a subprocess so a
driver script does not need ``svuvm`` importable in the interpreter that runs it.
"""

from __future__ import annotations

import shlex
import subprocess
from pathlib import Path


def read_tokens(python: str) -> tuple[Path, Path, str]:
    """Return (bridge_pkg.sv, _svuvm.so, ldflags) from ``svuvm.config``."""
    proc = subprocess.run(
        [python, "-m", "svuvm.config"],
        capture_output=True, text=True, check=True,
    )
    parts = shlex.split(proc.stdout.strip())
    if len(parts) != 4 or parts[2] != "-LDFLAGS":
        raise RuntimeError(f"unexpected svuvm.config output: {proc.stdout!r}")
    return Path(parts[0]), Path(parts[1]), parts[3]
