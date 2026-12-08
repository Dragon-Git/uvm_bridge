#!/usr/bin/env python3
"""Derive the MSVC ``/EXPORT:`` flags for every host symbol _svuvm.pyd needs.

On Windows the pyd links its VPI/DPI calls against the no-op stubs in
``inc/dpi_stub.c`` (PE has no ELF-style global symbol interposition and MSVC
has no weak symbols). The runtime resolvers in ``vpi_user_wrap.h`` therefore
look the real implementations up in the host EXE's export table. Only symbols
that are *actually defined* by the host may be exported: asking ``link.exe``
to export an undefined name is an immediate LNK2001.

The safe export set is the intersection of two independently discovered sets:

* ``defined`` -- symbols the host model can really supply, gathered from
  Verilator's ``verilated_vpi.cpp`` (VPI), ``verilated_dpi.cpp`` (the two DPI
  scope entry points), generated ``Vtop__Dpi.h``/``.cpp`` or the checked-in
  ``export "DPI-C"`` declarations in ``python_bridge_pkg_export.svh`` and
  ``uvm_globals.svh`` (bare DPI export names), and ``uvm_hdl_verilator.c``
  (the six uvm_hdl_* C imports that Vtop compiles in);
* ``needed`` -- non-static function definitions in ``inc/dpi_stub.c`` (every
  symbol the pyd may statically bind to), plus the report DPI export
  ``m__uvm_report_dpi`` which has no stub but is resolved by the report path.

A symbol in ``needed`` but not in ``defined`` is left unexported on purpose;
the resolver then falls back to the in-module stub instead of breaking the
link. ``find_factory_override`` is blocklisted: the Vtop signature takes a
``const char**`` output while the stub/export_dpi.h takes ``const char*`` by
value, so exporting it would corrupt the caller's stack (P1 follow-up).

The two scope symbols are hard requirements for a working DPI bridge; their
absence is reported explicitly on stderr. The result is emitted as one
``/EXPORT:<name>`` per line, ready to be appended to Verilator's ``-LDFLAGS``
on Windows.

Usage::

    python script/gen_vpi_exports.py <verilated_vpi.cpp> <dpi_stub.c> \
        [--dpi-source FILE ...] [--hdl-source FILE ...] \
        [--scope-source FILE ...] [--output FILE]

The original two-positional interface still produces exactly the VPI-only
export list. With no ``--output`` the flags go to stdout. A short
human-readable summary is always written to stderr so it never pollutes
CMake's captured output.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable
from pathlib import Path

_IDENT = r"[A-Za-z_][A-Za-z0-9_]*"

# C/C++ definition head: optional 'extern "C"', an optional return type
# (possibly a pointer), the function name, then an opening parenthesis.
# Anchored at column 0 so calls such as "  vpi_printf(...)" are not mistaken
# for definitions. The prefix capture lets us exclude `static` helpers.
_DEF_HEAD = re.compile(
    r'^[ \t]*(?:extern[ \t]+"C"[ \t]+)?'
    r"(?P<prefix>(?:[A-Za-z_][A-Za-z0-9_:<>,\* \t]*?[ \t\*]+)?)"
    rf"(?P<name>{_IDENT})[ \t]*\("
)

_DPI_EXPORT = re.compile(
    rf'^[ \t]*export[ \t]+"DPI-C"[ \t]+(?:task|function)[ \t]+(?P<name>{_IDENT})',
    re.MULTILINE,
)

# Number of lines inspected after a head to tell a definition from a
# prototype; Verilator wraps a few signatures over several lines.
_SIGNATURE_WINDOW = 16

# Keywords whose `name(` head is a statement, not a function definition.
_CONTROL_NAMES = frozenset(
    {"if", "for", "while", "switch", "return", "sizeof", "catch", "new", "delete"}
)

# Hard requirements for the DPI scope bridge.
_SCOPE_SYMBOLS = frozenset({"svSetScope", "svGetScopeFromName"})

# Signature mismatch on the host side (const char** vs const char*).
_BLOCKLIST = frozenset({"find_factory_override"})

# Resolved by the report dispatcher but not defined in the pyd stub set.
_EXTRA_NEEDED = frozenset({"m__uvm_report_dpi"})

# The six C imports provided by uvm_hdl_verilator.c inside Vtop.
_HDL_PREFIX = "uvm_hdl_"


def _head_name(line: str) -> tuple[str, str] | None:
    """Return (name, prefix) for a function-definition head, else None."""
    match = _DEF_HEAD.match(line)
    if match is None:
        return None
    name = match.group("name")
    if name in _CONTROL_NAMES or re.search(r"\bstatic\b", match.group("prefix")):
        return None
    return name, match.group("prefix")


def extract_definitions(path: Path) -> set[str]:
    """Return non-static C/C++ function definitions found in ``path``.

    A name counts as defined only when the first ``{`` following its signature
    head appears before any ``;``; prototypes and calls are therefore ignored.

    Args:
        path: Source file to scan (Verilator runtime, stub, or generated DPI).

    Returns:
        Set of defined function names.

    Raises:
        OSError: If the file cannot be read.
    """
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    names: set[str] = set()
    for index, line in enumerate(lines):
        head = _head_name(line)
        if head is None:
            continue
        name = head[0]
        for follow in lines[index : index + _SIGNATURE_WINDOW]:
            if "{" in follow:
                names.add(name)
                break
            if ";" in follow:
                break
    return names


def extract_prototypes(path: Path) -> set[str]:
    """Return C function prototypes found in a generated header.

    Args:
        path: Header file (typically ``Vtop__Dpi.h``).

    Returns:
        Set of declared function names (declarations end with ``;``).

    Raises:
        OSError: If the file cannot be read.
    """
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    names: set[str] = set()
    for index, line in enumerate(lines):
        head = _DEF_HEAD.match(line)
        if head is None:
            continue
        name = head.group("name")
        if name in _CONTROL_NAMES or re.search(r"\bstatic\b", head.group("prefix")):
            continue
        for follow in lines[index : index + _SIGNATURE_WINDOW]:
            if "{" in follow:
                break
            if ";" in follow:
                names.add(name)
                break
    return names


def extract_sv_exports(path: Path) -> set[str]:
    """Return bare names from ``export "DPI-C" function/task`` declarations.

    Args:
        path: SystemVerilog package or generated ``*_export.svh`` include.

    Returns:
        Set of DPI export names.

    Raises:
        OSError: If the file cannot be read.
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    return {
        match.group("name")
        for match in _DPI_EXPORT.finditer(text)
    }


def extract_dpi_source(path: Path) -> set[str]:
    """Dispatch DPI-source parsing by file type.

    Args:
        path: Generated ``.h``/``.cpp``, or checked-in ``.sv``/``.svh``.

    Returns:
        Set of DPI export names declared or defined in the file.

    Raises:
        OSError: If the file cannot be read.
    """
    suffix = path.suffix.lower()
    if suffix in {".sv", ".svh"}:
        return extract_sv_exports(path)
    if suffix in {".h", ".hpp", ".hh"}:
        return extract_prototypes(path)
    return extract_definitions(path)


def extract_optional_source(
    path: Path, extractor: Callable[[Path], set[str]], option: str
) -> set[str]:
    """Extract from a best-effort source, tolerating a missing file.

    The repeatable ``--dpi-source``/``--scope-source``/``--hdl-source`` inputs
    are gathered on a best-effort basis: a source that is absent contributes
    no names, so the affected symbol falls back to the in-pyd stub instead of
    taking down the whole CMake configure. The two positional inputs are hard
    requirements and are still read directly without this guard.

    Args:
        path: Optional source file named by a repeatable CLI option.
        extractor: Parser that turns an existing file into symbol names.
        option: CLI option name, used only in the warning message.

    Returns:
        The extracted names, or an empty set when ``path`` does not exist.
    """
    if not path.exists():
        print(f"warning: {option} not found, skipping: {path}", file=sys.stderr)
        return set()
    return extractor(path)


def export_flags(defined: set[str], needed: set[str]) -> list[str]:
    """Return sorted ``/EXPORT:`` flags for the safe intersection.

    Args:
        defined: Symbols implemented by the host.
        needed: Symbols the pyd has stubs for and may resolve dynamically.

    Returns:
        One ``/EXPORT:<name>`` token per symbol, deterministically ordered.
    """
    safe = (defined & needed) - _BLOCKLIST
    return ["/EXPORT:" + name for name in sorted(safe)]


def main(argv: list[str] | None = None) -> int:
    """Parse arguments, collect both symbol sets and emit the export flags."""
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
        "--dpi-source",
        type=Path,
        action="append",
        default=[],
        help="Vtop__Dpi.h/.cpp or export \"DPI-C\" .sv/.svh (repeatable)",
    )
    parser.add_argument(
        "--hdl-source",
        type=Path,
        action="append",
        default=[],
        help="uvm_hdl_verilator.c (repeatable)",
    )
    parser.add_argument(
        "--scope-source",
        type=Path,
        action="append",
        default=[],
        help="Verilator's include/verilated_dpi.cpp (repeatable)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="write flags to this file instead of stdout",
    )
    args = parser.parse_args(argv)

    defined = extract_definitions(args.verilated_vpi)
    for path in args.dpi_source:
        defined |= extract_optional_source(path, extract_dpi_source, "--dpi-source")
    for path in args.hdl_source:
        defined |= {
            name
            for name in extract_optional_source(path, extract_definitions, "--hdl-source")
            if name.startswith(_HDL_PREFIX)
        }
    for path in args.scope_source:
        defined |= extract_optional_source(path, extract_definitions, "--scope-source") & _SCOPE_SYMBOLS

    needed = extract_definitions(args.dpi_stub) | _EXTRA_NEEDED
    flags = export_flags(defined, needed)

    text = "\n".join(flags)
    if flags:
        text += "\n"
    if args.output is None:
        sys.stdout.write(text)
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")

    exported = {flag[len("/EXPORT:") :] for flag in flags}
    missing_scope = sorted(_SCOPE_SYMBOLS - exported)
    print(
        f"[gen_vpi_exports] defined={len(defined)} needed={len(needed)} "
        f"exported={len(flags)} scope="
        + ("ok" if not missing_scope else "MISSING:" + ",".join(missing_scope))
        + " blocklisted=" + ",".join(sorted(_BLOCKLIST & (defined & needed))),
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
