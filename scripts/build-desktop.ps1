param(
    [ValidateSet("x86_64-pc-windows-msvc", "i686-pc-windows-msvc", "aarch64-pc-windows-msvc")]
    [string]$TargetTriple = "x86_64-pc-windows-msvc",
    [string]$CargoTargetDirectory = '',
    [switch]$SkipMsiVerification,
    [string]$SignerThumbprint,
    [string]$TimestampUrl,
    [switch]$ShowSigningPlan
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot

# Release builds use an isolated Cargo cache and a checkout outside the account profile.
$remapRoot=$Root
if (!$env:CARGO_HOME -or $env:CARGO_HOME -match '\\Users\\|\s' -or $remapRoot -match '\\Users\\|\s') {throw 'Use short neutral paths for CARGO_HOME and the build checkout.'}
if ($env:CARGO_ENCODED_RUSTFLAGS) {throw 'Clear encoded flags before using the release build.'}
$env:RUSTFLAGS="-C target-feature=+crt-static $env:RUSTFLAGS --remap-path-prefix=$remapRoot=/src --remap-path-prefix=$($remapRoot.Replace('\','/'))=/src --remap-path-prefix=$env:CARGO_HOME=/cargo --remap-path-prefix=$($env:CARGO_HOME.Replace('\','/'))=/cargo --remap-path-prefix=$env:USERPROFILE=/tools -C link-arg=/PDBALTPATH:%_PDB%"

Set-Location $Root
. (Join-Path $PSScriptRoot 'lib/artifact-sha256.ps1')
. (Join-Path $PSScriptRoot 'lib/windows-signing.ps1')
$SigningPlan = Get-ReefVisionSigningPlan $SignerThumbprint $TimestampUrl
if ($ShowSigningPlan) {
    [ordered]@{ signing = $SigningPlan; unsigned = (-not [bool]$SigningPlan) } | ConvertTo-Json -Depth 5
    return
}
if ($SigningPlan) {
    if ($SkipMsiVerification) { throw 'Signing requires full MSI verification.' }
    $SignTool = (Get-Command signtool.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    $Insignia = Join-Path $env:LOCALAPPDATA 'tauri/WixTools314/insignia.exe'
    if (-not (Test-Path -LiteralPath $Insignia -PathType Leaf)) { throw 'The WiX 3.14 cabinet inscription tool is required.' }
}

function Test-ReefVisionSourceTreeClean {
    git diff --quiet --ignore-submodules --
    if ($LASTEXITCODE -ne 0) { return $false }

    git diff --cached --quiet --ignore-submodules --
    if ($LASTEXITCODE -ne 0) { return $false }

    $Untracked = @(git ls-files --others --exclude-standard)
    if ($LASTEXITCODE -ne 0 -or $Untracked.Count -gt 0) { return $false }

    return $true
}

$BuildCommit = (git rev-parse HEAD)
if ($LASTEXITCODE -ne 0 -or -not (Test-ReefVisionSourceTreeClean)) {
    throw 'Production installers must be built from a clean committed source tree.'
}

if (-not $CargoTargetDirectory) {
    $CargoTargetDirectory = Join-Path $Root 'apps\web\src-tauri\target'
}
$CargoTargetDirectory = [System.IO.Path]::GetFullPath($CargoTargetDirectory)
if (-not $CargoTargetDirectory.StartsWith($Root + [System.IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw 'The cargo build directory must be inside this repository.'
}
$env:CARGO_TARGET_DIR = $CargoTargetDirectory

. (Join-Path $PSScriptRoot "lib\node-tools.ps1")
$NodeTools = Ensure-ReefVisionNodeTools
$RustTools = Ensure-ReefVisionRustTools -Purpose "build the ReefVision desktop installer" -TargetTriple $TargetTriple
Assert-ReefVisionPublicLockfile -NodeTools $NodeTools

function Build-ReefVisionSplitCabinetMsi {
    param([Parameter(Mandatory = $true)][string]$TargetTriple)

    $ReleaseRoot = Join-Path $CargoTargetDirectory "$TargetTriple\release"
    $WixRoot = Join-Path $ReleaseRoot "wix\x64"
    $WixSource = Join-Path $WixRoot "main.wxs"
    $WixObject = Join-Path $WixRoot "main.wixobj"
    $Locale = Join-Path $WixRoot "locale.wxl"
    $InstallerDirectory = Join-Path $ReleaseRoot "bundle\msi"
    $Installer = Join-Path $InstallerDirectory "ReefVision_$($TauriConfig.version)_x64_en-US.msi"
    $WixTools = Join-Path $env:LOCALAPPDATA "tauri\WixTools314"
    $Candle = Join-Path $WixTools "candle.exe"
    $Light = Join-Path $WixTools "light.exe"

    foreach ($requiredPath in @($WixSource, $Locale, $Candle, $Light)) {
        if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
            throw "Split-cabinet MSI fallback requires: $requiredPath"
        }
    }

    $Source = Get-Content -LiteralPath $WixSource -Raw
    $EmbeddedMedia = '<Media Id="1" Cabinet="app.cab" EmbedCab="yes" />'
    $SplitMedia = '<MediaTemplate CabinetTemplate="rv{0}.cab" EmbedCab="no" MaximumUncompressedMediaSize="700" />'
    if (-not $Source.Contains($EmbeddedMedia)) {
        throw "Generated WiX source does not contain the expected single embedded cabinet definition."
    }
    Set-Content -LiteralPath $WixSource -Value $Source.Replace($EmbeddedMedia, $SplitMedia) -Encoding UTF8

    New-Item -ItemType Directory -Path $InstallerDirectory -Force | Out-Null
    Get-ChildItem -LiteralPath $InstallerDirectory -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Extension -in @('.msi', '.cab', '.wixpdb') } |
        Remove-Item -Force

    Write-Host "Rebuilding WiX source with split external cabinets..."
    & $Candle -nologo -arch x64 $WixSource "-dSourceDir=$(Join-Path $ReleaseRoot 'ReefVision.exe')" -out $WixObject
    if ($LASTEXITCODE -ne 0) {
        throw "WiX candle.exe failed with exit code $LASTEXITCODE."
    }

    Write-Host "Linking split-cabinet ReefVision MSI..."
    & $Light -nologo -ext WixUIExtension -ext WixUtilExtension -cultures:en-us -loc $Locale -out $Installer $WixObject
    if ($LASTEXITCODE -ne 0) {
        throw "WiX light.exe failed with exit code $LASTEXITCODE."
    }

    if (-not (Test-Path -LiteralPath $Installer -PathType Leaf)) {
        throw "Split-cabinet WiX build did not produce the expected MSI: $Installer"
    }
    Write-Host "Split-cabinet MSI: $Installer" -ForegroundColor Green
}

# WiX embeds the hash-pinned offline redistributable. Disable Tauri's mutable
# latest-runtime download so manufacturing has no dependency on a remote URL.
$OfflinePrerequisite = Join-Path $Root '.desktop/MicrosoftEdgeWebView2RuntimeInstallerX64.exe'
$WebViewDigest = Get-ReefVisionArtifactSha256 -Path $OfflinePrerequisite
if ($WebViewDigest -ine '00e9d4b9a1fc262393234092f4aa5ec565479caed2801d2df01634a7429674eb') {
    throw 'Unexpected offline WebView2 redistributable. Check the approved prebuilt input.'
}
$TauriConfigPath = Join-Path $Root "apps\web\src-tauri\tauri.conf.json"
$TauriConfig = Get-Content -LiteralPath $TauriConfigPath -Raw | ConvertFrom-Json
if ($TauriConfig.bundle.resources.'../../../.desktop/release-2.0.6/backend/' -ne 'backend/') {
    throw "Tauri must map the complete weight-free release backend directory to backend/."
}
if ($TauriConfig.bundle.resources.'../../../.desktop/release-2.0.6/bundled-models/' -ne 'bundled-models/') {
    throw "Tauri must package the weight-free manifest as bundled-models/."
}
if ($TauriConfig.bundle.resources.'../../../.desktop/release-2.0.6/automation/' -ne 'automation/') {
    throw 'Tauri must package the separate Windows automation launcher and offline SDK wheel.'
}

if (-not (Test-Path ".venv" -PathType Container)) {
    throw "Run .\scripts\bootstrap.ps1 first."
}

$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
$BundleScript = Join-Path $PSScriptRoot "stage-bundled-models.py"
$ModelCatalog = Join-Path $Root "config\model_catalog.json"
$BundledModels = Join-Path $Root ".desktop\release-2.0.6\bundled-models"

$ModelAuditScript = Join-Path $PSScriptRoot "audit-model-downloadability.py"

Write-ReefVisionStep "Checking ReefVision 2.0.6 public versions"
& $VenvPython (Join-Path $PSScriptRoot "check-release-version.py")
if ($LASTEXITCODE -ne 0) { throw "Release version consistency check failed." }

Write-ReefVisionStep 'Staging the Windows automation console and offline SDK'
$AutomationDirectory = Join-Path $Root '.desktop\release-2.0.6\automation'
$AutomationCargoTarget = Join-Path $Root '.desktop\release-2.0.6\automation-target'
$AutomationCargoManifest = Join-Path $Root 'apps\windows-automation\Cargo.toml'
& $RustTools.Cargo build --locked --release --target $TargetTriple --target-dir $AutomationCargoTarget --manifest-path $AutomationCargoManifest
if ($LASTEXITCODE -ne 0) { throw 'Could not build the native Windows automation console.' }
New-Item -ItemType Directory -Path $AutomationDirectory -Force | Out-Null
$AutomationConsole = Join-Path $AutomationDirectory 'reefvision.exe'
Copy-Item -LiteralPath (Join-Path $AutomationCargoTarget "$TargetTriple\release\reefvision.exe") -Destination $AutomationConsole
$AutomationSdk = & $VenvPython (Join-Path $PSScriptRoot 'build-automation-sdk-wheel.py') --output (Join-Path $AutomationDirectory 'sdk')
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $AutomationSdk -PathType Leaf)) {
    throw 'Could not build the offline SDK wheel from the canonical SDK source.'
}

