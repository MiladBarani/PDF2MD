# pdf2md-web

A local web app for converting PDF and Office files to clean, lightweight Markdown — with a drag-and-drop UI, a custom output folder, side-by-side PDF ↔ Markdown preview, and a **column-aware PDF engine** that reads two-column academic papers (IEEE/ACM style) in the correct order.

Conversion engine: [MarkItDown](https://github.com/microsoft/markitdown) by Microsoft (MIT License), plus a custom column-aware extractor for PDFs built on [pdfplumber](https://github.com/jsvine/pdfplumber).

> **100% local.** This is not a hosted website. The app runs on your own machine and is only reachable from your own browser (`127.0.0.1`). No file ever leaves your computer.

## Features

- **Drag & drop** multiple files: PDF, DOCX, PPTX, XLSX, HTML, CSV, JSON, XML
- **Column-aware PDF reading** — two-column papers come out in correct reading order (left column, then right column), instead of the scrambled line-by-line merge that standard extractors produce
- **Footnote handling** — small-font footnotes (e.g. IEEE author affiliations) are moved to the end of the page instead of interrupting a sentence mid-column
- **Equation-friendly extraction** — sub/superscripts stay attached to their line, and multi-line equation systems fused by tall braces are decomposed back into readable lines
- **Side-by-side preview** — open any result to see the original PDF next to the converted Markdown (rendered or raw)
- **Choose the output folder** (or leave it empty and just download the result)
- **Conversion stats** per file: size reduction, Markdown size, and an estimated token count (useful when preparing documents for LLMs)

## Why Markdown?

PDFs are heavy and hard for language models to consume. Converting a paper to Markdown typically shrinks it by 90%+ while keeping the content, which means far fewer tokens when you upload it to an LLM like Claude or ChatGPT.

## Install

Requires Python 3.9+.

```bash
pip install -r requirements.txt
```

For scanned/image-based PDFs (OCR), additionally:

```bash
pip install markitdown-ocr
```

## Run

```bash
python app.py
```

Then open in your browser:

```
http://127.0.0.1:5000
```

To stop the server, press `Ctrl+C` in the terminal.

## Usage

1. Drag files into the drop zone (or click to browse).
2. Type an output folder path, or click **Browse…** to open a native OS folder dialog. Leave it empty to just get a download link.
3. Click **Convert**. For each file you'll see the size reduction, the resulting Markdown size, and an estimated token count.
4. Click **Preview ⇆** on any result to compare the original PDF with the Markdown output side by side.

## Project structure

```
pdf2md-web/
├── app.py               # Flask server: upload, convert, download, preview endpoints
├── column_pdf.py        # Column-aware PDF text extraction (see below)
├── requirements.txt
└── templates/
    └── index.html       # Single-file frontend (UI + preview overlay)
```

## How the column-aware engine works

Standard PDF text extractors (including MarkItDown's built-in engine) group words into lines purely by vertical position. On a two-column page, words from both columns at the same height get merged into one line — the end of a sentence in the left column gets stitched to an unrelated sentence in the right column.

`column_pdf.py` fixes this in four steps:

1. **Gutter detection via a horizontal occupancy profile.** The engine scans the middle band of the page for the widest vertical strip that almost no word crosses — the empty gap between the columns. This method is insensitive to equations and fragmented rows, which break statistical per-row approaches.
2. **Overlap-based row clustering.** Words are grouped into rows by vertical overlap, so sub/superscripts merge into their base line instead of becoming stray one-word fragments.
3. **Positional row classification.** Each row is classified as `left`, `right`, `split` (one line from each column at the same height), or `wide` (genuine full-width content — only when text physically crosses the gutter). Extra internal gaps inside a column's text (tables, math, references) do not affect the classification.
4. **Buffered reconstruction.** The left and right columns accumulate in separate buffers. Only a genuine full-width row (a title, a page-wide figure/table) flushes them — because a real full-width element truly breaks the page into an upper and a lower band. Footnotes (small font, bottom of page) are diverted to the end of the page.

Single-column pages are detected and handled with plain extraction. A final sanity check catches false positives (e.g. an aligned table on a single-column page mimicking a gutter).

## Known limitations

- **Mathematical formulas** come out readable but not perfect: fractions split across lines, and matrices lose their 2D structure. `(cid:NN)` tokens are font glyphs that the PDF itself provides no Unicode mapping for — no text-layer extractor can recover them. For faithful math-to-LaTeX conversion you need OCR-based tools such as [Marker](https://github.com/VikParuchuri/marker) or [Nougat](https://github.com/facebookresearch/nougat).
- **Scanned PDFs** have no text layer; install the OCR extra (see above).
- Layouts with **three or more columns** are not specifically handled.
- The **Browse…** button needs a GUI environment (it uses the OS folder dialog via tkinter). On a headless server, just type the path manually.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Address already in use` | Port 5000 is taken — change `port=5000` in `app.py` (e.g. to `5050`). |
| **Browse…** does nothing | No GUI available (e.g. bare SSH server). Type the output path manually. |
| Error writing to the output path | Make sure the user running `app.py` has write permission to that folder. |
| Preview shows raw text instead of rendered Markdown | The renderer loads from a CDN; when offline it falls back to raw text automatically. |

## Credits & license

- Conversion engine: [MarkItDown](https://github.com/microsoft/markitdown) — Microsoft, MIT License
- PDF parsing: [pdfplumber](https://github.com/jsvine/pdfplumber) — MIT License
- Markdown rendering in the preview: [marked](https://github.com/markedjs/marked) — MIT License
