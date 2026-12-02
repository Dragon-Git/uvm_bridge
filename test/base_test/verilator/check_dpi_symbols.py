#!/usr/bin/env python3
"""静态 DPI 符号门禁。

用途
----
版本解耦构建把被测版本的 ``uvm_regex.cc``（adapter 内嵌）与
``uvm_svcmd_dpi.c``（独立 C-linkage TU，经 sim_runner 生成）纳入同一链接，
以及可选的 ``uvm_hdl_polling.c``；6 个 ``uvm_hdl_*`` 则由独立的标准
IEEE 1800 VPI 编译单元 ``uvm_hdl_vpi.c`` 提供。它**不再** include
``uvm_common.c``：``m_uvm_report_dpi`` / ``int_str_max`` 等 7 个符号由
已编入 ``_svuvm.so`` 的 UVM 1.1 compat 层提供。
历史上不同 UVM 代的 regex API 是**整代重写**：3.2 用
``uvm_re_comp/compexec/...``，1.2 用 ``uvm_dpi_regcomp/regexec/regfree``。
若某版本 SV 侧 ``import "DPI-C"`` 的符号没有被 adapter 的 include 集提供，
链接期才会暴露；本脚本在构建前用纯文本扫描提前发现这种缺口。

方法（纯标准库，不编译、不依赖 nm）
------------------------------------
* 需求集：``<dpi>/*.svh`` 中所有 ``import "DPI-C" ... function ... uvm_xxx(``
  的 ``uvm_*`` 名字。
* 提供集：实际纳入构建的被测 C/C++ 源里定义的 ``uvm_xxx(`` 名字
  （``uvm_regex.cc`` / ``uvm_svcmd_dpi.c`` / ``uvm_hdl_polling.c``，内嵌或
  独立 TU 纳入）+ VPI 编译单元 ``uvm_hdl_vpi.c`` 的 6 个导出。
* 正向门禁：6 个 ``uvm_hdl_*`` 必须在 VPI 源里有 ``uvm_xxx(...) {`` 定义。
* 反向门禁：纳入构建的源文件与 adapter 中若出现旧手写后端残留 token
  （``hdl_bridge_attach`` / ``hdl_find`` / ``uvm_hdl_map`` / ``__Vforce*`` /
  ``rootp`` / ``HdlEntry`` / ``VlVarTableEntry``），立即 exit 1。
* 缺失 = 需求 - 提供 - external；有缺失则退出码 1。

边界
----
本脚本只守 ``uvm_*`` 前缀的 SV DPI import。``m_uvm_report_dpi`` /
``int_str_max`` / ``push_data`` / ``walk_level`` 不在该前缀集合内，由
``_svuvm.so`` 内 compat 层的符号解析（AC5）与跨版本 report 回归（AC7）覆盖，
不由本门禁判定。

定位
----
10 版本实跑（``pytest -m verilator_run``）已是符号对齐的强证明；本脚本是
**静态防御 + CI 前置快速检查**，刻意不接入 CI 主路径，也不编译产物。运行::

    python check_dpi_symbols.py <dpi_dir>
    python check_dpi_symbols.py --selfcheck   # 对比已克隆的 3.2 与 1.2
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# 6 个 VPI 导出（uvm_hdl_vpi.c 独立 TU），不来自被测源。
_ADAPTER_HDL_EXPORTS = frozenset({
    "uvm_hdl_check_path",
    "uvm_hdl_deposit",
    "uvm_hdl_read",
    "uvm_hdl_force",
    "uvm_hdl_release",
    "uvm_hdl_release_and_read",
})

# 实际纳入构建的源文件：被测源在 <dpi_dir>，adapter/VPI 源在 base_test/。
# uvm_common.c 已移除：其符号由 _svuvm.so 内的 compat 层提供。
_ADAPTER_INCLUDED_SOURCES = (
    "uvm_regex.cc",
    "uvm_svcmd_dpi.c",
    "uvm_hdl_polling.c",  # 存在且 -DUVM_HDL_POLLING 时
    "uvm_hdl_vpi.c",      # 标准 VPI 独立 TU
)
_REPO_BASE_TEST_DIR = Path(__file__).resolve().parents[1]
_ADAPTER_SOURCE = "uvm_dpi_adapter.cc"

# 旧手写后端的残留 token：出现即判定为未清理干净的旧实现。
_FORBIDDEN_LEGACY = (
    "hdl_bridge_attach",
    "hdl_find",
    "uvm_hdl_map",
    "__VforceEn",
    "__VforceVal",
    "__VforceRd",
    "rootp",
    "HdlEntry",
    "VlVarTableEntry",
)

_RE_UVM_CALL = re.compile(r"\b(uvm_[A-Za-z0-9_]+)\s*\(")
# 更严格的函数定义：行内 ``uvm_xxx(参数)`` 后跟 ``{``（C/C++ 函数体）。
_RE_FUNC_DEF = re.compile(r"\b(uvm_[A-Za-z0-9_]+)\s*\([^;{}]*\)\s*(?:const\s*)?\{", re.DOTALL)


def _dpi_dir(tag: str) -> Path:
    """已克隆版本的 dpi 目录；不存在时返回空路径（--selfcheck 跳过）。"""
    return Path("/tmp/uvm-compat") / tag / "src" / "dpi"


def _resolve_source(dpi: Path, name: str) -> Path:
    """被测版本源从 dpi 目录取；adapter/VPI 源从 base_test/ 取。"""
    src = dpi / name
    return src if src.is_file() else (_REPO_BASE_TEST_DIR / name)


def extract_required(dpi: Path) -> set[str]:
    """从 ``*.svh`` 的 import \"DPI-C\" 声明提取 SV 侧需要的 uvm_* 符号。"""
    required: set[str] = set()
    for svh in sorted(dpi.glob("*.svh")):
        text = svh.read_text(encoding="utf-8", errors="replace")
        # import 声明可能跨行；逐条匹配 import ... function ... ; 再取 uvm_xxx(
        for imp in re.finditer(r'import\s+"DPI-C"[^;]*;', text, re.DOTALL):
            required.update(_RE_UVM_CALL.findall(imp.group(0)))
    return {s for s in required if s.startswith("uvm_")}


