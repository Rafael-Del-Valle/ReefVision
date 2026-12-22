# Install ReefVision 2.0.6 on Windows 11 x64

**Rafael Del Valle** · Research Preview · AGPL-3.0-only for original application code

## Start on CPU

1. Back up your projects. Use a regular Windows account on a supported x64 PC. Allow at least **6 GiB** free for CPU or **16 GiB** for CUDA, plus space for projects and temporary files. Choose a new local folder, at most 80 characters. Keep data outside it. The default is `%LOCALAPPDATA%\Programs\ReefVision-RP1`.
2. Use Windows Update for the OS, .NET Framework 4.8.x, UCRT and system curl. If missing, install the [latest supported Visual C++ v14 x64 runtime](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist) and [WebView2 Evergreen Runtime](https://developer.microsoft.com/en-us/microsoft-edge/webview2/) directly from Microsoft. Restart if requested. Setup checks presence and then tests runtime functions. It cannot certify every installed component version.
3. Get `ReefVision-2.0.6-preview.1-Setup-x64.exe` and `SHA256SUMS.txt` from the same [v2.0.6-preview.1 release](https://github.com/Rafael-Del-Valle/ReefVision/releases/tag/v2.0.6-preview.1). This preview is unsigned. Check the SHA-256 below and use a trusted source. Stop on a mismatch or a policy block. Never disable Windows protections.

```powershell
Get-FileHash -Algorithm SHA256 -LiteralPath '.\ReefVision-2.0.6-preview.1-Setup-x64.exe'
```

Expected SHA-256 is `ea048483423e16fff838b3380d2764bedf45520955e3071330637afba49238d5`.

4. Open the EXE, select **Prerequisites**, review the linked vendor agreements and notices, then close that dialog. If you agree, leave **Include CUDA acceleration** unchecked and click **Download and install**. User-requested downloads come directly from Python.org, PyPI and PyTorch via HTTPS. Setup verifies the pinned archives before use. Budget about 525 MB for CPU. Leave the installer running during download, extraction, functional checks and file indexing.
5. Open **ReefVision Research Preview** from Start and choose **Start on CPU**. The app uses private CPython 3.12.10 and PyTorch 2.14.1+cpu or 2.14.1+cu126, OpenCV contrib 4.12.0.88 and imageio-ffmpeg 0.6.0. No developer tools, system Python or source build are required. Start with a copy of an annotated image project. Try one small training run, review detections and verify an exported clip before committing to a study. Some workflows require separately obtained model weights.

## Optional CUDA on the same installation

Use a compatible NVIDIA GPU and install the current supported [NVIDIA driver](https://www.nvidia.com/en-us/drivers/) directly. The tested GPU was an RTX 3090 with driver 617.42. The runtime uses PyTorch cu126 with CUDA 12.6 and cuDNN 9.10.2. The installer checks the driver and device and performs an execution probe. Hardware presence alone does not guarantee compatibility.

Select **Include CUDA acceleration** during initial setup or choose **Install CUDA** in the Start menu manager after closing the app. This requests up to 3008 MB more from the package publishers. Review the vendor terms first. No separate application, system CUDA Toolkit or silent driver installation is needed. Use **Start with CUDA** for a GPU-capable session. If the launch probe fails, the manager reports the problem and selects CPU. A failure during a running job may require manually restarting on CPU. Keep the CPU environment installed.

## Optional private download folder

The Prerequisites ZIP contains a PowerShell helper, licenses or terms and hash manifests. It contains no runtime payload. For a private installation on a machine with restricted connectivity, extract that ZIP, read `terms.txt`, and run the following in PowerShell 7 from the extracted directory. Place the verified setup EXE alongside the script. Adjust drive letters as needed. Use a new protected folder, keep the files private and observe the vendors’ terms.

```powershell
.\Get-Prerequisites.ps1 -Media D:\RVMedia -AcceptVendorTerms
$p = Start-Process -FilePath '.\ReefVision-2.0.6-preview.1-Setup-x64.exe' -ArgumentList '--quiet --install --accept --media D:\RVMedia' -Wait -PassThru
$p.ExitCode
```

For GPU media append `-IncludeCuda` to the first command and include `--cuda` inside the argument string. Install Microsoft prerequisites and the optional driver separately before using cached media. Exit code 0 indicates success, 1 an error and 2 a CPU installation with a GPU warning. Do not upload or mirror this download folder or the installed environment.

## Troubleshooting and removal

From the application folder run `Start-Process .\Manage.exe -ArgumentList '--quiet --check' -Wait -PassThru` and inspect ExitCode. Add `--cuda` to the argument string to check the optional environment. Check `%TEMP%\ReefVision-preview-*.log` locally. Logs may contain private paths. If a download is unavailable or a digest changes, stop and obtain a reviewed release. Do not substitute another wheel. Avoid manually installing packages in these environments.

Close the application and background services. Use Settings → Apps → Installed apps → **ReefVision Research Preview** → Uninstall. Removal checks the managed file index and preserves unmanaged or modified files. Keep project backups. See [rollback guidance](https://github.com/Rafael-Del-Valle/ReefVision/blob/v2.0.6-preview.1/ROLLBACK.md).

Training and video checks used small fixtures. Validate measurements, calibration, predictions and training performance independently. Use the companion Notices and Corresponding-Source archives with this release. Previously built MSI, offline runtime bundles and CUDA installers are outside this installation path.
