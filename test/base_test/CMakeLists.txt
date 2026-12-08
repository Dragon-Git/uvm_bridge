cmake_minimum_required(VERSION 3.15)
project(base_test LANGUAGES CXX)

find_package(Python REQUIRED COMPONENTS Interpreter Development)

# The Debug build installs itself as verilator_bin_dbg.exe, and the Release
# one as verilator_bin.exe; both come before the extensionless "verilator",
# which is a Perl script that Windows cannot execute.
find_program(VERILATOR NAMES verilator_bin_dbg.exe verilator_bin.exe verilator.exe verilator_bin verilator
    PATHS $ENV{VERILATOR_ROOT}/bin
    NO_DEFAULT_PATH
)
if(NOT VERILATOR)
    find_program(VERILATOR NAMES verilator_bin_dbg.exe verilator_bin.exe verilator.exe verilator_bin verilator)
endif()
if(NOT VERILATOR)
    message(FATAL_ERROR "verilator not found")
endif()
message(STATUS "Found verilator: ${VERILATOR}")

if(WIN32)
    if(NOT DEFINED ENV{VERILATOR_ROOT})
        message(FATAL_ERROR "VERILATOR_ROOT environment variable is required on Windows")
    endif()
endif()
# Call verilator_bin(.exe) directly instead of the Perl wrapper. The wrapper's
# sh_escape mangles -CFLAGS/-LDFLAGS spacing and its verilator_bin() drops the
# .exe suffix so system() can't spawn it on Windows. find_program already
# resolved VERILATOR to verilator_bin.exe there; it takes the same arguments and
# only needs VERILATOR_ROOT in the environment (passed by the build target).
set(VERILATOR_CMD ${VERILATOR})

execute_process(
    COMMAND ${Python_EXECUTABLE} -m svuvm.config
    OUTPUT_VARIABLE SVUVM_CONFIG_OUTPUT
    OUTPUT_STRIP_TRAILING_WHITESPACE
    RESULT_VARIABLE SVUVM_CONFIG_RESULT
)
if(NOT SVUVM_CONFIG_RESULT EQUAL 0)
    message(FATAL_ERROR "svuvm.config failed: ${SVUVM_CONFIG_RESULT}")
endif()

execute_process(
    COMMAND ${Python_EXECUTABLE} -c "import svuvm, os; print(os.path.dirname(svuvm.__file__))"
    OUTPUT_VARIABLE SVUVM_DIR
    OUTPUT_STRIP_TRAILING_WHITESPACE
)
message(STATUS "svuvm dir: ${SVUVM_DIR}")

get_filename_component(PROJECT_ROOT ${CMAKE_CURRENT_SOURCE_DIR}/../.. ABSOLUTE)
set(UVM_HOME ${PROJECT_ROOT}/uvm-verilator/src)
set(TEST_DIR ${CMAKE_CURRENT_SOURCE_DIR})
set(BUILD_DIR ${CMAKE_CURRENT_BINARY_DIR}/build)
set(SVUVM_PKG_SV ${SVUVM_DIR}/python_bridge_pkg.sv)

set(VERILATOR_FLAGS
    --vpi --binary
    -top top -Mdir ${BUILD_DIR}
    -Wno-lint -Wno-style -Wno-SYMRSVDWORD
    -Wno-WIDTHTRUNC -Wno-WIDTHEXPAND
    -Wno-IGNOREDRETURN -Wno-CONSTRAINTIGN
    -Wno-ZERODLY -Wno-CASTCONST
)

# python_bridge_pkg.sv includes python_bridge_pkg_export.svh from its own
# directory; Verilator does not search the including file's directory by default.
set(INCLUDE_DIRS +incdir+${UVM_HOME} +incdir+${SVUVM_DIR})

set(CXX_CFLAGS
    -CFLAGS "-I${UVM_HOME}/dpi"
    -CFLAGS "-I${PROJECT_ROOT}/inc"
    -CFLAGS "-DVERILATOR"
)

set(SV_SOURCES
    ${UVM_HOME}/dpi/uvm_dpi.cc
    ${UVM_HOME}/uvm_pkg.sv
    ${SVUVM_PKG_SV}
    ${TEST_DIR}/top.sv
)

