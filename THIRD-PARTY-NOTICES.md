# ReefVision Windows Research Preview third-party notices

Developed and maintained by Rafael Del Valle. Original software is licensed under AGPL-3.0-only. Retain the included copyright and licenses. This release contains the compiled desktop, application resources, setup and scientific code. The CPU, CUDA and converter JSON manifests where applicable describe external downloads. See terms.txt. Third-party downloads remain under their respective licenses.

The legal directory contains historical reference inventories of the qualified environments. Use the package manifests for exact new runtime versions and URLs. Paths in legal/NOTICES.csv resolve under third-party in the installed folder or setup/notices in the source. Upstream notices cover the application build and additional historical inputs. References to frozen packages and bundled dependencies describe the prior distribution. The standalone setup includes no third-party runtime cache.

- SentencePiece 0.2.1 and Tokenizers 0.22.1 retain their [SentencePiece](https://github.com/google/sentencepiece/blob/v0.2.1/LICENSE) and [Tokenizers](https://github.com/huggingface/tokenizers/blob/v0.22.1/LICENSE) terms in the service and legal directory.
- The [DroneModels database](https://github.com/Theta-Limited/DroneModels) is copyright Theta Informatics LLC, 2025–2026, under [Apache-2.0](legal/Theta-LICENSE.txt). The provisional telephoto table adapts source geometry for video cropping. Its coefficients are model-derived. The RGB wide table identifies DroneVideoMeasure as the calibration tool.
- Video Depth Anything retains its source license. The sample MP4s are excluded. The demo uses generated shapes.
- The imageio-ffmpeg wrapper license does not cover the separate Gyan FFmpeg 7.1 executable. The user-acquired wheel contains the executable. See [FFmpeg licensing](https://ffmpeg.org/legal.html). The application also uses optional providers, PyTorch, Ultralytics, OpenCV and Polars.

The desktop uses Tauri and WebView2. Rust, JavaScript and Python dependencies, fonts, native libraries, codecs and installation prerequisites retain their own terms. Retain copyright notices, source access and modification notices for the exact components you distribute. No warranty is provided.
