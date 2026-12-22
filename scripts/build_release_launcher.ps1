param([Parameter(Mandatory)][string]$BuildRoot)
$ErrorActionPreference='Stop'
$root=(Resolve-Path -LiteralPath $BuildRoot).Path
$src=(Resolve-Path -LiteralPath "$PSScriptRoot\..").Path
if ($root -match '\s|\\Users\\' -or $src -match '\s|\\Users\\') {throw 'Use short neutral directories without spaces.'}
$env:CARGO_HOME="$root\cargo"
$env:CARGO_NET_OFFLINE='true'
$env:CARGO_INCREMENTAL='0'
$env:CARGO_TARGET_DIR="$root\t0"
$env:RUSTFLAGS="-C target-feature=+crt-static --remap-path-prefix=$root=/src --remap-path-prefix=$($root.Replace('\','/'))=/src --remap-path-prefix=$env:USERPROFILE=/tools -C link-arg=/PDBALTPATH:%_PDB%"
if (!$src.StartsWith("$root\",[StringComparison]::OrdinalIgnoreCase)){throw 'Stage source below BuildRoot.'}
if(Test-Path $env:CARGO_TARGET_DIR){throw 'Choose a fresh Cargo target directory.'}
Set-Location -LiteralPath $src
if ($env:TAURI_CONFIG) {throw 'Start with a clean Tauri environment.'}
$extra=@('--target','x86_64-pc-windows-msvc','--features','tauri/custom-protocol')
& cargo.exe build --release --frozen --manifest-path apps/web/src-tauri/Cargo.toml @extra
if ($LASTEXITCODE){throw 'Desktop build failed'}