if(WIN32)
    # MSVC has no POSIX <regex.h>.  uvm-verilator's uvm_dpi.h includes
    # <regex.h>, which now resolves to inc/regex.h (already on the -CFLAGS
    # include path); compile the std::regex-backed implementation for it.
    list(APPEND SV_SOURCES ${PROJECT_ROOT}/src/regex_msvc.cc)
    # MSVC CRT has no POSIX dirname(), and VL_ATTR_WEAK expands to nothing
    # under MSVC so Vtop__main.o's vlog_startup_routines is a strong
    # undefined reference.  Provide both C-linkage shims.
    list(APPEND SV_SOURCES ${PROJECT_ROOT}/src/verilator_msvc.cc)
    # std::regex needs C++ exceptions enabled on MSVC.
    list(APPEND CXX_CFLAGS -CFLAGS "-EHsc")
    # Verilator master's generated model uses C++20 coroutines.
    list(APPEND CXX_CFLAGS -CFLAGS "-std:c++20")

    # The wheel installs _svuvm<EXT_SUFFIX> (e.g. _svuvm.cp310-win_amd64.pyd),
    # but inc/svuvm.def declares LIBRARY _svuvm because that same file also
    # builds the pyd. Using it verbatim for an import library bakes
    # "_svuvm.dll" into every import descriptor -- a file that never exists,
    # so Vtop.exe cannot start and /DELAYLOAD:_svuvm.pyd is dropped (LNK4199).
    # Generate a build-tree def from the running interpreter's EXT_SUFFIX so
    # the import library and /DELAYLOAD: both name the real pyd, unchanged
    # across CPython 3.9-3.14.
    set(SVUVM_SOURCE_DEF ${PROJECT_ROOT}/inc/svuvm.def)
    set(SVUVM_DEF_GENERATOR ${PROJECT_ROOT}/script/gen_svuvm_import_def.py)
    set(SVUVM_IMPORT_DEF ${BUILD_DIR}/svuvm_import.def)
    execute_process(
        COMMAND ${Python_EXECUTABLE} ${SVUVM_DEF_GENERATOR}
                ${SVUVM_SOURCE_DEF} ${SVUVM_IMPORT_DEF}
        OUTPUT_VARIABLE SVUVM_DLL_NAME
        OUTPUT_STRIP_TRAILING_WHITESPACE
        RESULT_VARIABLE SVUVM_DEF_RESULT
    )
    if(NOT SVUVM_DEF_RESULT EQUAL 0 OR NOT SVUVM_DLL_NAME)
        message(FATAL_ERROR "Failed to generate the svuvm import def: ${SVUVM_DEF_RESULT}")
    endif()
    message(STATUS "svuvm import DLL: ${SVUVM_DLL_NAME}")

    set(SVUVM_LIB ${BUILD_DIR}/_svuvm.lib)
    add_custom_command(
        OUTPUT ${SVUVM_LIB}
        COMMAND ${Python_EXECUTABLE} ${SVUVM_DEF_GENERATOR}
                ${SVUVM_SOURCE_DEF} ${SVUVM_IMPORT_DEF}
        COMMAND lib.exe /def:${SVUVM_IMPORT_DEF} /out:${SVUVM_LIB} /machine:x64
        DEPENDS ${SVUVM_SOURCE_DEF} ${SVUVM_DEF_GENERATOR}
        COMMENT "Generating _svuvm.lib for ${SVUVM_DLL_NAME}"
        VERBATIM
    )
    set(SVUVM_LIB_DEPENDS ${SVUVM_LIB})

    # Vtop.exe must export every symbol the runtime resolvers in
    # vpi_user_wrap.h look up in the host module: VPI functions, the two DPI
    # scope entry points, all DPI exports bound from Python, the six uvm_hdl_*
    # C imports and the report DPI export. Derive the list from what the host
    # really defines intersected with the stubs the pyd actually binds:
    # /EXPORT: of an undefined symbol is LNK2001, and a symbol absent from the
    # host sources is left to the in-pyd stub fallback.
    set(VPI_SOURCE "$ENV{VERILATOR_ROOT}/include/verilated_vpi.cpp")
    set(SCOPE_SOURCE "$ENV{VERILATOR_ROOT}/include/verilated_dpi.cpp")
    foreach(SOURCE_FILE IN ITEMS ${VPI_SOURCE} ${SCOPE_SOURCE})
        if(NOT EXISTS "${SOURCE_FILE}")
            message(FATAL_ERROR "Verilator source not found: ${SOURCE_FILE}")
        endif()
    endforeach()

    # DPI export names come from the installed svuvm package's
    # python_bridge_pkg_export.svh (shipped with the pip wheel) and from the
    # generated Vtop__Dpi.h when a previous build left one behind. The
    # inc/export_dpi.h prototype file is a generated, gitignored build
    # artifact that does not exist in a clean checkout, so it must not be a
    # required configure-time input here.
    set(DPI_EXPORT_SOURCES "")
    set(SVUVM_EXPORT_SVH ${SVUVM_DIR}/python_bridge_pkg_export.svh)
    if(EXISTS "${SVUVM_EXPORT_SVH}")
        list(APPEND DPI_EXPORT_SOURCES ${SVUVM_EXPORT_SVH})
    endif()
    set(UVM_GLOBALS_SVH ${UVM_HOME}/base/uvm_globals.svh)
    if(EXISTS "${UVM_GLOBALS_SVH}")
        list(APPEND DPI_EXPORT_SOURCES ${UVM_GLOBALS_SVH})
    endif()
    set(VTOP_DPI_HEADER ${BUILD_DIR}/Vtop__Dpi.h)
    if(EXISTS "${VTOP_DPI_HEADER}")
        list(APPEND DPI_EXPORT_SOURCES ${VTOP_DPI_HEADER})
    endif()
    set(HDL_SOURCE ${UVM_HOME}/dpi/uvm_hdl_verilator.c)
    if(NOT EXISTS "${HDL_SOURCE}")
        message(FATAL_ERROR "uvm_hdl_verilator.c not found: ${HDL_SOURCE}")
    endif()

    set(HOST_EXPORTS_FILE ${BUILD_DIR}/host_exports.txt)
    set(HOST_EXPORT_ARGS "")
    foreach(DPI_SOURCE IN LISTS DPI_EXPORT_SOURCES)
        list(APPEND HOST_EXPORT_ARGS --dpi-source ${DPI_SOURCE})
    endforeach()
    execute_process(
        COMMAND ${Python_EXECUTABLE} ${PROJECT_ROOT}/script/gen_vpi_exports.py
                ${VPI_SOURCE} ${PROJECT_ROOT}/inc/dpi_stub.c
                --scope-source ${SCOPE_SOURCE}
                --hdl-source ${HDL_SOURCE}
                ${HOST_EXPORT_ARGS}
                --output ${HOST_EXPORTS_FILE}
        RESULT_VARIABLE HOST_EXPORTS_RESULT
    )
    if(NOT HOST_EXPORTS_RESULT EQUAL 0)
        message(FATAL_ERROR "Failed to derive host exports: ${HOST_EXPORTS_RESULT}")
    endif()
    file(STRINGS ${HOST_EXPORTS_FILE} HOST_EXPORT_FLAGS)
    list(LENGTH HOST_EXPORT_FLAGS HOST_EXPORT_COUNT)
    message(STATUS "Host exports for Vtop.exe: ${HOST_EXPORT_COUNT} symbols")

    get_filename_component(PYTHON_LIB_DIR ${Python_EXECUTABLE} DIRECTORY)
    set(PYTHON_LIB_DIR ${PYTHON_LIB_DIR}/libs)
    set(PYTHON_LIB ${PYTHON_LIB_DIR}/python${Python_VERSION_MAJOR}${Python_VERSION_MINOR}.lib)
    set(LDFLAGS
        -LDFLAGS ${SVUVM_LIB}
        -LDFLAGS ${PYTHON_LIB}
        -LDFLAGS "/LIBPATH:${PYTHON_LIB_DIR}"
        -LDFLAGS "/DELAYLOAD:${SVUVM_DLL_NAME}"
        -LDFLAGS "delayimp.lib"
    )
    foreach(HOST_FLAG IN LISTS HOST_EXPORT_FLAGS)
        list(APPEND LDFLAGS -LDFLAGS ${HOST_FLAG})
    endforeach()
    set(VTOP_EXE ${BUILD_DIR}/Vtop.exe)
    # Post-link gate: link.exe silently drops /EXPORT: entries it cannot
    # resolve, so verify the two mandatory scope symbols are really in the PE
    # export table (otherwise the first DPI call aborts with VL_FATAL_MT).
    set(POST_BUILD_COMMANDS
        COMMAND ${Python_EXECUTABLE}
                ${PROJECT_ROOT}/script/check_host_exports.py ${VTOP_EXE})
