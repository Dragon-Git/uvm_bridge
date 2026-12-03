// Standard IEEE 1800 VPI implementation of the UVM HDL backdoor.
// Six uvm_hdl_* exports, built as an independent TU (see sim_runner).
// Errors go through the runtime report shim in uvm_dpi_rt.h, which resolves
// m_uvm_report_dpi at call time and leaves no link-time reference behind.

#include "svdpi.h"
#include "vpi_user.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>

#ifdef __cplusplus
extern "C" {
#endif

#include "uvm_dpi.h"      /* M_UVM_ERROR / M_UVM_NONE and the six prototypes */
#include "uvm_dpi_rt.h"   /* runtime-resolved report channel */

/* 4096 words = 131072 bits; bounds the stack array shared by get/set. */
#define UVM_VPI_VECVAL_MAX_WORDS 4096

static char m_uvm_temp_print_buffer[1024];

/* Report the backdoor diagnostic through the runtime shim: if a UVM report
 * implementation is present in the global scope it is used, otherwise a
 * local stderr fallback keeps this object free of any link-time dependency. */
static void m_uvm_error(const char *id, const char *msg, ...) {
  va_list argptr;
  va_start(argptr, msg);
  vsnprintf(m_uvm_temp_print_buffer, sizeof(m_uvm_temp_print_buffer), msg, argptr);
  va_end(argptr);
  uvm_dpi_rt_report(M_UVM_ERROR, (char *)id, &m_uvm_temp_print_buffer[0], M_UVM_NONE,
                    (char *)__FILE__, __LINE__);
}

static int UVM_HDL_MAX_WIDTH = 0;
static int uvm_hdl_max_width(void) {
  if (!UVM_HDL_MAX_WIDTH) {
    vpiHandle ms = vpi_handle_by_name((PLI_BYTE8 *)"uvm_pkg::UVM_HDL_MAX_WIDTH", 0);
    if (ms == 0) {
      UVM_HDL_MAX_WIDTH = 1024;  /* parameter not visible: UVM's SV-side default */
    } else {
      s_vpi_value value_s = {vpiIntVal, {0}};
      vpi_get_value(ms, &value_s);
      UVM_HDL_MAX_WIDTH = value_s.value.integer;
      vpi_release_handle(ms);
      if (UVM_HDL_MAX_WIDTH <= 0) UVM_HDL_MAX_WIDTH = 1024;
    }
  }
  return UVM_HDL_MAX_WIDTH;
}

/* deposit/force: read-modify-write; release: vector/suppress format. */
static int uvm_hdl_set_vlog(char *path, p_vpi_vecval value, PLI_INT32 flag) {
  vpiHandle r;
  vpiHandle returnHandle;
  s_vpi_value value_s = {vpiVectorVal, {0}};
  s_vpi_time time_s = {vpiSimTime, 0, 0, 0.0};
  s_vpi_vecval cur[UVM_VPI_VECVAL_MAX_WORDS];
  PLI_INT32 size;
  int i, chunks;
  static int s_maxsize = -1;

  if (path == NULL || path[0] == '\0') {
    m_uvm_error("UVM/DPI/VLOG_PUT", "NULL or empty HDL path passed to uvm_hdl_set_vlog");
    return 0;
  }
  r = vpi_handle_by_name(path, 0);
  if (r == 0) {
    m_uvm_error("UVM/DPI/VLOG_PUT",
                "set: unable to locate hdl path (%s)\n Either the name is incorrect, "
                "or you may not have PLI/ACC visibility to that name", path);
    return 0;
  }
  if (value == NULL && flag != vpiReleaseFlag) {
    m_uvm_error("UVM/DPI/VLOG_PUT",
                "NULL value pointer passed for hdl path '%s' in non-release operation", path);
    vpi_release_handle(r);
    return 0;
  }

  if (s_maxsize == -1) s_maxsize = uvm_hdl_max_width();
  size = vpi_get(vpiSize, r);
  if (size <= 0) {
    m_uvm_error("UVM/DPI/VLOG_PUT", "hdl path '%s' has non-positive vpiSize %0d", path, size);
    vpi_release_handle(r);
    return 0;
  }
  chunks = (size - 1) / 32 + 1;
  if (chunks > UVM_VPI_VECVAL_MAX_WORDS) {
    m_uvm_error("UVM/DPI/VLOG_PUT",
                "hdl path '%s' needs %0d words, exceeding the %0d-word limit",
                path, chunks, UVM_VPI_VECVAL_MAX_WORDS);
    vpi_release_handle(r);
    return 0;
  }
  if (size > s_maxsize) {
    m_uvm_error("UVM/DPI/VLOG_PUT",
                "hdl path '%s' is %0d bits, but the maximum size is %0d.  "
                "You can increase the maximum via a compile-time flag: "
                "+define+UVM_HDL_MAX_WIDTH=<value>", path, size, s_maxsize);
    vpi_release_handle(r);
    return 0;
  }

  if (flag == vpiReleaseFlag) {
    /* vpiVectorVal writes back the restored value; vpiSuppressVal for a pure
     * release. value_s must be non-NULL: vpi_put_value ignores NULL valuep. */
    value_s.format = value ? vpiVectorVal : vpiSuppressVal;
    value_s.value.vector = value;
  } else {
    /* vpi_get_value storage is valid only until the next get; copy to cur[]
     * before modifying so high words are not cleared. */
    memset(cur, 0, sizeof(cur));
    value_s.format = vpiVectorVal;
    value_s.value.vector = NULL;
    vpi_get_value(r, &value_s);
    if (value_s.format == vpiVectorVal && value_s.value.vector != NULL) {
      memcpy(cur, value_s.value.vector, (size_t)chunks * sizeof(s_vpi_vecval));
    }
    for (i = 0; i < chunks; ++i) {
      cur[i].aval = value[i].aval;
      cur[i].bval = value[i].bval;
    }
    value_s.format = vpiVectorVal;
    value_s.value.vector = cur;
  }

  returnHandle = vpi_put_value(r, &value_s, &time_s, flag);
  /* IEEE 1800 does not require a non-NULL return unless vpiReturnEvent was
   * requested: some kernels return NULL on a successful write. Decide by
   * reading the value back instead of trusting the return value or hard-coding
   * a simulator name. For a pure release there is no written vector to check. */
  if (returnHandle == 0 && flag != vpiReleaseFlag && value != NULL) {
    s_vpi_value rb = {vpiVectorVal, {0}};
    int ok = 1, j;
    rb.value.vector = NULL;
    vpi_get_value(r, &rb);
    if (rb.format == vpiVectorVal && rb.value.vector != NULL) {
      for (j = 0; j < chunks; ++j) {
        if (rb.value.vector[j].aval != value[j].aval ||
            rb.value.vector[j].bval != value[j].bval) { ok = 0; break; }
      }
    } else {
      ok = 0;
    }
    if (!ok) {
      vpi_release_handle(r);
      m_uvm_error("UVM/DPI/VLOG_PUT",
                  "failed to set hdl path '%s'. Common reasons include a signal having an "
                  "unsupported type, such as a real or a string, or attempting to force a signal "
                  "that is not marked as /*verilator forceable*/", path);
      return 0;
    }
  }
  /* read back the restored value written by vpi_put_value; skip for pure release. */
  if (flag == vpiReleaseFlag && value != NULL && value_s.value.vector != NULL) {
    for (i = 0; i < chunks; ++i) {
      value[i] = value_s.value.vector[i];
    }
  }
  vpi_release_handle(r);
  return 1;
}

/* vpi_get_value -> memcpy back to caller. */
static int uvm_hdl_get_vlog(char *path, p_vpi_vecval value) {
  vpiHandle r;
  s_vpi_value value_s = {vpiVectorVal, {0}};
  PLI_INT32 size;
  int chunks;
  static int s_maxsize = -1;

  if (path == NULL || path[0] == '\0') {
    m_uvm_error("UVM/DPI/VLOG_GET", "NULL or empty HDL path passed to uvm_hdl_get_vlog");
    return 0;
  }
  r = vpi_handle_by_name(path, 0);
  if (r == 0) {
    m_uvm_error("UVM/DPI/VLOG_GET",
                "unable to locate hdl path (%s)\n Either the name is incorrect, or you "
                "may not have PLI/ACC visibility to that name", path);
    return 0;
  }
  if (value == NULL) {
    m_uvm_error("UVM/DPI/VLOG_GET", "NULL value pointer passed for hdl path '%s'", path);
    vpi_release_handle(r);
    return 0;
  }

  if (s_maxsize == -1) s_maxsize = uvm_hdl_max_width();
  size = vpi_get(vpiSize, r);
  if (size <= 0) {
    m_uvm_error("UVM/DPI/VLOG_GET", "hdl path '%s' has non-positive vpiSize %0d", path, size);
    vpi_release_handle(r);
    return 0;
  }
  chunks = (size - 1) / 32 + 1;
  if (chunks > UVM_VPI_VECVAL_MAX_WORDS) {
    m_uvm_error("UVM/DPI/VLOG_GET",
                "hdl path '%s' needs %0d words, exceeding the %0d-word limit",
                path, chunks, UVM_VPI_VECVAL_MAX_WORDS);
    vpi_release_handle(r);
    return 0;
  }
  if (size > s_maxsize) {
    m_uvm_error("UVM/DPI/VLOG_GET",
                "hdl path '%s' is %0d bits, but the maximum size is %0d.  "
                "You can increase the maximum via a compile-time flag: "
                "+define+UVM_HDL_MAX_WIDTH=<value>", path, size, s_maxsize);
    vpi_release_handle(r);
    return 0;
  }

  value_s.format = vpiVectorVal;
  value_s.value.vector = NULL;
  vpi_get_value(r, &value_s);
  if (value_s.format != vpiVectorVal || value_s.value.vector == NULL) {
    m_uvm_error("UVM/DPI/VLOG_GET",
                "failed to get value for hdl path '%s'. Common reasons include a signal having an "
                "unsupported type, such as a real or a string", path);
    vpi_release_handle(r);
    return 0;
  }
  memcpy(value, value_s.value.vector, (size_t)chunks * sizeof(s_vpi_vecval));
  vpi_release_handle(r);
  return 1;
}

/* The six DPI exports (C linkage, unmangled). */

int uvm_hdl_check_path(char *path) {
  vpiHandle handle;
  int found;
  if (path == NULL || path[0] == '\0') {
    m_uvm_error("UVM/DPI/VLOG_CHECK", "NULL or empty HDL path passed to uvm_hdl_check_path");
    return 0;
  }
  handle = vpi_handle_by_name(path, 0);
  found = (handle != 0);
  if (handle) vpi_release_handle(handle);
  return found;
}

int uvm_hdl_read(char *path, p_vpi_vecval value) { return uvm_hdl_get_vlog(path, value); }
int uvm_hdl_deposit(char *path, p_vpi_vecval value) { return uvm_hdl_set_vlog(path, value, vpiNoDelay); }
int uvm_hdl_force(char *path, p_vpi_vecval value) { return uvm_hdl_set_vlog(path, value, vpiForceFlag); }
int uvm_hdl_release(char *path) { return uvm_hdl_set_vlog(path, NULL, vpiReleaseFlag); }

int uvm_hdl_release_and_read(char *path, p_vpi_vecval value) {
  return uvm_hdl_set_vlog(path, value, vpiReleaseFlag);
}

#ifdef __cplusplus
}  /* extern "C" */
#endif