Write-ReefVisionStep "Auditing the architecture-first model catalog"
& $VenvPython $ModelAuditScript --catalog $ModelCatalog
if ($LASTEXITCODE -ne 0) { throw "No-pretrained model policy audit failed." }

# Use a separate release staging tree. Legacy bundles and researcher caches are preserved.
Write-ReefVisionStep "Staging the weight-free model manifest"
& $VenvPython $BundleScript --catalog $ModelCatalog --output $BundledModels
if ($LASTEXITCODE -ne 0) { throw "Failed to stage the weight-free manifest." }
& $VenvPython $ModelAuditScript --catalog $ModelCatalog --bundle-root $BundledModels
if ($LASTEXITCODE -ne 0) { throw "Staged model resource audit failed." }

& (Join-Path $PSScriptRoot "build-desktop-backend.ps1") -TargetTriple $TargetTriple

$ReleaseBackend = Join-Path $Root ".desktop\release-2.0.6\backend"
& $VenvPython $ModelAuditScript --catalog $ModelCatalog --bundle-root $BundledModels --runtime-root $ReleaseBackend
if ($LASTEXITCODE -ne 0) { throw "Release backend contains prohibited model assets." }

Write-ReefVisionStep "Building the Tauri MSI installer"
# The Tauri WiX subprocess clears custom environment variables. Resolve the
# redistributable against the generated WiX source in release/wix/x64.
$OfflineStage = Join-Path $CargoTargetDirectory "$TargetTriple/release"
New-Item -ItemType Directory -Force -Path $OfflineStage | Out-Null
$StagedRuntime = Join-Path $OfflineStage 'MicrosoftEdgeWebView2RuntimeInstallerX64.exe'
Copy-Item -LiteralPath $OfflinePrerequisite -Destination $StagedRuntime
if ((Get-ReefVisionArtifactSha256 -Path $StagedRuntime) -cne $WebViewDigest) {
    throw 'Offline prerequisite changed during staging.'
}
$BundleCommand = 'desktop:build'
if ($SigningPlan) {
    Set-ReefVisionArtifactSignature $AutomationConsole $SigningPlan $SignTool
    Set-ReefVisionArtifactSignature (Join-Path $ReleaseBackend 'reefvision-api/reefvision-api.exe') $SigningPlan $SignTool
    Invoke-ReefVisionNpm -NodeTools $NodeTools -Arguments @('--prefix', 'apps/web', 'run', 'desktop:compile', '--', '--target', $TargetTriple) -AdditionalPathEntries @((Split-Path -Parent $RustTools.Cargo))
    Set-ReefVisionArtifactSignature (Join-Path $CargoTargetDirectory "$TargetTriple/release/ReefVision.exe") $SigningPlan $SignTool
    $BundleCommand = 'desktop:bundle'
}
$GeneratedWixDirectory = Join-Path $CargoTargetDirectory "$TargetTriple\release\wix\x64"
$InstallerDirectory = Join-Path $CargoTargetDirectory "$TargetTriple\release\bundle\msi"
foreach ($generatedPath in @(
    (Join-Path $GeneratedWixDirectory "main.wxs"),
    (Join-Path $GeneratedWixDirectory "main.wixobj")
)) {
    Remove-Item -LiteralPath $generatedPath -Force -ErrorAction SilentlyContinue
}
if (Test-Path -LiteralPath $InstallerDirectory -PathType Container) {
    Get-ChildItem -LiteralPath $InstallerDirectory -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Extension -in @('.msi', '.cab', '.wixpdb') } |
        Remove-Item -Force
}
try {
    Invoke-ReefVisionNpm -NodeTools $NodeTools -Arguments @(
        "--prefix",
        "apps/web",
        "run",
        $BundleCommand,
        "--",
        "--target",
        $TargetTriple
    ) -AdditionalPathEntries @(
        (Split-Path -Parent $RustTools.Cargo)
    )
}
catch {
    if ($TargetTriple -ne "x86_64-pc-windows-msvc" -or
        -not (Test-Path -LiteralPath (Join-Path $GeneratedWixDirectory "main.wxs") -PathType Leaf)) {
        # A missing WiX source means Tauri failed BEFORE MSI linking.
        # Retain that actual failure rather than inventing a cabinet-overflow diagnosis.
        throw
    }
    Write-Warning "Tauri MSI creation failed after generating WiX source; attempting split external cabinets."
    Build-ReefVisionSplitCabinetMsi -TargetTriple $TargetTriple
}