else()
    set(SVUVM_LIB_DEPENDS "")
    set(LDFLAGS ${SVUVM_CONFIG_OUTPUT})
    string(REGEX MATCH "-LDFLAGS \"[^\"]*\"" LDFLAGS "${LDFLAGS}")
    set(VTOP_EXE ${BUILD_DIR}/Vtop)
    set(POST_BUILD_COMMANDS "")
endif()

# Git-Bash make treats backslashes in VERILATOR_ROOT as escapes and eats
# them when verilated.mk builds paths such as $(VERILATOR_ROOT)/include/verilated.cpp.
# Normalize to forward slashes for the command that reaches make.
string(REPLACE "\\" "/" VERILATOR_ROOT_FOR_MAKE "$ENV{VERILATOR_ROOT}")

# Verilator's generated verilated.mk hardcodes GNU ar/ld syntax (-rc/-s/-o)
# which MSVC's lib.exe/link.exe reject. Route AR/LINK through shim scripts
# that translate those flags. Its compile rules use GNU-only options that
# cl.exe cannot honor: -o is deprecated (it emits <basename>.obj, not the .o
# make expects), -include/-MMD are rejected, and -x c++-header PCH generation
# is a no-op. CXX goes through a shim that maps -o to native /Fo<obj>, drops
# the GCC-only flags, and skips PCH creation.
# The leading -r disables GNU make's built-in implicit rules: with our
# overridden LINK they produce ghost Vtop.o and python.obj inputs plus a
# second, empty wrapper invocation. All Verilator rules are explicit, so -r
# does not affect them. GNU make also exports these MAKEFLAGS variables into
# the recipe environment: MSVC link.exe reads LINK/_LINK_ as prepended
# command-line options, so it would treat the wrapper's "python" token as a
# python.obj input (LNK1181). msvc-link.py therefore clears LINK/_LINK_ from
# the child environment before invoking link.exe. MSVC's link.exe never scans
# a static library for the entry point (LNK1561), so msvc-link.py injects
# /WHOLEARCHIVE: into .a archives to force Vtop__main.o in; .lib files stay
# untouched. Build env assignments as a
# list so MAKEFLAGS is injected only on Windows, leaving other platforms alone.
set(BUILD_ENV "VERILATOR_ROOT=${VERILATOR_ROOT_FOR_MAKE}")
if(WIN32)
    string(REPLACE "\\" "/" SCRIPTS_DIR_FOR_MAKE "${PROJECT_ROOT}/script")
    list(APPEND BUILD_ENV
        "MAKEFLAGS=-r CXX=python\\ ${SCRIPTS_DIR_FOR_MAKE}/msvc-cxx.py LINK=python\\ ${SCRIPTS_DIR_FOR_MAKE}/msvc-link.py AR=python\\ ${SCRIPTS_DIR_FOR_MAKE}/msvc-ar.py")
