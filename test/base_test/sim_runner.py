"""Simulator build/run logic for test/base_test, without a Makefile.

conftest.py (the pytest driver) and test/uvm_compat/test_compat.py both call
:func:`run` and :func:`lint` here, so the verilator and xezim command lines live
in exactly one place. test/cocotb_test/conftest.py calls :func:`cocotb_run`,
which shares the svuvm/UVM build flags (including the critical +incdir for the
generated export header) with :func:`verilator_run`. Environment variables keep
their old Makefile names:

  NPROC         parallel verilator compile jobs (default: min of the CPUs this
                process may run on and the cgroup CPU quota, see _nproc)
  RUN_OPTS      extra plusargs appended to the base_test run flags
  MAX_TIME      xezim --max-time (simulation time, default 10ms)
  SIM_TIMEOUT   wall-clock cap for one simulator run (default 300s)
  SIM_BUILD_TIMEOUT wall-clock cap for one compile (default SIM_TIMEOUT * 2)
  XEZIM_PREFIX  xezim install prefix; otherwise derived from `xezim` on PATH
  XEZIM_UVM_SRC path to uvm_pkg.sv, used to derive the xezim UVM home

Pass criteria are unchanged: exit 0 AND the completion marker that base_test.py
prints only when every check passed. Grep for the marker, not the UVM_ERROR
count: base_test.py intentionally raises UVM_ERROR/UVM_FATAL, and xezim stops
silently at --max-time. A ``[VPI]`` diagnostic also fails the run.

Also usable as a CLI, which replaces the old make targets:

    python test/base_test/sim_runner.py run  --sim verilator
    python test/base_test/sim_runner.py run  --sim xezim --uvm-home /tmp/uvm-1.2
    python test/base_test/sim_runner.py lint --uvm-home uvm-verilator/src
"""

from __future__ import annotations

import glob
import hashlib
import math
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ral_common.spec import SimConfig

ROOT = Path(__file__).resolve().parents[2]
TEST_DIR = Path(__file__).resolve().parent
TOP_SV = TEST_DIR / "top.sv"
COCOTB_TEST_DIR = ROOT / "test" / "cocotb_test"
COCOTB_TOP_SV = COCOTB_TEST_DIR / "top.sv"
DEFAULT_BUILD_DIR = TEST_DIR / "build"
DEFAULT_COCOTB_BUILD_DIR = COCOTB_TEST_DIR / "build"
DEFAULT_UVM_HOME = ROOT / "uvm-verilator" / "src"

# Written by base_test.py on its last line; xezim also stops silently at
# --max-time, so a zero exit alone does not mean the test ran to the end.
FINISHED = "所有新增API测试完成"

# Shared by the base_test (--binary) and cocotb (-cc --exe --build) builds so
# the two drivers cannot drift apart on warning suppression.
VERILATOR_WARNINGS = [
    "-Wno-lint", "-Wno-style", "-Wno-SYMRSVDWORD", "-Wno-WIDTHTRUNC",
    "-Wno-WIDTHEXPAND", "-Wno-IGNOREDRETURN", "-Wno-CONSTRAINTIGN",
    "-Wno-ZERODLY", "-Wno-CASTCONST",
]
VERILATOR_FLAGS = ["--vpi", "--binary", "-top", "top", "-Wno-fatal", *VERILATOR_WARNINGS]
LINT_FLAGS = [
    "-Wno-fatal", "-Wno-lint", "-Wno-style", "-Wno-SYMRSVDWORD",
    "-Wno-WIDTHTRUNC", "-Wno-WIDTHEXPAND", "-Wno-IGNOREDRETURN",
    "-Wno-CONSTRAINTIGN", "-Wno-ZERODLY", "-Wno-CASTCONST",
    "-DUVM_NO_MALLOC", "-DVERILATOR",
]
# opt-in 后门后端专用；默认 _verilator_build 完全不引用这些 flag。
# 真实设计的信号自带 public_flat+forceable 注解，无需全局 --public-flat-rw
# （会与 verilator 自生成的 clone 等方法冲突导致编译失败）。
VERILATOR_HDL_FLAGS = ["--vpi", "--timing", "-Wno-fatal", "-Wno-WIDTHEXPAND"]


class SimError(RuntimeError):
    """A prerequisite is missing; callers surface this as a failure."""


class SimTimeoutError(SimError):
    """A simulator/compiler run was killed after its wall-clock cap.

    Subclasses :class:`SimError` so every existing ``except SimError`` caller
    stays valid, while fixtures that skip *missing prerequisites* can treat a
    hang as a hard failure instead of a silent skip.
    """


DEFAULT_SIM_TIMEOUT = 300.0


def _env_timeout(name: str, default: float) -> float:
    """Read a positive timeout in seconds from ``name``, else return ``default``.

    A malformed or non-finite value is diagnosed on stderr and ignored: a typo
    in the environment must neither hang forever nor kill every run instantly.
    """
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        print(f"WARNING: {name}={raw!r} is not a number; using {default:g}s", file=sys.stderr)
        return default
    if not math.isfinite(value) or value <= 0:
        print(f"WARNING: {name}={raw!r} is not a positive finite number; using {default:g}s", file=sys.stderr)
        return default
    return value


def _sim_timeout() -> float:
    """Wall-clock seconds granted to one simulator run (``SIM_TIMEOUT``)."""
    return _env_timeout("SIM_TIMEOUT", DEFAULT_SIM_TIMEOUT)


def _build_timeout() -> float:
    """Wall-clock seconds granted to one compile (``SIM_BUILD_TIMEOUT``).

    Compilation is routinely slower than the run itself, so the default is
    twice the simulator cap and stays independent of simulation-time caps.
    """
    return _env_timeout("SIM_BUILD_TIMEOUT", _sim_timeout() * 2)


