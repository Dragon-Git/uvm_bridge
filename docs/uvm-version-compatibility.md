# UVM 版本兼容

`src/svuvm/python_bridge_pkg.sv` 对各 UVM 发行版的适配情况与版本差异。

测试于 2026-12-03，xezim 0.11.7、Verilator nightly `b90547e6d5ac`。UVM 源码取自
`chipsalliance/uvm-verilator` 的 tag。表格的期望值以 `test/uvm_compat/test_compat.py` 为准，每次
推送由 CI 逐版本校验。

## 1. 结果

三条 leg 检查的东西不同：

- **xezim**（`pytest -m run`）：解释执行，跑完整的 `base_test`（`test/base_test`）。
- **verilator lint**（`pytest -m lint`）：只做精化（`test/base_test/sim_runner.py` 调用 `verilator --lint-only`），不构建，用同一套检查覆盖全部 15 个版本。
- **verilator run**（`pytest -m verilator_run`）：用标准 IEEE 1800 VPI 后端（`uvm_hdl_vpi.c` 独立 TU）+ 两腿共用的 `test/base_test/uvm_dpi_adapter.cc` adapter 实际构建并跑完整 `base_test`，覆盖 14 个版本（1.1a、1.1b、1.1c、1.1d 与 1.2 起的 10 个），见 §3.3。

| UVM | xezim（运行） | verilator（lint） | verilator（运行） |
|-----|--------------|------------------|------------------|
| `uvm-1.0p1` | 部分：运行到第 7 项 `config_db`，objection 负计数（§3.2） | ✓ | — 不在矩阵内；手工跑为 37 PASS / 38 FAIL（§3.2） |
| `uvm-1.1a` | ✓ | ✓ | ✓（无条件 compat 桥） |
| `uvm-1.1b` | ✓ | ✓（预包含 shim，§3.1） | ✓ |
| `uvm-1.1c` | ✓ | ✓（同上） | ✓ |
| `uvm-1.1d` | ✓ | ✓ | ✓（无条件 compat 桥） |
| `uvm-1.2` | ✓ | ✓ | ✓ |
| `uvm-2017-0.9` | ✓ | ✓ | ✓ |
| `uvm-2017-1.0` | ✓ | ✓ | ✓ |
| `uvm-2017-1.1` | ✓ | ✓ | ✓ |
| `uvm-2020-1.0` | ✓ | ✓ | ✓ |
| `uvm-2020-1.1` | ✓ | ✓ | ✓ |
| `uvm-2020-2.0` | ✓ | ✓ | ✓ |
| `uvm-2020-3.0` | ✓ | ✓ | ✓ |
| `uvm-2020-3.1` | ✓ | ✓ | ✓ |
| `uvm-2020-3.2` | ✓ | ✓ | ✓ |

1.1b / 1.1c 另需 `inc/uvm_record_attribute_compat.svh` 补上缺失的 `` `uvm_record_attribute ``
（§3.1）。

compat 桥已编入 `_svuvm.so`（无探测、无宏），提供 1.0/1.1 缺少的 4 个 C 符号
（`m_uvm_report_dpi` / `int_str_max` / `push_data` / `walk_level`）；另有 12 个
svcmd/regex DPI 符号由 `src/svuvm/uvm_dpi_svcmd.c` 提供、全部 weak 导出。DUT 因此**不编译被测
版本的 `src/dpi/uvm_svcmd_dpi.c`**：A 组（1.0p1 / 1.1a / 1.1b）的 `dpi_get_next_arg_c` /
`dpi_get_tool_name_c` / `dpi_get_tool_version_c` / `dpi_regcomp` / `dpi_regexec` / `dpi_regfree`
与 B/C 组（1.1c 及以后）的 `uvm_dpi_*` 同名导出都由 .so 提供。实现先以 `dlsym(RTLD_DEFAULT)` +
`dladdr` 判自身，再走 `dl_iterate_phdr` 两阶段探测（回调只收集路径，回调内 `dlopen` 会在 glibc
加载器锁上死锁），最后才自实现；参数源 VPI argv 优先、`/proc/self/cmdline` 兜底，`-f` 后继用
`fopen` 试探区分文件名与 VPI 已展开子数组，并保留子数组首元素。宿主自带 strong 定义时——商业
仿真器的 `-uvm` bundle，或仍链接上游 C 源的用户树——链接器按 strong-over-weak 选中宿主。

UVM 1.1 没有 report DPI，compat 桥把 Python 报告经 SV export `svuvm_report_dpi` 按 severity
分派到各版本都存在的 `uvm_report_info/warning/error/fatal`，转进真实 report server，经
`uvm_root` → `process_report()`，因此 severity/id/quit 计数都是真的（回归测试
`test_uvm_report_real` 验证报告前后计数增量，以 NO_ACTION / verbosity 过滤作负控）。
`m_uvm_report_dpi` / `int_str_max` 因 adapter 不 include `uvm_common.c` 而继续由 compat 桥提供；
adapter 内用 `#define` 把它们重定向到 `uvm_dpi_rt.h` 的运行时 shim，不与 .so 形成链接期循环依赖。

