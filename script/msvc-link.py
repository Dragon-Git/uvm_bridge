#!/usr/bin/env python3
"""Translate GNU ld's "-o <out>" to MSVC link.exe's "/OUT:<out>".

Verilator's generated Makefile hardcodes `$(LINK) ... -o $@`.  link.exe does
not understand -o, and the output name must be kept verbatim because make
expects that exact target.  A native Windows Python wrapper avoids MSYS
argument rewriting and resolves the real MSVC linker explicitly, instead of
picking up Git's coreutils link.exe from PATH.

Verilator also links its model from a static archive (Vtop__ALL.a) holding the
object that defines ``main`` (Vtop__main.o).  Unlike GNU ld, link.exe only
extracts an archive member when another input references a symbol it defines;
it never scans a library for the entry point, which fails with LNK1561.  Each
``.a`` argument is therefore passed as ``/WHOLEARCHIVE:<archive>`` so every
member is linked as if listed individually.  ``.lib`` inputs are left alone.
"""

import os
import shutil
import subprocess
import sys


def msvc_tool(name: str) -> str:
    """Locate an MSVC tool, preferring the directory of the working cl.exe."""
    # cl.exe already resolves correctly in the verified build, and MSVC keeps
    # link.exe/lib.exe beside it.  This also avoids Git's coreutils link.exe,
    # which shadows the real linker on PATH.
    cl = shutil.which("cl.exe")
    if cl:
        candidate = os.path.join(os.path.dirname(cl), name)
        if os.path.isfile(candidate):
            return candidate

    vct = os.environ.get("VCToolsInstallDir", "")
    if vct:
        candidate = os.path.join(vct, "bin", "Hostx64", "x64", name)
        if os.path.isfile(candidate):
            return candidate

    found = shutil.which(name)
    if found:
        normalized = found.lower().replace("\\", "/")
        if ("/usr/bin/" not in normalized
                and "/git/bin/" not in normalized):
            return found
    return name


def link_env() -> dict[str, str]:
    """Return the child environment with link.exe's option variables removed.

    GNU make exports command-line variables injected through MAKEFLAGS (our
    LINK wrapper command among them) into the recipe environment.  link.exe
    prepends the contents of LINK/_LINK_ to its own command line, which would
    make it treat the wrapper's ``python`` token as a ``python.obj`` input and
    fail with LNK1181.  Everything else -- notably PATH, VCToolsInstallDir and
    LIB -- is kept so link.exe and its libraries still resolve.
    """
    env = os.environ.copy()
    env.pop("LINK", None)
    env.pop("_LINK_", None)
    return env


WHOLEARCHIVE_PREFIX = "/WHOLEARCHIVE:"


def with_wholearchive(arg: str) -> str:
    """Return ``/WHOLEARCHIVE:<arg>`` for a bare .a archive, else the arg.

    link.exe only extracts an archive member when another input references a
    symbol it defines; ``main`` is never referenced, so the member defining it
    (Vtop__main.o) stays in Vtop__ALL.a and linking ends with LNK1561.
    /WHOLEARCHIVE: treats every member as a separate linker input.  Only
    Verilator-generated ``.a`` archives are rewritten: option tokens starting
    with ``/`` or ``-`` (e.g. ``/LIBPATH:C:/sdk/foo.a`` or ``-Wl,foo.a``) are
    passed through unchanged so an option merely ending in ``.a`` is never
    mangled; ``.lib`` imports and already-prefixed arguments also pass through,
    keeping the translation idempotent.
    """
    if arg.startswith(("/", "-")):
        return arg
    lowered = arg.lower()
    if lowered.endswith(".a") and not lowered.startswith(
            WHOLEARCHIVE_PREFIX.lower()):
        return WHOLEARCHIVE_PREFIX + arg
    return arg


def main(argv: list[str]) -> int:
    """Run the translated link.exe command and return its exit code."""
    print("[MSVC-LINK] argv=" + repr(argv), file=sys.stderr, flush=True)
    args: list[str] = []
    out = ""
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "-o":
            if index + 1 >= len(argv):
                print("msvc-link.py: -o requires an argument",
                      file=sys.stderr)
                return 2
            out = argv[index + 1]
            index += 2
            continue
        args.append(with_wholearchive(arg))
        index += 1

    if not out:
        print("msvc-link.py: missing -o output", file=sys.stderr)
        return 2

    args.append("/OUT:" + out)
    print("[MSVC-LINK] out=" + repr(args), file=sys.stderr, flush=True)
    # make expects the literal target (e.g. "Vtop") to exist; appending .exe
    # to /OUT: would leave that target missing and trigger make's built-in
    # link rule.  The CMake run target still uses Vtop.exe, so also copy the
    # image under that name when the requested output has no .exe suffix.
    needs_copy = not out.lower().endswith(".exe")

    if os.environ.get("UVM_BRIDGE_DRYRUN") == "1":
        print("DRYRUN: link.exe " + " ".join(args))
        if needs_copy:
            print(f"DRYRUN: copyfile {out} -> {out}.exe")
        return 0

    result = subprocess.call([msvc_tool("link.exe")] + args, env=link_env())
    if result != 0:
        return result

    # link.exe may add an .exe suffix to /OUT: by itself.  make expects the
    # literal target name, so ensure both spellings exist after a successful
    # link, copying in whichever direction is needed.
    if not out.lower().endswith(".exe"):
        exe_path = out + ".exe"
        out_exists = os.path.isfile(out)
        exe_exists = os.path.isfile(exe_path)
        if out_exists and not exe_exists:
            shutil.copyfile(out, exe_path)
        elif exe_exists and not out_exists:
            shutil.copyfile(exe_path, out)
        elif not out_exists and not exe_exists:
            print("[MSVC-LINK] no output produced: " + out
                  + " or " + exe_path, file=sys.stderr, flush=True)
            return 1
    elif not os.path.isfile(out):
        print("[MSVC-LINK] no output produced: " + out,
              file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
