"""
column_pdf.py — column-aware text extraction for multi-column PDFs
(academic papers in IEEE/ACM-style layouts and similar).

v3 changes
----------
1. Gutter detection now uses a horizontal occupancy profile (the empty
   vertical strip between the columns) instead of per-row gap statistics.
   Math-heavy pages produce many fragmented rows that broke the old
   statistical test; the occupancy profile is insensitive to that.
2. Row clustering is overlap-based instead of coordinate-bucketing, so
   superscripts/subscripts merge into their base line instead of
   becoming stray one-word rows.
3. Footnotes (small-font rows at the bottom of the page, e.g. IEEE
   author affiliations) are detected and moved to the end of the page
   so they no longer interrupt a sentence mid-column.
"""

import pdfplumber

GUTTER_MIN_GAP = 9        # Minimum width (pt) of the empty strip between columns
ROW_OVERLAP_RATIO = 0.4   # Words share a row if vertical overlap >= this share
                          # of the shorter word's height
COLUMN_EDGE_TOL = 25      # Slack (pt) when testing whether a row stays inside one column
WORD_CROSS_MARGIN = 4     # A word must extend this far past both sides of the gutter
                          # to count as physically crossing it
MIN_SIDE_WORD_RATIO = 0.2 # Each column must hold at least this share of the page's words
MAX_WIDE_ROW_RATIO = 0.5  # If more rows than this are full-width, treat page as single-column
FOOTNOTE_SIZE_RATIO = 0.9   # Footnote font < 90% of the body font size...
FOOTNOTE_TOP_RATIO = 0.72   # ...and located in the bottom ~28% of the page
MAX_FOOTNOTE_ROWS = 6       # Bigger small-font blocks (e.g. references) are body text


def _cluster_rows(words):
    """
    Groups words into rows by vertical overlap. Sub/superscripts overlap
    their base line vertically, so they merge into the same row instead
    of forming stray fragment rows (which both scrambled equations and
    broke the page statistics on math-heavy pages).
    """
    ws = sorted(words, key=lambda w: w["top"])
    rows = []
    cur, cur_top, cur_bottom = [], None, None
    for w in ws:
        if cur and min(cur_bottom, w["bottom"]) - w["top"] >= ROW_OVERLAP_RATIO * min(
            cur_bottom - cur_top, w["bottom"] - w["top"]
        ):
            cur.append(w)
            cur_top = min(cur_top, w["top"])
            cur_bottom = max(cur_bottom, w["bottom"])
        else:
            if cur:
                rows.append(cur)
            cur, cur_top, cur_bottom = [w], w["top"], w["bottom"]
    if cur:
        rows.append(cur)
    return rows


def _find_gutter(words, rows, page_width):
    """
    Finds the gutter as the widest vertical strip in the middle band of
    the page (30%..70% of width) that almost no word crosses, with a
    substantial share of the page's words fully on each side. Returns
    the strip's center x, or None for single-column pages.
    """
    x_lo, x_hi = int(page_width * 0.30), int(page_width * 0.70)
    # A few genuinely full-width elements (title, authors, wide figures)
    # are allowed to cross the gutter.
    cross_tol = max(2, round(0.08 * len(rows)))

    coverage = [0] * (x_hi - x_lo + 1)
    for w in words:
        a = max(x_lo, int(w["x0"]))
        b = min(x_hi, int(w["x1"]))
        for x in range(a, b + 1):
            coverage[x - x_lo] += 1

    best = None  # (width, center)
    run_start = None
    for i, c in enumerate(coverage + [10**9]):  # sentinel closes the last run
        if c <= cross_tol:
            if run_start is None:
                run_start = i
        else:
            if run_start is not None:
                width = i - run_start
                if width >= GUTTER_MIN_GAP:
                    center = x_lo + (run_start + i - 1) / 2
                    if best is None or width > best[0]:
                        best = (width, center)
                run_start = None

    if best is None:
        return None

    gutter_x = best[1]
    left_n = sum(1 for w in words if w["x1"] <= gutter_x)
    right_n = sum(1 for w in words if w["x0"] >= gutter_x)
    if (left_n < MIN_SIDE_WORD_RATIO * len(words)
            or right_n < MIN_SIDE_WORD_RATIO * len(words)):
        return None
    return gutter_x


