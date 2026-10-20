#!/usr/bin/env python3
"""Wrap cl.exe so Verilator's GNU-style compile rules work with native MSVC.

verilated.mk emits three command forms that cl.exe cannot run as-is:

* ``$(CXX) ... -c -o $@ $<`` -- the object path uses GNU ``-o``.  cl.exe 19.x
  still parses the spelling but reports D9035 (deprecated) and writes the
  default ``<basename>.obj`` instead of the requested ``.o``.  make then never
  sees its target and lib.exe dies with LNK1181 on the first missing object.
  The native spelling is ``/Fo<file>`` with no separating space or colon.
* ``$(CXX) ... -include <pch> -c $<`` -- GCC force-includes its precompiled
  header.  cl.exe rejects ``-include`` (D9002) and treats the operand as a
  stray source file (D9024/D9027).  Every Verilator-generated ``.cpp`` already
  includes ``Vtop__pch.h`` or its concrete dependencies, so the flag is dropped
  rather than mapped to ``/FI``: the GCC ``.gch`` operand is not a real header
  on disk here and MSVC cannot consume GCC's PCH format anyway.
* ``$(CXX) ... -c -x c++-header <pch>.h -o <pch>.gch`` -- GCC PCH creation.
  MSVC has no equivalent and cl.exe reports D9021 (no action performed).  The
  wrapper skips the invocation and leaves a placeholder output so make's
  dependency graph stays consistent.

GCC dependency-generation flags (``-MMD`` and friends) are also removed;
Verilator tracks dependencies itself via ``*.verilator_deplist.tmp``.
Diagnostics always show the incoming and the translated argument list.
"""

import os
import shutil
import subprocess
import sys

SOURCE_SUFFIXES = (".cpp", ".cc", ".cxx", ".c")
# cl.exe does not understand GCC dependency generation (D9002); Verilator
# tracks dependencies through its own .verilator_deplist.tmp mechanism.
DEP_FLAGS_WITHOUT_VALUE = ("-MMD", "-MD", "-MP")
DEP_FLAGS_WITH_VALUE = ("-MF", "-MT", "-MQ")


def find_cl() -> str:
    """Locate cl.exe via PATH, then VCToolsInstallDir, then a bare name."""
    cl = shutil.which("cl.exe")
    if cl:
        return cl
    vct = os.environ.get("VCToolsInstallDir", "")
    if vct:
        candidate = os.path.join(vct, "bin", "Hostx64", "x64", "cl.exe")
        if os.path.isfile(candidate):
            return candidate
    return "cl.exe"


def pch_creation_output(argv: list[str]) -> str:
    """Return the output target of a GCC PCH-creation command, else empty.

    Verilator emits ``-x c++-header <header> -o <header>.gch`` for its
    precompiled header and no other Verilator rule uses ``-x``, so its presence
    identifies that command unambiguously.
    """
    if "-x" not in argv:
        return ""
    index = 0
    while index < len(argv):
        if argv[index] == "-o" and index + 1 < len(argv):
            return argv[index + 1]
        if argv[index].startswith("/Fo"):
            return argv[index][3:]
        index += 1
    return ""


def translate(argv: list[str]) -> list[str]:
    """Return cl.exe arguments with GNU-only flags translated for MSVC."""
    original = list(argv)
    result: list[str] = []
    source = ""
    explicit_out = ""
    index = 0
    while index < len(original):
        arg = original[index]
        if arg in DEP_FLAGS_WITHOUT_VALUE:
            index += 1
            continue
        if arg in DEP_FLAGS_WITH_VALUE or arg in ("-include", "-x"):
            # Each of these GCC options consumes one operand; drop both.
            index += 2 if index + 1 < len(original) else 1
            continue
        if arg == "-o":
            if index + 1 >= len(original):
                result.append(arg)
                index += 1
                continue
            value = original[index + 1]
            if not explicit_out:
                explicit_out = value
            result.append("/Fo" + value)
            index += 2
            continue
        if arg.startswith("/Fo"):
            if not explicit_out:
                explicit_out = arg[3:]
            result.append(arg)
            index += 1
            continue
        result.append(arg)
        if not source and arg.lower().endswith(SOURCE_SUFFIXES):
            source = arg
        index += 1

    if "-c" not in result or not source or explicit_out:
        return result

    # make expects the object in its build directory, not beside an absolute
    # source path, so derive the name from the basename only.
    obj = os.path.splitext(os.path.basename(source))[0] + ".o"
    result.insert(result.index("-c") + 1, "/Fo" + obj)
    return result


def main(argv: list[str]) -> int:
    """Run the translated cl.exe command and return its exit code."""
    new_args: list[str]
    pch_out = pch_creation_output(argv)
    if pch_out:
        new_args = []
        print(f"[MSVC-CXX] in={argv!r} out=[] (GCC PCH skipped)",
              file=sys.stderr, flush=True)
        if os.environ.get("UVM_BRIDGE_DRYRUN") == "1":
            print("DRYRUN: cl.exe <GCC PCH skipped>, placeholder " + pch_out)
            return 0
        try:
            # Append mode keeps an existing PCH artifact untouched; the file
            # only needs to exist for make's dependency bookkeeping.
            with open(pch_out, "a", encoding="utf-8") as placeholder:
                placeholder.write("")
        except OSError as exc:
            print(f"[MSVC-CXX] cannot create PCH placeholder {pch_out}: {exc}",
                  file=sys.stderr, flush=True)
        return 0

    new_args = translate(argv)
    print(f"[MSVC-CXX] in={argv!r} out={new_args!r}",
          file=sys.stderr, flush=True)

    if os.environ.get("UVM_BRIDGE_DRYRUN") == "1":
        print("DRYRUN: cl.exe " + " ".join(new_args))
        return 0

    return subprocess.call([find_cl()] + new_args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
