#!/usr/bin/env python3
"""Xcelium (xrun) driver for the svuvm bridge (UVM 1.0p1-1.2).

Same assembly as ``vcs_run.py`` but for Cadence Xcelium.  The UVM 1.x
compatibility layer is compiled into ``_svuvm.so``, and ``VERILATOR`` stays
undefined.  The report bridge probes both "python_bridge_pkg" and
"python_bridge_pkg::" (the Incisive/NCSC spelling) at run time, so it works
unchanged on Xcelium.

Not exercised in this repository - no Xcelium license.  Without ``--run`` the
command is printed and nothing is invoked.

Usage:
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

from _svuvm_tokens import read_tokens

ROOT = Path(__file__).resolve().parents[1]
INC_DIR = ROOT / "inc"


def build_command(args: argparse.Namespace) -> list[str]:
    """Assemble the xrun compile+elaborate+simulate command line."""
    python = args.python or sys.executable
    sv_file, so_file, ldflags = read_tokens(python)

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
