/*---------------------------------------------------------------------------
 * uvm_dpi_svcmd.c - UVM svcmd/regex DPI provider inside `_svuvm.so`.
 *
 * PURPOSE
 *   UVM's SystemVerilog side imports twelve C functions.  This translation
 *   unit makes the prebuilt `_svuvm` extension provide them, so a DUT does
 *   not compile the version's own `src/dpi/uvm_svcmd_dpi.c`:
 *
 *     A group  (UVM 1.0p1 / 1.1a / 1.1b - no `uvm_` prefix, no-arg getter)
 *       dpi_get_next_arg_c, dpi_get_tool_name_c, dpi_get_tool_version_c,
 *       dpi_regcomp, dpi_regexec, dpi_regfree
 *     B/C group (UVM 1.1c and newer - `uvm_dpi_` prefix, `int init` getter)
 *       uvm_dpi_get_next_arg_c, uvm_dpi_get_tool_name_c,
 *       uvm_dpi_get_tool_version_c, uvm_dpi_regcomp, uvm_dpi_regexec,
 *       uvm_dpi_regfree
 *
 * WHY EVERY DEFINITION IS WEAK
 *   A DUT may still carry a STRONG definition - a commercial simulator's
 *   `-uvm` bundle, or a user tree that keeps linking `uvm_svcmd_dpi.c`.  The
 *   linker's strong-over-weak rule then selects the DUT's object and these
 *   definitions back off.  Weak also means "no link error" for a DUT that references a name this file
 *   does not happen to export.
 *
 * SELF-CALLS
 *   Once this file exports `dpi_get_next_arg_c`, any direct call to that name
 *   inside its own body would bind to this definition and recurse forever
 *   (measured: the process hangs).  The host is therefore always located at
 *   run time and called through the resulting function pointer.
 *
 * HOST PROBE (three layers, tried in order)
 *   1. dlsym(RTLD_DEFAULT, name).  `dladdr` decides whether the hit belongs to
 *      this shared object; a foreign hit is forwarded.  This covers the normal
 *      cases: the exe exports the symbol, or the simulator's DPI library was
 *      loaded before us.
 *   2. Enumerate the loaded objects' paths, then dlopen() each path and probe
 *      it with dlsym() outside the enumeration callback.  Covers "we were
 *      loaded before the host" and hosts loaded with RTLD_LOCAL, where layer 1
 *      returns this very object.  Paths come from dl_iterate_phdr on Linux (two
 *      phases: the callback only strdup()s paths - calling dlopen inside it
 *      deadlocks on glibc's loader lock) and from the dyld image API on macOS.
 *   3. No host found: implement the function here.
 *
 * ARGUMENT SOURCE AND `-f`
 *   The upstream `uvm_dpi_get_next_arg_c` treats whatever follows `-f` as a
 *   `char **` that VPI has already expanded, which is true for commercial
 *   simulators but NOT for Verilator: its `vpi_get_vlog_info` returns the raw
 *   command line, so following `-f` is a file name string and dereferencing it
 *   as an array segfaults.  Each `-f`/`-F` successor is therefore tested with
 *   fopen(): readable -> parse the file and expand it recursively, otherwise
 *   -> treat it as a VPI sub-array and copy its elements, KEEPING the first
 *   element (upstream 1.2's `walk_level` does `++n` and silently drops it).
 *   Tokens are returned flat, without upstream's "__-f__" nesting markers.
 *
 *   When `vpi_get_vlog_info` cannot be resolved (pure Python process, or a host
 *   that keeps it out of the dynamic symbol table) `/proc/self/cmdline` is the
 *   fallback on Linux; it carries the same `-f` shape.  macOS has no procfs,
 *   so that case simply yields no arguments there.
 *
 * `init` ON THE B GROUP
 *   UVM 1.1c/1.1d's SystemVerilog calls the getter with NO arguments while the
 *   C export takes `int init`, so the callee reads whatever the caller left in
 *   `edi` (measured: 1, 0x12345678, -724211952).  Reset is therefore driven by
 *   "not built yet", "init == 1" (the documented 1.2 meaning) and "the previous
 *   pass returned NULL", never by a bare `if (init)`.
 *
 * SCOPE
 *   Not here: the `uvm_hdl_*` backdoor (`test/base_test/uvm_hdl_vpi.c`) and
 *   `uvm_re_*` / `uvm_glob_to_re` (UVM's own `uvm_regex.cc`).
 *---------------------------------------------------------------------------*/

