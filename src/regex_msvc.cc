//----------------------------------------------------------------------
// POSIX <regex.h> compatibility implementation for MSVC.
//
// MSVC does not ship the POSIX regex API.  This file implements the small
// subset used by uvm-verilator/src/dpi/uvm_regex.cc on top of C++ std::regex.
// It is compiled only when _MSC_VER is defined, or when the test macro
// UVM_BRIDGE_FORCE_STD_REGEX is defined (for non-MSVC local verification).
//----------------------------------------------------------------------

#include <regex.h>  // inc/regex.h shim, found through -Iinc

#if defined(_MSC_VER) || defined(UVM_BRIDGE_FORCE_STD_REGEX)

#include <cstring>
#include <new>
#include <regex>
#include <string>

extern "C" {

int regcomp(regex_t* preg, const char* regex, int cflags) {
    if (preg == nullptr || regex == nullptr) {
        return 1;
    }

    // The caller owns the regex_t storage (it may come from malloc()), so
    // initialize every field explicitly before doing anything else.
    preg->impl = nullptr;
    preg->cflags = cflags;
    preg->error[0] = '\0';

    try {
        std::regex::flag_type flags = std::regex::extended;
        if (cflags & REG_ICASE) {
            flags |= std::regex::icase;
        }
        // std::regex always keeps capture groups; REG_NOSUB is honoured by
        // regexec(), which simply skips filling pmatch[] for such patterns.
        std::regex* compiled = new std::regex(regex, flags);
        preg->impl = compiled;
        return 0;
    } catch (const std::regex_error& error) {
        std::strncpy(preg->error, error.what(), sizeof(preg->error) - 1);
        preg->error[sizeof(preg->error) - 1] = '\0';
        return 1;
    } catch (...) {
        std::strncpy(preg->error, "regcomp: unexpected exception",
                     sizeof(preg->error) - 1);
        preg->error[sizeof(preg->error) - 1] = '\0';
        return 1;
    }
}

int regexec(const regex_t* preg, const char* string, size_t nmatch,
            regmatch_t pmatch[], int eflags) {
    if (preg == nullptr || preg->impl == nullptr || string == nullptr) {
        return REG_NOMATCH;
    }

    try {
        const std::regex* compiled = static_cast<const std::regex*>(preg->impl);

        std::regex_constants::match_flag_type flags =
            std::regex_constants::match_default;
        if (eflags & REG_NOTBOL) {
            flags |= std::regex_constants::match_not_bol;
        }
        if (eflags & REG_NOTEOL) {
            flags |= std::regex_constants::match_not_eol;
        }

        std::cmatch match;
        if (!std::regex_search(string, match, *compiled, flags)) {
            return REG_NOMATCH;
        }

        // POSIX REG_NOSUB means the caller does not request subexpressions.
        if ((preg->cflags & REG_NOSUB) != 0 || nmatch == 0 ||
            pmatch == nullptr) {
            return 0;
        }

        // pmatch[0] covers the whole match; subsequent entries cover capture
        // groups.  Unavailable groups are reported as (-1, -1), as POSIX does.
        for (size_t i = 0; i < nmatch; ++i) {
            if (i < match.size() && match[i].matched) {
                pmatch[i].rm_so =
                    static_cast<regoff_t>(match[i].first - string);
                pmatch[i].rm_eo =
                    static_cast<regoff_t>(match[i].second - string);
            } else {
                pmatch[i].rm_so = -1;
                pmatch[i].rm_eo = -1;
            }
        }
        return 0;
    } catch (...) {
        return REG_NOMATCH;
    }
}

void regfree(regex_t* preg) {
    if (preg == nullptr || preg->impl == nullptr) {
        return;
    }
    try {
        std::regex* compiled = static_cast<std::regex*>(preg->impl);
        delete compiled;
        preg->impl = nullptr;
        preg->error[0] = '\0';
    } catch (...) {
        // Destroying std::regex must not throw; never let anything escape
        // across the extern "C" boundary regardless.
        preg->impl = nullptr;
    }
}

size_t regerror(int errcode, const regex_t* preg, char* errbuf,
                size_t errbuf_size) {
    const char* message = "Success";
    if (errcode != 0) {
        if (preg != nullptr && preg->error[0] != '\0') {
            message = preg->error;
        } else {
            message = "Invalid regular expression";
        }
    }

    const size_t length = std::strlen(message);
    if (errbuf != nullptr && errbuf_size > 0) {
        const size_t copied = (length < errbuf_size - 1)
                                  ? length
                                  : errbuf_size - 1;
        std::memcpy(errbuf, message, copied);
        errbuf[copied] = '\0';
    }
    // POSIX returns the buffer size required, including the terminating NUL.
    return length + 1;
}

}  // extern "C"

#endif  // defined(_MSC_VER) || defined(UVM_BRIDGE_FORCE_STD_REGEX)
