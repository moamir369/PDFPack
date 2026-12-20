# PDFPack

**Merge images and PDFs into one PDF that fits your size limit.**

PDFPack is a desktop tool (Python + Tkinter) for people who scan or photograph their documents page by page and need to combine them into a single, small PDF, for example for application portals and upload forms with a file size limit. You control the quality of **each page independently**, see the **exact final size** before exporting, and let **Auto Fit** bring the file **under 1 MB**.

![Screenshot](docs/pdfpack-main-window.png)

## Why PDFPack?

PDFPack started from a real need: combining photos of personal documents into **one PDF under 1 MB** for an application that had a strict size limit.

Two problems came up:

- **Privacy.** The documents were sensitive, so uploading them to online converters or AI tools was not an option. PDFPack runs **entirely on your computer**: nothing is uploaded, and it needs no internet connection.
- **Quality.** Compressing the whole file at once ruins the pages that matter. Some pages (stamps, signatures, small text) must stay perfectly readable, while others can be reduced a lot. So PDFPack lets you set the quality of **each page separately** and shows the exact size as you go.

Not every document is a photo, so PDFPack also accepts **PDF files** and treats each of their pages the same way.

## Features

- **100% offline and private**: your files never leave your computer.
- Add **JPG, JPEG, PNG, WEBP** images and **PDF** files.
- Multi-page PDFs are split into independent pages.
- Page preview, reorder (Move Up / Move Down) and remove.
- **Per-page quality control**:
  - `High`, `Medium`, `Strong`, `Extreme` presets.
  - `Custom`: choose your own DPI and JPEG quality.
  - Optional **grayscale** for much smaller files.
  - **Lock** pages (certificates, stamps, signatures) so they are never changed automatically.
  - Apply settings to one page, to the whole source file, or to all pages.
- **Live size display**: the exact size of the final PDF is calculated before export, together with the size of every page, a progress bar against the target, and the largest page.
- **Auto Fit**: reaches the target size only when you press it (or when you accept it before export).
- Calculations run in background threads, so the interface stays responsive.

## Quality presets

| Level   | DPI | JPEG quality | Notes                                         |
| ------- | --- | ------------ | --------------------------------------------- |
| High    | 220 | 92           | PDF pages are kept as-is (text stays selectable) |
| Medium  | 130 | 78           | Balanced                                      |
| Strong  | 90  | 65           | Smaller file                                  |
| Extreme | 72  | 45           | Smallest preset, small text may be hard to read |
| Custom  | 40-220 | 10-95     | You choose                                    |

## How Auto Fit works

1. Lowers the quality of the largest unlocked pages, one level at a time, as long as it really makes them smaller.
2. If the file is still over the target, converts unlocked pages to grayscale, largest first.
3. Locked pages and `Custom` pages are never changed.

The default target is **0.95 MB (950,000 bytes)** to leave a safety margin under 1 MB. Change `TARGET_MB` at the top of `src/main.py` to adjust it.

## Installation

Requirements: Python 3.9+.

```bash
git clone https://github.com/<your-username>/pdfpack.git
cd pdfpack
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

On Ubuntu/Debian you may also need Tkinter and the Pillow Tk bindings:

```bash
sudo apt install python3-tk python3-pil.imagetk
```

## Usage

```bash
python3 src/main.py
```

1. Click **Add Files** and select your images and PDFs.
2. Select a page to preview it and adjust its quality, grayscale or lock.
3. Watch the **Final PDF Size** panel. If it is red, press **Auto Fit** or lower some pages manually.
4. Click **Export PDF**.

## Project structure

```
pdfpack/
├── src/
│   ├── main.py          # Tkinter GUI
│   └── compressor.py    # PDF building, compression, size estimation, Auto Fit
├── requirements.txt
└── README.md
```

`main.py` handles the user interface only. `compressor.py` does all document processing, so the engine can be reused or tested without the GUI.

## Limitations

- Pages converted to images (any level other than `High` for PDFs, and all images) are no longer searchable or selectable as text.
- Password-protected PDFs are not supported.
- Images are placed on A4 pages (orientation follows the image). PDF pages keep their original size.
- The sum of the per-page sizes can be slightly higher than the real total, because shared resources such as fonts are counted per page. The total shown is always the exact size of the final PDF.

## Roadmap

- Compress PDF pages while keeping their text (image recompression inside the PDF).
- Before/after comparison preview.
- Support for different page sizes.
- Suggest settings automatically for important pages.

## Built with

- [PyMuPDF](https://pymupdf.readthedocs.io/)
- [Pillow](https://python-pillow.org/)
- Tkinter

## License

Add a `LICENSE` file of your choice (for example MIT) before publishing.
