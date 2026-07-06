#!/usr/bin/env python3
"""
pdf2md-web — a local web app for converting PDF/Office files to Markdown,
with visual file selection, a custom output path, and a side-by-side
PDF ↔ Markdown preview. Runs entirely locally; no file is ever sent to
an external server.

Run:
    pip install -r requirements.txt
    python app.py
Then open in your browser: http://127.0.0.1:5000
"""

import re
import time
import tempfile
import uuid
from pathlib import Path

from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    render_template,
    request,
    send_from_directory,
)

try:
    from markitdown import MarkItDown
except ImportError:
    raise SystemExit(
        "The markitdown library is not installed.\nRun: pip install 'markitdown[pdf]'"
    )

from column_pdf import convert_pdf_column_aware  # column-aware extraction, PDF-only

APP_DIR = Path(__file__).parent.resolve()
DOWNLOAD_CACHE = APP_DIR / ".download_cache"
DOWNLOAD_CACHE.mkdir(exist_ok=True)

CACHE_MAX_AGE_HOURS = 24  # cached .md files older than this are removed on startup

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024  # 100MB total request cap

md_engine = MarkItDown()


def clean_download_cache(max_age_hours: int = CACHE_MAX_AGE_HOURS) -> None:
    """Removes old cached files so the cache doesn't grow forever."""
    cutoff = time.time() - max_age_hours * 3600
    for p in DOWNLOAD_CACHE.glob("*.md"):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
        except OSError:
            pass


def estimate_tokens(text: str) -> int:
    """
    Token-count estimate. Latin text averages ~4 chars/token; non-Latin
    scripts (Persian/Arabic, CJK, ...) average closer to ~2 chars/token,
    so we weight the two character classes separately.
    """
    non_latin = len(re.findall(r"[^\x00-\x7F]", text))
    latin = len(text) - non_latin
    return max(1, latin // 4 + non_latin // 2)


def safe_stem(name: str) -> str:
    """A filesystem-safe version of the file's base name."""
    stem = Path(name).stem
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", stem).strip() or "converted"
    return stem[:120]


def unique_path(directory: Path, stem: str, ext: str = ".md") -> Path:
    """Avoids silently overwriting when two inputs share the same name."""
    candidate = directory / f"{stem}{ext}"
    i = 2
    while candidate.exists():
        candidate = directory / f"{stem} ({i}){ext}"
        i += 1
    return candidate


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/browse-folder", methods=["POST"])
def browse_folder():
    """
    Attempts to open the OS's native folder-picker dialog (tkinter).
    If the server environment has no GUI (e.g. no DISPLAY), returns a
    clear error and the user can type the path manually instead.
    """
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        folder = filedialog.askdirectory(title="Select the output folder")
        root.destroy()
        if folder:
            return jsonify({"ok": True, "path": folder})
        return jsonify({"ok": False, "error": "Selection cancelled"})
    except Exception as e:
        return jsonify({
            "ok": False,
            "error": f"Native dialog unavailable ({e}). Please type the path manually."
        })


@app.route("/api/convert", methods=["POST"])
def convert():
    files = request.files.getlist("files")
    output_dir = (request.form.get("output_dir") or "").strip()

    if not files:
        return jsonify({"ok": False, "error": "No files were sent"}), 400

    target_dir = None
    if output_dir:
        target_dir = Path(output_dir).expanduser()
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            return jsonify({
                "ok": False,
                "error": f"Cannot write to path \u201c{output_dir}\u201d: {e}"
            }), 400

    results = []
    for f in files:
        original_name = f.filename
        stem = safe_stem(original_name)
        suffix = Path(original_name).suffix

        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            f.save(tmp.name)
            tmp_path = Path(tmp.name)

        entry = {"name": original_name}
        try:
            original_size = tmp_path.stat().st_size
            if suffix.lower() == ".pdf":
                # For PDFs, use the column-aware module so multi-column
                # documents (like academic papers) are read correctly.
                md_text = convert_pdf_column_aware(str(tmp_path))
            else:
                md_text = md_engine.convert(str(tmp_path)).text_content
            md_bytes = md_text.encode("utf-8")

            # A copy is always kept in the download cache (a reliable fallback)
            cache_name = f"{uuid.uuid4().hex}_{stem}.md"
            (DOWNLOAD_CACHE / cache_name).write_bytes(md_bytes)

            saved_to = None
            write_error = None
            if target_dir:
                try:
                    out_path = unique_path(target_dir, stem)
                    out_path.write_bytes(md_bytes)
                    saved_to = str(out_path)
                except Exception as e:
                    write_error = str(e)

            entry.update({
                "ok": True,
                "original_size": original_size,
                "md_size": len(md_bytes),
                "reduction_pct": round((1 - len(md_bytes) / original_size) * 100) if original_size else 0,
                "tokens": estimate_tokens(md_text),
                "saved_to": saved_to,
                "write_error": write_error,
                "download_url": f"/api/download/{cache_name}",
                "view_url": f"/api/view/{cache_name}",
                "is_pdf": suffix.lower() == ".pdf",
            })
        except Exception as e:
            entry.update({"ok": False, "error": str(e)})
        finally:
            tmp_path.unlink(missing_ok=True)

        results.append(entry)

    return jsonify({"ok": True, "results": results})


@app.route("/api/download/<filename>")
def download(filename):
    return send_from_directory(DOWNLOAD_CACHE, filename, as_attachment=True)


@app.route("/api/view/<filename>")
def view_md(filename):
    """Serves the converted Markdown inline (used by the preview pane)."""
    path = (DOWNLOAD_CACHE / filename).resolve()
    if path.parent != DOWNLOAD_CACHE or not path.is_file():
        abort(404)
    return Response(path.read_text("utf-8"), mimetype="text/plain; charset=utf-8")


if __name__ == "__main__":
    clean_download_cache()
    print("Running at http://127.0.0.1:5000 ...")
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=False)