def _as_text(value) -> str:
    """Render captured subprocess output whether it is bytes, str or None."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _exec(cmd, *, env=None, cwd=None, timeout: float | None = None):
    """Run ``cmd`` without a shell; ``timeout`` caps wall-clock seconds.

    ``timeout=None`` keeps the original unbounded behaviour verbatim. On a
    timeout :func:`subprocess.run` has already killed and reaped the child;
    whatever it managed to print is attached to :class:`SimTimeoutError`.
    """
    try:
        return subprocess.run(
            [str(part) for part in cmd],
            cwd=str(cwd) if cwd else None,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise SimError(f"command not found: {cmd[0]} ({exc})") from exc
    except subprocess.TimeoutExpired as exc:
        command = " ".join(str(part) for part in cmd)
        stdout = _as_text(exc.stdout).strip()
        stderr = _as_text(exc.stderr).strip()
        message = f"command timed out after {timeout} seconds (killed): {command}"
        if stdout:
            message += f"\n--- partial stdout ---\n{stdout}"
        if stderr:
            message += f"\n--- partial stderr ---\n{stderr}"
        if not stdout and not stderr:
            message += "\n(no output captured before timeout)"
        raise SimTimeoutError(message) from exc


def _output(proc):
    return proc.stdout + proc.stderr


def _run_flags(config=None):
    """Build simulator plusargs; ``config=None`` is the untouched base path."""
    extra = os.environ.get("RUN_OPTS", "").split()
    if config is None:
        return ["+UVM_TESTNAME=base_test", "+UVM_NO_RELNOTES", "+UVM_OBJECTION_TRACE", *extra]
    flags = [f"+UVM_TESTNAME={config.uvm_testname}", "+UVM_NO_RELNOTES"]
    if config.py_dir:
        flags.append(f"+PY_DIR={config.py_dir}")
    flags.extend(config.run_flags)
    flags.extend(extra)
    return flags


def _cases_only(config):
    """True when the RAL verdict rule applies (no ``[VPI]`` diagnostics)."""
    if config is None:
        return False
    verdict = getattr(config, "verdict", None)
    return str(getattr(verdict, "value", verdict)) == "cases"


def _validate_config(config):
    """Fail loudly on a missing source, incdir or Python entry directory."""
    missing: list[str] = []
    if not config.top_sv.is_file():
        missing.append(f"top.sv {config.top_sv}")
    for path in config.sv_sources:
        if not Path(path).is_file():
            missing.append(f"SV source {path}")
    for path in config.incdirs:
        if not Path(path).is_dir():
            missing.append(f"incdir {path}")
    if config.py_dir and not Path(config.py_dir).is_dir():
        missing.append(f"PY_DIR {config.py_dir}")
    if missing:
        raise SimError("missing RAL simulation inputs: " + ", ".join(missing))


def _cgroup_cpu_limit() -> int | None:
    """CPU cap imposed by the container's cgroup, or ``None`` when unbounded.

    ``os.cpu_count()`` reports the *host* CPU count, which inside a container
    can be many times the CPU quota actually granted. Compiling with that many
    jobs oversubscribes the quota and makes verilator/g++ thrash, so the limit
    is read here and the caller takes the minimum.

    Supports cgroup v2 (``/sys/fs/cgroup/cpu.max``: ``"<quota> <period>"``,
    quota ``max`` meaning unlimited) with a cgroup v1 fallback
    (``cpu.cfs_quota_us`` / ``cpu.cfs_period_us``, quota ``-1`` meaning
    unlimited). Missing, unreadable or malformed files yield ``None``: the
    absence of a cgroup constraint must never be an error.
    """

    def _read(path: str) -> str | None:
        """Return the file's stripped contents, or ``None`` if unreadable."""
        try:
            return Path(path).read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return None

    def _from_pair(quota_text: str | None, period_text: str | None) -> int | None:
        """Turn a raw ``(quota, period)`` pair into whole CPUs, else ``None``."""
        if quota_text is None or period_text is None:
            return None
        # "max" (v2) and negative values (v1) both mean "no quota".
        try:
            quota = int(quota_text)
            period = int(period_text)
        except ValueError:
            return None
        if quota <= 0 or period <= 0:
            return None
        # Round down: a partial CPU cannot run a whole compile job.
        return max(1, quota // period)

    # cgroup v2: a single file, "<quota> <period>".
    v2 = _read("/sys/fs/cgroup/cpu.max")
    if v2:
        fields = v2.split()
        if len(fields) == 2:
            limit = _from_pair(fields[0], fields[1])
            if limit is not None:
                return limit

    # cgroup v1 fallback: quota and period live in two separate files.
    return _from_pair(
        _read("/sys/fs/cgroup/cpu/cpu.cfs_quota_us"),
        _read("/sys/fs/cgroup/cpu/cpu.cfs_period_us"),
    )


def _nproc() -> int:
    """Parallel compile jobs: ``NPROC`` wins, else host CPUs capped by cgroup.

    An explicit ``NPROC`` is honoured verbatim, so a developer can still force
    any job count. Otherwise the usable CPU count is the number of CPUs this
    process may run on (affinity mask, else ``os.cpu_count()``) reduced by the
    container's cgroup quota. The result is never below 1.
    """
    raw = os.environ.get("NPROC")
    if raw:
        return int(raw)
    try:
        visible = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        # No affinity support (e.g. macOS) or the call failed; fall back.
        visible = os.cpu_count() or 10
    limit = _cgroup_cpu_limit()
    if limit is not None:
        visible = min(visible, limit)
    return max(1, visible)


def _ld_undef_symbol(c_symbol: str) -> str:
    """Mach-O C symbols carry a leading '_'; ld64 -u takes the literal name."""
    return f"_{c_symbol}" if platform.system() == "Darwin" else c_symbol


def _svuvm_dir(python):
    proc = _exec([python, "-c", "import svuvm, os; print(os.path.dirname(svuvm.__file__))"])
    path = proc.stdout.strip()
    if proc.returncode != 0 or not path:
        raise SimError(f"svuvm is not importable with {python}")
    return Path(path)


def _svuvm_config(python):
    """Split ``python -m svuvm.config`` into [sv, so, -LDFLAGS, ldflags]."""
    proc = _exec([python, "-m", "svuvm.config"])
    if proc.returncode != 0:
        raise SimError(f"python -m svuvm.config failed:\n{_output(proc)}")
    parts = shlex.split(proc.stdout.strip())
    if len(parts) != 4:
        raise SimError(f"unexpected svuvm.config output: {proc.stdout!r}")
    return parts


def _libpython(python):
    code = (
        "import sysconfig, os, glob; "
        "d=sysconfig.get_config_var('LIBDIR'); "
        "v=sysconfig.get_config_var('LDVERSION') or ''; "
        "c=[f for p in ('.dylib', '.so') for f in glob.glob(os.path.join(d, 'libpython' + v + p + '*'))]; "
        "print(c[0] if c else '')"
    )
    path = _exec([python, "-c", code]).stdout.strip()
    if not path:
        raise SimError("libpython not found (needed to preload Py* symbols for xezim)")
    return path


def _verdict(rc, out, sim, config=None):
    """Apply the completion-marker and [VPI] checks, mirroring the Makefile.

    With a RAL ``config`` the marker is suite-supplied and ``[VPI]`` diagnostics
    are irrelevant (RAL produces none); the JSON cases are the verdict there.
    """
    if rc != 0:
        return rc, out + f"\n{sim} exited with {rc}\n"
    marker = FINISHED if config is None else config.completion_marker
    if marker not in out:
        if sim == "xezim":
            message = "ERROR: Python test did not run to completion (max-time cap?)"
        else:
            message = "ERROR: Python test did not pass all checks"
        return 1, out + f"\n{message}\n"
    if _cases_only(config):
        return 0, out
    diagnostics = [line for line in out.splitlines() if line.startswith("[VPI]")]
    if diagnostics:
        body = "\n".join(diagnostics)
        return 1, out + f"\nERROR: simulator emitted [VPI] diagnostics:\n{body}\n"
    return 0, out


def _record_attribute_shim(uvm_home):
    """Return the ``uvm_record_attribute`` pre-include shim when needed.

    UVM 1.1b/1.1c expand ``uvm_record_field`` from
    ``tlm2/uvm_tlm2_generic_payload.svh`` into ``uvm_record_attribute``, but
    define that macro only under QUESTA/VCS/INCA.  Verilator defines none of
    them, so elaboration stops with "Define or directive not defined".

    From 1.1d on the macro is wrapped in ``ifndef uvm_record_attribute`` and
    gets an ``else`` branch of its own (1.2 records through
    ``uvm_recorder::record_generic``), so those releases are detected and
    skipped -- overlaying an empty macro there would silently disable
    transaction recording.
    """
    uvm_home = Path(uvm_home)
    try:
        tlm2 = (uvm_home / "tlm2" / "uvm_tlm2_generic_payload.svh").read_text(
            encoding="utf-8", errors="ignore"
        )
        defs = (uvm_home / "macros" / "uvm_object_defines.svh").read_text(
            encoding="utf-8", errors="ignore"
        )
    except OSError:
        return None
    if "`uvm_record_field" not in tlm2 and "`uvm_record_attribute" not in tlm2:
        return None
    if "`uvm_record_attribute" not in defs:
        return None
    # 1.1d/1.2 already self-heal with a default branch.
    if "`ifndef uvm_record_attribute" in defs:
        return None
    shim = ROOT / "inc" / "uvm_record_attribute_compat.svh"
    return shim if shim.is_file() else None


def _verilator_build(python, build_dir, uvm_home, config=None):
    sv_file, so_file, _flag, ldflags = _svuvm_config(python)
    # _svuvm.so now carries the compatible DPI definitions, so its references to
    # SV exports no longer pull Vtop__Dpi.o out of Vtop__ALL.a by themselves.
    # Force one export in; that object brings the rest of the export table.
    ldflags = f"{ldflags} -Wl,-u,{_ld_undef_symbol('svuvm_report_dpi')}"
    jobs = _nproc()
    pre = ["-LDFLAGS", "-Wl,--no-as-needed"] if platform.system() == "Linux" else []
    post = ["-LDFLAGS", "-Wl,--as-needed"] if platform.system() == "Linux" else []
    cflags = f"-I{uvm_home / 'dpi'} -I{ROOT / 'inc'} -DVERILATOR -DUVM_NO_MALLOC"
    regex_flag, regex_srcs = _regex_cpp_parts(uvm_home / "dpi")
    cflags += regex_flag
    includes = [f"+incdir+{uvm_home}", f"+incdir+{Path(sv_file).parent}"]
    # The stock dpi/uvm_dpi.cc is NOT compiled: uvm_dpi_adapter.cc + uvm_hdl_vpi.c
    # replace it (uvm_hdl_* via standard VPI, regex via uvm_regex.cc), and UVM
    # 1.2's uvm_hdl.c is a vendor-backend switch that #error's without
    # VCS/QUESTA/INCA.
    shim = _record_attribute_shim(uvm_home)
    core_sources = [*([shim] if shim else []), uvm_home / "uvm_pkg.sv"]
    dpi_sources = [TEST_DIR / "uvm_hdl_vpi.c", TEST_DIR / "uvm_dpi_adapter.cc", *regex_srcs]
    if config is None:
        cmd = [
            "verilator", "-j", str(jobs), *VERILATOR_FLAGS,
            "-Mdir", build_dir, "--output-groups", str(jobs),
            *includes,
            *core_sources,
            *pre, sv_file, so_file, "-LDFLAGS", ldflags,
            *dpi_sources, TOP_SV, "-CFLAGS", cflags, *post,
        ]
        cwd = TEST_DIR
    else:
        # RAL: every extra package/RTL file is passed explicitly, in order,
        # and each suite incdir is visible to `import` and `include`.
        includes.extend(f"+incdir+{Path(path)}" for path in config.incdirs)
        # Extra warnings are suite-scoped: base_test keeps its exact old list.
        warnings = [*VERILATOR_FLAGS, *config.verilator_warnings]
        cmd = [
            "verilator", "-j", str(jobs), *warnings,
            "-Mdir", build_dir, "--output-groups", str(jobs),
            *includes,
            *core_sources,
            *pre, sv_file, so_file, "-LDFLAGS", ldflags,
            *config.sv_sources, *dpi_sources, config.top_sv,
            "-CFLAGS", cflags, *post,
        ]
        cwd = config.test_dir
    proc = _exec(cmd, cwd=cwd, timeout=_build_timeout())
    return proc.returncode, _output(proc)


def _pythonpath(config, env):
    """Return the PYTHONPATH for a RAL config, preserving the existing tail."""
    parts = [str(Path(config.test_dir))]
    parts.extend(str(Path(path)) for path in config.pythonpath_roots)
    if config.py_dir:
        parts.append(str(config.py_dir))
    existing = env.get("PYTHONPATH")
    if existing:
        parts.append(existing)
    return os.pathsep.join(parts)


def verilator_run(python, build_dir, uvm_home, extra_env, config=None):
    build_dir.mkdir(parents=True, exist_ok=True)
    rc, out = _verilator_build(python, build_dir, uvm_home, config)
    if rc != 0:
        return rc, out

    env = os.environ.copy()
    if extra_env:
        env.update({key: str(value) for key, value in extra_env.items()})
    if config is None:
        env["PYTHONPATH"] = str(TEST_DIR)
        cwd = TEST_DIR
    else:
        env["PYTHONPATH"] = _pythonpath(config, env)
        cwd = config.test_dir
    # Searched by the macOS loader; harmless on Linux.
    env["DYLD_LIBRARY_PATH"] = str(Path(sysconfig.get_paths()["purelib"]) / "svuvm")

    proc = _exec([build_dir / "Vtop", *_run_flags(config)], cwd=cwd, env=env, timeout=_sim_timeout())
    log = _output(proc)
    (build_dir / "verilator.log").write_text(log, encoding="utf-8")
    return _verdict(proc.returncode, log, "verilator", config)


def _verilator_hdl_sources(
    svcmd_tu: Path | None = None,
) -> list[Path]:
    """源文件集：真实 base_test + 两腿共用 adapter + 标准 VPI 后端 TU。

    ``uvm_hdl_vpi.c`` 独立成 TU，导出 6 个 C 链接的 ``uvm_hdl_*``；adapter
    不 include 任何 uvm_hdl 实现，避免重复定义。官方 ``uvm_dpi.cc`` 被
    adapter 取代——它 include 的 ``uvm_hdl.c`` 对缺少厂商后端的版本直接
    ``#error``。

    ``svcmd_tu`` 默认为 ``None``：12 个 DPI 符号由 ``_svuvm.so`` 提供。仅当
    ``SVUVM_INJECT_SVCMD_DPI=1`` 时才注入被测版本的源码，且必须独立成 TU——
    1.1d 的无参 ``uvm_dpi_get_next_arg_c`` 与 ``inc/uvm_dpi.h`` 的带参声明同处
    一个 TU 会编译期冲突。
    """
    sources = [
        TEST_DIR / "uvm_hdl_vpi.c",
        TEST_DIR / "uvm_dpi_adapter.cc",
    ]
    if svcmd_tu is not None:
        sources.append(Path(svcmd_tu))
    return sources


def _verilator_hdl_build(python, build_dir, uvm_home):
    """一步构建（generate + 编译链接）：``--binary``，与默认路径一致。

    真实 base_test（``top.sv`` + 被测版本 ``uvm_pkg.sv`` + svuvm
    python_bridge）。6 个 ``uvm_hdl_*`` 来自独立 VPI TU，全部源在 generate
    阶段传入。
    """
    build_dir = Path(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    uvm_home = Path(uvm_home)

    for required in (
        TOP_SV,
        uvm_home / "uvm_pkg.sv",
        TEST_DIR / "uvm_hdl_vpi.c",
        TEST_DIR / "uvm_dpi_adapter.cc",
    ):
        if not Path(required).is_file():
            raise SimError(f"verilator HDL backend source not found: {required}")

    # 被测版本的 dpi/uvm_svcmd_dpi.c 默认不编译：12 个 svcmd/regex DPI 符号
    # 由 _svuvm.so 的 weak 定义提供。SVUVM_INJECT_SVCMD_DPI=1 时恢复为独立
    # TU，用于与上游对照 bisect。
    svcmd_tu = _svcmd_tu(build_dir, uvm_home / "dpi" / "uvm_svcmd_dpi.c")

    # svuvm 的 python bridge（sv 文件 + .so + ldflags），与默认 build 同源。
    sv_file, so_file, _flag, ldflags = _svuvm_config(python)
    # compat 编入 .so 后其 svuvm_report_dpi 强引用不再随独立 .o 进链接，
    # 用 -u 强制从 Vtop__ALL.a 拉入 Vtop__Dpi.o，保住 SV export 的 report 链。
    hdl_ldflags = f"{ldflags} -Wl,-u,{_ld_undef_symbol('svuvm_report_dpi')}"
    pre = ["-LDFLAGS", "-Wl,--no-as-needed"] if platform.system() == "Linux" else []
    post = ["-LDFLAGS", "-Wl,--as-needed"] if platform.system() == "Linux" else []

    jobs = _nproc()
    # incdir 顺序：被测版本 src/dpi 必须在仓库 inc 之前（§6.2.5），
    # 这样 uvm_common.c/uvm_regex.cc 等由被测版本提供，避免整代重写。
    cflags = (
        f"-I{uvm_home / 'dpi'} -I{ROOT / 'inc'} -I{TEST_DIR} "
        "-DVERILATOR -DUVM_NO_MALLOC -DUVM_VERILATOR -Wno-format-security"
    )
    # polling 文件在 2017-1.0 缺失、2020-3.2 存在；按被测 dpi 目录探测。
    if (uvm_home / "dpi" / "uvm_hdl_polling.c").is_file():
        cflags += " -DUVM_HDL_POLLING"
    regex_flag, regex_srcs = _regex_cpp_parts(uvm_home / "dpi")
    cflags += regex_flag
    includes = [f"+incdir+{uvm_home}", f"+incdir+{Path(sv_file).parent}"]
    shim = _record_attribute_shim(uvm_home)

    # source 列表对齐默认 build：svuvm / UVM pkg / TOP_SV / ldflags；
    # 官方 uvm_dpi.cc 由 adapter 取代（见 _verilator_hdl_sources）。
    gen_cmd = [
        "verilator", "-j", str(jobs), "--binary",
        *VERILATOR_WARNINGS, *VERILATOR_HDL_FLAGS,
        "-top", "top", "-Mdir", build_dir, "--output-groups", str(jobs),
        *includes,
        *([shim] if shim else []),
        uvm_home / "uvm_pkg.sv",
        *pre, sv_file, so_file, "-LDFLAGS", hdl_ldflags, TOP_SV,
        *_verilator_hdl_sources(svcmd_tu=svcmd_tu),
        *regex_srcs,
        "-CFLAGS", cflags, *post,
    ]
    proc = _exec(gen_cmd, cwd=TEST_DIR, timeout=_build_timeout())
    return proc.returncode, _output(proc)


def verilator_hdl_run(python, build_dir, uvm_home, extra_env, config=None):
    """opt-in 的 verilator 后门路径，构建并运行被测版本的 base_test。"""
    if config is not None:
        raise SimError("verilator_hdl_run does not support RAL config yet")
    build_dir = Path(build_dir)
    rc, out = _verilator_hdl_build(python, build_dir, uvm_home)
    if rc != 0:
        return rc, out

    env = os.environ.copy()
    if extra_env:
        env.update({key: str(value) for key, value in extra_env.items()})
    env["PYTHONPATH"] = str(TEST_DIR)
    # Searched by the macOS loader; harmless on Linux.
    env["DYLD_LIBRARY_PATH"] = str(Path(sysconfig.get_paths()["purelib"]) / "svuvm")

    proc = _exec(
        [build_dir / "Vtop", *_run_flags()], cwd=TEST_DIR, env=env, timeout=_sim_timeout()
    )
    log = _output(proc)
    (build_dir / "verilator.log").write_text(log, encoding="utf-8")
    return _verdict(proc.returncode, log, "verilator")


def _cocotb_config(python, option, required=True):
    """Return one ``python -m cocotb_tools.config`` value."""
    proc = _exec([python, "-m", "cocotb_tools.config", option])
    value = proc.stdout.strip()
    if proc.returncode != 0 or (required and not value):
        raise SimError(
            f"cocotb_tools.config {option} failed with {python}:\n{_output(proc)}"
        )
    return value


def _cocotb_build(python, build_dir, uvm_home, cocotb_lib_dir, verilator_cpp):
    """Compile the cocotb top with the version-decoupled DPI source set.

    UVM 1.1 has no report DPI: its ``uvm_dpi.cc`` neither references
    ``m__uvm_report_dpi`` (the only object that pulled ``Vtop__Dpi.o`` out of
    ``Vtop__ALL.a`` on newer versions) nor carries the with-arg svcmd getter.
    Linking that file directly therefore leaves every SV export undefined and
    lets the version-specific getter shape decide the ABI of the DPI call.
    Use the same adapter + independent VPI TU as the passing base_test HDL
    backend for every UVM version, force the SV export object into the link with
    ``-u``, and let ``_svuvm.so`` supply the svcmd/regex DPI symbols; symbol
    arbitration then always picks the tested version's own getter when it
    defines one (strong beats the library's weak copy).
    """
    sv_file, so_file, _flag, ldflags = _svuvm_config(python)
    jobs = _nproc()
    pre = ["-LDFLAGS", "-Wl,--no-as-needed"] if platform.system() == "Linux" else []
    post = ["-LDFLAGS", "-Wl,--as-needed"] if platform.system() == "Linux" else []
    uvm_home = Path(uvm_home)
    build_dir = Path(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    # Twelve svcmd/regex DPI symbols live in _svuvm.so (weak), so the tested
    # version's own uvm_svcmd_dpi.c is not compiled in. SVUVM_INJECT_SVCMD_DPI=1
    # restores it as an independent C-linkage TU rather than an adapter include:
    # UVM 1.1's no-arg getter would clash with inc/uvm_dpi.h's with-arg
    # declaration inside the adapter's TU.
    svcmd_tu = _svcmd_tu(build_dir, uvm_home / "dpi" / "uvm_svcmd_dpi.c")

    cflags = (
        f"-I{uvm_home / 'dpi'} -I{ROOT / 'inc'} -I{TEST_DIR} "
        "-DVERILATOR -DUVM_NO_MALLOC -DUVM_VERILATOR -Wno-format-security"
    )
    if (uvm_home / "dpi" / "uvm_hdl_polling.c").is_file():
        cflags += " -DUVM_HDL_POLLING"
    regex_flag, regex_srcs = _regex_cpp_parts(uvm_home / "dpi")
    cflags += regex_flag
    shim = _record_attribute_shim(uvm_home)
    # Keep every cocotb VPI library in the link: the simulator binary resolves
    # these symbols through GPI_USERS at run time instead of via a direct call.
    # -u forces Vtop__Dpi.o out of Vtop__ALL.a even on UVM 1.1, where no C
    # source references an SV export and compat lives only inside _svuvm.so.
    cocotb_ldflags = (
        f"{ldflags} -L{cocotb_lib_dir} -Wl,-rpath,{cocotb_lib_dir} "
        f"-lcocotbvpi_verilator -Wl,-u,{_ld_undef_symbol('svuvm_report_dpi')}"
    )
    cmd = [
        "verilator", "-j", str(jobs), "--vpi", "-cc", "--exe", "--build", "--timing",
        "-top", "top", "-Mdir", build_dir, "--output-groups", str(jobs),
        # UVM 1.x emits %Warning-NONSTD for $psprintf; keep the cocotb leg
        # compatible with every version in the matrix, like the HDL backend.
        *VERILATOR_WARNINGS, "-Wno-fatal",
        # +incdir for the UVM package AND for the installed svuvm package:
        # python_bridge_pkg.sv includes python_bridge_pkg_export.svh from its
        # own directory. Omitting the second one was the cause of CI failure
        # 45630027133; keep it here as well as in _verilator_build/lint.
        f"+incdir+{uvm_home}", f"+incdir+{Path(sv_file).parent}",
        *([shim] if shim else []),
        uvm_home / "uvm_pkg.sv",
        *pre, sv_file, so_file,
        "-LDFLAGS", cocotb_ldflags,
        COCOTB_TOP_SV, "-CFLAGS", cflags, *post,
        TEST_DIR / "uvm_hdl_vpi.c",
        TEST_DIR / "uvm_dpi_adapter.cc",
        *regex_srcs,
        *_svcmd_link_sources(svcmd_tu),
        verilator_cpp,
    ]
    # ccache keys a compilation by the command line, but clang's PCH stores
    # the *absolute* path of the -Mdir header it was generated from. The
    # pre-pytest cocotb Makefile ran from the repository root with
    # "-Mdir build", so .ccache-vlt still holds a Vtop__pch.h.fast.gch that
    # names <repo>/build/Vtop__pch.h. Serving that entry to this build, which
    # uses -Mdir <repo>/test/cocotb_test/build, makes clang abort with
    # "malformed or corrupted precompiled file ... could not find file
    # '<repo>/build/Vtop__pch.h'". Give cocotb its own ccache namespace keyed
    # by the build directory: entries produced for another -Mdir can never be
    # served here, while repeated runs in the same directory still hit cache.
    # base_test and the wheel build keep their existing warmed caches.
    env = os.environ.copy()
    ccache_root = env.get("CCACHE_DIR")
    if ccache_root:
        mdir_key = hashlib.sha256(str(Path(build_dir).resolve()).encode("utf-8")).hexdigest()[:12]
        env["CCACHE_DIR"] = str(Path(ccache_root) / f"cocotb-{mdir_key}")
    proc = _exec(cmd, cwd=COCOTB_TEST_DIR, env=env, timeout=_build_timeout())
    return proc.returncode, _output(proc)


def cocotb_run(python, build_dir, uvm_home, extra_env):
    """Build and run ``test/cocotb_test``; return ``(returncode, log)``.

    Unlike :func:`verilator_run` this deliberately does not apply
    :func:`_verdict`: cocotb can report a failed test while Vtop still exits
    zero. The caller must consult the ``SVUVM_RESULT_JSON`` payload for the
    per-case verdict and only treat a nonzero returncode as a hard failure.
    """
    if not COCOTB_TOP_SV.is_file():
        raise SimError(f"{COCOTB_TOP_SV} not found")
    build_dir = Path(build_dir)

    share = _cocotb_config(python, "--share")
    lib_dir = _cocotb_config(python, "--lib-dir")
    libpython = _cocotb_config(python, "--libpython")
    python_bin = _cocotb_config(python, "--python-bin")
    pygpi_entry = _cocotb_config(python, "--pygpi-entry-point", required=False)
    verilator_cpp = Path(share) / "lib" / "verilator" / "verilator.cpp"
    if not verilator_cpp.is_file():
        raise SimError(f"cocotb verilator shim not found at {verilator_cpp}")

    build_dir.mkdir(parents=True, exist_ok=True)
    rc, out = _cocotb_build(python, build_dir, uvm_home, lib_dir, verilator_cpp)
    if rc != 0:
        return rc, out

    env = os.environ.copy()
    if extra_env:
        env.update({key: str(value) for key, value in extra_env.items()})
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(COCOTB_TEST_DIR) + (os.pathsep + existing if existing else "")
    env["DYLD_LIBRARY_PATH"] = str(Path(sysconfig.get_paths()["purelib"]) / "svuvm")
    # cocotb 2.1 splits the simulator-side loader (GPI_USERS) from the
    # Python-side entry point (PYGPI_USERS). GPI_USERS contains a semicolon,
    # so it must be passed through the env dict, never through a shell line.
    env["GPI_USERS"] = f"{libpython};{pygpi_entry}" if pygpi_entry else libpython
    env["PYGPI_USERS"] = "cocotb._init:init_package_from_simulation"
    env["PYGPI_PYTHON_BIN"] = python_bin
    env["COCOTB_TEST_MODULES"] = "base_test"
    env["COCOTB_RESULTS_FILE"] = str(build_dir / "results.xml")

    proc = _exec([build_dir / "Vtop", *_run_flags()], cwd=COCOTB_TEST_DIR, env=env, timeout=_sim_timeout())
    log = _output(proc)
    (build_dir / "cocotb.log").write_text(log, encoding="utf-8")
    return proc.returncode, log


def _cocotb_vpi_lib(python):
    """Resolve cocotb's plain IEEE 1800 VPI library (``vcs`` flavour by default).

    This mirrors the vendored runner's ``_vpi_lib`` property, including its
    2.0/2.1 fallback, but keeps the resolution in a subprocess so importing
    this module never imports cocotb into the pytest process.
    """
    flavour = os.environ.get("XEZIM_COCOTB_VPI_FLAVOUR", "vcs")
    code = (
        "import cocotb_tools.config as c; "
        "p = getattr(c, 'lib_name_path', None); "
        f"print(p('vpi', {flavour!r}) if p else c.libs_dir + '/' + c.lib_name('vpi', {flavour!r}))"
    )
    proc = _exec([python, "-c", code])
    path = proc.stdout.strip()
    if proc.returncode != 0 or not path or not Path(path).is_file():
        raise SimError(f"cocotb VPI lib ({flavour} flavour) not found: {path or _output(proc)}")
    return path


def _svcmd_tu_source(svcmd_src: Path) -> str:
    """Generate the independent C-linkage TU for the tested uvm_svcmd_dpi.c.

    Only built when ``SVUVM_INJECT_SVCMD_DPI`` is set (see :func:`_svcmd_tu`);
    the output matches what the builds before ``_svuvm.so`` carried, so a DPI
    difference can be bisected against upstream.

    XEZIM's ``vpi_get_vlog_info`` fills ``argv`` with exactly ``argc`` entries
    and no trailing NULL. UVM 1.1's no-arg getter walks until a NULL entry,
    so it reads past the array and crashes in strcmp. For those versions the
    generated TU wraps ``vpi_get_vlog_info`` with a copy that appends the
    sentinel (and falls back to an empty argv), leaving all other getter
    semantics, including ``-f`` stacks, untouched.
    """
    source = svcmd_src.read_text(encoding="utf-8", errors="replace")
    include = f'#include "{svcmd_src.resolve().as_posix()}"\n'
    header = "// Generated by sim_runner.py - independent C-linkage TU.\n"
    # Report/max calls are redirected to the runtime shims so this TU carries no
    # link-time reference to _svuvm.so. Only the with-arg getter branch
    # (UVM >= 1.2) needs them: that source includes uvm_dpi.h and calls
    # m_uvm_report_dpi. The no-arg branch below stays shim-free to avoid a
    # declaration clash with inc/uvm_dpi.h.
    shim = ('#include "uvm_dpi_rt.h"\n'
            '#include "uvm_dpi.h"\n'
            '#define m_uvm_report_dpi uvm_dpi_rt_report\n'
            '#define int_str_max uvm_dpi_rt_int_str_max\n')
    if not re.search(r"get_next_arg_c\s*\(\s*\)", source):
        return header + 'extern "C" {\n' + shim + include + "}\n"
    # No-arg getter (UVM 1.1x): the source neither includes uvm_dpi.h nor calls
    # m_uvm_report_dpi/int_str_max. Injecting the shim here would drag the
    # project's with-arg uvm_dpi_get_next_arg_c(int) declaration into this TU
    # and clash with the source's no-arg definition (uvm-1.1d compile error).
    return header + '\n'.join([
        'extern "C" {',
        '#include <stdlib.h>',
        '#include <string.h>',
        '#include "vpi_user.h"',
        'static char *xezim_svcmd_empty_argv[1] = { NULL };',
        'static char **xezim_svcmd_argv = NULL;',
        'static int xezim_svcmd_argc = 0;',
        'static PLI_INT32 xezim_svcmd_get_vlog_info(p_vpi_vlog_info info) {',
        '  PLI_INT32 rc = vpi_get_vlog_info(info);',
        '  if (info == NULL || rc == 0 || info->argv == NULL || info->argc <= 0) {',
        '    if (info != NULL) { info->argc = 0; info->argv = xezim_svcmd_empty_argv; }',
        '    return rc;',
        '  }',
        '  if (info->argc + 1 > xezim_svcmd_argc) {',
        '    free(xezim_svcmd_argv);',
        '    xezim_svcmd_argv = (char **)malloc(sizeof(char *) * (info->argc + 1));',
        '    xezim_svcmd_argc = info->argc + 1;',
        '  }',
        '  if (xezim_svcmd_argv == NULL) {',
        '    info->argc = 0;',
        '    info->argv = xezim_svcmd_empty_argv;',
        '    return rc;',
        '  }',
        '  memcpy(xezim_svcmd_argv, info->argv, sizeof(char *) * info->argc);',
        '  xezim_svcmd_argv[info->argc] = NULL;',
        '  info->argv = xezim_svcmd_argv;',
        '  return rc;',
        '}',
        '}  // extern "C"',
        '#define vpi_get_vlog_info xezim_svcmd_get_vlog_info',
        'extern "C" {',
        include.rstrip('\n'),
        '}',
        '#undef vpi_get_vlog_info',
        '',
    ])


# The twelve svcmd/regex DPI symbols (A group `dpi_*` for UVM 1.0p1/1.1a/1.1b,
# B/C group `uvm_dpi_*` for 1.1c and newer) are weak-defined in `_svuvm` - see
# src/svuvm/uvm_dpi_svcmd.c - so a DUT does not compile UVM's own
# src/dpi/uvm_svcmd_dpi.c. The variable below restores that source as a separate
# TU for a bisect against upstream.
INJECT_SVCMD_DPI_ENV = "SVUVM_INJECT_SVCMD_DPI"


def _inject_svcmd_dpi() -> bool:
    """True when the caller explicitly restores the old C-source injection."""
    raw = os.environ.get(INJECT_SVCMD_DPI_ENV, "").strip().lower()
    if not raw:
        return False
    return raw not in ("0", "no", "false", "off")


def _svcmd_tu(build_dir: Path, svcmd_src: Path) -> Path | None:
    """Return the generated svcmd TU, or ``None`` when ``_svuvm.so`` provides it.

    ``None`` is the default: the twelve symbols come from the shared object on
    every UVM version. ``SVUVM_INJECT_SVCMD_DPI=1`` restores the tested
    version's own source for a DPI bisect; only then must it exist.
    """
    if not _inject_svcmd_dpi():
        return None
    svcmd_src = Path(svcmd_src)
    if not svcmd_src.is_file():
        raise SimError(f"UVM svcmd source not found: {svcmd_src}")
    build_dir = Path(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    svcmd_tu = build_dir / "uvm_svcmd_dpi_tu.cpp"
    svcmd_tu.write_text(_svcmd_tu_source(svcmd_src), encoding="utf-8")
    return svcmd_tu


def _svcmd_link_sources(svcmd_tu: Path | None) -> list[Path]:
    """The svcmd TU as a zero- or one-element source list."""
    return [] if svcmd_tu is None else [Path(svcmd_tu)]


def _regex_cpp_parts(dpi_dir: Path) -> tuple[str, list[Path]]:
    """Detect the pre-1.1 ``dpi/uvm_regex.cc`` that is C++, not C.

    UVM 1.0p1 ships a ``uvm_regex.cc`` built on ``<iostream>``/``<map>``/
    ``<string>`` that wraps its exported entry points in its own
    ``extern "C"`` block. Including it inside the adapter's ``extern "C"``
    block makes every std header template "have C linkage" and fails to
    compile. Such a file must be compiled as an independent C++ TU, with the
    adapter told to skip the include.
    """
    path = Path(dpi_dir) / "uvm_regex.cc"
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return "", []
    if "#include <iostream>" in text or "uvm_re_cache" in text:
        return " -DUVM_REGEX_STANDALONE", [path]
    return "", []


def _build_xezim_dpi_so(build_dir: Path, prefix: Path, home: Path):
    """Compile the shared adapter + VPI backend into ``<build_dir>/uvm_dpi_xezim.so``.

    Returns ``(dpi_so, proc)``: the caller decides whether a compiler failure is
    raised (:func:`_build_cocotb_uvm_dpi`) or returned (:func:`xezim_run`).
    """
    dpi_src = TEST_DIR / "uvm_dpi_adapter.cc"
    hdl_src = TEST_DIR / "uvm_hdl_vpi.c"
    for required in (dpi_src, hdl_src):
        if not required.is_file():
            raise SimError(f"{required} not found")
    build_dir = Path(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    dpi_so = build_dir / "uvm_dpi_xezim.so"
    src = Path(home) / "src" / "dpi"
    # Twelve svcmd/regex DPI symbols come from _svuvm.so (weak), which the run
    # command lists as the last --dpi-lib; nothing is injected by default.
    # SVUVM_INJECT_SVCMD_DPI=1 restores the C source as an independent TU (the
    # 1.1 argv sentinel included) for a bisect.
    svcmd_tu = _svcmd_tu(build_dir, src / "uvm_svcmd_dpi.c")
    flags = ["-DUVM_HDL_POLLING"] if (src / "uvm_hdl_polling.c").is_file() else []
    regex_flag, regex_srcs = _regex_cpp_parts(src)
    if regex_flag:
        flags.append(regex_flag.strip())
    linker = (
        ["-Wl,-undefined,dynamic_lookup"]
        if platform.system() == "Darwin"
        else ["-Wl,-z,lazy"]
    )
    # report/max 走运行时 shim（uvm_dpi_rt.h），vpi_put_value 用读回验证。
    cmd = [
        "c++", "-shared", "-fPIC", *linker, "-std=c++17", "-Wno-format-security",
        "-DUVM_NO_MALLOC", *flags,
        "-I", src, "-I", ROOT / "inc", "-I", Path(prefix) / "include", "-I", TEST_DIR,
        dpi_src, hdl_src, *regex_srcs, *_svcmd_link_sources(svcmd_tu), "-o", dpi_so,
    ]
    return dpi_so, _exec(cmd, timeout=_build_timeout())


def _build_cocotb_uvm_dpi(build_dir: Path, prefix: Path, home: Path) -> Path:
    """Build ``uvm_dpi_xezim.so`` for the xezim cocotb leg; raise on failure."""
    dpi_so, proc = _build_xezim_dpi_so(build_dir, prefix, home)
    if proc.returncode != 0:
        raise SimError(f"uvm_dpi_xezim.so build failed:\n{_output(proc)}")
    if not dpi_so.is_file():
        raise SimError(f"uvm_dpi_xezim.so was not produced at {dpi_so}")
    return dpi_so


def _cocotb_xezim_command(python, build_dir, uvm_home, vpi_lib, libpython,
                          pygpi_entry, uvm_dpi_so, dpi_libs, sv_file, max_time) -> list[str]:
    """Assemble the xezim command that runs the cocotb regression.

    Reproduces the vendored runner's ``_test_command`` semantics (one VPI
    library, ``--sv2017``, ``-s top``, plusargs from ``_run_flags``) and adds
    the svuvm/UVM DPI assembly. ``python`` and ``pygpi_entry`` are accepted for
    signature parity: they configure the environment in
    :func:`cocotb_run_xezim`, not the command line.
    """
    prefix = _xezim_prefix()
    xezim = prefix / "bin" / "xezim"
    if not xezim.is_file():
        raise SimError(f"{xezim} not found")
    home = _xezim_uvm_home(prefix, uvm_home)
    uvm_pkg = home / "src" / "uvm_pkg.sv"
    if not uvm_pkg.is_file():
        raise SimError(f"bundled UVM not found at {home}")
    svuvm_dir = Path(sv_file).parent

    cmd = [
        xezim, "--simulate", "--sv2017",
        "--vpi-lib", vpi_lib,
        "--dpi-lib", libpython,
        "--dpi-lib", Path(uvm_dpi_so).resolve(),
        *(part for lib in dpi_libs for part in ("--dpi-lib", lib)),
        "-uvm", "-s", "top",
        f"+incdir+{home}", f"+incdir+{svuvm_dir}",
        uvm_pkg, sv_file, COCOTB_TOP_SV,
        *_run_flags(),
        "--max-time", max_time or os.environ.get("MAX_TIME", "10ms"),
        "--error-exit",
    ]
    return [str(part) for part in cmd]


def cocotb_run_xezim(python, build_dir, uvm_home, extra_env, max_time=None) -> tuple[int, str]:
    """Run ``test/cocotb_test`` on xezim; return ``(returncode, log)``.

    Like :func:`cocotb_run` this deliberately does not apply :func:`_verdict`:
    cocotb reports per-case failures through ``SVUVM_RESULT_JSON`` while the
    simulator may still exit zero. Only a nonzero returncode is a hard failure.
    All prerequisite checks raise :class:`SimError` instead of silently
    skipping a missing library or source.
    """
    if not COCOTB_TOP_SV.is_file():
        raise SimError(f"{COCOTB_TOP_SV} not found")
    build_dir = Path(build_dir)

    prefix = _xezim_prefix()
    xezim = prefix / "bin" / "xezim"
    if not xezim.is_file():
        raise SimError(f"{xezim} not found")
    home = _xezim_uvm_home(prefix, uvm_home)
    if not (home / "src" / "uvm_pkg.sv").is_file():
        raise SimError(f"bundled UVM not found at {home}")

    svuvm_dir = _svuvm_dir(python)
    sv_file = svuvm_dir / "python_bridge_pkg.sv"
    if not sv_file.is_file():
        raise SimError(f"{sv_file} not found")
    dpi_libs = sorted(glob.glob(str(svuvm_dir / "_svuvm*.so")))
    if not dpi_libs:
        raise SimError(f"no _svuvm*.so under {svuvm_dir}")

    vpi_lib = _cocotb_vpi_lib(python)
    libpython = _libpython(python)
    pygpi_entry = _cocotb_config(python, "--pygpi-entry-point", required=False)
    if not pygpi_entry:
        raise SimError("cocotb --pygpi-entry-point is required for xezim GPI_USERS")
    libs_dir = _cocotb_config(python, "--lib-dir")

    dpi_so = _build_cocotb_uvm_dpi(build_dir, prefix, home)
    cmd = _cocotb_xezim_command(
        python, build_dir, uvm_home, vpi_lib, libpython, pygpi_entry,
        dpi_so, dpi_libs, sv_file, max_time,
    )

    env = os.environ.copy()
    if extra_env:
        env.update({key: str(value) for key, value in extra_env.items()})
    # PYTHONPATH must contain the cocotb_test directory so both
    # py_task("base_test", "main") and COCOTB_TEST_MODULES resolve to the same
    # simulator-side module. Do NOT prepend site-packages here: in the
    # embedded interpreter PYTHONPATH entries precede the stdlib, and a PyPI
    # `argparse` backport installed there would shadow the stdlib module
    # (cocotb's regression then fails on `allow_abbrev`). site-packages is
    # already on the embedded interpreter's path via normal site init.
    parts = [str(COCOTB_TEST_DIR)]
    existing = env.get("PYTHONPATH")
    if existing:
        parts.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    # GPI_USERS and --dpi-lib must use the SAME libpython. sysconfig and
    # cocotb_tools.config point at different interpreters in this environment,
    # so both places go through _libpython() (the sysconfig-derived path).
    env["GPI_USERS"] = f"{libpython};{pygpi_entry}"
    env["PYGPI_USERS"] = "cocotb._init:init_package_from_simulation"
    env["PYGPI_PYTHON_BIN"] = python
    env["COCOTB_TEST_MODULES"] = "base_test"
    env["COCOTB_RESULTS_FILE"] = str(build_dir / "results.xml")
    env["XEZIM_UVM_DIR"] = str(home)
    ld_parts = [libs_dir, str(svuvm_dir)]
    existing_ld = env.get("LD_LIBRARY_PATH")
    if existing_ld:
        ld_parts.append(existing_ld)
    env["LD_LIBRARY_PATH"] = os.pathsep.join(ld_parts)

    proc = _exec(cmd, cwd=COCOTB_TEST_DIR, env=env, timeout=_sim_timeout())
    log = _output(proc)
    (build_dir / "xezim.log").write_text(log, encoding="utf-8")
    return proc.returncode, log


def _xezim_prefix():
    raw = os.environ.get("XEZIM_PREFIX")
    if raw:
        return Path(raw)
    which = shutil.which("xezim")
    if which:
        return Path(which).resolve().parent.parent
    raise SimError("xezim not on PATH; set XEZIM_PREFIX to the unpacked xezim/ dir")


def _xezim_uvm_home(prefix, uvm_home):
    if uvm_home is not None:
        return Path(uvm_home)
    src = os.environ.get("XEZIM_UVM_SRC")
    if src:
        path = Path(src)
        return path.parent if path.name == "uvm_pkg.sv" else path
    return prefix / "share" / "uvm"


def xezim_run(python, build_dir, uvm_home, max_time, extra_env, config=None):
    prefix = _xezim_prefix()
    xezim = prefix / "bin" / "xezim"
    if not xezim.is_file():
        raise SimError(f"{xezim} not found")

    home = _xezim_uvm_home(prefix, uvm_home)
    if not (home / "src" / "uvm_pkg.sv").is_file():
        raise SimError(f"bundled UVM not found at {home}")

    svuvm_dir = _svuvm_dir(python)
    sv = svuvm_dir / "python_bridge_pkg.sv"
    if not sv.is_file():
        raise SimError(f"{sv} not found")
    dpi_libs = sorted(glob.glob(str(svuvm_dir / "_svuvm*.so")))
    if not dpi_libs:
        raise SimError(f"no _svuvm*.so under {svuvm_dir}")
    libpython = _libpython(python)

    dpi_so, proc = _build_xezim_dpi_so(build_dir, prefix, home)
    if proc.returncode != 0:
        return proc.returncode, _output(proc)

    env = os.environ.copy()
    if extra_env:
        env.update({key: str(value) for key, value in extra_env.items()})
    if config is None:
        existing = env.get("PYTHONPATH")
        env["PYTHONPATH"] = str(TEST_DIR) + (os.pathsep + existing if existing else "")
        top = TOP_SV
        extra_sources: list[Path] = []
        extra_incdirs: list[str] = []
    else:
        # The old Makefile put py_dir first so `reg_test` and `svuvm_hwio`
        # resolve before anything else on the simulator's PYTHONPATH.
        env["PYTHONPATH"] = _pythonpath(config, env)
        top = config.top_sv
        extra_sources = [Path(path) for path in config.sv_sources]
        extra_incdirs = [f"+incdir+{Path(path)}" for path in config.incdirs]
    env["XEZIM_UVM_DIR"] = str(home)

    cmd = [
        xezim, "--simulate", "-s", "top",
        "--dpi-lib", libpython,
        "--dpi-lib", dpi_so.resolve(),
        "--dpi-lib", dpi_libs[0],
        "--max-time", max_time or os.environ.get("MAX_TIME", "10ms"),
        "--error-exit", "-uvm", f"+incdir+{svuvm_dir}", *extra_incdirs,
        sv, *extra_sources, top, *_run_flags(config),
    ]
    proc = _exec(cmd, cwd=ROOT, env=env, timeout=_sim_timeout())
    log = _output(proc)
    (build_dir / "xezim.log").write_text(log, encoding="utf-8")
    return _verdict(proc.returncode, log, "xezim", config)


def run(sim, *, config: SimConfig | None = None, python=None, build_dir=None,
        uvm_home=None, max_time=None, extra_env=None, hdl_backend=False):
    """Run a test on ``sim``; return ``(returncode, output)``.

    With ``config=None`` (base_test / cocotb callers) the defaults below apply.
    A RAL ``config`` supplies its own sources, incdirs, UVM test, PY_DIR and
    verdict rule; the explicit ``extra_env`` still wins over config defaults.

    ``hdl_backend=True`` selects the standard VPI HDL backend on verilator.
    """
    python = python or sys.executable
    build_dir = Path(build_dir) if build_dir else DEFAULT_BUILD_DIR
    if config is not None:
        _validate_config(config)
        extra_env = config.merged_env(extra_env)
    if sim == "verilator":
        if hdl_backend:
            return verilator_hdl_run(python, build_dir, Path(uvm_home) if uvm_home else DEFAULT_UVM_HOME, extra_env, config)
        return verilator_run(python, build_dir, Path(uvm_home) if uvm_home else DEFAULT_UVM_HOME, extra_env, config)
    if sim == "xezim":
        return xezim_run(python, build_dir, uvm_home, max_time, extra_env, config)
    raise SimError(f"unknown simulator {sim!r}")


def lint(*, python=None, uvm_home=None):
    """Elaborate the bridge + top against a UVM source tree; return (rc, output)."""
    python = python or sys.executable
    home = Path(uvm_home) if uvm_home else DEFAULT_UVM_HOME
    sv = _svuvm_dir(python) / "python_bridge_pkg.sv"
    shim = _record_attribute_shim(home)
    cmd = [
        "verilator", "--lint-only", "-top", "top", *LINT_FLAGS,
        f"+incdir+{home}", f"+incdir+{sv.parent}",
        f"-I{home / 'dpi'}", f"-I{ROOT / 'inc'}",
        *([shim] if shim else []),
        home / "uvm_pkg.sv", sv, TOP_SV,
    ]
    proc = _exec(cmd, cwd=TEST_DIR, timeout=_build_timeout())
    return proc.returncode, _output(proc)


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="Build/run the base and cocotb tests without make")
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("run", "lint"):
        p = sub.add_parser(action)
        p.add_argument("--sim", default=os.environ.get("SIM", "verilator"), choices=["verilator", "xezim"])
        p.add_argument("--uvm-home")
        p.add_argument("--build-dir")
        p.add_argument("--max-time")
        p.add_argument("--hdl-backend", choices=["verilator-flat"], default=None,
                       help="opt into the standard VPI HDL backend")
    cocotb_parser = sub.add_parser("cocotb", help="run test/cocotb_test on verilator or xezim")
    cocotb_parser.add_argument("--sim", default=os.environ.get("SIM", "verilator"),
                               choices=["verilator", "xezim"])
    cocotb_parser.add_argument("--uvm-home")
    cocotb_parser.add_argument("--build-dir")
    cocotb_parser.add_argument("--max-time")
    args = parser.parse_args(argv)
    try:
        if args.action == "lint":
            rc, out = lint(uvm_home=args.uvm_home)
        elif args.action == "cocotb" and args.sim == "xezim":
            xezim_build = (
                Path(args.build_dir) if args.build_dir else DEFAULT_COCOTB_BUILD_DIR / "xezim"
            )
            rc, out = cocotb_run_xezim(
                sys.executable,
                xezim_build,
                Path(args.uvm_home) if args.uvm_home else None,
                None,
                args.max_time,
            )
        elif args.action == "cocotb":
            rc, out = cocotb_run(
                sys.executable,
                Path(args.build_dir) if args.build_dir else DEFAULT_COCOTB_BUILD_DIR,
                Path(args.uvm_home) if args.uvm_home else DEFAULT_UVM_HOME,
                None,
            )
        else:
            rc, out = run(
                args.sim,
                build_dir=args.build_dir,
                uvm_home=args.uvm_home,
                max_time=args.max_time,
                hdl_backend=(getattr(args, "hdl_backend", None) == "verilator-flat"),
            )
    except SimError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(out, end="")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
