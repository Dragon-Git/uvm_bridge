#!/usr/bin/env python3
"""Verify that Vtop.exe exports the host symbols _svuvm.pyd resolves at runtime.

``link.exe`` silently drops /EXPORT: entries for names it cannot resolve from
the link inputs, so a successful link is not enough: the two DPI scope entry
points must really be present in the PE export table or the first DPI call
aborts with Verilator's ``VL_FATAL_MT("... scope wasn't set")``.

Usage::

    python script/check_host_exports.py <Vtop.exe> [--required NAME ...]
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_REQUIRED = ("svSetScope", "svGetScopeFromName")


def find_dumpbin() -> Path:
    """Locate dumpbin.exe on PATH or in the active Visual Studio install.

    Returns:
        Absolute path to ``dumpbin.exe``.

    Raises:
        SystemExit: If no copy can be found.
    """
    for candidate in ("dumpbin.exe", "dumpbin"):
        found = shutil.which(candidate)
        if found:
            return Path(found)
    vc_install_dir = os.environ.get("VCINSTALLDIR")
    if vc_install_dir:
        candidate = Path(vc_install_dir) / "bin" / "Hostx64" / "x64" / "dumpbin.exe"
        if candidate.is_file():
            return candidate
    raise SystemExit("dumpbin.exe not found; run from a Visual Studio Developer prompt")


def parse_export_names(output: str) -> set[str]:
    """Extract exported symbol names from ``dumpbin /EXPORTS`` output.

    Each export row starts with a decimal ordinal, followed by hint, RVA and
    name; only the final token is the exported symbol.

    Args:
        output: Standard output of ``dumpbin /EXPORTS``.

    Returns:
        Set of exported names.
    """
    names: set[str] = set()
    for line in output.splitlines():
        tokens = line.split()
        if len(tokens) >= 4 and tokens[0].isdigit():
            names.add(tokens[-1])
    return names


def main(argv: list[str] | None = None) -> int:
    """Run dumpbin and fail when a required host export is missing."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path, help="linked Vtop.exe")
    parser.add_argument(
        "--required",
        nargs="*",
        default=list(DEFAULT_REQUIRED),
        help="symbols that must be present in the export table",
    )
    args = parser.parse_args(argv)

    if not args.exe.is_file():
        raise SystemExit(f"Vtop.exe not found: {args.exe}")
    dumpbin = find_dumpbin()
    process = subprocess.run(
        [str(dumpbin), "/EXPORTS", str(args.exe)],
        capture_output=True,
        text=True,
        check=False,
    )
    if process.returncode != 0:
        print(process.stderr, file=sys.stderr)
        raise SystemExit(f"dumpbin /EXPORTS failed: {process.returncode}")

    exported = parse_export_names(process.stdout)
    print(f"[check_host_exports] {args.exe.name}: {len(exported)} exports", flush=True)
    missing = [name for name in args.required if name not in exported]
    if missing:
        raise SystemExit("required host exports missing: " + ", ".join(missing))
    return 0


if __name__ == "__main__":
    sys.exit(main())