判定标准是仿真进程退出码为 0 且日志出现 `所有新增API测试完成`。日志中的 `UVM_FATAL: 10` / `UVM_ERROR: 20` 是 `base_test` 自身 API 测试的固定计数（含 `UVM_FATAL TEST SUCCESS!` 与 `set_severity_count` 用例），逐版本一致，不是失败。

## 2. 桥接层的版本适配

三组条件编译各自只判上游宏；`PB_UVM_PRE_1_2` / `PB_UVM_PRE_2017` 是由它们派生的区间宏（§2.3），
全文只在一处定义。

### 2.1 drain time：`UVM_VERSION_POST_2020_1_1`

run 时 objection 的归属在 2020-2.0 改变：该版本起由 phase hopper 持有，`uvm_test_done_objection` 不复存在；此前是 run 相位自己的 objection。

`uvm_phase_hopper` 类只存在于 2020-2.0 及以后，而 `UVM_VERSION_POST_2020_1_1` 的定义范围与之逐版本一致（实测 15 个 tag），所以单个 `` `ifdef `` 就同时回答了"该类是否存在"。

旧路径不能用 `uvm_test_done_objection`（IEEE-2017 基线已移除），改用 run 相位的公开 objection。

hopper 单例由 `run_test()` 的 fork 在 `build_phase` 之前创建，因此暴露 `get_objection()` 的 type override 必须在 `base_test::new()` 里注册——注册晚了单例已是错误类型，`$cast` 会失败。

### 2.2 printer / comparer knob：两端析取

`set/get_default_printer_knob` 与 comparer 的同名函数需要访问默认对象的成员，而访问方式和可见性在两个版本区间里互补：

| | 1.2 | 2017-* / 2020-1.x | 2020-2.0+ |
|---|---|---|---|
| 默认 printer 取法 | `uvm_default_printer` 全局 | `uvm_printer::get_default()` | 同左 |
| `knobs` 可见性 | public | **local，外部不可达** | public |
| `header` / `footer` | 有 | 无 | 有 |
| 默认 comparer 取法 | `uvm_comparer::init()` | `uvm_comparer::get_default()` | 同左 |

条件因此写成 `` `ifdef PB_UVM_PRE_2017 `` 与 `` `elsif UVM_VERSION_POST_2020_1_1 `` 的析取——没有任何单个上游宏同时覆盖两端而不含中间。`knobs` 不可达的版本上 knob 名照常被接受、不产生效果，与既有的 `max_width` / `min_width` 同样处理。

### 2.3 1.1 / 1.0 的接口改名

| 桥接调用 | 1.1 及更早的名字 |
|---------|------------------|
| `uvm_factory::find_wrapper_by_name` | `find_by_name` |
| `uvm_report_server::report_summarize` | `summarize` |
| `uvm_component::get_report_max_verbosity_level` | `uvm_get_max_verbosity` |
| `uvm_root::set_finish_on_completion` | 公开变量 `finish_on_completion` |
| `uvm_comparer::set_severity` / `get_severity` | 成员 `sev`，无访问器 |

另有两处是缺失而非改名：`UVM_PHASE_UNINITIALIZED` 是 1.2 引入的，1.0/1.1 没有这个状态，所以那两条路径上不产生该 case 标签；`uvm_config_db_options` 是 1.1 引入的，1.0 的 tracing 开关无处可设，函数接受调用但不产生效果。

后三处的旧路径对 1.0、1.1、1.2 相同（1.2 也没有这三个），前三处只对 1.0 与 1.1 相同（1.2 已改名）。因此定义两个区间宏表示这两段范围，一处定义、全文引用：

```systemverilog
`ifdef UVM_VERSION_1_0
`define PB_UVM_PRE_1_2
`endif
`ifdef UVM_VERSION_1_1
`define PB_UVM_PRE_1_2
`endif
`ifdef PB_UVM_PRE_1_2
`define PB_UVM_PRE_2017
`endif
`ifdef UVM_VERSION_1_2
`define PB_UVM_PRE_2017
`endif
```

两者都是**否定判断**：`UVM_VERSION_1_0` / `_1_1` / `_1_2` 定义了即表示版本早于 2017。
正向判断在这里不可用——`UVM_POST_VERSION_1_1` 在 2020-1.0 与 2020-1.1 里没有定义。

## 3. 上游 UVM 的版本差异

以下三项都来自上游 UVM 版本自身，与桥接层无关。

### 3.0 UVM 1.1：`set_quit_count` 自赋值缺陷

UVM 1.1 的 `uvm_report_server::set_quit_count()` 写成了
`quit_count = quit_count < 0 ? 0 : quit_count;`——赋值目标是参数本身，不是成员，所以调用完全无效
（`get_quit_count()` 读不到写入值）。该缺陷自 1.2 起修复（改用成员 `m_quit_count`）。这是上游缺陷，
桥接层不改上游源码；因此 `test_report_server` 对 quit_count 采用**增量断言**：用一条带 `UVM_COUNT`
动作的 `uvm_report(UVM_FATAL, ...)` 验证 `get_quit_count()` 在报告前后 +1，而不再断言绝对值。
该断言在 1.1 与 1.2 两侧都成立。

### 3.1 UVM 1.1b / 1.1c：redaction 宏无兜底（已用预包含 shim 补齐）

这两个版本的 `` `uvm_record_attribute `` 只在 `` `ifdef QUESTA `` 下定义，没有 `` `else ``，而它们自己的 `tlm2/uvm_tlm2_generic_payload.svh` 无条件使用（经 `` `uvm_record_field `` 展开）。在任何非 Questa 工具下都会产生 50 个语法错误。1.1d 补上了 `` `elsif VCS `` / `` `elsif INCA `` / `` `else ``（空定义），因此自带兜底。