#if defined(__linux__)
#define _GNU_SOURCE /* dl_iterate_phdr, RTLD_NOLOAD */
#endif

#ifdef _WIN32
#include <windows.h>
#include <stddef.h>
#include <stdint.h>

/* Same dlfcn shim pattern as svuvm.cpp: GetProcAddress cannot do POSIX
 * global-scope search, so RTLD_DEFAULT is NULL and layer 1 finds nothing.
 * Host-probe semantics stay unchanged; this only unblocks MSVC compilation. */
#ifndef RTLD_DEFAULT
#define RTLD_DEFAULT NULL
#endif
#define RTLD_NOW 2
static void *dlopen(const char *filename, int flags) {
  (void)flags;
  if (filename == NULL) {
    return (void *)GetModuleHandle(NULL);
  }
  return (void *)LoadLibraryA(filename);
}
static void *dlsym(void *handle, const char *symbol) {
  return (void *)GetProcAddress((HMODULE)handle, symbol);
}
static int dlclose(void *handle) {
  return FreeLibrary((HMODULE)handle) ? 0 : -1;
}
typedef struct {
  void *dli_fbase;
} Dl_info;
static int dladdr(const void *addr, Dl_info *info) {
  HMODULE module = NULL;
  if (addr == NULL || info == NULL) {
    return 0;
  }
  if (!GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
                              GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
                          (LPCSTR)(uintptr_t)addr, &module)) {
    return 0;
  }
  info->dli_fbase = (void *)module;
  return 1;
}

/* Follow the Windows regex policy already documented in inc/uvm_dpi.h:
 * the POSIX regex type is disabled, so every compiled handle matches nothing. */
typedef struct {
  int _dummy;
} regex_t;
#define REG_EXTENDED 0
#define REG_NOSUB 0
#define REG_NOMATCH 1
static int regcomp(regex_t *regex, const char *pattern, int cflags) {
  (void)regex;
  (void)pattern;
  (void)cflags;
  return 0;
}
static int regexec(const regex_t *regex, const char *string, size_t nmatch,
                   void *pmatch, int eflags) {
  (void)regex;
  (void)string;
  (void)nmatch;
  (void)pmatch;
  (void)eflags;
  return REG_NOMATCH;
}
static void regfree(regex_t *regex) { (void)regex; }
#else
#include <dlfcn.h>
#if defined(__linux__)
#include <link.h> /* dl_iterate_phdr, struct dl_phdr_info */
#elif defined(__APPLE__)
#include <mach-o/dyld.h> /* _dyld_image_count, _dyld_get_image_name */
#include <stdint.h>      /* uint32_t */
#endif
#include <regex.h>
#endif
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Weak: a DUT-provided strong definition wins at link time.
 * Default visibility: nanobind builds the C++ TUs with hidden visibility, and a
 * hidden symbol would neither satisfy the DUT's undefined reference nor be
 * reachable from the DUT's dlsym() lookup. */
#ifdef _WIN32
/* Windows has no weak symbols or visibility; svuvm.def controls DLL export. */
#define SVUVM_DPI_EXPORT
#else
#define SVUVM_DPI_EXPORT __attribute__((weak, visibility("default")))
#endif

/* Recursion guard for nested `-f` files (`-f a.f` where a.f says `-f a.f`). */
#define SVUVM_F_MAX_DEPTH 32

/*---------------------------------------------------------------------------
 * Layer 1 helper: does this address belong to the shared object we live in?
 *
 * The comparison is `dladdr(...).dli_fbase` against our own base address; a
 * function pointer cannot simply be compared with `&symbol` because the PLT
 * entry and the definition legitimately differ.
 *---------------------------------------------------------------------------*/
static void *svuvm_self_base(void) {
  static void *base = NULL;
  static int resolved = 0;
  if (!resolved) {
    Dl_info info;
    if (dladdr((void *)(size_t)&svuvm_self_base, &info) != 0) {
      base = info.dli_fbase;
    }
    resolved = 1;
  }
  return base;
}

