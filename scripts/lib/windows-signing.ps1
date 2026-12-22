# Signing is opt-in. The release owner supplies a certificate selector, never a PFX or password.
function Get-ReefVisionSigningPlan {
    param([string]$Thumbprint, [string]$TimestampUrl)
    if (-not $Thumbprint -and -not $TimestampUrl) { return $null }
    if ($Thumbprint -notmatch '^[a-fA-F0-9]{40}$') { throw 'Supply the exact public certificate thumbprint (40 hexadecimal characters).' }
    $uri = $null
    if (-not [uri]::TryCreate($TimestampUrl, [UriKind]::Absolute, [ref]$uri) -or
        $uri.Scheme -ne 'https' -or $uri.UserInfo -or $uri.Fragment) {
        throw 'Supply an HTTPS RFC 3161 timestamp URL without credentials or fragments.'
    }
    [ordered]@{ certificate_thumbprint = $Thumbprint.ToUpperInvariant(); timestamp = $uri.AbsoluteUri
        digest = 'SHA256'; timestamp_digest = 'SHA256'
        order = @('automation console', 'backend', 'desktop shell', 'external cabinets', 'MSI cabinet signature table', 'MSI') }
}

function Set-ReefVisionArtifactSignature {
    param([string]$Path, $Plan, [string]$SignTool)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { throw "Missing signing input $Path" }
    & $SignTool sign /sha1 $Plan.certificate_thumbprint /fd SHA256 /tr $Plan.timestamp /td SHA256 $Path | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Authenticode signing failed for $Path." }
    Assert-ReefVisionArtifactSignature $Path $Plan.certificate_thumbprint $SignTool
}

function Assert-ReefVisionArtifactSignature {
    param([string]$Path, [string]$Thumbprint, [string]$SignTool)
    & $SignTool verify /pa /all /tw $Path | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Authenticode verification failed for $Path." }
    $signature = Get-AuthenticodeSignature -LiteralPath $Path
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Thumbprint -ne $Thumbprint -or
        -not $signature.TimeStamperCertificate) { throw "Invalid publisher signature or missing timestamp on $Path." }
}

function Assert-ReefVisionCabinetSignatureTable {
    param([string]$Msi, [int]$ExpectedCabinets)
    if ($ExpectedCabinets -eq 0) { return }
    $installer = New-Object -ComObject WindowsInstaller.Installer
    $db = $installer.OpenDatabase($Msi, 0)
    $mediaView = $db.OpenView('SELECT `DiskId`, `Cabinet` FROM `Media`')
    $mediaView.Execute()
    $external = @(while ($row = $mediaView.Fetch()) {
        $cabinet = $row.StringData(2)
        if ($cabinet -and -not $cabinet.StartsWith('#')) { [string]$row.IntegerData(1) }
    })
    $mediaView.Close()
    $sigView = $db.OpenView('SELECT `Table`, `SignObject`, `DigitalCertificate_` FROM `MsiDigitalSignature`')
    $sigView.Execute()
    $signed = @(while ($row = $sigView.Fetch()) {
        if ($row.StringData(1) -eq 'Media' -and $row.StringData(3)) { $row.StringData(2) }
    })
    $sigView.Close()
    if ($external.Count -ne $ExpectedCabinets -or $signed.Count -ne $external.Count -or
        @(Compare-Object $external $signed).Count) { throw 'External MSI media lack matching certificate records.' }
}
