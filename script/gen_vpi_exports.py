#!/usr/bin/env python3
"""Derive the MSVC ``/EXPORT:`` flags for VPI symbols Vtop.exe can really supply.

On Windows the ``_svuvm.pyd`` links its VPI calls against the no-op stubs in
``inc/dpi_stub.c`` (PE has no ELF-style global symbol interposition and MSVC has
no weak symbols).  The runtime resolver in ``vpi_user_wrap.h`` therefore looks
the real implementation up in the host EXE's export table.  Only symbols that
are *actually defined* by Verilator's ``verilated_vpi.cpp`` may be exported:
asking ``link.exe`` to export an undefined name is an immediate LNK2001.

The safe export set is the intersection of two independently discovered sets:

* ``defined`` -- ``vpi_*`` function definitions in Verilator's
  ``include/verilated_vpi.cpp`` (what the host model can really implement);
* ``needed`` -- ``vpi_*`` function definitions in ``inc/dpi_stub.c`` (the stubs
  compiled into the pyd, i.e. every VPI symbol the module may bind to).

A symbol in ``needed`` but not in ``defined`` is left unexported on purpose; the
resolver then falls back to the in-module stub instead of breaking the link.
The result is emitted as one ``/EXPORT:<name>`` per line, ready to be appended
to Verilator's ``-LDFLAGS`` on Windows.

Usage::

    python script/gen_vpi_exports.py <verilated_vpi.cpp> <dpi_stub.c> \
        [--output FILE]

With no ``--output`` the flags go to stdout.  A short human-readable summary
is always written to stderr so it never pollutes CMake's captured output.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# A C/C++ definition head: optional "extern \"C\"", an optional return type
# (possibly a pointer), the vpi_* name, then an opening parenthesis.  Anchored
# at column 0 so calls such as "  vpi_printf(...)" are not mistaken for a
# definition.
_DEF_HEAD = re.compile(
    r'^[ \t]*(?:extern[ \t]+"C"[ \t]+)?'
    r"(?:[A-Za-z_][A-Za-z0-9_:<>,\* \t]*?[ \t\*]+)?"
    r"(vpi_[A-Za-z0-9_]+)[ \t]*\(",
)

# Number of lines inspected after a head to tell a definition from a
# prototype; Verilator wraps a few signatures over several lines.
_SIGNATURE_WINDOW = 16


def extract_definitions(path: Path) -> set[str]:
    """Return the set of ``vpi_*`` functions defined in a C/C++ source file.

    A name counts as defined only when the first ``{`` following its signature
    head appears before any ``;``; prototypes and calls are therefore ignored.
    File-local ``static`` helpers are excluded because the linker cannot export
    them.

    Args:
        path: Source file to scan (``verilated_vpi.cpp`` or ``dpi_stub.c``).

    Returns:
        Sorted-independent set of defined ``vpi_*`` symbol names.

    Raises:
        OSError: If the file cannot be read.
    """
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    names: set[str] = set()
    for index, line in enumerate(lines):
        match = _DEF_HEAD.match(line)
        if match is None:
            continue
        name = match.group(1)
        # A `static` return-type qualifier gives internal linkage; exporting it
        # would be LNK2001 even though the token looks like a definition.
        head = line[: match.start(1)]
        if re.search(r"\bstatic\b", head):
            continue
        for follow in lines[index : index + _SIGNATURE_WINDOW]:
            if "{" in follow:
                names.add(name)
                break
            if ";" in follow:
                break
    return names


def export_flags(defined: set[str], needed: set[str]) -> list[str]:
    """Return sorted ``/EXPORT:`` flags for the safe intersection.

    Args:
        defined: Symbols implemented by the Verilator runtime.
        needed: Symbols the pyd has stubs for and may resolve dynamically.

    Returns:
        One ``/EXPORT:<name>`` token per symbol, deterministically ordered.
    """
    return ["/EXPORT:" + name for name in sorted(defined & needed)]


def main(argv: list[str] | None = None) -> int:
    """Parse arguments, extract both symbol sets and emit the export flags."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "verilated_vpi",
        type=Path,
        help="Verilator's include/verilated_vpi.cpp",
    )
    parser.add_argument(
        "dpi_stub",
        type=Path,
        help="inc/dpi_stub.c (the stubs compiled into _svuvm.pyd)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="write flags to this file instead of stdout",
    )
    args = parser.parse_args(argv)

    defined = extract_definitions(args.verilated_vpi)
    needed = extract_definitions(args.dpi_stub)
    flags = export_flags(defined, needed)

    text = "\n".join(flags)
    if flags:
        text += "\n"
    if args.output is None:
        sys.stdout.write(text)
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")

    print(
        f"[gen_vpi_exports] defined={len(defined)} needed={len(needed)} "
        f"exported={len(flags)}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