static int svuvm_is_self(const void *addr) {
  Dl_info info;
  if (addr == NULL) {
    return 0;
  }
  if (dladdr(addr, &info) == 0) {
    /* Not in any loaded object: cannot be this one. */
    return 0;
  }
  return info.dli_fbase == svuvm_self_base();
}

/*---------------------------------------------------------------------------
 * Layer 2: collect the paths of the loaded objects, then probe each one.
 *---------------------------------------------------------------------------*/
struct svuvm_paths {
  char **items;
  int count;
  int cap;
};

#if defined(__linux__)
/* Callback contract: allocate and copy only.  No dlopen(), no dlsym(). */
static int svuvm_collect_paths(struct dl_phdr_info *info, size_t size,
                               void *data) {
  struct svuvm_paths *paths = (struct svuvm_paths *)data;
  (void)size;

  if (info->dlpi_name == NULL || info->dlpi_name[0] == '\0') {
    /* The main executable has no name here; layer 1 already sees its
     * exported symbols, and dlopen(NULL) is the last thing we try. */
    return 0;
  }
  if (paths->count == paths->cap) {
    int cap = paths->cap > 0 ? paths->cap * 2 : 16;
    char **grown = (char **)realloc(paths->items, sizeof(char *) * (size_t)cap);
    if (grown == NULL) {
      return 0; /* keep what we have; a short list is still usable */
    }
    paths->items = grown;
    paths->cap = cap;
  }
  {
    char *copy = strdup(info->dlpi_name);
    if (copy != NULL) {
      paths->items[paths->count++] = copy;
    }
  }
  return 0;
}
#endif /* defined(__linux__) */

static void svuvm_free_paths(struct svuvm_paths *paths) {
  int i;
  for (i = 0; i < paths->count; ++i) {
    free(paths->items[i]);
  }
  free(paths->items);
  paths->items = NULL;
  paths->count = 0;
  paths->cap = 0;
}

/* Fill `paths` with the path of every named loaded object.  The enumeration
 * itself only allocates and copies: no dlopen()/dlsym() while the loader is
 * walking its internal list. */
static void svuvm_collect_object_paths(struct svuvm_paths *paths) {
#if defined(__linux__)
  dl_iterate_phdr(svuvm_collect_paths, paths);
#elif defined(__APPLE__)
  uint32_t i;
  uint32_t count = _dyld_image_count();
  for (i = 0; i < count; ++i) {
    const char *name = _dyld_get_image_name(i);
    if (name == NULL || name[0] == '\0') {
      continue; /* no path to dlopen */
    }
    if (paths->count == paths->cap) {
      int cap = paths->cap > 0 ? paths->cap * 2 : 16;
      char **grown =
          (char **)realloc(paths->items, sizeof(char *) * (size_t)cap);
      if (grown == NULL) {
        continue; /* keep what we have; a short list is still usable */
      }
      paths->items = grown;
      paths->cap = cap;
    }
    {
      char *copy = strdup(name);
      if (copy != NULL) {
        paths->items[paths->count++] = copy;
      }
    }
  }
#else
  (void)paths; /* no enumeration on this platform; layers 1 and 3 still apply */
#endif
}

/* Return the host definition of `name`, or NULL when only we provide it. */
static void *svuvm_host_symbol(const char *name) {
  void *found = NULL;
  struct svuvm_paths paths;
  int i;

  /* Phase 0: the common case - somebody earlier in the global scope has it. */
  {
    void *addr = dlsym(RTLD_DEFAULT, name);
    if (addr != NULL && !svuvm_is_self(addr)) {
      return addr;
    }
  }

  /* Phase 1: collect paths. */
  paths.items = NULL;
  paths.count = 0;
  paths.cap = 0;
  svuvm_collect_object_paths(&paths);

  /* Phase 2: probe outside the callback.  On Linux RTLD_NOLOAD cannot run code,
   * so it neither duplicates a mapping nor triggers constructors of a library
   * that is in the process but not yet initialized.  macOS has no RTLD_NOLOAD;
   * dlopen() of an already-loaded image returns the same handle with its
   * reference count incremented, balanced by the dlclose() below. */
  for (i = 0; i < paths.count && found == NULL; ++i) {
#if defined(__linux__)
    void *handle = dlopen(paths.items[i], RTLD_NOW | RTLD_NOLOAD);
#elif defined(__APPLE__)
    void *handle = dlopen(paths.items[i], RTLD_NOW);
#else
    void *handle = NULL;
#endif
    if (handle != NULL) {
      void *addr = dlsym(handle, name);
      dlclose(handle);
      if (addr != NULL && !svuvm_is_self(addr)) {
        found = addr;
      }
    }
  }
  svuvm_free_paths(&paths);
  if (found != NULL) {
    return found;
  }

  /* Last chance: the handle for the running image.  Not dlclose()d - glibc
   * treats the main mapping specially. */
  {
    void *handle = dlopen(NULL, RTLD_NOW);
    if (handle != NULL) {
      void *addr = dlsym(handle, name);
      if (addr != NULL && !svuvm_is_self(addr)) {
        found = addr;
      }
    }
  }
  return found;
}

