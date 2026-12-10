#!/usr/bin/env python3
"""Generate a Windows import-library .def whose LIBRARY name matches the pyd.

The wheel installs the extension as ``_svuvm<EXT_SUFFIX>``; for CPython 3.10
x64 that is ``_svuvm.cp310-win_amd64.pyd``.  ``inc/svuvm.def`` is also used
when *building* the pyd, where its plain ``LIBRARY _svuvm`` name is fine.
Passing that same file to ``lib.exe /def:`` to create an import library,
however, bakes ``_svuvm.dll`` into every import descriptor -- a file that
does not exist.  Vtop.exe then cannot start, and ``/DELAYLOAD:_svuvm.pyd``
is discarded with LNK4199 because it matches no import.

This generator copies the checked-in def but rewrites its ``LIBRARY`` line
to ``_svuvm<EXT_SUFFIX>``.  The import library, the delay-load descriptor
and the installed pyd then all use the same name.  ``EXT_SUFFIX`` comes
from the running interpreter (``_imp.extension_suffixes()[0]`` on Windows,
see CPython ``Python/dynload_win.c``), so one formula covers CPython 3.9
through 3.14 without hard-coding a version or ABI tag.

The generated DLL name is printed to stdout and nothing else, so a CMake
``execute_process(OUTPUT_VARIABLE ...)`` can consume it directly.
"""

from __future__ import annotations

import argparse
import re
import sys
import sysconfig
from pathlib import Path

MODULE_NAME: str = "_svuvm"
LIBRARY_LINE = re.compile(r"^LIBRARY[ \t]+[^\r\n]*$", re.MULTILINE)


def dll_name(ext_suffix: str) -> str:
    """Return the on-disk pyd filename for the given extension suffix.

    Args:
        ext_suffix: ``sysconfig.get_config_var("EXT_SUFFIX")`` value.

    Returns:
        The DLL name to put in ``LIBRARY`` and ``/DELAYLOAD:``.

    Raises:
        ValueError: If ``ext_suffix`` is not a Windows ``.pyd`` suffix.
    """
    if not ext_suffix:
        raise ValueError("sysconfig.get_config_var('EXT_SUFFIX') is empty")
    if not ext_suffix.endswith(".pyd"):
        raise ValueError(
            "expected a Windows .pyd extension suffix, got " + repr(ext_suffix)
        )
    return MODULE_NAME + ext_suffix


def generate_def(source: Path, output: Path, ext_suffix: str) -> str:
    """Write ``source`` with its LIBRARY line replaced and return the DLL name.

    Args:
        source: Checked-in ``inc/svuvm.def``.
        output: Generated def consumed by ``lib.exe /def:``.
        ext_suffix: Interpreter suffix, e.g. ``.cp310-win_amd64.pyd``.

    Returns:
        The DLL name written to the LIBRARY line.

    Raises:
        ValueError: If the source def has no (or more than one) LIBRARY line.
    """
    name: str = dll_name(ext_suffix)
    text: str = source.read_text(encoding="utf-8")
    rendered: str
    count: int
    rendered, count = LIBRARY_LINE.subn("LIBRARY " + name, text, count=1)
    if count != 1:
        raise ValueError("expected exactly one LIBRARY line in " + str(source))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(rendered, encoding="utf-8")
    return name


def main(argv: list[str] | None = None) -> int:
    """Parse arguments, generate the def and print its DLL name."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_def", type=Path, help="checked-in inc/svuvm.def")
    parser.add_argument("output_def", type=Path, help="generated def for lib.exe")
    parser.add_argument(
        "--ext-suffix",
        default=sysconfig.get_config_var("EXT_SUFFIX"),
        help="override the interpreter extension suffix (cross-platform testing)",
    )
    args = parser.parse_args(argv)
    name: str = generate_def(args.source_def, args.output_def, args.ext_suffix)
    print(name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