桥接层不改上游源码，而是在编译期前置一个 shim：`inc/uvm_record_attribute_compat.svh` 在 QUESTA / VCS / INCA 均未定义时给出空宏，`sim_runner._record_attribute_shim()` 只在「`tlm2/uvm_tlm2_generic_payload.svh` 实际展开该宏」且「`uvm_object_defines.svh` 还没有 `` `ifndef uvm_record_attribute `` 守卫」的版本（即 1.1b / 1.1c）把它作为第一个源文件传给 Verilator，宏因此在 `uvm_object_defines.svh` 展开前就已可见。

1.1d / 1.2 不注入：它们已有 `else` 分支，1.2 还会经 `uvm_recorder::record_generic` 真正记录；覆盖空宏会把这条路径静默关掉。shim 只对 1.1b / 1.1c 生效，lint 与 run 两条 leg 均记为通过（各 54 项）。

### 3.2 UVM 1.0p1：4 处 API 差异（已用 `UVM_VERSION_1_0` 补齐）

| 桥接调用 | 1.0p1 | 处理 |
|---------|-------|------|
| `uvm_reg::get_mirrored_value` | 叫 `get()`（2 处） | `ifdef UVM_VERSION_1_0` 走 `get()` |
| `uvm_reg_field::get_mirrored_value` | 叫 `get()` | 同上 |
| `uvm_domain::m_get_transitive_children` | **不存在**，也没有等价的相位遍历接口 | 1.0 分支按固定 phase 名走 `find_by_name()`，用 `get_state() == UVM_PHASE_EXECUTING` 定位 |

`UVM_VERSION_1_0` 是该版本 `macros/uvm_version_defines.svh` 独有的宏（1.1+ 定义 `UVM_VERSION_1_1` / `UVM_VERSION_1_2`，不定义它），桥文件开头已经 include `uvm_macros.svh`，因此宏可见。补齐后 1.0p1 的 verilator lint 为 0 error。

xezim 上的失败不在编译期，而在运行期第 7 个用例 `config_db`：1.0p1 的 `uvm_objection::m_drop` 把 drop 推入 `m_scheduled_list` 延迟执行，延迟 drop 在后续用例被集中释放，向 `uvm_top` 传播时命中 `OBJTN_ZERO` 守卫，报 `UVM_FATAL ... attempted to drop objection 'configure' count below zero`，前 6 项 PASS。这是 1.0p1 objection 语义与桥的 phase 驱动方式不匹配，与 DPI 符号来源无关；用 `SVUVM_INJECT_SVCMD_DPI=1` 恢复旧的 C 源码注入方式对照跑，停在同一位置。因此 xezim 列仍记为 partial。

verilator run 能构建（约 50 秒），但只跑出 37 项 PASS、38 项失败、42 项跳过：`config_db` 的 int/real/string 往返、`vpi_handle_by_name`、`get_current_phase_name`、子组件枚举全部返回默认值，objection 也出现同样的 `below zero`。失败面覆盖绝大多数 API，说明 1.0p1 的 SV 运行时接口与桥的期望整体错位，不是单点可补；该格因此保持 fail。

### 3.3 verilator：官方 DPI 后端缺失，本仓库自建标准 VPI adapter

上游 UVM 的 `uvm_hdl.c` 只认 VCS / QUESTA / XCELIUM，缺少后端时直接报错：

```
uvm-2017-0.9/src/dpi/uvm_hdl.c:33:2: error: #error "hdl vendor backend is missing"
```

`uvm_hdl_verilator.c` 到 2020-3.2 才加入。默认官方路径（`pytest -m lint`、`--binary` 的那条）
用官方 `uvm_dpi.cc`，它 include `uvm_hdl.c`，因此在旧版本上无法构建；`--lint-only` 不编译 DPI 的
C++，既不受后端缺失影响，又比对桥接与每个版本的 SystemVerilog 接口，覆盖全部 15 个版本。

opt-in 路径用标准 IEEE 1800 VPI 实现 HDL 后门（nightly `b90547e6` 下按名命中与
`vpiNoDelay`/`vpiForceFlag`/`vpiReleaseFlag` 可用），为此自建
`test/base_test/uvm_dpi_adapter.cc` adapter：

- **跳过** `uvm_hdl.c`，不链接官方 VPI 后端；
- **纳入被测版本自带的** `uvm_regex.cc`（1.1 及以后 adapter 内嵌；1.0p1 的这份是 C++，按文件
  内容识别后独立成 TU 并定义 `UVM_REGEX_STANDALONE`，否则 `<map>` / `<iostream>` 模板会落在
  `extern "C"` 块里），polling 源码仅在被测版本提供时条件编译；**不再 include `uvm_common.c`**。
  不再纳入 `uvm_svcmd_dpi.c`——12 个 svcmd/regex DPI 符号由 `_svuvm.so` 提供；
- **compat 已编入 `_svuvm.so`**：`m_uvm_report_dpi` / `int_str_max` / `push_data` /
  `walk_level` 四个 weak 符号覆盖全部版本，无探测、无 `-D` 宏；另有
  `src/svuvm/uvm_dpi_svcmd.c` 导出的 12 个 weak svcmd 符号（A 组 `dpi_*` 与 B/C 组
  `uvm_dpi_*`），实现内按 `dlsym` + `dladdr` → `dl_iterate_phdr` 两阶段 → 自实现三层解析宿主，
  不直呼同名符号（否则解析到自己会无限递归）。宿主提供 strong 定义时按 strong-over-weak 让位；
- 用独立编译单元 `test/base_test/uvm_hdl_vpi.c` 以标准 IEEE 1800 VPI 实现 6 个
  `uvm_hdl_*`：`vpi_handle_by_name` 按名查询 + `vpi_get_value`/`vpi_put_value` 读写，写入前
  `memcpy` 到本地 `cur[]` 做 read-modify-write 保高位，release 用 `vpiSuppressVal`，
  `uvm_hdl_max_width()` 查参失败回退 1024。错误经 weak `m_uvm_report_dpi` 汇入真实 report
  server。写访存走 `vpi_put_value`，不需要 `--public-flat-rw`。

于是 verilator run 覆盖 14 个版本：1.1a–1.1d 与 1.2 起的 10 个。`uvm-2017-1.1` 的 `do_bus_access` 用了
无 cast 的嵌套 stream，旧版 verilator 会生成非法 C++（`VlQueue<unsigned char>` → `IData`，
issue #9414）；上游已在 commit `ced21b319` 修复，含该修复的 nightly（`b90547e6` 起）下无需源码补丁
即通过。lint 仍作为全 15 版本的接口比对保留。

## 4. 复现

```sh
# 取某个版本
git clone --depth 1 --branch uvm-2020-3.2 \
  https://github.com/chipsalliance/uvm-verilator.git /tmp/uvm-2020-3.2

