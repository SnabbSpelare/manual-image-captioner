# Manual Image Captioner (Python)

A lightweight, offline Python GUI for manually captioning large image datasets efficiently.

Designed for fast, keyboard-first workflows where accuracy matters more than automation.

## Features

- Works fully **offline**
- Handles **thousands of images** per folder
- **Keyboard navigation** (Left / Right)
- ALT + Left / Right navigation while typing captions
- Session-based captions (no save button required)
- Resume work automatically per folder
- Load and edit existing `.txt` captions
- Export captions as a ZIP (filenames match images)
- Square-image enforcement (1:1 only)
- Thumbnails with paging for fast jumping
- Images are **never modified**

## What "Clear Session Captions" Means

- Clears captions stored **inside the app only**
- Resets progress for the current folder
- Does **not** delete images
- Does **not** delete existing `.txt` files

## Requirements

- Windows 10 / 11
- Python 3.10+
- PyQt5

Install dependency:

```bash
python -m pip install PyQt5
```

## Intended Use

This tool is meant for:

Dataset preparation

Manual caption refinement

Training data curation (SD / SDXL / Flux / LoRA workflows)

It intentionally avoids cloud services, accounts, telemetry, or auto-captioning.

License

No license provided.
All rights reserved by default.