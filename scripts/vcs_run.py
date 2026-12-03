#!/usr/bin/env python3
"""VCS driver for the svuvm bridge (UVM 1.0p1-1.2).

Same compile-time assembly as ``test/base_test/sim_runner.py`` on Verilator, but
for Synopsys VCS and without defining ``VERILATOR`` (that macro belongs to UVM's
Verilator HDL backend).  The UVM 1.x compatibility layer is compiled into
``_svuvm.so``: no version detection, no ``-D`` flags.

Not exercised in this repository - no VCS license.  Without ``--run`` the
command is printed and nothing is invoked.

Usage:
    python scripts/vcs_run.py --uvm-src /tmp/uvm-compat/uvm-1.1d/src \
        --top-sv ./test/base_test/top.sv --test base_test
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
    """Assemble the VCS compile+link command line.

    The compat layer is already inside ``_svuvm.so``, so no extra TU is needed;
    the bridge package's directory is on the SV search path; ``VERILATOR`` stays
    undefined.
    """
    python = args.python or sys.executable
    sv_file, so_file, ldflags = read_tokens(python)

    uvm_src = Path(args.uvm_src)
    cmd = [
        args.vcs or "vcs",
        "-full64", "-sverilog", "-timescale=1ns/1ps",
        "+incdir+" + str(uvm_src),
        "+incdir+" + str(sv_file.parent),
        "-I" + str(INC_DIR),
        str(uvm_src / "uvm_pkg.sv"),
        str(sv_file),
        str(so_file),
        args.top_sv,
        "-LDFLAGS", ldflags,
        "-o", str(Path(args.build_dir) / "simv"),
    ]
    return cmd


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uvm-src", required=True, help="UVM src dir (contains uvm_pkg.sv)")
    parser.add_argument("--top-sv", default=str(ROOT / "test" / "base_test" / "top.sv"))
    parser.add_argument("--build-dir", default=str(ROOT / "build" / "vcs"))
    parser.add_argument("--test", default="base_test", help="+UVM_TESTNAME value")
    parser.add_argument("--python", default=None)
    parser.add_argument("--vcs", default=os.environ.get("VCS"))
    parser.add_argument("--run", action="store_true", help="actually invoke VCS (default: dry run)")
    args = parser.parse_args(argv)

    Path(args.build_dir).mkdir(parents=True, exist_ok=True)
    cmd = build_command(args)
    print(" ".join(shlex.quote(c) for c in cmd))

    if not args.run:
        print("[vcs_run] dry run only; pass --run to execute (needs a VCS license).")
        return 0

    proc = subprocess.run(cmd, cwd=args.build_dir, check=False)
    if proc.returncode != 0:
        return proc.returncode
    simv = subprocess.run(
        [str(Path(args.build_dir) / "simv"), f"+UVM_TESTNAME={args.test}"],
        cwd=args.build_dir,
        check=False,
        env={**os.environ, "PYTHONPATH": str(ROOT / "test" / "base_test")},
    )
    return simv.returncode


if __name__ == "__main__":
    raise SystemExit(main())