# xezim 跑 base_test（需 xezim 在 PATH 或设置 XEZIM_PREFIX）
python test/base_test/sim_runner.py run --sim xezim \
  --uvm-home /tmp/uvm-2020-3.2

# verilator lint（需要 verilator 已在 PATH）
python test/base_test/sim_runner.py lint --uvm-home /tmp/uvm-2020-3.2/src

# verilator run（opt-in 标准 VPI 后端，跑完整 base_test）
python test/base_test/sim_runner.py run --sim verilator \
  --hdl-backend verilator-flat --uvm-home /tmp/uvm-2020-3.2/src \
  --build-dir build.vlt-hdl
```

五个代表 tag 的本地复现（`NPROC=4`，逐 tag 串行，避免 `-n auto` 与 `-j 4` 叠加超核）：

```sh
NPROC=4 pytest -n 1 -v \
  "test/uvm_compat/test_compat.py::test_verilator_run[uvm-1.1a]" \
  "test/uvm_compat/test_compat.py::test_verilator_run[uvm-1.1d]" \
  "test/uvm_compat/test_compat.py::test_verilator_run[uvm-1.2]" \
  "test/uvm_compat/test_compat.py::test_verilator_run[uvm-2017-1.1]" \
  "test/uvm_compat/test_compat.py::test_verilator_run[uvm-2020-3.2]"
