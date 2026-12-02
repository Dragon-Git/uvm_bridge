#!/usr/bin/env python3
"""VCS driver skeleton for the svuvm bridge (UVM 1.1+ compatible).

This mirrors the compile-time assembly done by ``test/base_test/sim_runner.py``
for Verilator, but for Synopsys VCS and WITHOUT defining the ``VERILATOR``
macro (that macro belongs to UVM's Verilator HDL backend).  The UVM 1.1
compatibility shim is compiled into ``_svuvm.so``: zero configuration, no
version detection and no ``-D`` flags.

STATUS: skeleton - command construction is complete and unit-testable, but it
has NOT been executed here (no VCS license in this environment).  Verification
boundary accepted by the project: code correctness for VCS/Xcelium, real run
only for Verilator.

Usage (print the command; add --run to actually invoke VCS):
    python scripts/vcs_run.py --uvm-src /tmp/uvm-compat/uvm-1.1d/src \
        --top-top ./test/base_test/top.sv --test base_test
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
    """Assemble the full VCS compile+link+run command line.

    Key properties (shared with the Verilator driver):
      * the compat shim is compiled into ``_svuvm.so``, no separate TU to add;
      * the bridge .svh include dir is on the SV search path;
      * ``VERILATOR`` is deliberately NOT defined.
    """
    python = args.python or sys.executable
    sv_file, so_file, ldflags = _svuvm_tokens(python)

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
