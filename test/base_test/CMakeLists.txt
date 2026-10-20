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
    set(DEF_FILE ${PROJECT_ROOT}/inc/svuvm.def)
    set(SVUVM_LIB ${BUILD_DIR}/_svuvm.lib)
    add_custom_command(
        OUTPUT ${SVUVM_LIB}
        COMMAND lib.exe /def:${DEF_FILE} /out:${SVUVM_LIB} /machine:x64
        DEPENDS ${DEF_FILE}
        COMMENT "Generating _svuvm.lib from svuvm.def"
    )
    set(SVUVM_LIB_DEPENDS ${SVUVM_LIB})
    get_filename_component(PYTHON_LIB_DIR ${Python_EXECUTABLE} DIRECTORY)
    set(PYTHON_LIB_DIR ${PYTHON_LIB_DIR}/libs)
    set(PYTHON_LIB ${PYTHON_LIB_DIR}/python${Python_VERSION_MAJOR}${Python_VERSION_MINOR}.lib)
    set(LDFLAGS
        -LDFLAGS ${SVUVM_LIB}
        -LDFLAGS ${PYTHON_LIB}
        -LDFLAGS "/LIBPATH:${PYTHON_LIB_DIR}"
        -LDFLAGS "/DELAYLOAD:_svuvm.pyd"
        -LDFLAGS "delayimp.lib"
    )
    set(VTOP_EXE ${BUILD_DIR}/Vtop.exe)
else()
    set(SVUVM_LIB_DEPENDS "")
    set(LDFLAGS ${SVUVM_CONFIG_OUTPUT})
    string(REGEX MATCH "-LDFLAGS \"[^\"]*\"" LDFLAGS "${LDFLAGS}")
    set(VTOP_EXE ${BUILD_DIR}/Vtop)
endif()

add_custom_target(build
    COMMAND ${CMAKE_COMMAND} -E env "VERILATOR_ROOT=$ENV{VERILATOR_ROOT}" ${VERILATOR_CMD} ${VERILATOR_FLAGS} ${INCLUDE_DIRS} ${SV_SOURCES} ${CXX_CFLAGS} ${LDFLAGS}
    DEPENDS ${SVUVM_LIB_DEPENDS}
    WORKING_DIRECTORY ${CMAKE_CURRENT_BINARY_DIR}
    COMMENT "Building Vtop with verilator"
)

if(WIN32)
    set(RUN_ENV
        ${CMAKE_COMMAND} -E env
        "PATH=${SVUVM_DIR};$ENV{PATH}"
        "PYTHONPATH=${TEST_DIR};$ENV{PYTHONPATH}"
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