/*---------------------------------------------------------------------------
 * VPI log info, resolved at run time.
 *
 * `s_vpi_vlog_info` (IEEE 1800) is `{PLI_INT32 argc; char **argv; char
 * *product; char *version;}`.  Declared locally with that layout and resolved
 * through dlsym() rather than including inc/vpi_user.h, so the library keeps
 * no link-time dependency on a simulator.
 *---------------------------------------------------------------------------*/
struct svuvm_vlog_info {
  int argc;
  char **argv;
  char *product;
  char *version;
};

typedef int (*svuvm_vlog_info_fn)(struct svuvm_vlog_info *info);

static svuvm_vlog_info_fn svuvm_vlog_info_entry(void) {
  static svuvm_vlog_info_fn entry = NULL;
  static int resolved = 0;
  if (!resolved) {
    entry = (svuvm_vlog_info_fn)svuvm_host_symbol("vpi_get_vlog_info");
    resolved = 1;
  }
  return entry;
}

static int svuvm_get_vlog_info(struct svuvm_vlog_info *info) {
  svuvm_vlog_info_fn entry;
  memset(info, 0, sizeof(*info));
  entry = svuvm_vlog_info_entry();
  if (entry == NULL) {
    return 0;
  }
  /* A host may implement vpi_get_vlog_info without touching every field, so
   * only trust argc/argv when the call reported success and gave us an array. */
  if (entry(info) == 0 || info->argc < 0 || info->argv == NULL) {
    info->argc = 0;
    info->argv = NULL;
  }
  return 1;
}

/*---------------------------------------------------------------------------
 * Token list: one flat, NUL-terminated-in-count array per getter family.
 *
 * Strings are strdup()ed once and kept for the lifetime of the process: the SV
 * side holds the returned pointers across calls and may hand them to further
 * DPI calls, so nothing here may free them.  A second build (init == 1) only
 * rewinds the cursor; the tokens themselves cannot change while the process
 * runs.
 *---------------------------------------------------------------------------*/
struct svuvm_args {
  char **items;
  int count;
  int cap;
  int pos;
  int built;
};

static void svuvm_args_push(struct svuvm_args *args, const char *text) {
  char *copy;
  if (text == NULL) {
    return;
  }
  if (args->count == args->cap) {
    int cap = args->cap > 0 ? args->cap * 2 : 64;
    char **grown = (char **)realloc(args->items, sizeof(char *) * (size_t)cap);
    if (grown == NULL) {
      return;
    }
    args->items = grown;
    args->cap = cap;
  }
  copy = strdup(text);
  if (copy != NULL) {
    args->items[args->count++] = copy;
  }
}

