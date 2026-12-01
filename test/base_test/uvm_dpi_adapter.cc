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

// The stable interface declaration header is always included: zero version
// probing, no -D flags. The seven C symbols referenced by _svuvm.so are now
// weak-defined inside that shared object by its compiled-in compat TU.
#include "uvm_dpi.h"

// Forward declaration: uvm_dpi.h omits this prototype; without it g++ would
// mangle the symbol and the SV dlsym lookup would fail.
unsigned char uvm_re_compexecfree(const char* re, const char* str,
                                   unsigned char deglob, int* exec_ret);

// uvm_common.c / uvm_svcmd_dpi.c are never included here: compat's weak
// symbols are already inside _svuvm.so, while the tested uvm_svcmd_dpi.c stays
// a separate extern "C" TU. 1.1d's no-arg uvm_dpi_get_next_arg_c() would
// clash with inc/uvm_dpi.h in a single TU.
#include "uvm_regex.cc"

// uvm_hdl_polling.c ships with 2020-3.2 but is absent from 2017-1.0.
// sim_runner auto-defines UVM_HDL_POLLING when the file exists.
#ifdef UVM_HDL_POLLING
#ifdef UVM_HDL_NO_REPORT
/* XEZIM: redirect polling's report calls to a local sink so uvm_dpi_xezim.so
 * has no m_uvm_report_dpi reference (would cycle with _svuvm.so). */
static void xezim_polling_no_report(int severity, char *id, char *message,
                                    int verbosity, char *file, int linenum) {
  (void)id; (void)verbosity; (void)file; (void)linenum;
  fprintf(stderr, "UVM/DPI/HDL_POLLING[%d]: %s\n", severity,
          message ? message : "");
}
#define m_uvm_report_dpi xezim_polling_no_report
#endif
#include "uvm_hdl_polling.c"
#ifdef UVM_HDL_NO_REPORT
#undef m_uvm_report_dpi
#endif
#endif


#ifdef __cplusplus
}  // extern "C"
#endif
