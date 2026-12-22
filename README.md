# ReefVision 2.0.6 · Research Preview · Windows x64

Annotate marine imagery, train computer vision models and review predictions against the source images. ReefPose is the integrated workspace for landmarks, pose and movement analysis.

Developed and maintained by **Rafael Del Valle**. Original application code is licensed under **AGPL-3.0-only**. Third-party terms and attribution remain in force.

For Windows 11 x64, get [ReefVision-2.0.6-preview.1-Setup-x64.exe](https://github.com/Rafael-Del-Valle/ReefVision/releases/download/v2.0.6-preview.1/ReefVision-2.0.6-preview.1-Setup-x64.exe) and [follow the installation guide](INSTALL.md). Setup installs CPU support first. Optional CUDA uses the same application. This repository contains the corresponding application source and build controls.

## What you can do

- Draw and review boxes, masks and landmarks. Freeze dataset versions for comparisons.
- Train and evaluate models, inspect active learning queues and preserve review decisions.
- Use ReefPose to follow landmarks over time. Export study records and exchange compatible deployments with Edge.

## Getting started

See [Quick start](QUICK-START.md), [release notes](RELEASE-NOTES.md), [building](BUILD.md) and [known limitations](KNOWN-LIMITATIONS.md). Training and video checks used small fixtures. Validate measurements, calibration, predictions and training performance independently.

## Interpretation

Trained model performance depends on data quality, architecture and training configuration. Small objects, class imbalance, annotation omissions and threshold selection can obscure poor recall. Verify class support and false positives on independently reviewed material before deployment. No experimental weights are supplied. ReefVision and ReefPose still need independent scientific validation. Check camera calibration and coordinate units before interpreting measurements.

[Known limitations](KNOWN-LIMITATIONS.md) · [Release notes](RELEASE-NOTES.md) · [Build instructions](BUILD.md)

## Citation and reuse

Cite **Rafael Del Valle, ReefVision 2.0.6 (computer software)**. Include the release URL, runtime, model identity, parameters and any workflow-specific references in your methods. See [CITATION.cff](CITATION.cff).

The original software is available under [AGPL-3.0-only](LICENSE). For third-party licenses, source packages and exceptions, see [Third-party notices](THIRD-PARTY-NOTICES.md).

## Reporting problems

Use the repository’s Issues tab for reproducible software defects. Include version, Windows build, runtime, minimal synthetic steps, expected result and actual result. Keep original data, locations, unpublished results, model files, credentials and logs private. See [Support](SUPPORT.md), [Security](SECURITY.md) and [Contributing](CONTRIBUTING.md).

## Related software

[ReefVision Edge](https://github.com/Rafael-Del-Valle/ReefVision-Edge) · [ReefVision Synthesis](https://github.com/Rafael-Del-Valle/ReefVision-Synthesis) (proposed repository)