# WiX emits external cabinets in the generated wix directory. Windows
# Installer requires every non-embedded cabinet referenced by the MSI Media
# table to be distributed beside the MSI.
$GeneratedCabFiles = @(
    Get-ChildItem `
        -LiteralPath $GeneratedWixDirectory `
        -Filter '*.cab' `
        -File `
        -ErrorAction SilentlyContinue
)

foreach ($GeneratedCab in $GeneratedCabFiles) {
    $DestinationCab = Join-Path $InstallerDirectory $GeneratedCab.Name

    if (Test-Path -LiteralPath $DestinationCab -PathType Leaf) {
        $SourceHash = Get-ReefVisionArtifactSha256 -Path $GeneratedCab.FullName
        $DestinationHash = Get-ReefVisionArtifactSha256 -Path $DestinationCab

        if ($SourceHash -ne $DestinationHash) {
            throw "Generated CAB conflicts with MSI output: $($GeneratedCab.Name)"
        }

        Remove-Item `
            -LiteralPath $GeneratedCab.FullName `
            -Force
    }
    else {
        Move-Item `
            -LiteralPath $GeneratedCab.FullName `
            -Destination $DestinationCab
    }

    Write-Host "External cabinet output: $DestinationCab" -ForegroundColor Green
}

$StagedCatalog = Join-Path $Root ".desktop\release-2.0.6\backend\reefvision-api\_internal\config\model_catalog.json"
if (-not (Test-Path $StagedCatalog -PathType Leaf)) {
    throw "Desktop packaging lost the required Model Hub catalog: $StagedCatalog"
}
$Installers = @(Get-ChildItem -LiteralPath $InstallerDirectory -Filter '*.msi' -File -ErrorAction SilentlyContinue)
if ($Installers.Count -eq 0) {
    throw "Tauri did not produce an MSI installer in $InstallerDirectory"
}
Write-Host "Desktop installer output: $InstallerDirectory" -ForegroundColor Green

