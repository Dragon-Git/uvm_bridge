//----------------------------------------------------------------------
// MSVC compatibility shims for Verilator-generated models.
//
// This file closes two *unrelated* link-time gaps that only exist on
// Windows, because the Linux toolchain (GCC/glibc) supplies both pieces:
//
//  1) dirname()  -- POSIX <libgen.h> API used by the DPI import wrapper
//     Verilator generates for python_bridge_pkg.sv:
//
//         import "DPI-C" pure function string dirname(string file_path);
//
//     glibc provides dirname() and -lc links it automatically.  The MSVC
//     CRT has no dirname(), so the wrapper's undefined `dirname` yields
//     LNK2019.  Verilator declares it (verified from generated sources) as
//
//         extern "C" const char* dirname(const char* file_path);
//
//     We match that declaration exactly.  In particular we do *not* adopt
//     the POSIX in-place `char* dirname(char*)` signature: the wrapper
//     passes std::string::c_str(), which must not be written to.
//
//  2) vlog_startup_routines -- Verilator's generated --main/--binary
//     Vtop__main.cpp declares
//
//         extern "C" void (*vlog_startup_routines[])() VL_ATTR_WEAK;
//
//     VL_ATTR_WEAK is __attribute__((weak)) with GCC, so on Linux the
//     symbol may stay undefined and main() sees 0.  With MSVC it expands
//     to nothing, turning the same declaration into a *strong* undefined
//     reference -> LNK2019.  We define the empty, NULL-terminated table;
//     main()'s `if (vlog_startup_routines)` loop then stops immediately
//     without invoking any callback, which is semantically equivalent.
//
// Both symbols must use the C linkage: the linker errors name them
// unmangled (`dirname`, `vlog_startup_routines`).
//
// Compiled only when _MSC_VER is defined, alongside regex_msvc.cc.  On
// non-MSVC compilers this translation unit is intentionally empty.
//----------------------------------------------------------------------

#if defined(_MSC_VER)

#include <algorithm>
#include <cstring>
#include <stdlib.h>  // _splitpath_s
#include <string>
#include <vector>

extern "C" {

const char* dirname(const char* path) {
    // Verilator --timing may run DPI imports on worker threads, so the
    // returned buffer is thread_local.  The generated wrapper copies the
    // string immediately (VL_CVT_N_CSTR), so the next call on the same
    // thread may safely reuse it.
    static thread_local std::string result;

    if (path == nullptr || *path == '\0') {
        result = ".";
        return result.c_str();
    }

    const std::string original(path);
    std::string trimmed(original);
    const auto is_separator = [](char c) { return c == '/' || c == '\\'; };

    // POSIX dirname() removes trailing slashes before locating the parent.
    // Keep one leading slash when the whole path is separators.
    while (trimmed.size() > 1 && is_separator(trimmed.back())) {
        trimmed.pop_back();
    }

    const bool all_separators =
        std::all_of(trimmed.begin(), trimmed.end(), is_separator);
    if (all_separators) {
        // glibc returns "//" for exactly two leading slashes and "/"
        // otherwise; POSIX leaves that case implementation-defined.
        const bool double_root = original.size() == 2 &&
                                 is_separator(original[0]) &&
                                 is_separator(original[1]);
        result = double_root ? "//" : "/";
        return result.c_str();
    }

    // _splitpath_s accepts both '/' and '\\' on Windows and reports the
    // directory part including its trailing separator.  Size every output
    // buffer from the input so long paths cannot trigger ERANGE.
    std::vector<char> drive(trimmed.size() + 1);
    std::vector<char> dir(trimmed.size() + 1);
    std::vector<char> fname(trimmed.size() + 1);
    std::vector<char> ext(trimmed.size() + 1);
    if (_splitpath_s(trimmed.c_str(), drive.data(), drive.size(),
                     dir.data(), dir.size(), fname.data(), fname.size(),
                     ext.data(), ext.size()) != 0) {
        result = ".";
        return result.c_str();
    }

    std::string directory(dir.data());
    while (!directory.empty() && is_separator(directory.back())) {
        directory.pop_back();
    }

    std::string prefix(drive.data());
    if (!directory.empty()) {
        prefix += directory;
        result = prefix;
        return result.c_str();
    }

    // No directory component: either a filesystem root or a bare name.
    // POSIX dirname() returns "." for a bare name and the root for a
    // rooted path.
    const bool rooted =
        is_separator(trimmed[0]) ||
        (prefix.size() >= 2 && prefix[1] == ':' && trimmed.size() > 2 &&
         is_separator(trimmed[2]));
    if (rooted) {
        if (prefix.empty()) {
            result = "/";
        } else {
            if (prefix.back() != '\\' && prefix.back() != '/') {
                prefix += '\\';
            }
            result = prefix;
        }
    } else {
        result = prefix.empty() ? "." : prefix;
    }
    return result.c_str();
}

// See file header: MSVC has no weak symbols, so the declaration in
// Vtop__main.cpp is a strong undefined reference without this definition.
void (*vlog_startup_routines[])() = {nullptr};

}  // extern "C"

#endif  // defined(_MSC_VER)
