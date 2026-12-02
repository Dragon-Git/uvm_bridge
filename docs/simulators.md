# 仿真器接入

桥接层与仿真器无关。`python_bridge_pkg.sv` 只使用标准 DPI-C 的 `import` / `export`，`inc/` 下是
通用的 VPI 与 svdpi 头文件；除 `getenv` 的一处符号冲突处理外（见 Verilator 一节），不针对仿真器
裁剪功能。三条接入路径的差别仅在于桥接层以何种方式进入构建：Verilator 与 VCS 在编译期纳入，
xezim 在运行期加载。

| 仿真器 | 完整 API | 覆盖 / 验证边界 |
|--------|---------|-----------------|
| Verilator | 是（含 UVM 1.1 实跑） | 每次推送，真实运行 |
| xezim | 是（含 UVM 1.1 实跑） | 每次推送，真实运行 |
| VCS | 是（含 UVM 1.1） | **未实跑**：无 license，仅保证代码正确 |
| Xcelium | 是（含 UVM 1.1） | **未实跑**：无 runner、无 license，仅保证代码正确 |

Verilator 有两条路径：**默认**（官方 `uvm_dpi.cc`，仅对 2020-3.2 完整构建）与 **opt-in 标准 VPI**
（`--hdl-backend verilator-flat`，版本解耦 adapter + 独立 VPI 后端 TU，可对 1.2 起的所有版本
实跑，见下文与版本矩阵）。两条路径的命令与边界不同，下文分别说明；本文默认小节给出的是默认
官方路径。

CI 只覆盖 Verilator 与 xezim 两条路径。VCS 按下文接入，未纳入自动化验证。UVM 版本矩阵见
[uvm-version-compatibility.md](uvm-version-compatibility.md)。

**三条路径现在都支持 UVM 1.1（1.0p1 仍受上游自身缺陷限制）。** UVM 1.1 没有 report DPI，是纯
SystemVerilog 实现。兼容桥已编入 `_svuvm.so`（无探测、无宏）：它把 Python 的
`uvm_report/uvm_info/uvm_error` 经 SV export `svuvm_report_dpi` 分派到各版本都存在的
`uvm_report_info/warning/error/fatal` 全局函数，转进真实 report server。
`m_uvm_report_dpi` / `int_str_max` 在所有版本都由它提供，而 `push_data` / `walk_level` /
`uvm_dpi_get_*` 在 1.2+ 由被测 `uvm_svcmd_dpi.c` 的 strong 定义覆盖。三家模拟器共用这同一套
零配置方案。

VCS/Xcelium 的 1.1 支持**未经实跑验证**（环境中无 license / runner），只保证接入代码正确；
1.1 的真实运行验证在 Verilator 与 xezim 双路径完成（`pytest -m verilator_run` / `-m run`）。
UVM 版本矩阵见 [uvm-version-compatibility.md](uvm-version-compatibility.md)。

## 公共部分

### 命令行的三样内容

`python -m svuvm.config` 输出三项：桥接的 SV 包、已编译的扩展模块、Python 链接参数。

```console
$ python -m svuvm.config
/path/to/svuvm/python_bridge_pkg.sv /path/to/svuvm/_svuvm.cpython-312-x86_64-linux-gnu.so -LDFLAGS "-L/usr/lib -lpython3.12 -ldl -lm"
```

安装包还在同一目录提供 `python_bridge_pkg_export.svh`（生成的 DPI-C export 声明）；桥接包用它替代了原地生成的 export 区，因此仿真器需把该目录加入 include 搜索路径。下文各示例中的 `+incdir+` / `-I` 即为此。

第三项的值内部含空格并由双引号包围，因此**不能**直接以命令替换的方式传入仿真器：

```bash
vcs $(python -m svuvm.config) top.sv    # 错误
```

命令替换的结果只经过分词，不重新解析引号，`-LDFLAGS` 会收到 `"-L/usr/lib`、`-lpython3.12`、
`-ldl`、`-lm"` 四个残缺参数（`"` 成为字面字符），链接阶段失败。先赋值再展开同样不行：

