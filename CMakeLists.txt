cmake_minimum_required(VERSION 3.15...3.27)
project(svuvm LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

find_package(Python 3.9 COMPONENTS Interpreter Development.Module REQUIRED)

if (NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Choose the type of build." FORCE)
  set_property(CACHE CMAKE_BUILD_TYPE PROPERTY STRINGS "Debug" "Release" "MinSizeRel" "RelWithDebInfo")
endif()

execute_process(
  COMMAND "${Python_EXECUTABLE}" -m nanobind --cmake_dir
  OUTPUT_STRIP_TRAILING_WHITESPACE OUTPUT_VARIABLE nanobind_ROOT)
find_package(nanobind CONFIG REQUIRED)

# 代码生成：在构建前生成必要的文件
# 三个生成器共享 scripts/gen_manifest.py；manifest 变更即触发重新生成。
set(SVUVM_GENERATOR_MANIFEST ${CMAKE_SOURCE_DIR}/scripts/gen_manifest.py)

# 生成VPI属性头文件（保持原有位置，该文件已被 .gitignore 忽略）
add_custom_command(
  OUTPUT ${CMAKE_SOURCE_DIR}/inc/vpi_attr.h
  COMMAND "${Python_EXECUTABLE}" ${CMAKE_SOURCE_DIR}/scripts/generate_vpi_attr.py ${CMAKE_SOURCE_DIR}
  DEPENDS ${CMAKE_SOURCE_DIR}/inc/vpi_user.h ${CMAKE_SOURCE_DIR}/inc/sv_vpi_user.h
          ${CMAKE_SOURCE_DIR}/scripts/generate_vpi_attr.py ${SVUVM_GENERATOR_MANIFEST}
  COMMENT "Generating vpi_attr.h"
  VERBATIM
)

# 生成SV导出声明到构建目录：入库的 python_bridge_pkg.sv 只含一个稳定的
# `include，生成过程不再原地改写任何入库文件。
set(SV_EXPORT_SVH ${CMAKE_BINARY_DIR}/python_bridge_pkg_export.svh)
set(SV_EXPORT_HEADER ${CMAKE_BINARY_DIR}/export_dpi.h)
add_custom_command(
  OUTPUT ${SV_EXPORT_SVH} ${SV_EXPORT_HEADER}
  COMMAND "${Python_EXECUTABLE}" ${CMAKE_SOURCE_DIR}/scripts/generate_sv_export.py
          ${CMAKE_SOURCE_DIR} --output-dir ${CMAKE_BINARY_DIR}
  DEPENDS ${CMAKE_SOURCE_DIR}/src/svuvm/python_bridge_pkg.sv
          ${CMAKE_SOURCE_DIR}/scripts/generate_sv_export.py ${SVUVM_GENERATOR_MANIFEST}
  COMMENT "Generating SV export declarations into the build directory"
  VERBATIM
)

file(GLOB SVUVM_SOURCES "src/svuvm/*.cpp")

# 创建 nanobind 模块：compat 与 svcmd DPI 作为独立 TU 编入 .so。
# 两个 .c 必须各自成 TU（见文件头注释）：weak/strong 仲裁只发生在链接期。
# On Windows, compile dpi_stub.c directly into the _svuvm module
# (as object files) so that the VPI/SV DPI stubs are statically
# linked into _svuvm.pyd. This avoids the need to link a separate
# dpi_stub library while still satisfying the linker.
#
# PE/COFF has no ELF-style global symbol interposition and MSVC has no weak
# symbols, so these stubs are NOT overridden at runtime by the simulator.
# Instead, the bindings in vpi_user_wrap.h resolve the real VPI entry points
# at first use from the host executable's export table (GetProcAddress on
# GetModuleHandle(NULL)), falling back to these stubs when the host does not
# export them (e.g. the pyd is imported by a plain python.exe).  test/base_test
# exports those symbols from Vtop.exe via generated /EXPORT: flags.
#
# The svuvm.def file (in inc/) controls the exported symbols so that
# only PyInit__svuvm and the SV-facing DPI exports are visible to the
# Python/SV environment, while VPI references remain private.
if(WIN32)
  enable_language(C)
  set(SVUVM_SOURCES ${SVUVM_SOURCES} inc/dpi_stub.c)
endif()

nanobind_add_module(
  _svuvm
  NOMINSIZE
  ${SVUVM_SOURCES}
  src/svuvm/uvm11_compat.c
  src/svuvm/uvm_dpi_svcmd.c
)

# svcmd DPI provider 用 dlsym/dlopen 加平台原生的已加载镜像枚举做宿主探测
#（Linux: dl_iterate_phdr；macOS: dyld image API）。
# glibc 2.34 起 dl* 符号已在 libc 内，旧平台仍需显式链 libdl。
target_link_libraries(_svuvm PRIVATE ${CMAKE_DL_LIBS})

# 添加代码生成的依赖 - 使用自定义目标而非直接引用文件路径
add_custom_target(generate_vpi_attr DEPENDS ${CMAKE_SOURCE_DIR}/inc/vpi_attr.h)
add_custom_target(generate_sv_export DEPENDS ${SV_EXPORT_SVH} ${SV_EXPORT_HEADER})
add_dependencies(_svuvm generate_vpi_attr generate_sv_export)

# 添加包含目录：构建目录提供生成物 export_dpi.h
target_include_directories(_svuvm PRIVATE inc ${CMAKE_BINARY_DIR})

if(APPLE)
  set_target_properties(_svuvm PROPERTIES
    BUNDLE FALSE
    MACOSX_RPATH TRUE
  )
  target_link_options(_svuvm PRIVATE
    "-undefined" "dynamic_lookup"
    "-Wl,-dylib"
  )
elseif(UNIX)
  target_link_options(_svuvm PRIVATE
    "-Wl,-z,lazy"
    "-Wl,-z,undefs"
  )
elseif(WIN32)
  # Disable dllimport for VPI/DPI functions so that the stubs in
  # dpi_stub.c (compiled directly into _svuvm) can satisfy the
  # references without __imp_ prefix.
  target_compile_definitions(_svuvm PRIVATE PLI_DLLISPEC= DPI_DLLISPEC=)
  # The pyd's copy of dpi_stub.c must not define the ten UVM DPI symbols that
  # uvm11_compat.c / uvm_dpi_svcmd.c already provide: MSVC has no weak symbols,
  # so two strong definitions in one DLL trigger LNK2005 / LNK1169.  All other
  # stubs (VPI/SV, uvm_hdl_*, svuvm_report_dpi, SV exports) are still required.
  # This define is PRIVATE to _svuvm; the standalone dpi_stub.dll stays complete.
  target_compile_definitions(_svuvm PRIVATE SVUVM_DPI_STUB_VPI_ONLY)
  # Use svuvm.def to control exported symbols. This explicitly
  # declares PyInit__svuvm and the SV-facing DPI export functions
  # as exported, and ensures the resulting .pyd is properly named
  # (resolves MSB8012 TargetPath/OutputFile mismatch warnings).
  set_target_properties(_svuvm PROPERTIES
    WINDOWS_EXPORT_ALL_SYMBOLS OFF
  )
  target_link_options(_svuvm PRIVATE
    "/DEF:${CMAKE_SOURCE_DIR}/inc/svuvm.def"
  )
endif()

add_library(dpi_stub SHARED inc/dpi_stub.c)
set_target_properties(dpi_stub PROPERTIES
  POSITION_INDEPENDENT_CODE ON
  LIBRARY_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}"
  PREFIX ""
  C_VISIBILITY_PRESET default
)

if(WIN32)
  set_target_properties(dpi_stub PROPERTIES
    WINDOWS_EXPORT_ALL_SYMBOLS ON
    SUFFIX ".dll"
  )
  # Suppress C4273: inconsistent dll linkage warnings.
  # VPI functions are declared with __declspec(dllimport) in headers
  # but defined without decoration in dpi_stub.c. We intentionally
  # override dllimport with empty macros to avoid __imp_ prefix.
  target_compile_definitions(dpi_stub PRIVATE PLI_DLLISPEC= DPI_DLLISPEC=)
else()
  set_target_properties(dpi_stub PROPERTIES
    WINDOWS_EXPORT_ALL_SYMBOLS ON
  )
endif()

# Stub generation is skipped on Windows because MSVC multi-config
# generators place the .pyd in a Release/ subdirectory, which
# gen_stub.py does not currently handle. Stubs are nice-to-have
# for IDE autocompletion but are not required at runtime.
if(NOT WIN32)
  add_custom_command(
    OUTPUT ${CMAKE_BINARY_DIR}/_svuvm/__init__.pyi ${CMAKE_BINARY_DIR}/_svuvm/vpi.pyi
    COMMAND "${Python_EXECUTABLE}" ${CMAKE_SOURCE_DIR}/scripts/gen_stub.py -i ${CMAKE_BINARY_DIR} -m _svuvm -r -O ${CMAKE_BINARY_DIR}
    WORKING_DIRECTORY ${CMAKE_BINARY_DIR}
    DEPENDS _svuvm dpi_stub ${CMAKE_SOURCE_DIR}/scripts/gen_stub.py
            ${SVUVM_GENERATOR_MANIFEST}
    COMMENT "Generating Python stubs for _svuvm (recursive)"
    VERBATIM
  )

  add_custom_target(svuvm_stub ALL DEPENDS ${CMAKE_BINARY_DIR}/_svuvm/__init__.pyi)
endif()

install(TARGETS _svuvm LIBRARY DESTINATION svuvm)
# export .svh 与入库的 python_bridge_pkg.sv 一同安装，仿真器从包目录 include
install(FILES ${SV_EXPORT_SVH} DESTINATION svuvm)
if(NOT WIN32)
  install(DIRECTORY ${CMAKE_BINARY_DIR}/_svuvm
          DESTINATION svuvm
          FILES_MATCHING PATTERN "*.pyi")
endif()
