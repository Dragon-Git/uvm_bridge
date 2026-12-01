#!/usr/bin/env python3
"""Xcelium (xrun) driver skeleton for the svuvm bridge (UVM 1.1+ compatible).

Same assembly as ``vcs_run.py`` but for Cadence Xcelium.  The UVM 1.1
compatibility shim is compiled into ``_svuvm.so``: zero configuration, no
version detection and no ``-D`` flags.  ``VERILATOR`` is deliberately NOT
defined.  The compat C shim probes its package scope against both
"python_bridge_pkg" and "python_bridge_pkg::" (the Incisive/NCSC spelling), so
the report bridge works on Xcelium too; that scope probe is a simulator
spelling difference, not a UVM version probe.

STATUS: skeleton - command construction is complete and unit-testable, but it
has NOT been executed here (no Xcelium license in this environment).  The
accepted verification boundary is code correctness for Xcelium; real runs are
covered only on Verilator.

Usage (print the command; add --run to actually invoke xrun):
    python scripts/xcelium_run.py --uvm-src /tmp/uvm-compat/uvm-1.1d/src \
        --test base_test
"""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INC_DIR = ROOT / "inc"


def _svuvm_tokens(python: str) -> tuple[Path, Path, str]:
    """Return (bridge_pkg.sv, _svuvm.so, ldflags) from svuvm.config."""
    proc = subprocess.run(
        [python, "-m", "svuvm.config"],
        capture_output=True, text=True, check=True,
    )
    parts = shlex.split(proc.stdout.strip())
    if len(parts) != 4 or parts[2] != "-LDFLAGS":
        raise RuntimeError(f"unexpected svuvm.config output: {proc.stdout!r}")
    return Path(parts[0]), Path(parts[1]), parts[3]


def build_command(args: argparse.Namespace) -> list[str]:
    """Assemble the full xrun compile+elaborate+simulate command line."""
    python = args.python or sys.executable
    sv_file, so_file, ldflags = _svuvm_tokens(python)

    uvm_src = Path(args.uvm_src)
    cmd = [
        args.xrun or "xrun",
        "-64bit", "-sv", "-timescale", "1ns/1ps",
        "-incdir", str(uvm_src),
        "-incdir", str(sv_file.parent),
        "-I", str(INC_DIR),
        str(uvm_src / "uvm_pkg.sv"),
        str(sv_file),
        str(so_file),
        args.top_sv,
        "-ldflags", ldflags,
        "+UVM_TESTNAME=" + args.test,
    ]
    return cmd


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uvm-src", required=True, help="UVM src dir (contains uvm_pkg.sv)")
    parser.add_argument("--top-sv", default=str(ROOT / "test" / "base_test" / "top.sv"))
    parser.add_argument("--test", default="base_test", help="+UVM_TESTNAME value")
    parser.add_argument("--python", default=None)
    parser.add_argument("--xrun", default=os.environ.get("XRUN"))
    parser.add_argument("--run", action="store_true", help="actually invoke xrun (default: dry run)")
    args = parser.parse_args(argv)

    cmd = build_command(args)
    print(" ".join(shlex.quote(c) for c in cmd))

    if not args.run:
        print("[xcelium_run] dry run only; pass --run to execute (needs an Xcelium license).")
        return 0

    proc = subprocess.run(
        cmd,
        check=False,
        env={**os.environ, "PYTHONPATH": str(ROOT / "test" / "base_test")},
    )
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
