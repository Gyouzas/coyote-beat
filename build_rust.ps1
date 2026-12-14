# 编译 Rust 节奏内核：rust-core -> rhythm_core.pyd（放到 coyote-beat 根目录）
# 用法： powershell -ExecutionPolicy Bypass -File build_rust.ps1
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $here

$cargoBin = Join-Path $env:USERPROFILE ".cargo\bin"
if (-not (Test-Path $cargoBin)) { throw "没找到 Rust 工具链，先装 rustup" }

# mingw 的 gcc 作为链接器
$winlibs = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Directory -Filter "BrechtSanders.WinLibs*" -ErrorAction SilentlyContinue |
    ForEach-Object { Get-ChildItem $_.FullName -Directory -Recurse -Filter "bin" -ErrorAction SilentlyContinue } |
    Where-Object { Test-Path (Join-Path $_.FullName "gcc.exe") } |
    Select-Object -First 1
if (-not $winlibs) { throw "没找到 mingw 的 gcc，先装 WinLibs" }

$env:Path = "$cargoBin;$($winlibs.FullName);$env:Path"
$env:PYO3_PYTHON = Join-Path $here ".venv\Scripts\python.exe"
$env:CARGO_HTTP_TIMEOUT = "120"

Push-Location "rust-core"
try {
    cargo build --release
    if ($LASTEXITCODE -ne 0) { throw "cargo build 失败" }
    $dll = "target\x86_64-pc-windows-gnu\release\rhythm_core.dll"
    if (-not (Test-Path $dll)) { throw "没生成 $dll" }
    Copy-Item $dll "..\rhythm_core.pyd" -Force
    "已生成 $(Resolve-Path '..\rhythm_core.pyd')"
} finally {
    Pop-Location
}