```

完整 verilator-run 矩阵用 `NPROC=4 pytest -m verilator_run -n 1 -v test/uvm_compat`。本地把并行
放在单个构建内（`NPROC=4` × 1 worker），CI 放在版本之间（`NPROC=1` × 4 worker），两者都是 4 个
编译任务，按机器的 CPU 配额选一种即可。

两条 verilator 路径与 xezim 的 `--uvm-home` 含义不同：xezim 的运行器会自己附加 `/src`，
verilator（lint 与 opt-in run）都期待直接给 `src` 目录。

`sim_runner.py` 使用**已安装**的 `svuvm` 包内的 `python_bridge_pkg.sv`（即
`python -m svuvm.config` 输出的路径），而不是仓库中的 `src/svuvm/python_bridge_pkg.sv`。改动 SV
后需要重新安装才能生效：

```sh
pip install .
```

CI 中的 `.github/workflows/test.yml`（`uvm-compat-*`）跑同一组版本：期望值在
`test/uvm_compat/test_compat.py` 的表里，三条腿分别用 `pytest -m lint` / `pytest -m run` /
`pytest -m verilator_run` 并行执行，只在与期望不符时失败——已知的失败保持安静，开始通过的版本
也会被点名。`verilator_run` leg 用独立 job：`-n auto` 在 4 vCPU runner 上起 4 个 worker，
每个构建固定 `NPROC=1`，正好用满 4 核而不超卖；不依赖 xezim artifact。
