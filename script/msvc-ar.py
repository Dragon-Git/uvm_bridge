#!/usr/bin/env python3
"""Translate the GNU ar subset emitted by Verilator's verilated.mk to lib.exe.

Usage: msvc-ar.py <mode> <archive> [objects...]

A native Windows Python wrapper is used instead of a bash shim because MSYS
bash rewrites MSVC-style arguments such as /nologo into Git paths, and its
`link.exe`/`lib.exe` lookups can resolve to coreutils instead of MSVC.  Python
passes an argument list directly to CreateProcess, with no MSYS conversion.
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


def main(argv: list[str]) -> int:
    """Run the translated lib.exe command and return its exit code."""
    print("[MSVC-AR] argv=" + repr(argv), file=sys.stderr, flush=True)
    if len(argv) < 2:
        print("usage: msvc-ar.py <mode> <archive> [objects...]",
              file=sys.stderr)
        return 2

    mode, archive = argv[0], argv[1]
    objects = argv[2:]

    if mode in ("-s", "-x"):
        # lib.exe builds the symbol index itself, and the hierarchical
        # archive split (-x) is not used by this build.
        if os.environ.get("UVM_BRIDGE_DRYRUN") == "1":
            print(f"DRYRUN: ar {mode} no-op")
        return 0

    if mode not in ("-rc", "-rcs"):
        print(f"msvc-ar.py: unsupported ar mode: {mode}", file=sys.stderr)
        return 2

    args = ["/nologo", "/OUT:" + archive]
    if os.path.exists(archive):
        # xargs may split the object list into several calls.  Feeding the
        # existing library back as an input makes lib.exe rewrite it with the
        # union of the old and new members (GNU ar -r append semantics).
        args.append(archive)
    args.extend(objects)

    if os.environ.get("UVM_BRIDGE_DRYRUN") == "1":
        print("DRYRUN: lib.exe " + " ".join(args))
        return 0

    return subprocess.call([msvc_tool("lib.exe")] + args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