def _words_to_text(words):
    """
    Renders a row as text. Normal rows: left-to-right. Tall rows (a
    multi-line equation or matrix fused together by a full-height brace)
    are decomposed back into baseline sub-lines first, so a stacked
    system of equations reads line by line instead of interleaved.
    """
    ws = sorted(words, key=lambda w: w["x0"])
    heights = sorted(w["bottom"] - w["top"] for w in ws)
    med_h = max(heights[len(heights) // 2], 1.0)
    extent = max(w["bottom"] for w in ws) - min(w["top"] for w in ws)

    if extent <= 2.2 * med_h or len(ws) < 4:
        return " ".join(w["text"] for w in ws)

    sub = {}
    step = max(3.0, med_h * 0.7)
    for w in ws:
        key = round(w["bottom"] / step)
        sub.setdefault(key, []).append(w)
    return "\n".join(
        " ".join(w["text"] for w in sorted(sub[k], key=lambda w: w["x0"]))
        for k in sorted(sub)
    )


def _split_row(row_words, gutter_x):
    """
    Classifies a row relative to the gutter:
    - ("left", text) / ("right", text): entirely within one column.
    - ("split", left_text, right_text): one line from each column at the
      same height.
    - ("wide", text): genuine full-width content (a word physically
      crosses the gutter, or the flow runs through it with no gap).
    The decision is positional — extra internal gaps inside a column's
    text (tables, math, references) do not affect it.
    """
    ws = sorted(row_words, key=lambda w: w["x0"])
    row_x0, row_x1 = ws[0]["x0"], max(w["x1"] for w in ws)

    if row_x1 <= gutter_x + COLUMN_EDGE_TOL:
        return ("left", _words_to_text(ws))
    if row_x0 >= gutter_x - COLUMN_EDGE_TOL:
        return ("right", _words_to_text(ws))

    for w in ws:
        if w["x0"] < gutter_x - WORD_CROSS_MARGIN and w["x1"] > gutter_x + WORD_CROSS_MARGIN:
            return ("wide", _words_to_text(ws))

    left_part = [w for w in ws if (w["x0"] + w["x1"]) / 2 < gutter_x]
    right_part = [w for w in ws if (w["x0"] + w["x1"]) / 2 >= gutter_x]
    if not left_part or not right_part:
        return ("wide", _words_to_text(ws))

    gap_at_gutter = min(w["x0"] for w in right_part) - max(w["x1"] for w in left_part)
    if gap_at_gutter >= GUTTER_MIN_GAP:
        return ("split", _words_to_text(left_part), _words_to_text(right_part))

    return ("wide", _words_to_text(ws))


def _body_font_size(words):
    """The page's dominant (body) font size, weighted by text length."""
    weights = {}
    for w in words:
        if "size" in w and w["size"]:
            key = round(w["size"], 1)
            weights[key] = weights.get(key, 0) + len(w["text"])
    if not weights:
        return None
    return max(weights, key=weights.get)


def _partition_footnotes(words, body_size, page_height):
    """
    Separates footnote words (small font, bottom of the page — e.g. IEEE
    author-affiliation blocks) from the main text BEFORE row clustering,
    so a footnote line can never merge with a body line sitting at the
    same height in the other column.

    Guard: a references section is also set in a small font and can
    reach the bottom of the page. A real footnote block is short, so if
    the candidate block has too many rows it is left untouched.
    """
    if body_size is None:
        return words, []
    fn = [
        w for w in words
        if w["top"] > FOOTNOTE_TOP_RATIO * page_height
        and w.get("size")
        and w["size"] < FOOTNOTE_SIZE_RATIO * body_size
    ]
    if not fn:
        return words, []
    fn_rows = _cluster_rows(fn)
    if len(fn_rows) > MAX_FOOTNOTE_ROWS:
        return words, []
    fn_ids = {id(w) for w in fn}
    main = [w for w in words if id(w) not in fn_ids]
    return main, ["\n".join(_words_to_text(r) for r in fn_rows)]


def extract_page_text(page) -> str:
    """
    Returns a page's text in correct reading order: for two-column pages
    the whole left column, then the whole right column; genuine
    full-width rows (which really break the page into an upper and a
    lower band) are inserted in place; footnotes are appended at the
    end of the page. Single-column pages use plain extraction.
    """
    words = page.extract_words(
        x_tolerance=1.5, y_tolerance=3, keep_blank_chars=False, extra_attrs=["size"]
    )
    if not words:
        return ""

    body_size = _body_font_size(words)
    main_words, footnotes = _partition_footnotes(words, body_size, page.height)

    rows = _cluster_rows(main_words)
    gutter_x = _find_gutter(main_words, rows, page.width)

    if gutter_x is None:
        return page.extract_text() or ""

    classified = [_split_row(row_words, gutter_x) for row_words in rows]

    # Sanity check: on a genuine two-column page, full-width rows are the
    # exception. If most rows are full-width, the "gutter" was a
    # coincidence (e.g. an aligned table on a single-column page).
    wide_count = sum(1 for k in classified if k[0] == "wide")
    if classified and wide_count > MAX_WIDE_ROW_RATIO * len(classified):
        return page.extract_text() or ""

    output: list[str] = []
    left_buffer: list[str] = []
    right_buffer: list[str] = []

    def flush():
        if left_buffer:
            output.append("\n".join(left_buffer))
            left_buffer.clear()
        if right_buffer:
            output.append("\n".join(right_buffer))
            right_buffer.clear()

    for kind, *parts in classified:
        if kind == "left":
            left_buffer.append(parts[0])
        elif kind == "right":
            right_buffer.append(parts[0])
        elif kind == "split":
            left_buffer.append(parts[0])
            right_buffer.append(parts[1])
        else:  # wide
            flush()
            output.append(parts[0])

    flush()
    if footnotes:
        output.append("\n".join(footnotes))
    return "\n".join(output)


def convert_pdf_column_aware(path: str) -> str:
    """Processes the whole PDF page by page using extract_page_text."""
    pages_text = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            pages_text.append(extract_page_text(page))
    return "\n\n".join(pages_text)
