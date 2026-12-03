// -*- C/C++ -*-
//
// uvm_dpi_rt.h -- runtime-resolved DPI compatibility shim.
//
// The UVM DPI layer calls two helpers that live in _svuvm.so (weak
// m_uvm_report_dpi / int_str_max).  A link-time reference to either makes
// dlopen(RTLD_NOW) fail when this object is loaded before _svuvm.so, which is
// what xezim's --dpi-lib ordering does.
//
// This header resolves both lazily through dlsym(RTLD_DEFAULT, ...):
//   - a real implementation in the global scope at call time is used (identical
//     behaviour to a direct call);
//   - otherwise a local, side-effect-free fallback keeps the DPI layer intact.
// Because the calls go through function pointers obtained at run time, the
// resulting object carries NO undefined reference to either symbol.
//
// Usage: include this header, then (after uvm_dpi.h) redirect call sites:
//     #define m_uvm_report_dpi uvm_dpi_rt_report
//     #define int_str_max      uvm_dpi_rt_int_str_max
// The six uvm_hdl_* exports are not redirected: this repository's
// test/base_test/uvm_hdl_vpi.c provides them.

#ifndef UVM_DPI_RT_H
#define UVM_DPI_RT_H

#include <dlfcn.h>
#include <stdio.h>
#include <limits.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef void (*uvm_dpi_rt_report_fn)(int, char *, char *, int, char *, int);
typedef int  (*uvm_dpi_rt_strmax_fn)(int);

/* Unresolved sentinel is distinct from NULL, so a failed dlsym can be
 * attempted exactly once and then cached as NULL. */
#define UVM_DPI_RT_UNRESOLVED ((void *)1)

static void uvm_dpi_rt_report(int severity, char *id, char *message,
                              int verbosity, char *file, int linenum) {
  static uvm_dpi_rt_report_fn fn =
      (uvm_dpi_rt_report_fn)UVM_DPI_RT_UNRESOLVED;
  if (fn == (uvm_dpi_rt_report_fn)UVM_DPI_RT_UNRESOLVED) {
    fn = (uvm_dpi_rt_report_fn)dlsym(RTLD_DEFAULT, "m_uvm_report_dpi");
  }
  if (fn != NULL) {
    fn(severity, id, message, verbosity, file, linenum);
  } else {
    /* No UVM report implementation in scope: keep diagnostics visible. */
    fprintf(stderr, "UVM/DPI/REPORT[%d] %s: %s\n", severity,
            id ? id : "UVM", message ? message : "");
  }
}

static int uvm_dpi_rt_int_str_max(int radix_bits) {
  static uvm_dpi_rt_strmax_fn fn =
      (uvm_dpi_rt_strmax_fn)UVM_DPI_RT_UNRESOLVED;
  if (fn == (uvm_dpi_rt_strmax_fn)UVM_DPI_RT_UNRESOLVED) {
    fn = (uvm_dpi_rt_strmax_fn)dlsym(RTLD_DEFAULT, "int_str_max");
  }
  if (fn != NULL) {
    return fn(radix_bits);
  }
  /* Local equivalent of uvm_common.c:int_str_max(). */
  {
    int val = INT_MAX, ret = 1;
    while ((val = (val / radix_bits))) ret++;
    return ret;
  }
}

#ifdef __cplusplus
}  /* extern "C" */
#endif

#endif /* UVM_DPI_RT_H */