def extract_provided(dpi: Path) -> set[str]:
    """从 adapter 实际纳入的被测源 + VPI TU 的导出提取提供的 uvm_* 符号。"""
    provided: set[str] = set(_ADAPTER_HDL_EXPORTS)
    for name in _ADAPTER_INCLUDED_SOURCES:
        src = _resolve_source(dpi, name)
        if not src.is_file():
            continue
        text = src.read_text(encoding="utf-8", errors="replace")
        # 定义优先：函数体 ``uvm_xxx(...) {``；另外 C 源文件里的纯声明也可能
        # 是该版本真实导出（如 regex 用宏拼接），故并集宽松集。
        provided.update(_RE_FUNC_DEF.findall(text))
    return {s for s in provided if s.startswith("uvm_")}


def _vpi_export_defs(dpi: Path) -> set[str]:
    """在 VPI 编译单元中真实定义的 6 个导出（正向门禁）。"""
    src = _resolve_source(dpi, "uvm_hdl_vpi.c")
    if not src.is_file():
        return set()
    text = src.read_text(encoding="utf-8", errors="replace")
    return set(_RE_FUNC_DEF.findall(text)) & _ADAPTER_HDL_EXPORTS


def _legacy_hits(dpi: Path) -> list[str]:
    """扫描纳入构建的源文件与 adapter，返回旧后端残留 token 命中列表。"""
    hits: list[str] = []
    for name in (*_ADAPTER_INCLUDED_SOURCES, _ADAPTER_SOURCE):
        src = _resolve_source(dpi, name)
        if not src.is_file():
            continue
        text = src.read_text(encoding="utf-8", errors="replace")
        for token in _FORBIDDEN_LEGACY:
            if token in text:
                hits.append(f"{src.name}: {token}")
    return hits


def check(dpi: Path) -> int:
    """对比单个 dpi 目录，打印符号集、门禁结果；失败返回 1。"""
    if not dpi.is_dir():
        print(f"ERROR: dpi directory not found: {dpi}", file=sys.stderr)
        return 2
    required = extract_required(dpi)
    provided = extract_provided(dpi)
    # uvm_hdl_signal_size 由 svuvm 运行时提供（polling 相关），不在 adapter
    # include 的 UVM 源里；属已知外部提供，纳入允许集避免误报。
    external = {"uvm_hdl_signal_size"}
    missing = sorted(required - provided - external)
    missing_exports = sorted(_ADAPTER_HDL_EXPORTS - _vpi_export_defs(dpi))
    legacy = _legacy_hits(dpi)

    print(f"dpi: {dpi}")
    print(f"  required ({len(required)}): {', '.join(sorted(required))}")
    print(f"  provided ({len(provided)}): {', '.join(sorted(provided))}")
    print(f"  external-allowed ({len(external)}): {', '.join(sorted(external))}")
    if missing:
        print(f"  MISSING ({len(missing)}): {', '.join(missing)}", file=sys.stderr)
    if missing_exports:
        print(f"  MISSING VPI EXPORTS ({len(missing_exports)}): {', '.join(missing_exports)}",
              file=sys.stderr)
    if legacy:
        print(f"  FORBIDDEN LEGACY TOKENS ({len(legacy)}): {', '.join(legacy)}", file=sys.stderr)
    if missing or missing_exports or legacy:
        return 1
    print("  OK: all DPI imports provided; VPI exports present; no legacy backend residue")
    return 0


def selfcheck() -> int:
    """对 3.2 与 1.2 打印各自符号集，证明能区分两代 regex API。"""
    versions = ("uvm-2020-3.2", "uvm-1.2")
    sets: dict[str, set[str]] = {}
    rc = 0
    for tag in versions:
        dpi = _dpi_dir(tag)
        print(f"\n=== selfcheck {tag} ===")
        rc |= check(dpi)
        sets[tag] = extract_provided(dpi)

    # 两代 regex 符号应明显不同：3.2 有 uvm_re_comp，1.2 有 uvm_re_match。
    r32, r12 = sets.get(versions[0], set()), sets.get(versions[1], set())
    gen32 = {"uvm_re_comp", "uvm_re_compexec", "uvm_re_free"}
    gen12 = {"uvm_re_match"}
    ok_gen = bool(gen32 & r32) and bool(gen12 & r12) and not (gen32 & r12)
    print("\n=== generation-diff proof ===")
    print(f"  3.2 regex-generation symbols present: {sorted(gen32 & r32)}")
    print(f"  1.2 regex-generation symbols present: {sorted(gen12 & r12)}")
    print(f"  DISTINCT_GENERATIONS: {ok_gen}")
    if not ok_gen:
        print("  ERROR: script failed to distinguish the two regex API generations",
              file=sys.stderr)
        rc |= 1
    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dpi_dir", type=Path, nargs="?", help="UVM src/dpi directory")
    parser.add_argument("--selfcheck", action="store_true",
                        help="check 3.2 and 1.2, print their symbol sets and the diff")
    args = parser.parse_args(argv)

    if args.selfcheck:
        return selfcheck()
    if args.dpi_dir is None:
        parser.error("need DPI_DIR (or --selfcheck)")
    return check(args.dpi_dir)


if __name__ == "__main__":
    raise SystemExit(main())