/* Parse one `-f` file into tokens (quotes, '#' comments, whitespace). */
static void svuvm_parse_argfile(const char *buffer, char ***out_tokens,
                                int *out_count) {
  char **tokens = NULL;
  int count = 0;
  int cap = 0;
  size_t token_cap = 64;
  size_t token_len = 0;
  char *token = (char *)malloc(token_cap);
  int in_token = 0;
  char quote = '\0';
  const char *p = buffer;

  *out_tokens = NULL;
  *out_count = 0;
  if (token == NULL) {
    return;
  }

  while (*p != '\0') {
    char ch = *p;

    if (quote != '\0') {
      if (ch == quote) {
        quote = '\0';
      } else {
        if (token_len + 2 > token_cap) {
          size_t cap2 = token_cap * 2;
          char *grown = (char *)realloc(token, cap2);
          if (grown == NULL) {
            break;
          }
          token = grown;
          token_cap = cap2;
        }
        token[token_len++] = ch;
      }
      ++p;
      continue;
    }

    if (ch == '"' || ch == '\'') {
      quote = ch;
      in_token = 1;
      ++p;
      continue;
    }

    if (ch == '#' && !in_token) {
      /* Comment to end of line, only outside a token: a plusarg may legitimately
       * contain '#'. */
      while (*p != '\0' && *p != '\n') {
        ++p;
      }
      continue;
    }

    if (ch == ' ' || ch == '\t' || ch == '\n' || ch == '\r') {
      if (in_token) {
        char *copy = (char *)malloc(token_len + 1);
        if (copy != NULL) {
          memcpy(copy, token, token_len);
          copy[token_len] = '\0';
          if (count == cap) {
            int cap2 = cap > 0 ? cap * 2 : 16;
            char **grown = (char **)realloc(tokens, sizeof(char *) * (size_t)cap2);
            if (grown != NULL) {
              tokens = grown;
              cap = cap2;
            }
          }
          if (count < cap) {
            tokens[count++] = copy;
          } else {
            free(copy);
          }
        }
        token_len = 0;
        in_token = 0;
      }
      ++p;
      continue;
    }

    if (token_len + 2 > token_cap) {
      size_t cap2 = token_cap * 2;
      char *grown = (char *)realloc(token, cap2);
      if (grown == NULL) {
        break;
      }
      token = grown;
      token_cap = cap2;
    }
    token[token_len++] = ch;
    in_token = 1;
    ++p;
  }

  if (in_token && token_len > 0) {
    char *copy = (char *)malloc(token_len + 1);
    if (copy != NULL) {
      memcpy(copy, token, token_len);
      copy[token_len] = '\0';
      if (count == cap) {
        int cap2 = cap > 0 ? cap * 2 : 16;
        char **grown = (char **)realloc(tokens, sizeof(char *) * (size_t)cap2);
        if (grown != NULL) {
          tokens = grown;
          cap = cap2;
        }
      }
      if (count < cap) {
        tokens[count++] = copy;
      } else {
        free(copy);
      }
    }
  }

  free(token);
  *out_tokens = tokens;
  *out_count = count;
}

static void svuvm_walk_argv(struct svuvm_args *args, int argc, char **argv,
                            int depth);

/* Expand one `-f` file.  Unreadable paths are ignored here: the caller already
 * used a successful fopen() as the test for "this really is a file". */
static void svuvm_load_argfile(struct svuvm_args *args, const char *path,
                               int depth) {
  FILE *file;
  char *buffer = NULL;
  size_t cap = 4096;
  size_t len = 0;
  char **tokens = NULL;
  int count = 0;

  if (depth > SVUVM_F_MAX_DEPTH) {
    return;
  }
  file = fopen(path, "rb");
  if (file == NULL) {
    return;
  }

  buffer = (char *)malloc(cap);
  if (buffer != NULL) {
    for (;;) {
      size_t got;
      if (len + 1 >= cap) {
        size_t cap2 = cap * 2;
        char *grown = (char *)realloc(buffer, cap2);
        if (grown == NULL) {
          break;
        }
        buffer = grown;
        cap = cap2;
      }
      got = fread(buffer + len, 1, cap - len - 1, file);
      if (got == 0) {
        break;
      }
      len += got;
    }
    buffer[len] = '\0';
  }
  fclose(file);

  if (buffer != NULL) {
    svuvm_parse_argfile(buffer, &tokens, &count);
    svuvm_walk_argv(args, count, tokens, depth + 1);
    {
      int i;
      for (i = 0; i < count; ++i) {
        free(tokens[i]);
      }
    }
    free(tokens);
    free(buffer);
  }
}

