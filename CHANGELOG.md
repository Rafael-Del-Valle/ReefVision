> This source preview contains no Windows downloads. References to packaging, test results or installers describe separate builds.

# ReefVision · Release history

Developed and maintained by **Rafael Del Valle**. The original software is licensed under **AGPL-3.0-only**. Third-party components retain their own licenses and attribution.

## 2.0.6 · Research Preview candidate

CPU training and the Windows Polars compatibility fixes carry forward into this build. Version 2.0.6 corrects checkpoint delivery in the embedded browser after registration. The desktop checks compared the downloaded file with the registered digest.

Offline registered clean installation and upgrade were exercised in isolated Windows guests. Standard-user CPU fitting, model registration, checkpoint download and reopening worked in scoped tests. Desktop exercises included field review, behavior classification and invalid input. The upgrade project reopened. A combined upgrade followed by training still needs confirmation.

This entry describes the current candidate. Refer to earlier releases for historical changes.

## Publication packaging

The Windows launcher now uses remapped build paths and links its C runtime statically. The distribution omits two example videos and local wheel origins, and includes the missing SentencePiece and Tokenizers license texts. Use the included nine-image demonstration project for setup checks.