```bash
SVUVM_ARGS=$(python -m svuvm.config)
vcs $SVUVM_ARGS top.sv                  # 同样错误
```

正确做法是用 `eval` 把输出解析为**数组**，再以数组展开传入。这样引号被重新解析，且不会影响命令
其余部分的引号：

```bash
eval "SVUVM_ARGS=($(python -m svuvm.config))"
vcs "${SVUVM_ARGS[@]}" top.sv           # 正确
```

上述三条写法已在本机以等价命令逐条验证。注意数组语法需要 bash。

仓库自身的 `test/*/Makefile` 不受此影响：GNU make 先把 `$(shell ...)` 的结果展开进配方行，再由
shell 解析整行，此时引号仍按常规规则处理。

### 零配置 compat

`python -m svuvm.config` 的输出恒为上述三 token，没有版本探测 token；compat 已编入 `_svuvm.so`，
driver 不再需要单独的源文件路径。旧版本脚本传入的版本探测 flag 仍被 argparse 接受，但会被忽略：
只在 stderr 打印一行 WARNING，stdout 与默认调用逐字节一致，退出码 0。三家模拟器共用这同一条
零配置路径；`scripts/vcs_run.py` 与 `scripts/xcelium_run.py` 已按此拼好命令行（默认 dry-run
打印，加 `--run` 才真正调用）。

### 测试模块的可见性

测试模块所在目录必须在 `PYTHONPATH` 上。桥接层以测试类型名导入同名的 `.py`，而该目录不会
自动进入 `sys.path`；缺失时的表现为

```
ModuleNotFoundError: No module named '<测试名>'
```

下文示例假定 `top.sv` 与 `<测试名>.py` 位于同一目录，即当前目录。

## Verilator

```bash
git clone --depth 1 --branch uvm-2020-3.2 \
  https://github.com/chipsalliance/uvm-verilator.git
mkdir -p build

eval "SVUVM_ARGS=($(python -m svuvm.config))"

verilator -j "$(nproc)" --vpi --binary -top top -Mdir build \
  +incdir+"$PWD/uvm-verilator/src" +incdir+"$(dirname "${SVUVM_ARGS[0]}")" \
  "$PWD/uvm-verilator/src/uvm_pkg.sv" \
  "${SVUVM_ARGS[@]}" "$PWD/top.sv" \
  "$PWD/uvm-verilator/src/dpi/uvm_dpi.cc" \
  -CFLAGS "-I$PWD/uvm-verilator/src/dpi -I$PWD/inc -DVERILATOR"

PYTHONPATH=$PWD ./build/Vtop +UVM_TESTNAME=example_test
```

四处需要注意。