endif()

add_custom_target(build
    COMMAND ${CMAKE_COMMAND} -E env ${BUILD_ENV} ${VERILATOR_CMD} ${VERILATOR_FLAGS} ${INCLUDE_DIRS} ${SV_SOURCES} ${CXX_CFLAGS} ${LDFLAGS}
    ${POST_BUILD_COMMANDS}
    DEPENDS ${SVUVM_LIB_DEPENDS}
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
    COMMENT "Building Vtop with verilator"
)

if(WIN32)
    # Windows PATH/PYTHONPATH are semicolon-separated, which is also CMake's
    # list separator.  Without escaping, ${RUN_ENV} splits into extra argv
    # entries and `cmake -E env` executes a bare PATH fragment as the command,
    # failing with "no such file or directory" before Vtop.exe is ever started.
    # Escape the separators already inside the environment variables too, not
    # just the one we add, so each assignment stays a single argv.
    string(REPLACE ";" "\\;" ESC_PATH "$ENV{PATH}")
    string(REPLACE ";" "\\;" ESC_PYTHONPATH "${TEST_DIR};$ENV{PYTHONPATH}")
    set(RUN_ENV
        ${CMAKE_COMMAND} -E env
        "PATH=${SVUVM_DIR}\;${ESC_PATH}"
        "PYTHONPATH=${ESC_PYTHONPATH}"
    )
else()
    set(RUN_ENV
        ${CMAKE_COMMAND} -E env
        "DYLD_LIBRARY_PATH=${SVUVM_DIR}:$ENV{DYLD_LIBRARY_PATH}"
        "PYTHONPATH=${TEST_DIR}:$ENV{PYTHONPATH}"
    )
endif()

set(RUN_FLAGS
    +UVM_TESTNAME=base_test
    +UVM_NO_RELNOTES
    +UVM_OBJECTION_TRACE
)

add_custom_target(run
    COMMAND ${RUN_ENV} ${VTOP_EXE} ${RUN_FLAGS}
    DEPENDS build
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
    COMMENT "Running base test"
)