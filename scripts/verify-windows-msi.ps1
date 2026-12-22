param(
    [string]$TargetTriple = 'x86_64-pc-windows-msvc',
    [string]$InstallerDirectory = '',
    [string]$ExpectedVersion = '',
    [string]$ExpectedSignerThumbprint,
    [switch]$KeepExtracted
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot 'lib/artifact-sha256.ps1')
if ($ExpectedSignerThumbprint) {
    if ($ExpectedSignerThumbprint -notmatch '^[a-fA-F0-9]{40}$') { throw 'Expected an exact public signer thumbprint.' }
    . (Join-Path $PSScriptRoot 'lib/windows-signing.ps1')
    $SignTool = (Get-Command signtool.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
}

$RepositoryRoot = Split-Path -Parent $PSScriptRoot
if (-not $InstallerDirectory) {
    $InstallerDirectory = Join-Path $RepositoryRoot "apps\web\src-tauri\target\$TargetTriple\release\bundle\msi"
}
$InstallerDirectory = [System.IO.Path]::GetFullPath($InstallerDirectory)
if (-not (Test-Path $InstallerDirectory)) {
    throw "MSI output directory does not exist: $InstallerDirectory"
}

$MsiFiles = @(Get-ChildItem -Path $InstallerDirectory -Filter '*.msi' -File)
if ($MsiFiles.Count -ne 1) {
    throw "Expected exactly one MSI in $InstallerDirectory but found $($MsiFiles.Count)."
}
$Msi = $MsiFiles[0]
if (-not $ExpectedVersion) {
    $ExpectedVersion = (Get-Content -LiteralPath (Join-Path $RepositoryRoot 'apps\web\src-tauri\tauri.conf.json') -Raw | ConvertFrom-Json).version
}
$MsiDatabase = (New-Object -ComObject WindowsInstaller.Installer).OpenDatabase($Msi.FullName, 0)
$VersionView = $MsiDatabase.OpenView("SELECT ``Value`` FROM ``Property`` WHERE ``Property``='ProductVersion'")
$null = $VersionView.Execute()
$ProductVersion = $VersionView.Fetch().StringData(1)
$null = $VersionView.Close()
if ($ProductVersion -ne $ExpectedVersion) {
    throw "MSI ProductVersion $ProductVersion does not match expected $ExpectedVersion."
}
$CabFiles = @(Get-ChildItem -Path $InstallerDirectory -Filter '*.cab' -File)
foreach ($Cab in $CabFiles) {
    if ($Cab.Length -le 0) {
        throw "External cabinet is empty: $($Cab.FullName)"
    }
}

$Token = [Guid]::NewGuid().ToString('N').Substring(0, 8)
$Scratch = [IO.Path]::GetFullPath($env:TEMP)
$ExtractRoot = Join-Path $Scratch "rv1-$Token"
$SelfTestData = Join-Path $Scratch "rvd-$Token"
$SidecarLog = Join-Path $env:TEMP "reefvision-sidecar-$Token.log"

function Show-Tail {
    param([string]$Path, [int]$Lines = 120)
    if (Test-Path $Path) {
        Write-Host "---- tail: $Path ----"
        Get-Content -Path $Path -Tail $Lines | ForEach-Object { Write-Host $_ }
        Write-Host '---- end tail ----'
    }
}

try {
    New-Item -ItemType Directory -Force -Path $ExtractRoot | Out-Null
    New-Item -ItemType Directory -Force -Path $SelfTestData | Out-Null

    Write-Host "Verifying MSI: $($Msi.FullName)"
    Write-Host "External CAB files: $($CabFiles.Count)"
    if ($CabFiles.Count -gt 0) {
        $CabFiles | Sort-Object Name | ForEach-Object {
            Write-Host "  $($_.Name) ($([Math]::Round($_.Length / 1MB, 2)) MiB)"
        }
    }
    # Read the files directly. Do not invoke Windows Installer execute sequences
    # or run WebView2 setup on a manufacturing machine.
    Write-Host "Read-only WiX extraction root: $ExtractRoot"
    foreach ($library in @('WindowsInstaller', 'WindowsInstaller.Package', 'Compression', 'Compression.Cab')) {
        Add-Type -Path (Join-Path $env:LOCALAPPDATA "tauri/WixTools314/Microsoft.Deployment.$library.dll")
    }
    $package = [Microsoft.Deployment.WindowsInstaller.Package.InstallPackage]::new(
        $Msi.FullName, [Microsoft.Deployment.WindowsInstaller.DatabaseOpenMode]::ReadOnly,
        $InstallerDirectory, $ExtractRoot
    )
    try {
        $count = $package.Files.Keys.Count
        foreach ($entry in $package.Files.Values) {
            foreach ($name in @($entry.SourcePath, $entry.TargetPath)) {
                $full = [IO.Path]::GetFullPath([IO.Path]::Combine($ExtractRoot, $name))
                if (!$full.StartsWith($ExtractRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
                    throw 'An MSI file would leave the verification directory.'
                }
            }
        }
        $package.ExtractFiles()
    } finally {
        $package.Dispose()
    }
    $ExtractedFiles = @(Get-ChildItem -Path $ExtractRoot -Recurse -File)
    if ($ExtractedFiles.Count -eq 0 -or $ExtractedFiles.Count -ne $count) {
        throw 'MSI extraction file count mismatch.'
    }

    $DesktopCandidates = @($ExtractedFiles | Where-Object {
        $_.Name -ieq 'ReefVision.exe' -and
        (Test-Path -LiteralPath (Join-Path $_.DirectoryName 'backend\reefvision-api\reefvision-api.exe') -PathType Leaf)
    })
    if ($DesktopCandidates.Count -ne 1) {
        throw 'Extracted MSI must contain one primary ReefVision.exe beside its backend directory.'
    }
    $DesktopExe = $DesktopCandidates[0]
    $DesktopVersion = $DesktopExe.VersionInfo.ProductVersion
    if ($DesktopVersion -notin @($ExpectedVersion, "$ExpectedVersion.0")) {
        throw "Desktop version $DesktopVersion does not match expected $ExpectedVersion."
    }
    $SidecarExe = Get-Item -LiteralPath (Join-Path $DesktopExe.DirectoryName 'backend\reefvision-api\reefvision-api.exe')
    if ($ExpectedSignerThumbprint) {
        $console = Join-Path $DesktopExe.DirectoryName 'automation/reefvision.exe'
        foreach ($binary in @($DesktopExe.FullName, $SidecarExe.FullName, $console)) {
            Assert-ReefVisionArtifactSignature $binary $ExpectedSignerThumbprint $SignTool
        }
    }
    $ModelCatalog = @($ExtractedFiles | Where-Object { $_.Name -ieq 'model_catalog.json' }) | Select-Object -First 1
    if (-not $ModelCatalog) {
        throw 'Extracted MSI does not contain model_catalog.json.'
    }
    $PydanticCoreBinary = @(
        $ExtractedFiles | Where-Object {
            $_.Name -like '_pydantic_core*.pyd' -and
            $_.FullName -match '[\\/]pydantic_core[\\/]'
        }
    ) | Select-Object -First 1
    if (-not $PydanticCoreBinary) {
        throw 'Extracted MSI does not contain the compiled pydantic_core extension.'
    }
    $AlembicIni = @($ExtractedFiles | Where-Object { $_.Name -ieq 'alembic.ini' }) | Select-Object -First 1
    if (-not $AlembicIni) {
        throw 'Extracted MSI does not contain packaged alembic.ini.'
    }
    $MigrationFiles = @($ExtractedFiles | Where-Object {
        $_.Extension -ieq '.py' -and $_.FullName -match '[\\/]migrations[\\/]versions[\\/]'
    })
    if ($MigrationFiles.Count -eq 0) {
        throw 'Extracted MSI does not contain Alembic migration version files.'
    }
    $BundledManifest = @($ExtractedFiles | Where-Object {
        $_.Name -ieq 'manifest.json' -and $_.FullName -match '[\\/]bundled-models[\\/]'
    }) | Select-Object -First 1
    if (-not $BundledManifest) {
        throw 'Extracted MSI does not contain the bundled-model manifest.'
    }

    $Manifest = Get-Content -Raw -Path $BundledManifest.FullName | ConvertFrom-Json
    if ($Manifest.model_policy -ne 'architecture_first_no_pretrained_weights' -or
        [int]$Manifest.asset_count -ne 0 -or [int]$Manifest.provider_asset_count -ne 0 -or
        [long]$Manifest.total_size_bytes -ne 0) {
        throw 'Extracted MSI model manifest violates the weight-free release policy.'
    }
    $AuditPython = Join-Path $RepositoryRoot '.venv\Scripts\python.exe'
    $ModelAuditScript = Join-Path $PSScriptRoot 'audit-model-downloadability.py'
    & $AuditPython $ModelAuditScript --catalog $ModelCatalog.FullName --bundle-root $BundledManifest.Directory.FullName --runtime-root $ExtractRoot
    if ($LASTEXITCODE -ne 0) { throw 'Extracted MSI contains prohibited model assets or acquisition catalog paths.' }

    $Longest = $ExtractedFiles | Sort-Object { $_.FullName.Length } -Descending | Select-Object -First 1
    Write-Host "Extracted file count: $($ExtractedFiles.Count)"
    Write-Host "Longest extracted path: $($Longest.FullName.Length) characters"
    Write-Host "  $($Longest.FullName)"
    Write-Host "Desktop executable: $($DesktopExe.FullName)"
    Write-Host "Backend sidecar: $($SidecarExe.FullName)"
    Write-Host "Pydantic Core: $($PydanticCoreBinary.FullName)"
    Write-Host "Migration files: $($MigrationFiles.Count)"
    Write-Host "Bundled model assets: $($Manifest.asset_count)"

    Write-Host 'Running packaged backend self-test...'
    $SidecarProcess = Start-Process -FilePath $SidecarExe.FullName -ArgumentList @(
        '--self-test',
        '--safe-mode',
        '--data-dir', ('"{0}"' -f $SelfTestData),
        '--log-file', ('"{0}"' -f $SidecarLog)
    ) -Wait -PassThru -WindowStyle Hidden
    if ($SidecarProcess.ExitCode -ne 0) {
        Show-Tail -Path $SidecarLog
        throw "Packaged reefvision-api.exe self-test failed with exit code $($SidecarProcess.ExitCode)."
    }
    $SelfTestResultPath = Join-Path $SelfTestData 'self-test-result.json'
    if (-not (Test-Path -LiteralPath $SelfTestResultPath -PathType Leaf)) {
        Show-Tail -Path $SidecarLog
        throw "Packaged API self-test did not produce evidence: $SelfTestResultPath"
    }
    try {
        $SelfTestResult = Get-Content -LiteralPath $SelfTestResultPath -Raw | ConvertFrom-Json
    }
    catch {
        throw "Packaged API self-test evidence is invalid JSON: $SelfTestResultPath"
    }
    if ([string]$SelfTestResult.status -ne 'PASS') {
        throw "Packaged API self-test did not report PASS."
    }
    if ([string]$SelfTestResult.application_version -ne $ExpectedVersion) {
        throw "Packaged API self-test version $($SelfTestResult.application_version) does not match expected $ExpectedVersion."
    }
    if ([int]$SelfTestResult.openapi_path_count -le 0) {
        throw "Packaged API self-test reported no OpenAPI paths."
    }
    if ([version]$ExpectedVersion -ge [version]'2.0.0') {
        $WasmtimeVersion = [string]$SelfTestResult.wasmtime_runtime_version
        if ($WasmtimeVersion -cne '51.0.0') {
            throw "Packaged API self-test did not execute the pinned Wasmtime runtime."
        }
        $RuntimeRoot = Join-Path $SidecarExe.DirectoryName '_internal'
        foreach ($relativePath in @(
            'wasmtime\win32-x86_64\_wasmtime.dll',
            "wasmtime-$WasmtimeVersion.dist-info\METADATA",
            "wasmtime-$WasmtimeVersion.dist-info\licenses\LICENSE"
        )) {
            $RuntimeFile = Get-Item -LiteralPath (Join-Path $RuntimeRoot $relativePath)
            if ($RuntimeFile.PSIsContainer -or $RuntimeFile.Length -le 0) {
                throw "Packaged Wasmtime runtime file is missing or empty: $relativePath"
            }
            $RuntimeHash = Get-ReefVisionArtifactSha256 -Path $RuntimeFile.FullName
            Write-Host "Wasmtime $relativePath SHA-256: $RuntimeHash"
        }
        $AutomationConsole = Join-Path $DesktopExe.DirectoryName 'automation\reefvision.exe'
        $AutomationSdkDirectory = Join-Path $DesktopExe.DirectoryName 'automation\sdk'
        $AutomationSdkWheels = @(Get-ChildItem -LiteralPath $AutomationSdkDirectory -File -Filter '*.whl')
        if (-not (Test-Path -LiteralPath $AutomationConsole -PathType Leaf) -or $AutomationSdkWheels.Count -ne 1) {
            throw 'Extracted MSI must contain the separate Windows console and exactly one offline SDK wheel.'
        }
        & $AuditPython (Join-Path $PSScriptRoot 'build-automation-sdk-wheel.py') --verify-wheel $AutomationSdkWheels[0].FullName
        if ($LASTEXITCODE -ne 0) { throw 'The packaged offline SDK wheel differs from the canonical package.' }
        . (Join-Path $PSScriptRoot 'lib/windows-automation-acceptance.ps1')
        Invoke-ReefVisionPackagedAutomationProof -ConsolePath $AutomationConsole `
            -Scratch (Join-Path $SelfTestData 'automation-proof') -ExpectedVersion $ExpectedVersion
    }

    $DatabaseFiles = @(Get-ChildItem -Path $SelfTestData -Recurse -File | Where-Object {
        $_.Extension -in @('.db', '.sqlite', '.sqlite3')
    })
    if ($DatabaseFiles.Count -eq 0) {
        throw 'Packaged sidecar self-test did not create a migrated SQLite database.'
    }

    # Fresh startup must not seed a pretrained cache into the test profile.
    & $AuditPython $ModelAuditScript --catalog $ModelCatalog.FullName --runtime-root $SelfTestData
    if ($LASTEXITCODE -ne 0) { throw 'Fresh-profile self-test created prohibited model assets.' }

    Write-Host 'ReefVision Windows MSI verification passed.'
}
finally {
    if (-not $KeepExtracted) {
        foreach ($cleanupPath in @($ExtractRoot, $SelfTestData)) {
            $resolvedCleanupPath = [System.IO.Path]::GetFullPath($cleanupPath)
            if ($resolvedCleanupPath -notin @((Join-Path $Scratch "rv1-$Token"), (Join-Path $Scratch "rvd-$Token"))) {
                throw "Refusing cleanup outside the generated verification directories: $resolvedCleanupPath"
            }
        }
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $ExtractRoot
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $SelfTestData
    }
}