/* Copy argv into the token list, expanding `-f`/`-F` recursively. */
static void svuvm_walk_argv(struct svuvm_args *args, int argc, char **argv,
                            int depth) {
  int i;
  if (argv == NULL) {
    return;
  }
  for (i = 0; i < argc; ++i) {
    const char *entry = argv[i];
    if (entry == NULL) {
      break;
    }
    if (strcmp(entry, "-f") != 0 && strcmp(entry, "-F") != 0) {
      svuvm_args_push(args, entry);
      continue;
    }
    if (i + 1 >= argc) {
      svuvm_args_push(args, entry);
      continue;
    }

    /* `-f` successor: a readable file (Verilator and every command line that
     * was never expanded) or an already-expanded VPI sub-array (commercial
     * simulators).  A file-name string tested as a pointer array would fault,
     * hence the fopen() probe rather than a cast. */
    {
      const char *next = argv[i + 1];
      FILE *probe = (next != NULL) ? fopen(next, "rb") : NULL;
      if (probe != NULL) {
        fclose(probe);
        svuvm_load_argfile(args, next, depth);
      } else if (next != NULL) {
        char **sub = (char **)next;
        int k;
        for (k = 0; sub[k] != NULL; ++k) {
          svuvm_args_push(args, sub[k]);
        }
      }
    }
    ++i; /* consume the argument that followed -f/-F */
  }
}

/* Fallback source: our own command line. */
static void svuvm_walk_cmdline(struct svuvm_args *args) {
  FILE *file = fopen("/proc/self/cmdline", "rb");
  char *buffer;
  size_t cap = 4096;
  size_t len = 0;
  char **argv;
  int argc = 0;
  int cap_args = 32;
  size_t offset;

  if (file == NULL) {
    return;
  }
  buffer = (char *)malloc(cap);
  if (buffer == NULL) {
    fclose(file);
    return;
  }
  for (;;) {
    size_t got;
    if (len + 1 >= cap) {
      size_t cap2 = cap * 2;
      char *grown = (char *)realloc(buffer, cap2);
      if (grown == NULL) {
        break;
      }
      buffer = grown;
      cap = cap2;
    }
    got = fread(buffer + len, 1, cap - len - 1, file);
    if (got == 0) {
      break;
    }
    len += got;
  }
  fclose(file);
  buffer[len] = '\0';

  argv = (char **)malloc(sizeof(char *) * (size_t)cap_args);
  if (argv == NULL) {
    free(buffer);
    return;
  }
  for (offset = 0; offset < len;) {
    char *entry = buffer + offset;
    size_t entry_len = strlen(entry);
    offset += entry_len + 1;
    if (argc == cap_args) {
      int cap2 = cap_args * 2;
      char **grown = (char **)realloc(argv, sizeof(char *) * (size_t)cap2);
      if (grown == NULL) {
        break;
      }
      argv = grown;
      cap_args = cap2;
    }
    /* /proc/self/cmdline is NUL-separated, so every entry is already a C
     * string. */
    argv[argc++] = entry;
    if (entry_len == 0 && offset >= len) {
      break;
    }
  }
  svuvm_walk_argv(args, argc, argv, 0);
  free(argv);
  free(buffer);
}

/* Build the token list once, preferring VPI's view of the command line. */
static void svuvm_args_build(struct svuvm_args *args) {
  struct svuvm_vlog_info info;
  if (args->built) {
    return;
  }
  args->built = 1;
  args->pos = 0;
  if (svuvm_get_vlog_info(&info)) {
    svuvm_walk_argv(args, info.argc, info.argv, 0);
    return;
  }
  svuvm_walk_cmdline(args);
}

/* Cursor semantics shared by both getter families:
 *   - a not-yet-built list is built on the first call whatever `init` says
 *     (1.1c/1.1d pass garbage there);
 *   - `init == 1` restarts the pass (the documented UVM 1.2 meaning);
 *   - NULL ends the pass and rewinds, so a caller that reads until NULL (every
 *     1.1x SV side) works without an explicit restart. */
static const char *svuvm_next_arg(struct svuvm_args *args, int init) {
  svuvm_args_build(args);
  if (init == 1) {
    args->pos = 0;
  }
  if (args->pos >= args->count) {
    args->pos = 0;
    return NULL;
  }
  return args->items[args->pos++];
}

/* One cursor per name group: an A-group call must not rewind a B-group pass or
 * vice versa. */
static struct svuvm_args svuvm_args_a = {NULL, 0, 0, 0, 0};
static struct svuvm_args svuvm_args_b = {NULL, 0, 0, 0, 0};

