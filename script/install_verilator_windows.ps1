$ErrorActionPreference = "Stop"

$WorkDir = "D:\a\verilator"
$InstallDir = "D:\a\verilator\install"
$WinFlexBisonDir = "D:\a\winflexbison"

if (-not (Test-Path $WorkDir)) {
    New-Item -ItemType Directory -Path $WorkDir -Force | Out-Null
}

# Locate the MSVC developer environment up front; the build below needs it
# on both the cached and freshly-built paths.
$vsInstallPath = & "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe" -all -products * -latest -property installationPath
$vsInstallPath = $vsInstallPath.Trim()
Write-Host "Found Visual Studio at: $vsInstallPath"

$vcvarsPath = Join-Path $vsInstallPath "VC\Auxiliary\Build\vcvars64.bat"
if (-not (Test-Path $vcvarsPath)) {
    Write-Error "vcvars64.bat not found at $vcvarsPath"
    exit 1
}
Write-Host "Using vcvars: $vcvarsPath"

# Verilator recurses deeply over the AST and MSVC's default 1 MB stack overflows
# on large designs (e.g. uvm_pkg.sv), surfacing as an access violation. On Linux
# the verilator Perl wrapper runs `ulimit -s unlimited`; there is no such step
# on Windows, so the stack reserve goes to the linker. It has to be a
# link-time flag: patching the PE header afterwards corrupts the binary.
$stackReserve = 536870912  # 512 MB

# A Release build installs bin\verilator_bin.exe, a Debug one
# bin\verilator_bin_dbg.exe. Check for both: a marker that names the one
# this script does not produce is never found, and Verilator is rebuilt on
# every run.
$installMarker = Join-Path $InstallDir "bin\verilator_bin.exe"
if (-not (Test-Path $installMarker)) {
    $installMarker = Join-Path $InstallDir "bin\verilator_bin_dbg.exe"
}
if (Test-Path $installMarker) {
    Write-Host "Verilator already built, skipping compile/install steps"
    $env:VERILATOR_ROOT = $InstallDir
    $env:PATH = "$InstallDir\bin;$env:PATH"
    exit 0
}

if (-not (Test-Path $WinFlexBisonDir)) {
    Write-Host "Downloading winflexbison..."
    $zipUrl = "https://github.com/lexxmark/winflexbison/releases/download/v2.5.25/win_flex_bison-2.5.25.zip"
    $zipPath = Join-Path $WorkDir "winflexbison.zip"
    Invoke-WebRequest -Uri $zipUrl -OutFile $zipPath -UseBasicParsing
    Expand-Archive -Path $zipPath -DestinationPath $WinFlexBisonDir -Force
    Remove-Item $zipPath -Force

    $flexExe = Join-Path $WinFlexBisonDir "win_flex.exe"
    $bisonExe = Join-Path $WinFlexBisonDir "win_bison.exe"
    Copy-Item $flexExe (Join-Path $WinFlexBisonDir "flex.exe") -Force
    Copy-Item $bisonExe (Join-Path $WinFlexBisonDir "bison.exe") -Force
}

$env:WIN_FLEX_BISON = $WinFlexBisonDir
$env:PATH = "$WinFlexBisonDir;$env:PATH"

Set-Location $WorkDir

# Track verilator's master branch: the official Windows CI (build-windows,
# windows-2025-vs2026 + MSVC) builds from master and its ci-win-test.ps1 runs
# a full UVM smoke test with "UVM TEST PASSED" asserted. The old v5.052
# tag produced a verilator_bin.exe that faults on startup under MSVC.
# Bump deliberately, not by accident.
$verilatorVersion = "master"

if (-not (Test-Path "verilator\.git")) {
    Write-Host "Cloning verilator $verilatorVersion..."
    git clone --depth 1 --branch $verilatorVersion https://github.com/verilator/verilator.git
}

# verilator 上游 src/CMakeLists.txt 在 MSVC 分支硬编码了 /STACK:10000000 (10MB)，
# 它是 target_link_options，排在 CMAKE_EXE_LINKER_FLAGS 之后；MSVC link.exe 对重复的
# /STACK 取最后一个生效，因此全局传入的 512MB 会被这个 target 级选项覆盖。
# 必须直接 patch 源文件，否则 verilator_bin.exe 仍按 10MB 链接，处理 uvm_pkg.sv 时
# 递归遍历 AST 栈溢出，表现为 access violation。
# 本步骤放在 clone 之后、cmake 之前且每次运行都执行，-replace 找不到模式时幂等跳过。
$srcCmake = Join-Path $WorkDir "verilator\src\CMakeLists.txt"
if (-not (Test-Path $srcCmake)) {
    Write-Error "verilator src/CMakeLists.txt not found at $srcCmake"
    exit 1
}
$cmakeText = Get-Content $srcCmake -Raw
if ($cmakeText -match '/STACK:10000000') {
    Write-Host "Patching verilator MSVC stack reserve: 10MB -> 512MB (/STACK:$stackReserve)"
    $cmakeText = $cmakeText -replace '/STACK:10000000', "/STACK:$stackReserve"
    Set-Content -Path $srcCmake -Value $cmakeText -NoNewline
} else {
    Write-Host "verilator CMakeLists already patched or pattern not found; continuing"
}

Set-Location verilator

$buildDir = Join-Path $WorkDir "verilator\build"
if (-not (Test-Path $buildDir)) {
    New-Item -ItemType Directory -Path $buildDir -Force | Out-Null
}

Set-Location $buildDir

Write-Host "Configuring verilator with CMake + Ninja (Release)..."
& cmd /c """$vcvarsPath"" && cmake .. -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=""$InstallDir"" -DFLEX_EXECUTABLE=""$WinFlexBisonDir\flex.exe"" -DBISON_EXECUTABLE=""$WinFlexBisonDir\bison.exe"""

if ($LASTEXITCODE -ne 0) {
    Write-Error "cmake configuration failed"
    exit 1
}

Write-Host "Building verilator (Release)..."
& cmd /c """$vcvarsPath"" && cmake --build . --config Release"
if ($LASTEXITCODE -ne 0) {
    Write-Error "cmake build failed"
    exit 1
}

Write-Host "Installing verilator (Release)..."
& cmd /c """$vcvarsPath"" && cmake --install . --prefix ""$InstallDir"" --config Release"
if ($LASTEXITCODE -ne 0) {
    Write-Error "cmake install failed"
    exit 1
}

$env:VERILATOR_ROOT = $InstallDir
$env:PATH = "$InstallDir\bin;$env:PATH"
Write-Host "Verilator installed to $InstallDir"