if ($Installers.Count -ne 1) {
    throw "Expected exactly one MSI in $InstallerDirectory but found $($Installers.Count)."
}

if ($SigningPlan) {
    $cabinets = @(Get-ChildItem -LiteralPath $InstallerDirectory -Filter '*.cab' -File)
    foreach ($cab in $cabinets) { Set-ReefVisionArtifactSignature $cab.FullName $SigningPlan $SignTool }
    if ($cabinets.Count) {
        Push-Location $InstallerDirectory
        try {
            & $Insignia -im $Installers[0].FullName -wx
            if ($LASTEXITCODE -ne 0) { throw 'Failed to inscribe cabinet signatures into the MSI.' }
        } finally { Pop-Location }
        Assert-ReefVisionCabinetSignatureTable $Installers[0].FullName $cabinets.Count
    }
    Set-ReefVisionArtifactSignature $Installers[0].FullName $SigningPlan $SignTool
}
$Sbom = Join-Path $InstallerDirectory 'components.cdx.json'
$PythonMetadata = (& $VenvPython -c "import sysconfig; print(sysconfig.get_path('purelib'))").Trim()
& $VenvPython (Join-Path $PSScriptRoot 'release-component-inventory.py') --repo $Root --source $BuildCommit --python-metadata $PythonMetadata --frozen-metadata (Join-Path $ReleaseBackend 'reefvision-api/_internal') --output $Sbom
if ($LASTEXITCODE -ne 0) { throw 'Could not write release component inventory.' }
$InstallerPayload = & (Join-Path $PSScriptRoot "verify-windows-installer-payload.ps1") `
    -InstallerDirectory $InstallerDirectory `
    -Version $TauriConfig.version