/*---------------------------------------------------------------------------
 * Tool name / version.
 *
 * Order: host definition -> VPI `product`/`version` -> "svuvm"/"0".  The
 * fallbacks live in writable static storage so the `char *` return type of the
 * UVM prototypes stays honest even for a caller that ignores const-ness.
 *---------------------------------------------------------------------------*/
static char *svuvm_tool_field(int want_version) {
  struct svuvm_vlog_info info;
  static char name_fallback[] = "svuvm";
  static char version_fallback[] = "0";

  if (svuvm_get_vlog_info(&info)) {
    char *value = want_version ? info.version : info.product;
    if (value != NULL && value[0] != '\0') {
      return value;
    }
  }
  return want_version ? version_fallback : name_fallback;
}

/*---------------------------------------------------------------------------
 * Cached host lookups.
 *
 * A probe can be expensive (the phdr scan opens every loaded object), and the
 * getters/regex bridges sit in code paths that are called repeatedly, so each
 * name is resolved once.  `(void *)1` is the "probed, not found" sentinel, which
 * keeps it distinguishable from "not probed yet" (NULL).
 *---------------------------------------------------------------------------*/
static void *svuvm_cached_symbol(void **cache, const char *name) {
  if (*cache == NULL) {
    *cache = svuvm_host_symbol(name);
    if (*cache == NULL) {
      *cache = (void *)(size_t)1;
    }
  }
  return *cache == (void *)(size_t)1 ? NULL : *cache;
}

/*---------------------------------------------------------------------------
 * POSIX regex bridge.
 *
 * Same contract as UVM's `uvm_svcmd_dpi.c`: the handle is a malloc()ed
 * `regex_t` compiled with REG_NOSUB|REG_EXTENDED, NULL means "compile failed",
 * a NULL handle matches nothing (return 1), and the handle is regfree()d plus
 * released.  Forwarding to a host definition keeps the allocator pairing
 * consistent whenever the host is present.
 *---------------------------------------------------------------------------*/
typedef regex_t *(*svuvm_regcomp_fn)(const char *pattern);
typedef int (*svuvm_regexec_fn)(regex_t *re, const char *str);
typedef void (*svuvm_regfree_fn)(regex_t *re);

static regex_t *svuvm_regex_compile(const char *pattern) {
  regex_t *re;
  if (pattern == NULL) {
    return NULL;
  }
  re = (regex_t *)malloc(sizeof(regex_t));
  if (re == NULL) {
    return NULL;
  }
  if (regcomp(re, pattern, REG_NOSUB | REG_EXTENDED) != 0) {
    free(re);
    return NULL;
  }
  return re;
}

static int svuvm_regex_exec(regex_t *re, const char *str) {
  if (re == NULL || str == NULL) {
    return 1;
  }
  return (int)regexec(re, str, (size_t)0, NULL, 0);
}

static void svuvm_regex_free(regex_t *re) {
  if (re == NULL) {
    return;
  }
  regfree(re);
  free(re);
}

/* Three forwarding shells, one per operation, shared by both name groups.  The
 * probe result is cached per (operation, name) pair: `regcomp`/`regexec` sit in
 * UVM's hot matching path, and while layer 1 is a cheap dlsym, the phdr scan is
 * only worth paying once. */
static regex_t *svuvm_forward_regcomp(void **cache, const char *name,
                                     const char *pattern) {
  void *host = svuvm_cached_symbol(cache, name);
  if (host != NULL) {
    return ((svuvm_regcomp_fn)host)(pattern);
  }
  return svuvm_regex_compile(pattern);
}

static int svuvm_forward_regexec(void **cache, const char *name, regex_t *re,
                                 const char *str) {
  void *host = svuvm_cached_symbol(cache, name);
  if (host != NULL) {
    return ((svuvm_regexec_fn)host)(re, str);
  }
  return svuvm_regex_exec(re, str);
}

static void svuvm_forward_regfree(void **cache, const char *name, regex_t *re) {
  void *host = svuvm_cached_symbol(cache, name);
  if (host != NULL) {
    ((svuvm_regfree_fn)host)(re);
    return;
  }
  svuvm_regex_free(re);
}

typedef const char *(*svuvm_next_arg_void_fn)(void);
typedef const char *(*svuvm_next_arg_int_fn)(int init);

