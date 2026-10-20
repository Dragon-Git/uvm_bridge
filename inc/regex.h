//----------------------------------------------------------------------
// POSIX <regex.h> compatibility shim for uvm_bridge.
//
// This header lives in inc/ and is reached through `-I<repo>/inc` (already
// passed to every Verilator C++ compile via CXX_CFLAGS in base_test).
//
// On non-MSVC toolchains it transparently forwards to the platform's real
// <regex.h> with #include_next, so existing Linux/macOS builds are unchanged.
//
// On MSVC -- or when UVM_BRIDGE_FORCE_STD_REGEX is defined for local testing
// on a non-MSVC host -- it declares the subset of the POSIX regex API that
// uvm-verilator/src/dpi/uvm_regex.cc uses.  The implementation lives in
// src/regex_msvc.cc and is backed by C++ std::regex.
//
// NOTE: regex_t must stay a POD because uvm_regex.cc allocates it with
// malloc() and never runs a C++ constructor on it.
//----------------------------------------------------------------------

#ifndef UVM_BRIDGE_REGEX_H
#define UVM_BRIDGE_REGEX_H

#include <stddef.h>

#if !defined(_MSC_VER) && !defined(UVM_BRIDGE_FORCE_STD_REGEX)

// Forward to the system-provided POSIX header.  This file is found through
// -Iinc, so #include_next continues the search after inc/ in the include path.
#include_next <regex.h>

#else  // _MSC_VER || UVM_BRIDGE_FORCE_STD_REGEX

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    void* impl;       // Opaque pointer to a heap-allocated std::regex.
    int cflags;       // Flags passed to regcomp().
    char error[256];  // Human-readable message from the last failed regcomp().
} regex_t;

typedef int regoff_t;

typedef struct {
    regoff_t rm_so;  // Offset of the first character in the match.
    regoff_t rm_eo;  // Offset one past the last character in the match.
} regmatch_t;

// Bit masks for the cflags argument of regcomp().
#define REG_EXTENDED 1
#define REG_ICASE 2
#define REG_NOSUB 4
#define REG_NEWLINE 8

// Bit masks for the eflags argument of regexec().  These values intentionally
// overlap with the cflags above, as they do on glibc: they belong to
// different parameter contexts.
#define REG_NOTBOL 1
#define REG_NOTEOL 2

// Return value of regexec() when the string does not match.
#define REG_NOMATCH 1

int regcomp(regex_t* preg, const char* regex, int cflags);
int regexec(const regex_t* preg, const char* string, size_t nmatch,
            regmatch_t pmatch[], int eflags);
void regfree(regex_t* preg);
size_t regerror(int errcode, const regex_t* preg, char* errbuf,
                size_t errbuf_size);

#ifdef __cplusplus
}  // extern "C"
#endif

#endif  // !_MSC_VER && !UVM_BRIDGE_FORCE_STD_REGEX

#endif  // UVM_BRIDGE_REGEX_H