if (-not $SkipMsiVerification) {
    Write-ReefVisionStep "Verifying the Windows MSI and packaged backend"
    # Windows Installer rejects some junction paths with 1620. Verify the
    # physical directory names the same files before invoking msiexec.
    $PhysicalDirectory = & $VenvPython -c 'import pathlib,sys; p=pathlib.Path(sys.argv[1]); q=p.resolve(strict=True); sys.exit(1) if not p.samefile(q) else print(q)' $InstallerDirectory
    if ($LASTEXITCODE -ne 0 -or !$PhysicalDirectory) { throw 'Cannot resolve the MSI directory.' }
    & (Join-Path $PSScriptRoot "verify-windows-msi.ps1") `
        -TargetTriple $TargetTriple `
        -InstallerDirectory $PhysicalDirectory `
        -ExpectedSignerThumbprint $SignerThumbprint
    if ($LASTEXITCODE -ne 0) {
        throw "Windows MSI verification failed with exit code $LASTEXITCODE."
    }
}
else {
    Write-Warning "MSI verification was explicitly skipped. This build is not release-validated."
}

if ((git rev-parse HEAD) -ne $BuildCommit -or -not (Test-ReefVisionSourceTreeClean)) {
    throw 'Source tree changed while packaging; do not release these artifacts.'
}
[ordered]@{
    version = $TauriConfig.version
    source_commit = $BuildCommit
    source_tree_clean = $true
    msi_verified = (-not [bool]$SkipMsiVerification)
    signature_state = $(if ($SigningPlan) { 'publisher-signed-and-timestamped' } else { 'unsigned' })
    signing = $SigningPlan
    sbom = [ordered]@{ name = 'components.cdx.json'; sha256 = Get-ReefVisionArtifactSha256 -Path $Sbom }
    build_environment = [ordered]@{
        os = [Environment]::OSVersion.VersionString
        target = $TargetTriple
        rustc = (& $RustTools.Rustc --version)
        cargo = (& $RustTools.Cargo --version)
        node = (& $NodeTools.Node --version)
        python = (& $VenvPython --version)
        pyinstaller = (& $VenvPython -m PyInstaller --version)
    }
    runtime = [ordered]@{
        backend = 'Bundled PyInstaller runtime; Python installation is not required'
        automation = [ordered]@{
            console = 'automation/reefvision.exe'
            console_sha256 = Get-ReefVisionArtifactSha256 -Path $AutomationConsole
            sdk_wheel = "automation/sdk/$([IO.Path]::GetFileName($AutomationSdk))"
            sdk_wheel_sha256 = Get-ReefVisionArtifactSha256 -Path $AutomationSdk
            sdk_source_sha256 = Get-ReefVisionArtifactSha256 -Path (Join-Path $Root 'apps/api/reefvision_sdk/__init__.py')
        }
        webview2_install_mode = 'offlineInstaller'
        webview2_sha256 = $WebViewDigest
        gpu = 'Compatible NVIDIA driver for CUDA inference; CPU supported'
        copernicus = 'Optional local Python worker with Copernicus Marine and configured credentials'
        checkpoints = 'User-registered local checkpoints; no bundled weights'
    }
    msi = [ordered]@{
        identity = $InstallerPayload.identity
        media = $InstallerPayload.media
    }
    files = $InstallerPayload.files
} | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $InstallerDirectory 'build-provenance.json') -Encoding UTF8