/*===========================================================================
 * A group: UVM 1.0p1 / 1.1a / 1.1b.  Six exported names, no `uvm_` prefix.
 *=========================================================================*/

SVUVM_DPI_EXPORT const char *dpi_get_next_arg_c(void) {
  static void *host = NULL;
  void *addr = svuvm_cached_symbol(&host, "dpi_get_next_arg_c");
  if (addr != NULL) {
    return ((svuvm_next_arg_void_fn)addr)();
  }
  return svuvm_next_arg(&svuvm_args_a, 0);
}

SVUVM_DPI_EXPORT char *dpi_get_tool_name_c(void) {
  static void *host = NULL;
  void *addr = svuvm_cached_symbol(&host, "dpi_get_tool_name_c");
  if (addr != NULL) {
    return ((char *(*)(void))addr)();
  }
  return svuvm_tool_field(0);
}

SVUVM_DPI_EXPORT char *dpi_get_tool_version_c(void) {
  static void *host = NULL;
  void *addr = svuvm_cached_symbol(&host, "dpi_get_tool_version_c");
  if (addr != NULL) {
    return ((char *(*)(void))addr)();
  }
  return svuvm_tool_field(1);
}

SVUVM_DPI_EXPORT regex_t *dpi_regcomp(const char *pattern) {
  static void *host = NULL;
  return svuvm_forward_regcomp(&host, "dpi_regcomp", pattern);
}

SVUVM_DPI_EXPORT int dpi_regexec(regex_t *re, const char *str) {
  static void *host = NULL;
  return svuvm_forward_regexec(&host, "dpi_regexec", re, str);
}

SVUVM_DPI_EXPORT void dpi_regfree(regex_t *re) {
  static void *host = NULL;
  svuvm_forward_regfree(&host, "dpi_regfree", re);
}

/*===========================================================================
 * B/C group: UVM 1.1c and newer.  Same six functions, `uvm_dpi_` prefix.
 *=========================================================================*/

SVUVM_DPI_EXPORT const char *uvm_dpi_get_next_arg_c(int init) {
  static void *host_b = NULL;
  static void *host_a = NULL;
  void *addr_b = svuvm_cached_symbol(&host_b, "uvm_dpi_get_next_arg_c");
  void *addr_a;
  if (addr_b != NULL) {
    return ((svuvm_next_arg_int_fn)addr_b)(init);
  }
  /* 1.1c/1.1d keep the legacy getter under the A-group name in some trees; it
   * is stateful and takes no argument, so `init` cannot be forwarded. */
  addr_a = svuvm_cached_symbol(&host_a, "dpi_get_next_arg_c");
  if (addr_a != NULL) {
    return ((svuvm_next_arg_void_fn)addr_a)();
  }
  return svuvm_next_arg(&svuvm_args_b, init);
}

SVUVM_DPI_EXPORT char *uvm_dpi_get_tool_name_c(void) {
  static void *host = NULL;
  void *addr = svuvm_cached_symbol(&host, "uvm_dpi_get_tool_name_c");
  if (addr != NULL) {
    return ((char *(*)(void))addr)();
  }
  return svuvm_tool_field(0);
}

SVUVM_DPI_EXPORT char *uvm_dpi_get_tool_version_c(void) {
  static void *host = NULL;
  void *addr = svuvm_cached_symbol(&host, "uvm_dpi_get_tool_version_c");
  if (addr != NULL) {
    return ((char *(*)(void))addr)();
  }
  return svuvm_tool_field(1);
}

SVUVM_DPI_EXPORT regex_t *uvm_dpi_regcomp(const char *pattern) {
  static void *host = NULL;
  return svuvm_forward_regcomp(&host, "uvm_dpi_regcomp", pattern);
}

SVUVM_DPI_EXPORT int uvm_dpi_regexec(regex_t *re, const char *str) {
  static void *host = NULL;
  return svuvm_forward_regexec(&host, "uvm_dpi_regexec", re, str);
}

SVUVM_DPI_EXPORT void uvm_dpi_regfree(regex_t *re) {
  static void *host = NULL;
  svuvm_forward_regfree(&host, "uvm_dpi_regfree", re);
}

#ifdef __cplusplus
} /* extern "C" */
#endif
