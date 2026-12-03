//----------------------------------------------------------------------
// UVM DPI version-decoupled adapter shared by both backends (Verilator/XEZIM).
// Mirrors uvm_dpi.cc but skips uvm_hdl.c; the six uvm_hdl_* exports live in
// the shared uvm_hdl_vpi.c TU, never included or redefined here.
//----------------------------------------------------------------------

#include <string.h>
#ifndef __cplusplus
// The 2020 uvm_regex.cc uses `false`, so a C build needs <stdbool.h>.
#include <stdbool.h>
#endif

// Everything below has C linkage, as in the reference uvm_dpi.cc: SV
// resolves DPI imports/exports by C name, and the UVM sources reference
// SV exports (m__uvm_report_dpi, uvm_polling_value_change_notify) via
// plain extern declarations that would be mangled otherwise.
#ifdef __cplusplus
extern "C" {
#endif

// Runtime-resolved DPI helpers: redirecting m_uvm_report_dpi / int_str_max to
// these shims keeps this object free of link-time references to _svuvm.so, so
// it can be loaded before that library (see uvm_dpi_rt.h).
#include "uvm_dpi_rt.h"

// Stable interface declarations, identical on every version: no probing, no
// -D flags.
#include "uvm_dpi.h"

// Redirect every DPI report/max call site (in uvm_regex.cc and below) to the
// runtime shims. Defined AFTER uvm_dpi.h so its declarations stay untouched.
#define m_uvm_report_dpi uvm_dpi_rt_report
#define int_str_max      uvm_dpi_rt_int_str_max

// Forward declaration: uvm_dpi.h omits this prototype; without it g++ would
// mangle the symbol and the SV dlsym lookup would fail.
unsigned char uvm_re_compexecfree(const char* re, const char* str,
                                   unsigned char deglob, int* exec_ret);

// uvm_common.c / uvm_svcmd_dpi.c are never included here: compat's weak
// symbols are already inside _svuvm.so, while the tested uvm_svcmd_dpi.c stays
// a separate extern "C" TU. 1.1d's no-arg uvm_dpi_get_next_arg_c() would
// clash with inc/uvm_dpi.h in a single TU.
// Pre-1.1 (1.0p1) ships a C++ uvm_regex.cc with its own extern "C" wrappers;
// including it here would make every <iostream>/<map> template "have C
// linkage". sim_runner detects that shape and compiles it as its own TU.
#ifndef UVM_REGEX_STANDALONE
#include "uvm_regex.cc"
#endif

// uvm_hdl_polling.c ships with 2020-3.2 but is absent from 2017-1.0.
// sim_runner defines UVM_HDL_POLLING when the file exists; its report calls
// are redirected by the shim macros above.
#ifdef UVM_HDL_POLLING
#include "uvm_hdl_polling.c"
#endif


#ifdef __cplusplus
}  // extern "C"
#endif
