#!/usr/bin/env python3
"""Patch UVM's polling DPI source so MSVC can compile it.

MSVC does not support C99 variable-length arrays.  uvm_hdl_polling.c sizes
five diagnostic buffers with strlen() at runtime; those become fixed-size
buffers here, and the nearby sprintf() calls become snprintf() so a long
signal name cannot overflow the buffer.

This script is applied by the Windows CI job right after cloning
Dragon-Git/uvm-verilator, because that repository is not vendored here.
"""

from __future__ import annotations

import pathlib
import re
import sys

DEFAULT_PATH = pathlib.Path("uvm-verilator/src/dpi/uvm_hdl_polling.c")


def replace_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"expected exactly one {label}, found {count}")
    return text.replace(old, new, 1)


def main() -> int:
    path = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_PATH
    text = path.read_text(encoding="utf-8")

    text = replace_once(
        text,
        "char buffer[strlen(str) + 1];",
        'char buffer[256];\n      snprintf(buffer, sizeof(buffer), "%s", str);',
        "callback buffer declaration",
    )
    text = replace_once(
        text,
        "char buffer0[strlen(str1) + strlen(name) + 32];",
        "char buffer0[1024];",
        "buffer0 declaration",
    )
    text = replace_once(
        text,
        "char buffer1[strlen(str2) + strlen(name) + 32];",
        "char buffer1[1024];",
        "buffer1 declaration",
    )

    # Two identical declarations exist; replace both with fixed-size buffers.
    vla = "char buffer[strlen(str) + strlen(name)];"
    if text.count(vla) != 2:
        raise SystemExit(f"expected two message buffer declarations, found {text.count(vla)}")
    text = text.replace(vla, "char buffer[1024];")

    text = replace_once(
        text,
        "sprintf(buffer,str,name);",
        "snprintf(buffer, sizeof(buffer), str, name);",
        "create message sprintf",
    )
    text = replace_once(
        text,
        "sprintf(buffer0, str1, name, sv_key, objType);",
        "snprintf(buffer0, sizeof(buffer0), str1, name, sv_key, objType);",
        "buffer0 sprintf",
    )
    text = replace_once(
        text,
        "sprintf(buffer1, str2, name);",
        "snprintf(buffer1, sizeof(buffer1), str2, name);",
        "buffer1 sprintf",
    )

    # The size-query error path never filled its buffer; fill it now.
    pattern = re.compile(
        r"(      \} else \{\n)(\t      uvm_polling_report_error\(&buffer\[0\]\);)"
    )
    text, count = pattern.subn(
        r"\1\t      snprintf(buffer, sizeof(buffer), str, name);\n\2", text, count=1
    )
    if count != 1:
        raise SystemExit(f"expected one size-query error report, found {count}")

    if re.search(r"char\s+\w+\s*\[strlen", text):
        raise SystemExit("variable-length array remains in patched file")

    path.write_text(text, encoding="utf-8")
    print(f"patched {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
