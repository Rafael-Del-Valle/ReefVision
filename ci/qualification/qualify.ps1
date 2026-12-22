#requires -Version 7.4
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[a-f0-9]{40}$')][string]$Revision,
    [Parameter(Mandatory)][ValidateSet('Test','Package')][string]$Phase
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Set-StrictMode -Version Latest
if (-not $IsWindows -or -not [Environment]::Is64BitProcess) { throw 'Use a disposable Windows x64 worker.' }
$repo = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
Set-Location -LiteralPath $repo
if (-not $env:RV_QUALIFICATION_ROOT) { throw 'Set the offline input directory on the private runner.' }
$inputs = (Resolve-Path -LiteralPath $env:RV_QUALIFICATION_ROOT).Path
if ($inputs.StartsWith($repo + '\', [StringComparison]::OrdinalIgnoreCase) -or $inputs -eq $repo) { throw 'Use external inputs.' }
$qa = Join-Path $inputs 'qa/Scripts/python.exe'
$gate = Join-Path $PSScriptRoot 'gate.py'
$baseline = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'baseline.json') -Raw | ConvertFrom-Json
$env:CUDA_VISIBLE_DEVICES = '-1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONNOUSERSITE = '1'
$env:HF_HUB_OFFLINE = '1'
$env:PIP_NO_INDEX = '1'
$env:PIP_DISABLE_PIP_VERSION_CHECK = '1'
$env:CARGO_NET_OFFLINE = 'true'
$env:npm_config_offline = 'true'
$env:YOLO_AUTOINSTALL = 'false'
$env:ULTRALYTICS_OFFLINE = 'true'
$env:PYTHONPATH = ''
if ($env:GITHUB_SHA -and $env:GITHUB_SHA -cne $Revision) { throw 'Runner and reviewed revisions differ.' }
if ($env:PYTHONOPTIMIZE) { throw 'Python assertions must stay enabled.' }
$stamp = if ($env:GITHUB_RUN_ID) { "$($env:GITHUB_RUN_ID)-$($env:GITHUB_RUN_ATTEMPT)" } else { 'local-' + $Revision.Substring(0,12) }
$job = Join-Path $inputs "runs/$stamp"
$received = Join-Path $job 'test-commit.txt'
$web = 'apps/web'
$manifest = 'apps/web/src-tauri/Cargo.toml'
& $qa -I -B $gate source $Revision
if ($Phase -eq 'Test') {
    if (Test-Path -LiteralPath $job) { throw 'Use a new private run directory.' }
    New-Item -ItemType Directory -Path $job | Out-Null
    & $qa -I -B (Join-Path $PSScriptRoot 'advisory_gate.py') (Join-Path $inputs 'review.json') $Revision $env:RV_REVIEW_SHA256
    & $qa -I -B -m ruff check --no-cache --select E9,F63,F7,F82 ci/qualification apps/api/reefvision
    & gitleaks.exe git --redact=100 --no-banner --log-level error .
    & cargo.exe tree --locked --offline --target x86_64-pc-windows-msvc --edges normal,build --manifest-path $manifest | Out-Null
    & npm.cmd --prefix $web ci --offline --no-audit --no-fund
    & npm.cmd --prefix $web test
    & npm.cmd --prefix $web run build
    $env:TEMP = $job
    $env:TMP = $job
    $env:PYTHONPATH = Join-Path $repo 'apps/api'
    $env:YOLO_CONFIG_DIR = Join-Path $job 'yolo'
    & $qa -B -m pytest -p no:cacheprovider -q --basetemp (Join-Path $job 't') apps/api/reefvision/tests/test_publication_guards.py apps/api/reefvision/tests/test_ecosystem_exchange.py apps/api/reefvision/tests/test_sparse_mask_runs.py apps/api/reefvision/tests/test_desktop_security_policy.py apps/api/reefvision/tests/test_checkpoint_registration_policy.py apps/api/reefvision/tests/test_backup_checkpoint_approvals.py apps/api/reefvision/tests/test_annotations.py::test_annotation_save_rejects_cross_project_classes_and_stale_revisions
    & $qa -I -B $gate source $Revision
    & $qa -I -B (Join-Path $PSScriptRoot 'advisory_gate.py') (Join-Path $inputs 'review.json') $Revision $env:RV_REVIEW_SHA256
    Set-Content -LiteralPath $received -Value $Revision -Encoding ascii
    return
}
& $qa -I -B (Join-Path $PSScriptRoot 'advisory_gate.py') (Join-Path $inputs 'review.json') $Revision $env:RV_REVIEW_SHA256
if ((Get-Content -LiteralPath $received -Raw).Trim() -cne $Revision) { throw 'Missing matching test receipt.' }
$dest = Join-Path $job 'manufacture'
if (Test-Path -LiteralPath $dest) { throw 'Refusing to reuse manufacturer output.' }
$wix = Join-Path $env:LOCALAPPDATA 'tauri/WixTools314'
foreach ($tool in 'candle.exe','light.exe','heat.exe') {
    if (-not (Test-Path -LiteralPath (Join-Path $wix $tool) -PathType Leaf)) { throw "Missing WiX tool $tool" }
}
New-Item -ItemType Directory -Path $dest | Out-Null
$runtime = Join-Path $repo '.venv/Scripts/python.exe'
if (Test-Path -LiteralPath '.venv') { throw 'Start with a fresh checkout.' }
& $qa -I -B -m venv .venv
$wheelhouse = Join-Path $inputs 'wheels'
& $runtime -I -B -m pip install --no-index --require-hashes --no-deps --only-binary=:all: --find-links $wheelhouse -r (Join-Path $inputs 'freeze-with-hashes.txt')
& $runtime -I -B $gate environment runtime
New-Item -ItemType Directory -Path '.desktop' -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $inputs 'provider-runtime') -Destination '.desktop/provider-runtime' -Recurse
Copy-Item -LiteralPath (Join-Path $inputs 'MicrosoftEdgeWebView2RuntimeInstallerX64.exe') -Destination '.desktop/'
& ./scripts/build-desktop.ps1 -TargetTriple x86_64-pc-windows-msvc
$media = Join-Path $repo 'apps/web/src-tauri/target/x86_64-pc-windows-msvc/release/bundle/msi'
& ./scripts/verify-windows-installer-payload.ps1 -InstallerDirectory $media -Version '2.0.6' -ExpectedFilename 'ReefVision_2.0.6_x64_en-US.msi' -SourceCommit $Revision -RequireProvenance | Out-Null
& $qa -I -B $gate media $Revision --folder $media
& $qa -I -B $gate source $Revision
Write-Output 'Private media checked. Signing, installation acceptance and all release decisions remain separate.'