**Verilator 需要包含 suspendable DPI export 的版本。** 该功能由上游
[PR #8863](https://github.com/verilator/verilator/pull/8863) 于 2026-11-12 合入：启用
timing 后（`--binary` 隐含该选项），Verilator 把 DPI **import task** 放到工作线程上执行，
export task 遇到延时或事件时把控制权交还仿真线程，时间推进后再恢复。可用含该功能的 nightly，
也可使用该功能合入之后发布的正式版本；判断依据是导出的 task 里能否出现延时控制——5.054 及更早的
版本会给出 `%Error-UNSUPPORTED: Timing controls inside DPI-exported tasks`。本仓库 CI 目前用
`ktbarrett/setup-verilator@dev` 的 `nightly`；含该功能的正式版本发布后可直接改用正式版本。

**只有 cocotb 需要显式写出 `--timing`。** `--binary` 隐含 `--timing`（可用 `--no-timing`
关闭），所以由 pytest 驱动的 `test/base_test/sim_runner.py` 负责构建，其 build 命令与 README 的
编译命令都不用写；`lint` 走 `--lint-only`，实测带或不带 `--timing` 结果完全相同，也不需要。cocotb 用
`--cc --exe --build`（没有 `--binary`），少了 `--timing` 会报 `%Error-NEEDTIMINGOPT`
（UVM 的 `#force_time`、`process::self()` 等），因此 `test/cocotb_test/Makefile` 保留该选项。

**按 phase 选择 Python 入口。** IEEE 1800-2023 35.8 不允许在 DPI import **function**
的上下文中调用耗时的 export task，Verilator 会在运行时以
`DPI exported task called from function context` 报错中止。桥接层为此提供两个入口：

| 入口 | DPI 声明 | C 侧返回 | 使用位置 | 可否调用耗时接口 |
| --- | --- | --- | --- | --- |
| `py_func` | `import function int` | `int`（恒 0） | `build_phase` / `connect_phase`（UVM 的 function phase） | 否 |
| `py_task` | `import task` | `int`（恒 0） | `main_phase`、`process_pool` | 是 |

`call_py_func` 已计划弃用，仍经 `py_func` 进入，因此只能用零时间接口；不再为它扩展耗时能力。

按 IEEE 1800-2023 35.5.4，import **task** 在 SV 侧声明时不写返回类型，但它的外部语言实现
**必须返回 `int`**：这个 `int` 不是 task 的结果（SV task 没有返回值，输出经指针参数传出），而是
DPI disable protocol 的完成状态（0 正常完成，非 0 表示被调用方 `disable`）。含该特性的
Verilator 在 `verilated_dpi.h` 用 `static_assert` 强制检查该返回类型。import **function** 则允许 `void`
或任意值；本桥把两个入口在 C 侧统一为 `int`，因此 `py_func` 的 SV 声明显式写成
`function int py_func(...)`，Verilator 生成 `extern int py_func(...)`，与 `py_task` 的
`extern int py_task(...)` ABI 一致。桥从不 disable 这两个入口，状态恒为 0（`py_task` 直接
透传 `py_func` 的返回值）。SV 侧把 `py_func` 当语句调用时必须写 `void'(py_func(...))` 显式
丢弃返回值，避免 `IGNOREDRETURN`（IEEE 1800-2023 13.4.1）；本仓库的仿真构建另以
`-Wno-IGNOREDRETURN` 兜底，但显式写法对其他仿真器和更严格的 lint 配置更稳妥。

`main_phase` 的 Python 回调（默认 `main`）经 `py_task` 进入，寄存器访问、事件等待、
`barrier_wait`、`start_seq`、`wait_unit` 均在其中可用；`build` / `connect` 回调仍只能使用
零时间的配置类接口。这是 UVM function phase 的 SV 语义，桥接层按此提供两个入口。
工作线程上还要处理 CPython 的 GIL：`svuvm.cpp` 在首次进入 `py_func`
时把主线程持有的 GIL 释放一次（不论解释器由桥本身还是由 cocotb 这类嵌入方初始化），并在
每次 DPI 调用期间再次释放。否则一个 worker 在 export task 里让出调度权时，另一个 worker
会卡在 `PyGILState_Ensure()` 上，与等待它的主线程形成死锁。

**UVM 源码必须使用带 Verilator 后端的版本（仅默认官方路径）。** 上游 UVM 自 2020-3.2 起才提供
Verilator 的 HDL 后端，更早的版本在 `uvm_hdl.c` 中因缺少后端直接报错。所以上例（默认路径）
取上游 2020-3.2，`Dragon-Git/uvm-verilator` fork 在此基础上额外支持更早的版本做 lint。

**opt-in 标准 VPI 路径解除了这个版本限制。** 本仓库提供 `--hdl-backend verilator-flat`
（见 `sim_runner.py` 的 `run` 子命令）：它跳过官方 `uvm_hdl.c`，用自建的
`test/base_test/uvm_dpi_adapter.cc` adapter（两腿共用）include 被测版本的 `uvm_regex.cc`
（不再 include `uvm_common.c`），被测 `uvm_svcmd_dpi.c` 作为独立 TU 链接；compat 已在
`_svuvm.so` 内。svcmd 单独成 TU 还避免了 1.1d 的无参 getter 与恒定头的带参声明在同一 TU
冲突。6 个 `uvm_hdl_*` 由独立编译单元
`test/base_test/uvm_hdl_vpi.c` 以**标准 IEEE 1800 VPI** 实现（`vpi_handle_by_name`
按名命中 + `vpi_get_value`/`vpi_put_value` 读写 + `read-modify-write` 保高位），错误经 weak
`m_uvm_report_dpi` 汇入真实 report server。这条路径可对 1.2 起的**所有**版本实跑完整
`base_test`（CI 中为 `pytest -m verilator_run`），无需 UVM 自带 Verilator 后端，也**不加**
`--public-flat-rw` 全局 flag。`uvm-2017-1.1` 的无 cast 嵌套 stream 曾触发 verilator issue
#9414，已在 nightly `b90547e6`（commit `ced21b319`）修复，无需补丁即通过。版本矩阵见
[uvm-version-compatibility.md](uvm-version-compatibility.md)。

`-CFLAGS` 里的 `-DVERILATOR` 是给 UVM DPI 代码用的；桥接层的 SV 包不再按仿真器裁剪功能，
与仿真器相关的条件编译只剩一处与符号冲突有关的 `ifndef VERILATOR`：
`import "DPI-C" function string getenv` 在 Verilator 下会生成
`const char* getenv(const char*)`，与 `<stdlib.h>` 里 libc 的 `char* getenv(const char*)`
冲突，因此仍在 `` `ifndef VERILATOR `` 下；其他仿真器把它直接链到 libc。

## xezim

xezim 以解释方式执行，无需预编译。有两项运行期要求：

- UVM 源码树通过 `XEZIM_UVM_DIR` 指定，取含 `src/` 的根目录；`-uvm` 选项依赖该变量。
- `_svuvm.so` 未链接 libpython，而 xezim 以 `RTLD_NOW` 加载它时 `--dpi-lib` 无法保证 libpython
  的符号全局可见，因此需在操作系统层面另行预加载。

```bash
git clone --depth 1 --branch uvm-2020-3.2 \
  https://github.com/chipsalliance/uvm-verilator.git

XEZIM_LIBPYTHON=$(python -c 'import sysconfig, os, glob; d = sysconfig.get_config_var("LIBDIR"); v = sysconfig.get_config_var("LDVERSION") or ""; print(next(p for f in ("*.so", "*.dylib") for p in glob.glob(os.path.join(d, "libpython" + v + f))))')
XEZIM_SVUVM=$(python -c 'import svuvm, os; print(os.path.dirname(svuvm.__file__))')
XEZIM_DPI_LIB=$(python -c 'import svuvm, os, glob; print(glob.glob(os.path.join(os.path.dirname(svuvm.__file__), "_svuvm*.so"))[0])')

PYTHONPATH=$PWD XEZIM_UVM_DIR=$PWD/uvm-verilator xezim --simulate -s top \
  --dpi-lib "$XEZIM_LIBPYTHON" \
  --dpi-lib "$PWD/build/uvm_dpi_xezim.so" \
  --dpi-lib "$XEZIM_DPI_LIB" \
  --max-time 10ms --error-exit -uvm -I "$XEZIM_SVUVM" \
  "$XEZIM_SVUVM/python_bridge_pkg.sv" "$PWD/top.sv" \
  +UVM_TESTNAME=example_test
```

`uvm_dpi_xezim.so` 与 Verilator 腿共用 `test/base_test/uvm_dpi_adapter.cc` 和
`test/base_test/uvm_hdl_vpi.c`，polling 条件统一为 `UVM_HDL_POLLING`；不 include
`uvm_common.c`，`uvm_svcmd_dpi.c` 独立成 extern "C" TU，并补 `-I inc` 作为 1.1 稳定头，因此
1.1a/1.1d 也可用。编译命令见 `test/base_test/sim_runner.py` 的 xezim 分支。

## VCS

VCS 在编译期纳入桥接层，与 Verilator 同类，但选项上有一处关键差异：**不要定义 `VERILATOR`**。
该宏属于 UVM 的 Verilator HDL 后端，VCS 侧不需要它。

**UVM 版本应显式指定。** VCS 内置 UVM 的版本随发行版而定，难以保证与矩阵一致，建议显式给出
源码树。桥接层支持 UVM 1.1（compat 已编入 `_svuvm.so`，且已在 Verilator/xezim 双路径实跑），
不再要求 ≥ 1.2；但 1.1 的 VCS 路径**未实跑验证**（无 license），仅保证代码正确。
`-CFLAGS` 只有两个 `-I`，没有版本宏：

```bash
eval "SVUVM_ARGS=($(python -m svuvm.config))"
vcs -full64 -sverilog -timescale=1ns/1ps \
  +incdir+"$UVM_SRC" +incdir+"$(dirname "${SVUVM_ARGS[0]}")" \
  "${SVUVM_ARGS[@]}" "$UVM_SRC/uvm_pkg.sv" top.sv \
  -CFLAGS "-I$UVM_SRC/dpi -I$PWD/inc"
```

`scripts/vcs_run.py` 已把上述拼装固化为可复用入口（默认 dry-run，`--run` 才执行）。支持的版本
范围与已知缺口见 [uvm-version-compatibility.md](uvm-version-compatibility.md)。

`-timescale` 供 UVM 的时间单位使用，建议显式给出。

```bash
eval "SVUVM_ARGS=($(python -m svuvm.config))"

vcs -full64 -sverilog \
  -timescale=1ns/1ps \
  -ntb_opts uvm-1.2 \
  +incdir+"$(dirname "${SVUVM_ARGS[0]}")" \
  "${SVUVM_ARGS[@]}" \
  top.sv

PYTHONPATH=$PWD ./simv +UVM_TESTNAME=example_test
```

说明：

- `-timescale` 的取值应按所用 VCS 与 UVM 版本调整；UVM 1.1 经 `_svuvm.so` 内 compat 支持（未实跑）。
- `uvm_hdl_*` 依赖 VPI 访问信号，需要相应的调试访问选项（例如 `-debug_access+all`），否则信号
  级操作不可用。
- 运行时 `_svuvm.so` 需要找到 libpython。链接参数已由 `-LDFLAGS` 提供；若运行时报找不到
  `libpython`，将 Python 的 `LIBDIR` 加入 `LD_LIBRARY_PATH`。
- `uvm-verilator` fork 仅为 Verilator 提供后端，对其余仿真器不是必需项，VCS 下用上游 UVM 即可。

## Xcelium

接入方式与 VCS 同类：编译期纳入、不定义 `VERILATOR`、compat 已编入 `_svuvm.so`、无 `-cflags`。
compat 桥对 Incisive/NCSC 的 scope 拼写 `python_bridge_pkg::`
也做了运行期探测（那是仿真器拼写差异，不是版本探测），因此 1.1 的 report 桥在 Xcelium 上同样
有效。`scripts/xcelium_run.py` 固化了命令行拼装（默认 dry-run）。**Xcelium 路径未实跑验证**：
环境中无 runner、无 license，仅保证代码正确。

## 其他仿真器

Questa 接入方式与 VCS 一致：同一段 `svuvm.config` 三 token、compat 已编入 `_svuvm.so`、
不定义 `VERILATOR`、显式指定 UVM 源码树、按需给出 timescale；同样未实跑验证。CI 覆盖情况
见开头表格。

### 未来扩展（预留，本期未实现）

R10 曾提议一个"强制 legacy"的环境变量逃生舱（例如 `SVUVM_FORCE_LEGACY`）。方案 A 下探测与
守卫已全部移除，不存在可供"强制"的分支，因此**本期不实现任何相关逻辑**：即使设置了该变量，
也不会改变构建行为。变量名与语义仅作为未来扩展的预留占位，不构成当前接口。
