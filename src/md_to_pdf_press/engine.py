#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
md2pdf_engine.py — 100% Local, Offline, Zero-Token Markdown-to-PDF Engine
=========================================================================
Converts single Markdown files, entire folders (batch), or multi-file merged books
into publication-grade PDFs using local Chromium (Edge / Chrome) over CDP +
bundled offline Marked.js, Mermaid.js, IBM Plex Sans Arabic & JetBrains Mono fonts.

Zero API calls · Zero AI tokens · Zero cloud dependencies · Full Arabic RTL + LTR Code BiDi.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import html
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Sequence

try:
    import aiohttp
except ImportError:  # Optional CDP WebSocket transport (`pip install md-to-pdf-press[cdp]`)
    aiohttp = None


SKILL_ROOT = Path(__file__).resolve().parent.parent
VENDOR_DIR = SKILL_ROOT / "vendor"
FONTS_DIR = VENDOR_DIR / "fonts"

ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]")
LATIN_RE = re.compile(r"[A-Za-z]")
FENCED_CODE_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
H1_RE = re.compile(r"^\s*#\s+(.+?)\s*$", re.MULTILINE)
HEADING_RE = re.compile(r"^\s*(#{1,3})\s+(.+?)\s*$", re.MULTILINE)


@dataclass
class ConvertOptions:
    theme: str = "light"            # "light" | "dark"
    orientation: str = "portrait"   # "portrait" | "landscape"
    paper: str = "A4"               # "A4" | "Letter"
    direction: str = "auto"         # "auto" | "rtl" | "ltr"
    page_numbers: bool = True
    include_cover: bool = False     # Auto cover page (default True on merged books)
    include_toc: bool = False       # Auto table of contents
    book_title: Optional[str] = None
    book_subtitle: Optional[str] = None
    font_scale: float = 1.0         # 0.85 .. 1.25
    css_file: Optional[Path] = None


@dataclass
class ConvertResult:
    source_paths: List[Path]
    output_pdf: Path
    pages: int = 0
    size_bytes: int = 0
    elapsed_sec: float = 0.0
    ok: bool = True
    error: str = ""


def find_local_browser() -> Path:
    """Locate Microsoft Edge or Google Chrome on Windows (portable across Home & Work PCs)."""
    env_browser = os.environ.get("MD2PDF_BROWSER")
    candidates = []
    if env_browser:
        candidates.append(Path(env_browser))

    prog_files = [
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        os.environ.get("ProgramFiles", r"C:\Program Files"),
        os.environ.get("LOCALAPPDATA", ""),
    ]
    rel_paths = [
        r"Microsoft\Edge\Application\msedge.exe",
        r"Google\Chrome\Application\chrome.exe",
        r"BraveSoftware\Brave-Browser\Application\brave.exe",
    ]
    for root in prog_files:
        if not root:
            continue
        for rel in rel_paths:
            candidates.append(Path(root) / rel)

    for cand in candidates:
        if cand.is_file():
            return cand

    for exe_name in ("msedge", "chrome", "chromium"):
        which = shutil.which(exe_name)
        if which:
            return Path(which)

    raise FileNotFoundError(
        "لم يتم العثور على متصفح Microsoft Edge أو Google Chrome محلياً لطباعة الـ PDF."
    )


def detect_direction(markdown_text: str, requested: str = "auto") -> str:
    if requested in ("rtl", "ltr"):
        return requested
    stripped = FENCED_CODE_RE.sub("", markdown_text)
    ar_count = len(ARABIC_RE.findall(stripped))
    lat_count = len(LATIN_RE.findall(stripped))
    total = ar_count + lat_count
    if total == 0:
        return "rtl"
    return "rtl" if (ar_count / total) >= 0.14 else "ltr"


def extract_first_title(markdown_text: str, fallback: str) -> str:
    m = H1_RE.search(markdown_text)
    if m:
        raw = m.group(1).strip()
        # Strip inline markdown backticks/asterisks for clean header/cover display
        raw = re.sub(r"[`*_~]+", "", raw).strip()
        return raw or fallback
    return fallback


def count_pdf_pages(pdf_path: Path) -> int:
    try:
        import pymupdf
        with pymupdf.open(str(pdf_path)) as doc:
            return len(doc)
    except Exception:
        try:
            from pypdf import PdfReader
            return len(PdfReader(str(pdf_path)).pages)
        except Exception:
            return 0


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _font_face_css() -> str:
    """Build @font-face declarations pointing directly to local bundled WOFF2 files."""
    if not FONTS_DIR.is_dir():
        return ""
    u = lambda name: (FONTS_DIR / name).as_uri()
    return f"""
    @font-face {{
      font-family: 'IBM Plex Sans Arabic';
      font-style: normal;
      font-weight: 400;
      src: url('{u("IBMPlexSansArabic-Arabic.woff2") if (FONTS_DIR / "IBMPlexSansArabic-Arabic.woff2").exists() else u("IBMPlexSansArabic-Regular.woff2")}') format('woff2');
    }}
    @font-face {{
      font-family: 'IBM Plex Sans Arabic';
      font-style: normal;
      font-weight: 600;
      src: url('{u("IBMPlexSansArabic-SemiBold.woff2")}') format('woff2');
    }}
    @font-face {{
      font-family: 'IBM Plex Sans Arabic';
      font-style: normal;
      font-weight: 700;
      src: url('{u("IBMPlexSansArabic-Bold.woff2")}') format('woff2');
    }}
    @font-face {{
      font-family: 'IBM Plex Sans Latin';
      font-style: normal;
      font-weight: 400;
      src: url('{u("IBMPlexSansArabic-Latin-Regular.woff2")}') format('woff2');
    }}
    @font-face {{
      font-family: 'IBM Plex Sans Latin';
      font-style: normal;
      font-weight: 600;
      src: url('{u("IBMPlexSansArabic-Latin-SemiBold.woff2")}') format('woff2');
    }}
    @font-face {{
      font-family: 'IBM Plex Sans Latin';
      font-style: normal;
      font-weight: 700;
      src: url('{u("IBMPlexSansArabic-Latin-Bold.woff2")}') format('woff2');
    }}
    @font-face {{
      font-family: 'JetBrains Mono';
      font-style: normal;
      font-weight: 400;
      src: url('{u("JetBrainsMono-Regular.woff2")}') format('woff2');
    }}
    @font-face {{
      font-family: 'JetBrains Mono';
      font-style: normal;
      font-weight: 600;
      src: url('{u("JetBrainsMono-SemiBold.woff2")}') format('woff2');
    }}
    """


def build_stylesheet(opts: ConvertOptions, doc_dir: str) -> str:
    is_dark = opts.theme.lower() == "dark"
    is_rtl = doc_dir == "rtl"
    scale = max(0.8, min(1.3, opts.font_scale))
    base_pt = round(10.4 * scale, 2)
    table_pt = round(8.7 * scale, 2)
    code_pt = round(8.8 * scale, 2)

    if not is_dark:
        palette = """
        :root {
          --bg-page: #FFFFFF;
          --bg-surface: #F6F7F9;
          --bg-elevated: #EEF1F6;
          --ink-primary: #14181F;
          --ink-secondary: #374151;
          --ink-muted: #64748B;
          --rule-strong: #14181F;
          --rule-hairline: #D5DAE2;
          --accent-brass: #B7791F;
          --accent-cobalt: #1D4ED8;
          --link-color: #1E40AF;
          --code-bg: #EEF2F7;
          --code-border: #CBD5E1;
          --code-ink: #0F172A;
          --pre-bg: #11161F;
          --pre-ink: #E5E7EB;
          --pre-border: #1F2937;
          --th-bg: #161D27;
          --th-ink: #F8FAFC;
          --tr-even: #F8FAFC;
          --blockquote-bg: #F8F9FB;
          --blockquote-bar: #94A3B8;
        }
        """
    else:
        palette = """
        :root {
          --bg-page: #0D1117;
          --bg-surface: #151B23;
          --bg-elevated: #1C2430;
          --ink-primary: #E6EDF3;
          --ink-secondary: #C2CBD6;
          --ink-muted: #8B949E;
          --rule-strong: #E6EDF3;
          --rule-hairline: #2A3441;
          --accent-brass: #E3A018;
          --accent-cobalt: #58A6FF;
          --link-color: #79C0FF;
          --code-bg: #1E2633;
          --code-border: #303B4D;
          --code-ink: #F2CC60;
          --pre-bg: #090C10;
          --pre-ink: #E6EDF3;
          --pre-border: #263040;
          --th-bg: #1F2937;
          --th-ink: #F8FAFC;
          --tr-even: #121820;
          --blockquote-bg: #141A22;
          --blockquote-bar: #4B5563;
        }
        """

    page_size = f"{opts.paper} {opts.orientation}"
    if is_dark:
        # Full-bleed dark page with internal padding so zero white border appears
        page_rule = f"""
        @page {{
          size: {page_size};
          margin: 12mm 13mm 14mm 13mm;
          background: #0D1117;
        }}
        .dark-bleed-bg {{
          position: fixed;
          top: -20mm;
          left: -20mm;
          right: -20mm;
          bottom: -20mm;
          background: #0D1117;
          z-index: -10;
        }}
        """
    else:
        page_rule = f"""
        @page {{
          size: {page_size};
          margin: 15mm 14mm 17mm 14mm;
        }}
        """

    border_side = "border-right" if is_rtl else "border-left"
    opp_radius = "8px 0 0 8px" if is_rtl else "0 8px 8px 0"
    cell_align = "right" if is_rtl else "left"

    return f"""
    {_font_face_css()}
    {palette}
    {page_rule}

    * {{
      box-sizing: border-box;
      -webkit-print-color-adjust: exact !important;
      print-color-adjust: exact !important;
    }}

    html, body {{
      margin: 0;
      padding: 0;
      background-color: var(--bg-page);
      color: var(--ink-primary);
      font-family: 'IBM Plex Sans Arabic', 'IBM Plex Sans Latin', 'Segoe UI', Tahoma, sans-serif;
      font-size: {base_pt}pt;
      line-height: 1.72;
      direction: {doc_dir};
      text-align: {cell_align};
      word-break: normal;
      overflow-wrap: break-word;
    }}

    /* Cover Page for Merged Books or Executive Reports */
    .book-cover {{
      min-height: 245mm;
      display: flex;
      flex-direction: column;
      justify-content: space-between;
      padding: 18mm 10mm 14mm 10mm;
      border-top: 5px solid var(--rule-strong);
      border-bottom: 2px solid var(--rule-hairline);
      page-break-after: always;
      break-after: page;
    }}
    .cover-kicker {{
      display: inline-block;
      font-size: 9pt;
      font-weight: 700;
      letter-spacing: 0.06em;
      text-transform: uppercase;
      color: var(--accent-brass);
      border-bottom: 2px solid var(--accent-brass);
      padding-bottom: 4px;
      margin-bottom: 14mm;
    }}
    .cover-title {{
      font-size: 25pt;
      font-weight: 700;
      line-height: 1.32;
      color: var(--ink-primary);
      margin: 0 0 6mm 0;
    }}
    .cover-subtitle {{
      font-size: 12pt;
      color: var(--ink-secondary);
      line-height: 1.65;
      margin: 0 0 10mm 0;
    }}
    .cover-meta-grid {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 10px;
      border-top: 1px solid var(--rule-hairline);
      padding-top: 6mm;
      font-size: 9pt;
      color: var(--ink-muted);
    }}
    .cover-meta-item strong {{
      display: block;
      color: var(--ink-primary);
      font-size: 10.5pt;
      margin-top: 2px;
    }}

    /* Auto Table of Contents */
    .book-toc {{
      padding: 4mm 0 8mm 0;
      page-break-after: always;
      break-after: page;
    }}
    .book-toc h2 {{
      margin-top: 0;
      font-size: 16pt;
      border-bottom: 2px solid var(--rule-strong);
      padding-bottom: 6px;
    }}
    .toc-list {{
      list-style: none;
      padding: 0;
      margin: 10px 0 0 0;
    }}
    .toc-item {{
      padding: 5px 0;
      border-bottom: 1px dashed var(--rule-hairline);
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      gap: 12px;
    }}
    .toc-item a {{
      color: var(--ink-primary);
      text-decoration: none;
      font-weight: 600;
    }}
    .toc-item.toc-h2 {{
      padding-inline-start: 16px;
      font-size: 9.5pt;
    }}
    .toc-item.toc-h2 a {{
      font-weight: 400;
      color: var(--ink-secondary);
    }}
    .toc-badge {{
      font-family: 'JetBrains Mono', monospace;
      font-size: 8pt;
      color: var(--ink-muted);
      direction: ltr;
      unicode-bidi: isolate;
      white-space: nowrap;
    }}

    /* Chapter Separation in Merged Books */
    .md-chapter + .md-chapter {{
      page-break-before: always;
      break-before: page;
    }}
    .chapter-ribbon {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 8.2pt;
      color: var(--ink-muted);
      border-bottom: 1px solid var(--rule-hairline);
      padding-bottom: 4px;
      margin-bottom: 10px;
    }}
    .chapter-ribbon code {{
      font-size: 7.8pt;
    }}

    /* Typography & Headings */
    h1, h2, h3, h4, h5, h6 {{
      color: var(--ink-primary);
      font-weight: 700;
      line-height: 1.36;
      page-break-after: avoid;
      break-after: avoid;
    }}
    h1 {{
      font-size: 18.5pt;
      margin: 0 0 12px 0;
      padding-bottom: 9px;
      border-bottom: 2.5px solid var(--rule-strong);
      position: relative;
    }}
    h1::after {{
      content: '';
      display: block;
      width: 56px;
      height: 4px;
      background: var(--accent-brass);
      margin-top: 7px;
    }}
    h2 {{
      font-size: 14pt;
      margin: 20px 0 9px 0;
      padding-bottom: 5px;
      border-bottom: 1px solid var(--rule-hairline);
      {border_side}: 4px solid var(--accent-brass);
      padding-inline-start: 9px;
    }}
    h3 {{
      font-size: 11.6pt;
      margin: 15px 0 6px 0;
      color: var(--ink-primary);
    }}
    h4 {{
      font-size: 10.5pt;
      margin: 12px 0 4px 0;
    }}

    p {{
      margin: 0 0 9px 0;
    }}

    ul, ol {{
      margin: 4px 0 11px 0;
      padding-inline-start: 22px;
    }}
    li {{
      margin-bottom: 4.5px;
    }}
    li > ul, li > ol {{
      margin-top: 3px;
      margin-bottom: 4px;
    }}

    hr {{
      border: 0;
      border-top: 1px solid var(--rule-hairline);
      margin: 16px 0;
    }}

    a {{
      color: var(--link-color);
      text-decoration: underline;
      text-underline-offset: 2px;
      overflow-wrap: anywhere;
    }}

    /* Inline Code & Fenced Code — Strict LTR BiDi Isolation */
    code {{
      font-family: 'JetBrains Mono', Consolas, 'Courier New', monospace;
      font-size: {code_pt}pt;
      direction: ltr;
      unicode-bidi: isolate;
      background: var(--code-bg);
      color: var(--code-ink);
      border: 1px solid var(--code-border);
      border-radius: 4px;
      padding: 1px 5px;
      overflow-wrap: anywhere;
    }}
    code.code-short {{
      white-space: nowrap;
      overflow-wrap: normal;
    }}

    pre {{
      direction: ltr;
      text-align: left;
      unicode-bidi: isolate;
      background: var(--pre-bg);
      color: var(--pre-ink);
      border: 1px solid var(--pre-border);
      border-radius: 6px;
      padding: 10px 13px;
      margin: 10px 0 14px 0;
      overflow-x: auto;
      white-space: pre-wrap;
      word-break: break-word;
      break-inside: avoid;
      page-break-inside: avoid;
    }}
    pre code {{
      background: transparent;
      color: inherit;
      border: none;
      padding: 0;
      font-size: {code_pt}pt;
      line-height: 1.55;
    }}

    /* Blockquotes & GitHub Alerts ([!IMPORTANT], [!TIP], [!WARNING], [!NOTE], [!CAUTION]) */
    blockquote {{
      margin: 10px 0 13px 0;
      padding: 9px 13px;
      background: var(--blockquote-bg);
      {border_side}: 4px solid var(--blockquote-bar);
      border-radius: {opp_radius};
      color: var(--ink-secondary);
      break-inside: avoid;
      page-break-inside: avoid;
    }}
    blockquote p:last-child, blockquote ul:last-child {{
      margin-bottom: 0;
    }}

    .gfm-alert {{
      margin: 11px 0 14px 0;
      padding: 10px 14px;
      border-radius: {opp_radius};
      border: 1px solid var(--rule-hairline);
      {border_side}-width: 4.5px;
      break-inside: avoid;
      page-break-inside: avoid;
    }}
    .gfm-alert-header {{
      display: flex;
      align-items: center;
      gap: 7px;
      font-weight: 700;
      font-size: 9.5pt;
      margin-bottom: 5px;
    }}
    .gfm-alert-header svg {{
      width: 15px;
      height: 15px;
      flex-shrink: 0;
    }}
    .gfm-alert p:last-child {{
      margin-bottom: 0;
    }}

    .gfm-alert-important {{
      background: {"#F5F0FF" if not is_dark else "#1D162B"};
      {border_side}-color: {"#7C3AED" if not is_dark else "#A78BFA"};
    }}
    .gfm-alert-important .gfm-alert-header {{ color: {"#6D28D9" if not is_dark else "#C4B5FD"}; }}

    .gfm-alert-tip {{
      background: {"#ECFDF5" if not is_dark else "#10231C"};
      {border_side}-color: {"#059669" if not is_dark else "#34D399"};
    }}
    .gfm-alert-tip .gfm-alert-header {{ color: {"#047857" if not is_dark else "#6EE7B7"}; }}

    .gfm-alert-warning {{
      background: {"#FFFBEB" if not is_dark else "#261D0D"};
      {border_side}-color: {"#D97706" if not is_dark else "#FBBF24"};
    }}
    .gfm-alert-warning .gfm-alert-header {{ color: {"#B45309" if not is_dark else "#FCD34D"}; }}

    .gfm-alert-note {{
      background: {"#EFF6FF" if not is_dark else "#111D2E"};
      {border_side}-color: {"#2563EB" if not is_dark else "#60A5FA"};
    }}
    .gfm-alert-note .gfm-alert-header {{ color: {"#1D4ED8" if not is_dark else "#93C5FD"}; }}

    .gfm-alert-caution {{
      background: {"#FEF2F2" if not is_dark else "#281316"};
      {border_side}-color: {"#DC2626" if not is_dark else "#F87171"};
    }}
    .gfm-alert-caution .gfm-alert-header {{ color: {"#B91C1C" if not is_dark else "#FCA5A5"}; }}

    /* Wide GFM Tables — Multi-Page Header Repeat + Zero Arabic Ligature Break */
    table {{
      width: 100%;
      border-collapse: collapse;
      margin: 11px 0 16px 0;
      font-size: {table_pt}pt;
      line-height: 1.5;
      word-break: normal;
    }}
    thead {{
      display: table-header-group;
    }}
    tr {{
      break-inside: avoid;
      page-break-inside: avoid;
    }}
    th {{
      background: var(--th-bg);
      color: var(--th-ink);
      font-weight: 700;
      padding: 7px 8px;
      border: 1px solid var(--th-bg);
      text-align: {cell_align};
    }}
    td {{
      padding: 6.5px 8px;
      border: 0.75pt solid var(--rule-hairline);
      vertical-align: top;
      text-align: {cell_align};
    }}
    tbody tr:nth-child(even) td {{
      background: var(--tr-even);
    }}
    td code, th code {{
      font-size: {round(table_pt * 0.93, 2)}pt;
      padding: 0.5px 4px;
    }}

    /* Images & Contact Sheets */
    img {{
      max-width: 100%;
      height: auto;
      display: block;
      margin: 10px auto;
      border-radius: 5px;
      border: 1px solid var(--rule-hairline);
      break-inside: avoid;
      page-break-inside: avoid;
    }}
    figure {{
      margin: 12px 0;
      text-align: center;
      break-inside: avoid;
      page-break-inside: avoid;
    }}
    figcaption {{
      font-size: 8.4pt;
      color: var(--ink-muted);
      margin-top: 5px;
    }}

    /* Mermaid Vector Diagrams */
    .mermaid-wrap {{
      margin: 12px 0 16px 0;
      padding: 12px 10px;
      background: var(--bg-surface);
      border: 1px solid var(--rule-hairline);
      border-radius: 7px;
      text-align: center;
      direction: ltr;
      break-inside: avoid;
      page-break-inside: avoid;
      overflow: hidden;
    }}
    .mermaid svg {{
      max-width: 100% !important;
      height: auto !important;
      display: inline-block;
    }}
    .mermaid .nodeLabel, .mermaid foreignObject div {{
      unicode-bidi: plaintext;
      line-height: 1.45;
    }}

    /* Checkboxes */
    input[type="checkbox"] {{
      accent-color: var(--accent-brass);
      transform: scale(1.08);
      margin-inline-end: 6px;
    }}
    """


def build_html_document(
    chapters: Sequence[tuple[Path, str]],
    opts: ConvertOptions,
) -> tuple[str, str, str]:
    """
    Build a self-contained offline HTML document referencing local vendor Marked + Mermaid.
    Returns (html_string, doc_title, doc_direction).
    """
    combined_md = "\n\n".join(text for _, text in chapters)
    doc_dir = detect_direction(combined_md, opts.direction)
    is_rtl = doc_dir == "rtl"
    is_dark = opts.theme.lower() == "dark"

    first_path, first_md = chapters[0]
    auto_title = opts.book_title or extract_first_title(first_md, first_path.stem)
    subtitle = opts.book_subtitle or (
        f"نسخة مجمّعة تضم {len(chapters)} ملفات مرجعية" if len(chapters) > 1 else ""
    )

    marked_uri = (VENDOR_DIR / "marked.min.js").as_uri()
    mermaid_uri = (VENDOR_DIR / "mermaid.min.js").as_uri()

    payload_items = []
    total_words = 0
    for idx, (md_path, md_text) in enumerate(chapters, start=1):
        total_words += len(md_text.split())
        payload_items.append(
            {
                "index": idx,
                "fileName": md_path.name,
                "stem": md_path.stem,
                "baseUrl": md_path.resolve().parent.as_uri() + "/",
                "title": extract_first_title(md_text, md_path.stem),
                "markdown": md_text,
            }
        )

    safe_json = json.dumps(
        {
            "chapters": payload_items,
            "isMulti": len(chapters) > 1,
            "includeCover": bool(opts.include_cover),
            "includeToc": bool(opts.include_toc),
            "bookTitle": auto_title,
            "bookSubtitle": subtitle,
            "totalWords": total_words,
            "isRtl": is_rtl,
            "isDark": is_dark,
            "dateStr": time.strftime("%Y-%m-%d"),
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")

    css = build_stylesheet(opts, doc_dir)
    custom_css = ""
    if opts.css_file is not None:
        # Link the original file so relative fonts and images resolve alongside it.
        css_uri = html.escape(opts.css_file.resolve().as_uri())
        custom_css = f'\n  <link rel="stylesheet" href="{css_uri}">'

    mermaid_vars = (
        {
            "background": "#151B23",
            "primaryColor": "#1E293B",
            "primaryTextColor": "#F1F5F9",
            "primaryBorderColor": "#E3A018",
            "lineColor": "#79C0FF",
            "secondaryColor": "#1C2430",
            "tertiaryColor": "#151B23",
            "fontFamily": '"IBM Plex Sans Arabic", "Segoe UI", Tahoma, sans-serif',
            "fontSize": "13px",
        }
        if is_dark
        else {
            "background": "#F6F7F9",
            "primaryColor": "#FFFFFF",
            "primaryTextColor": "#14181F",
            "primaryBorderColor": "#1E293B",
            "lineColor": "#B7791F",
            "secondaryColor": "#EEF1F6",
            "tertiaryColor": "#F8FAFC",
            "fontFamily": '"IBM Plex Sans Arabic", "Segoe UI", Tahoma, sans-serif',
            "fontSize": "13px",
        }
    )
    mermaid_vars_json = json.dumps(mermaid_vars, ensure_ascii=False)

    html_doc = f"""<!DOCTYPE html>
<html lang="{"ar" if is_rtl else "en"}" dir="{doc_dir}">
<head>
  <meta charset="UTF-8" />
  <title>{html.escape(auto_title)}</title>
  <style>{css}</style>{custom_css}
  <script src="{marked_uri}"></script>
  <script src="{mermaid_uri}"></script>
</head>
<body>
  {"<div class='dark-bleed-bg'></div>" if is_dark else ""}
  <div id="cover-root"></div>
  <div id="toc-root"></div>
  <main id="content-root"></main>

  <script id="md-payload" type="application/json">{safe_json}</script>
  <script>
  (async function() {{
    window.__MD_PDF_READY = false;
    window.__MD_PDF_ERROR = null;

    const ALERT_META = {{
      IMPORTANT: {{
        ar: 'هام جداً · IMPORTANT',
        en: 'IMPORTANT',
        cls: 'gfm-alert-important',
        svg: '<svg viewBox="0 0 16 16" fill="currentColor"><path d="M0 1.75C0 .784.784 0 1.75 0h12.5C15.216 0 16 .784 16 1.75v9.5A1.75 1.75 0 0 1 14.25 13H8.06l-2.573 2.573A1.458 1.458 0 0 1 3 14.543V13H1.75A1.75 1.75 0 0 1 0 11.25Zm1.75-.25a.25.25 0 0 0-.25.25v9.5c0 .138.112.25.25.25h2a.75.75 0 0 1 .75.75v2.19l2.72-2.72a.749.749 0 0 1 .53-.22h6.5a.25.25 0 0 0 .25-.25v-9.5a.25.25 0 0 0-.25-.25Zm7 2.25v2.5a.75.75 0 0 1-1.5 0v-2.5a.75.75 0 0 1 1.5 0ZM9 9a1 1 0 1 1-2 0 1 1 0 0 1 2 0Z"/></svg>'
      }},
      TIP: {{
        ar: 'نصيحة عملية · TIP',
        en: 'TIP',
        cls: 'gfm-alert-tip',
        svg: '<svg viewBox="0 0 16 16" fill="currentColor"><path d="M8 1.5c-2.363 0-4 1.69-4 3.75 0 .984.424 1.625.984 2.304l.214.253c.223.264.47.556.673.848.284.411.537.896.621 1.49a.75.75 0 0 1-1.484.211c-.04-.282-.163-.547-.37-.847a8.456 8.456 0 0 0-.542-.68c-.084-.1-.173-.205-.268-.32C3.201 7.75 2.5 6.766 2.5 5.25 2.5 2.31 4.863 0 8 0s5.5 2.31 5.5 5.25c0 1.516-.701 2.5-1.328 3.259-.095.115-.184.22-.268.319-.207.245-.383.453-.541.681-.208.3-.33.565-.37.847a.751.751 0 0 1-1.485-.212c.084-.593.337-1.078.621-1.489.203-.292.45-.584.673-.848.075-.088.147-.173.213-.253.561-.679.985-1.32.985-2.304 0-2.06-1.637-3.75-4-3.75ZM5.75 12h4.5a.75.75 0 0 1 0 1.5h-4.5a.75.75 0 0 1 0-1.5ZM6 15.25a.75.75 0 0 1 .75-.75h2.5a.75.75 0 0 1 0 1.5h-2.5a.75.75 0 0 1-.75-.75Z"/></svg>'
      }},
      WARNING: {{
        ar: 'تحذير هام · WARNING',
        en: 'WARNING',
        cls: 'gfm-alert-warning',
        svg: '<svg viewBox="0 0 16 16" fill="currentColor"><path d="M6.457 1.047c.659-1.234 2.427-1.234 3.086 0l6.082 11.378A1.75 1.75 0 0 1 14.082 15H1.918a1.75 1.75 0 0 1-1.543-2.575Zm1.763.707a.25.25 0 0 0-.44 0L1.698 13.132a.25.25 0 0 0 .22.368h12.164a.25.25 0 0 0 .22-.368Zm.53 3.996v2.5a.75.75 0 0 1-1.5 0v-2.5a.75.75 0 0 1 1.5 0ZM9 11a1 1 0 1 1-2 0 1 1 0 0 1 2 0Z"/></svg>'
      }},
      NOTE: {{
        ar: 'ملاحظة · NOTE',
        en: 'NOTE',
        cls: 'gfm-alert-note',
        svg: '<svg viewBox="0 0 16 16" fill="currentColor"><path d="M0 8a8 8 0 1 1 16 0A8 8 0 0 1 0 8Zm8-6.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13ZM6.5 7.75A.75.75 0 0 1 7.25 7h1a.75.75 0 0 1 .75.75v2.75h.25a.75.75 0 0 1 0 1.5h-2a.75.75 0 0 1 0-1.5h.25v-2h-.25a.75.75 0 0 1-.75-.75ZM8 6a1 1 0 1 1 0-2 1 1 0 0 1 0 2Z"/></svg>'
      }},
      CAUTION: {{
        ar: 'تنبيه حرج · CAUTION',
        en: 'CAUTION',
        cls: 'gfm-alert-caution',
        svg: '<svg viewBox="0 0 16 16" fill="currentColor"><path d="M4.47.22A.749.749 0 0 1 5 0h6c.199 0 .389.079.53.22l4.25 4.25c.141.14.22.331.22.53v6a.749.749 0 0 1-.22.53l-4.25 4.25A.749.749 0 0 1 11 16H5a.749.749 0 0 1-.53-.22L.22 11.53A.749.749 0 0 1 0 11V5c0-.199.079-.389.22-.53Zm.84 1.28L1.5 5.31v5.38l3.81 3.81h5.38l3.81-3.81V5.31L10.69 1.5ZM8 4a.75.75 0 0 1 .75.75v3.5a.75.75 0 0 1-1.5 0v-3.5A.75.75 0 0 1 8 4Zm0 8a1 1 0 1 1 0-2 1 1 0 0 1 0 2Z"/></svg>'
      }}
    }};

    function isRelativeUrl(u) {{
      if (!u) return false;
      return !/^(https?:|file:|data:|mailto:|#|javascript:)/i.test(u.trim());
    }}

    function normalizeArabicBoldDelimiters(md) {{
      // Fix CommonMark flanking limitation when Arabic proclitics (و / ف / ب / ل / ك) precede **bold**
      const lines = md.split('\\n');
      let inFence = false;
      return lines.map(line => {{
        if (/^\\s*```/.test(line)) {{
          inFence = !inFence;
          return line;
        }}
        if (inFence) return line;
        return line.replace(/([\\u0600-\\u06FF])\\*\\*(?=[^\\s*])([^\\n*]+?)\\*\\*/g, '$1<strong>$2</strong>');
      }}).join('\\n');
    }}

    try {{
      const payload = JSON.parse(document.getElementById('md-payload').textContent);
      marked.setOptions({{ gfm: true, breaks: false }});

      // 1. Optional Book Cover
      if (payload.includeCover) {{
        const coverEl = document.getElementById('cover-root');
        const kicker = payload.isRtl ? 'وثيقة مرجعية محلية · 0 TOKENS EDITION' : 'LOCAL REFERENCE MONOGRAPH · 0 TOKENS';
        const filesLabel = payload.isRtl ? 'عدد الملفات' : 'Source Files';
        const wordsLabel = payload.isRtl ? 'إجمالي الكلمات' : 'Word Count';
        const dateLabel = payload.isRtl ? 'تاريخ التصدير' : 'Generated';
        coverEl.innerHTML = `
          <section class="book-cover">
            <div>
              <div class="cover-kicker">${{kicker}}</div>
              <h1 class="cover-title" style="border:none;font-size:25pt;">${{payload.bookTitle}}</h1>
              ${{payload.bookSubtitle ? `<p class="cover-subtitle">${{payload.bookSubtitle}}</p>` : ''}}
            </div>
            <div class="cover-meta-grid">
              <div class="cover-meta-item">${{filesLabel}}<strong>${{payload.chapters.length}} Markdown</strong></div>
              <div class="cover-meta-item">${{wordsLabel}}<strong>${{payload.totalWords.toLocaleString()}}</strong></div>
              <div class="cover-meta-item">${{dateLabel}}<strong>${{payload.dateStr}}</strong></div>
            </div>
          </section>
        `;
      }}

      const contentRoot = document.getElementById('content-root');
      const tocEntries = [];
      let headingSeq = 0;

      // 2. Render Each Chapter
      for (const ch of payload.chapters) {{
        const sec = document.createElement('section');
        sec.className = 'md-chapter';

        if (payload.isMulti) {{
          const rib = document.createElement('div');
          rib.className = 'chapter-ribbon';
          rib.innerHTML = `<span>${{payload.isRtl ? 'القسم' : 'Chapter'}} ${{ch.index}} / ${{payload.chapters.length}}</span><code>${{ch.fileName}}</code>`;
          sec.appendChild(rib);
        }}

        const bodyDiv = document.createElement('div');
        bodyDiv.innerHTML = marked.parse(normalizeArabicBoldDelimiters(ch.markdown));

        // Keep short inline code chips (timestamps like 00:06:45, $20, CLI flags) on a single unbroken line
        bodyDiv.querySelectorAll('code').forEach(c => {{
          if (c.parentElement && c.parentElement.tagName === 'PRE') return;
          const txt = (c.textContent || '').trim();
          if (txt.length > 0 && txt.length <= 17 && !txt.includes('/')) {{
            c.classList.add('code-short');
          }}
        }});

        // Resolve relative images & links against this chapter's own directory
        bodyDiv.querySelectorAll('img[src]').forEach(img => {{
          const raw = img.getAttribute('src');
          if (isRelativeUrl(raw)) {{
            try {{ img.src = new URL(raw, ch.baseUrl).href; }} catch (e) {{}}
          }}
        }});
        bodyDiv.querySelectorAll('a[href]').forEach(a => {{
          const raw = a.getAttribute('href');
          if (isRelativeUrl(raw)) {{
            try {{ a.href = new URL(raw, ch.baseUrl).href; }} catch (e) {{}}
          }}
        }});

        // Transform GitHub Alerts: > [!IMPORTANT], > [!TIP], > [!WARNING], > [!NOTE], > [!CAUTION]
        bodyDiv.querySelectorAll('blockquote').forEach(bq => {{
          const firstP = bq.querySelector('p');
          if (!firstP) return;
          const m = firstP.innerHTML.trim().match(/^\\[!(IMPORTANT|TIP|WARNING|NOTE|CAUTION)\\](?:<br\\s*\\/?>|\\s*)/i);
          if (!m) return;
          const kind = m[1].toUpperCase();
          const meta = ALERT_META[kind];
          if (!meta) return;

          firstP.innerHTML = firstP.innerHTML.trim().slice(m[0].length).trim();
          const alertDiv = document.createElement('div');
          alertDiv.className = `gfm-alert ${{meta.cls}}`;

          const hdr = document.createElement('div');
          hdr.className = 'gfm-alert-header';
          hdr.innerHTML = `${{meta.svg}}<span>${{payload.isRtl ? meta.ar : meta.en}}</span>`;
          alertDiv.appendChild(hdr);

          while (bq.firstChild) {{
            const node = bq.firstChild;
            if (node.tagName === 'P' && !node.innerHTML.trim()) {{
              bq.removeChild(node);
            }} else {{
              alertDiv.appendChild(node);
            }}
          }}
          bq.replaceWith(alertDiv);
        }});

        // Prepare Mermaid blocks
        bodyDiv.querySelectorAll('pre > code.language-mermaid').forEach(codeEl => {{
          const pre = codeEl.parentElement;
          const wrap = document.createElement('div');
          wrap.className = 'mermaid-wrap';
          const mDiv = document.createElement('div');
          mDiv.className = 'mermaid';
          mDiv.textContent = codeEl.textContent;
          wrap.appendChild(mDiv);
          pre.replaceWith(wrap);
        }});

        // Collect headings for TOC & clickable anchors
        bodyDiv.querySelectorAll('h1, h2').forEach(h => {{
          headingSeq += 1;
          const hid = `sec-anchor-${{headingSeq}}`;
          h.id = hid;
          tocEntries.push({{
            id: hid,
            level: h.tagName.toLowerCase(),
            text: h.textContent.trim(),
            fileName: ch.fileName
          }});
        }});

        sec.appendChild(bodyDiv);
        contentRoot.appendChild(sec);
      }}

      // 3. Build Auto Table of Contents if requested
      if (payload.includeToc && tocEntries.length > 1) {{
        const tocRoot = document.getElementById('toc-root');
        const tocTitle = payload.isRtl ? 'فهرس المحتويات' : 'Table of Contents';
        const itemsHtml = tocEntries.map(item => `
          <li class="toc-item toc-${{item.level}}">
            <a href="#${{item.id}}">${{item.text}}</a>
            ${{payload.isMulti && item.level === 'h1' ? `<span class="toc-badge">${{item.fileName}}</span>` : ''}}
          </li>
        `).join('');
        tocRoot.innerHTML = `
          <nav class="book-toc">
            <h2>${{tocTitle}}</h2>
            <ul class="toc-list">${{itemsHtml}}</ul>
          </nav>
        `;
      }}

      // 4. Render Mermaid diagrams offline
      const mermaidNodes = Array.from(document.querySelectorAll('.mermaid'));
      if (mermaidNodes.length > 0 && window.mermaid) {{
        // Auto-convert wide 5+ node LR flowcharts in Portrait mode into compact wrapped labels
        mermaid.initialize({{
          startOnLoad: false,
          securityLevel: 'loose',
          theme: 'base',
          themeVariables: {mermaid_vars_json},
          flowchart: {{ htmlLabels: true, curve: 'basis', useMaxWidth: true, wrappingWidth: 160 }}
        }});
        await mermaid.run({{ nodes: mermaidNodes }});
        // Enforce natural RTL alignment on Mermaid HTML node labels that contain Arabic script
        document.querySelectorAll('.mermaid .nodeLabel').forEach(lbl => {{
          if (/[\\u0600-\\u06FF]/.test(lbl.textContent || '')) {{
            lbl.setAttribute('dir', 'rtl');
            lbl.style.direction = 'rtl';
            lbl.style.unicodeBidi = 'isolate';
          }}
        }});
      }}

      // 5. Wait for fonts & local images to finish decoding
      if (document.fonts && document.fonts.ready) {{
        await document.fonts.ready;
      }}
      const imgs = Array.from(document.images);
      await Promise.all(imgs.map(img => {{
        if (img.complete) return Promise.resolve();
        return new Promise(res => {{
          img.addEventListener('load', res, {{ once: true }});
          img.addEventListener('error', res, {{ once: true }});
        }});
      }}));

      // Small settle frame for SVG bounding boxes
      await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
      window.__MD_PDF_READY = true;
    }} catch (err) {{
      window.__MD_PDF_ERROR = String(err && err.stack ? err.stack : err);
      window.__MD_PDF_READY = true;
    }}
  }})();
  </script>
</body>
</html>
"""
    return html_doc, auto_title, doc_dir


class HeadlessPdfPrinter:
    """Persistent local Chromium (Edge / Chrome) CDP session for fast multi-file PDF printing."""

    def __init__(self, browser_exe: Optional[Path] = None):
        self.browser_exe = browser_exe or find_local_browser()
        self.port: int = 0
        self.proc: Optional[subprocess.Popen] = None
        self.profile_dir: Optional[str] = None
        self._http: Optional[aiohttp.ClientSession] = None

    async def __aenter__(self) -> "HeadlessPdfPrinter":
        self.port = _pick_free_port()
        self.profile_dir = tempfile.mkdtemp(prefix="md2pdf_edge_profile_")
        cmd = [
            str(self.browser_exe),
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-sync",
            "--allow-file-access-from-files",
            f"--user-data-dir={self.profile_dir}",
            f"--remote-debugging-port={self.port}",
            "about:blank",
        ]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        self._http = aiohttp.ClientSession()

        # Poll /json/version until CDP is ready (typically ~350ms)
        deadline = time.perf_counter() + 12.0
        while time.perf_counter() < deadline:
            try:
                async with self._http.get(
                    f"http://127.0.0.1:{self.port}/json/version",
                    timeout=aiohttp.ClientTimeout(total=0.6),
                ) as resp:
                    if resp.status == 200:
                        return self
            except Exception:
                await asyncio.sleep(0.08)

        await self.close()
        raise RuntimeError("تعذر تشغيل محرك الطباعة المحلي (Chromium CDP Timeout).")

    async def __aexit__(self, exc_type, exc, tb):
        await self.close()

    async def close(self):
        if self._http:
            try:
                await self._http.close()
            except Exception:
                pass
            self._http = None
        if self.proc:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None
        if self.profile_dir and os.path.isdir(self.profile_dir):
            shutil.rmtree(self.profile_dir, ignore_errors=True)
            self.profile_dir = None

    async def _cdp_send(self, ws: aiohttp.ClientWebSocketResponse, msg_id: int, method: str, params: dict) -> dict:
        await ws.send_json({"id": msg_id, "method": method, "params": params})
        while True:
            msg = await ws.receive(timeout=45.0)
            if msg.type == aiohttp.WSMsgType.TEXT:
                data = json.loads(msg.data)
                if data.get("id") == msg_id:
                    if "error" in data:
                        raise RuntimeError(f"CDP {method} error: {data['error']}")
                    return data.get("result", {})
            elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                raise RuntimeError(f"انقطع اتصال CDP أثناء تنفيذ {method}")

    async def render_html_to_pdf(
        self,
        html_path: Path,
        output_pdf: Path,
        doc_title: str,
        doc_dir: str,
        opts: ConvertOptions,
    ) -> None:
        assert self._http is not None
        # Create a fresh target page
        async with self._http.put(
            f"http://127.0.0.1:{self.port}/json/new?about:blank"
        ) as resp:
            target = await resp.json()

        target_id = target["id"]
        ws_url = target["webSocketDebuggerUrl"]
        msg_id = 0
        try:
            async with self._http.ws_connect(ws_url, max_msg_size=64 * 1024 * 1024) as ws:
                msg_id += 1
                await self._cdp_send(ws, msg_id, "Page.enable", {})
                msg_id += 1
                await self._cdp_send(ws, msg_id, "Runtime.enable", {})
                msg_id += 1
                await self._cdp_send(ws, msg_id, "Page.navigate", {"url": html_path.resolve().as_uri()})

                # Wait until window.__MD_PDF_READY === true
                deadline = time.perf_counter() + 40.0
                while time.perf_counter() < deadline:
                    msg_id += 1
                    res = await self._cdp_send(
                        ws,
                        msg_id,
                        "Runtime.evaluate",
                        {
                            "expression": "({ready: !!window.__MD_PDF_READY, err: window.__MD_PDF_ERROR})",
                            "returnByValue": True,
                        },
                    )
                    val = res.get("result", {}).get("value") or {}
                    if val.get("ready"):
                        if val.get("err"):
                            raise RuntimeError(f"خطأ أثناء تجهيز الصفحة: {val['err']}")
                        break
                    await asyncio.sleep(0.06)
                else:
                    raise TimeoutError("انتهت مهلة انتظار رسم مخططات Mermaid والخطوط.")

                is_dark = opts.theme.lower() == "dark"
                is_landscape = opts.orientation.lower() == "landscape"
                paper_w, paper_h = (8.27, 11.69) if opts.paper.upper() == "A4" else (8.5, 11.0)

                safe_hdr_title = html.escape(doc_title[:95])
                fg_muted = "#8B949E" if is_dark else "#64748B"
                bg_strip = "#0D1117" if is_dark else "transparent"
                page_word = "صفحة" if doc_dir == "rtl" else "Page"
                of_word = "من" if doc_dir == "rtl" else "of"
                hdr_dir = "rtl" if doc_dir == "rtl" else "ltr"

                header_tpl = f"""
                <div dir="{hdr_dir}" style="width:100%; direction:{hdr_dir}; unicode-bidi:plaintext;
                            font-size:7.5pt; font-family:'Segoe UI',Tahoma,sans-serif;
                            color:{fg_muted}; background:{bg_strip}; padding:0 14mm;
                            display:flex; justify-content:space-between; align-items:center;">
                  <span style="direction:{hdr_dir}; unicode-bidi:plaintext;">{safe_hdr_title}</span>
                  <span></span>
                </div>
                """
                footer_tpl = f"""
                <div dir="{hdr_dir}" style="width:100%; direction:{hdr_dir};
                            font-size:8pt; font-family:'Segoe UI',Tahoma,sans-serif;
                            color:{fg_muted}; background:{bg_strip}; padding:0 14mm;
                            display:flex; justify-content:center; align-items:center;">
                  <span>{page_word} <span class="pageNumber"></span> {of_word} <span class="totalPages"></span></span>
                </div>
                """

                print_params = {
                    "landscape": is_landscape,
                    "printBackground": True,
                    "paperWidth": paper_w,
                    "paperHeight": paper_h,
                    "preferCSSPageSize": True,
                    "displayHeaderFooter": bool(opts.page_numbers and not is_dark),
                    "headerTemplate": header_tpl if (opts.page_numbers and not is_dark) else "<span></span>",
                    "footerTemplate": footer_tpl if (opts.page_numbers and not is_dark) else "<span></span>",
                    "generateDocumentOutline": False,
                }

                # Collect logical Unicode headings + vertical ratios for clean PDF Outline Bookmarks
                msg_id += 1
                outline_eval = await self._cdp_send(
                    ws,
                    msg_id,
                    "Runtime.evaluate",
                    {
                        "expression": """(() => {
                          const totalH = Math.max(1, document.documentElement.scrollHeight);
                          return Array.from(document.querySelectorAll('#content-root h1, #content-root h2, #content-root h3')).map(h => ({
                            level: parseInt(h.tagName.slice(1), 10),
                            title: (h.textContent || '').replace(/\\s+/g, ' ').trim(),
                            ratio: Math.max(0, Math.min(0.999, (h.getBoundingClientRect().top + window.scrollY) / totalH))
                          })).filter(x => x.title.length > 0);
                        })()""",
                        "returnByValue": True,
                    },
                )
                headings_meta = outline_eval.get("result", {}).get("value") or []

                msg_id += 1
                pdf_res = await self._cdp_send(ws, msg_id, "Page.printToPDF", print_params)
                pdf_bytes = base64.b64decode(pdf_res["data"])
                output_pdf.parent.mkdir(parents=True, exist_ok=True)
                output_pdf.write_bytes(pdf_bytes)

                _finalize_pdf_postprocess(
                    output_pdf,
                    is_dark=is_dark,
                    stamp_numbers=bool(is_dark and opts.page_numbers),
                    headings_meta=headings_meta,
                )
        finally:
            try:
                async with self._http.get(
                    f"http://127.0.0.1:{self.port}/json/close/{target_id}"
                ):
                    pass
            except Exception:
                pass


def _finalize_pdf_postprocess(
    pdf_path: Path,
    is_dark: bool,
    stamp_numbers: bool,
    headings_meta: list,
) -> None:
    """Attach clean logical Unicode PDF bookmarks (H1..H3) and optional Dark Mode footer page numbers."""
    try:
        import pymupdf
        doc = pymupdf.open(str(pdf_path))
        total = len(doc)
        if total == 0:
            doc.close()
            return

        changed = False
        if stamp_numbers:
            for idx, page in enumerate(doc, start=1):
                rect = page.rect
                label = f"{idx} / {total}"
                footer_rect = pymupdf.Rect(0, rect.height - 24, rect.width, rect.height - 8)
                page.insert_textbox(
                    footer_rect,
                    label,
                    fontsize=8.2,
                    fontname="helv",
                    color=(0.55, 0.58, 0.62),
                    align=pymupdf.TEXT_ALIGN_CENTER,
                )
            changed = True

        if headings_meta:
            # PyMuPDF requires the first TOC item to start at level 1 and levels to step by at most +1
            toc = []
            prev_lvl = 0
            for item in headings_meta:
                lvl = max(1, min(3, int(item.get("level", 1))))
                if not toc:
                    lvl = 1
                elif lvl > prev_lvl + 1:
                    lvl = prev_lvl + 1
                prev_lvl = lvl
                ratio = float(item.get("ratio", 0.0))
                page_no = max(1, min(total, int(ratio * total) + 1))
                toc.append([lvl, str(item.get("title", "")), page_no])
            if toc:
                doc.set_toc(toc)
                changed = True

        if changed:
            tmp_out = pdf_path.with_suffix(".post.pdf")
            doc.save(str(tmp_out), garbage=3, deflate=True)
            doc.close()
            tmp_out.replace(pdf_path)
        else:
            doc.close()
    except Exception:
        pass


def discover_markdown_files(inputs: Sequence[str | Path], recursive: bool = True) -> List[Path]:
    """Resolve a mix of .md files and directories into an ordered, deduplicated list of .md files."""
    found: List[Path] = []
    seen = set()
    for item in inputs:
        p = Path(item).expanduser().resolve()
        if p.is_file() and p.suffix.lower() in (".md", ".markdown"):
            key = str(p).lower()
            if key not in seen:
                seen.add(key)
                found.append(p)
        elif p.is_dir():
            iterator = p.rglob("*.md") if recursive else p.glob("*.md")
            files = sorted(iterator, key=lambda x: str(x.relative_to(p)).lower())
            for f in files:
                if f.is_file():
                    key = str(f.resolve()).lower()
                    if key not in seen:
                        seen.add(key)
                        found.append(f.resolve())
    return found


async def convert_batch_async(
    md_files: Sequence[Path],
    opts: ConvertOptions,
    mode: str = "individual",  # "individual" | "merged" | "both"
    merged_output: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> List[ConvertResult]:
    """
    Convert one or many Markdown files using a single fast headless browser session.
    """
    files = [Path(f).resolve() for f in md_files]
    if not files:
        return []

    results: List[ConvertResult] = []
    do_individual = mode in ("individual", "both")
    do_merged = mode in ("merged", "both") and (len(files) >= 1)

    total_jobs = (len(files) if do_individual else 0) + (1 if do_merged else 0)
    done_jobs = 0

    tmp_html_dir = Path(tempfile.mkdtemp(prefix="md2pdf_html_"))
    try:
        async with HeadlessPdfPrinter() as printer:
            if do_individual:
                for idx, md_path in enumerate(files, start=1):
                    t0 = time.perf_counter()
                    if on_progress:
                        on_progress(done_jobs, total_jobs, f"جاري تحويل: {md_path.name}")

                    out_pdf = (
                        (Path(output_dir).resolve() / f"{md_path.stem}.pdf")
                        if output_dir
                        else md_path.with_suffix(".pdf")
                    )
                    try:
                        md_text = md_path.read_text(encoding="utf-8", errors="replace")
                        html_str, title, doc_dir = build_html_document([(md_path, md_text)], opts)
                        html_file = tmp_html_dir / f"single_{idx}.html"
                        html_file.write_text(html_str, encoding="utf-8")

                        await printer.render_html_to_pdf(html_file, out_pdf, title, doc_dir, opts)
                        elapsed = time.perf_counter() - t0
                        results.append(
                            ConvertResult(
                                source_paths=[md_path],
                                output_pdf=out_pdf,
                                pages=count_pdf_pages(out_pdf),
                                size_bytes=out_pdf.stat().st_size,
                                elapsed_sec=elapsed,
                                ok=True,
                            )
                        )
                    except Exception as exc:
                        results.append(
                            ConvertResult(
                                source_paths=[md_path],
                                output_pdf=out_pdf,
                                elapsed_sec=time.perf_counter() - t0,
                                ok=False,
                                error=str(exc),
                            )
                        )
                    done_jobs += 1
                    if on_progress:
                        on_progress(done_jobs, total_jobs, f"اكتمل: {out_pdf.name}")

            if do_merged:
                t0 = time.perf_counter()
                if merged_output:
                    merged_pdf = Path(merged_output).resolve()
                else:
                    common_parent = Path(os.path.commonpath([str(f.parent) for f in files]))
                    target_folder = Path(output_dir).resolve() if output_dir else common_parent
                    merged_pdf = target_folder / f"{common_parent.name}_Complete_Book.pdf"

                if on_progress:
                    on_progress(done_jobs, total_jobs, f"جاري بناء الكتاب المجمّع: {merged_pdf.name}")

                try:
                    chapters = [
                        (f, f.read_text(encoding="utf-8", errors="replace"))
                        for f in files
                    ]
                    merged_opts = ConvertOptions(
                        theme=opts.theme,
                        orientation=opts.orientation,
                        paper=opts.paper,
                        direction=opts.direction,
                        page_numbers=opts.page_numbers,
                        include_cover=True if len(files) > 1 else opts.include_cover,
                        include_toc=True if len(files) > 1 else opts.include_toc,
                        book_title=opts.book_title,
                        book_subtitle=opts.book_subtitle,
                        font_scale=opts.font_scale,
                        css_file=opts.css_file,
                    )
                    html_str, title, doc_dir = build_html_document(chapters, merged_opts)
                    html_file = tmp_html_dir / "merged_book.html"
                    html_file.write_text(html_str, encoding="utf-8")

                    await printer.render_html_to_pdf(html_file, merged_pdf, title, doc_dir, merged_opts)
                    elapsed = time.perf_counter() - t0
                    results.append(
                        ConvertResult(
                            source_paths=list(files),
                            output_pdf=merged_pdf,
                            pages=count_pdf_pages(merged_pdf),
                            size_bytes=merged_pdf.stat().st_size,
                            elapsed_sec=elapsed,
                            ok=True,
                        )
                    )
                except Exception as exc:
                    results.append(
                        ConvertResult(
                            source_paths=list(files),
                            output_pdf=merged_pdf,
                            elapsed_sec=time.perf_counter() - t0,
                            ok=False,
                            error=str(exc),
                        )
                    )
                done_jobs += 1
                if on_progress:
                    on_progress(done_jobs, total_jobs, f"اكتمل الكتاب المجمّع: {merged_pdf.name}")
    finally:
        shutil.rmtree(tmp_html_dir, ignore_errors=True)

    return results


def convert_batch(
    md_files: Sequence[Path],
    opts: ConvertOptions,
    mode: str = "individual",
    merged_output: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    on_progress: Optional[Callable[[int, int, str], None]] = None,
) -> List[ConvertResult]:
    return asyncio.run(
        convert_batch_async(
            md_files=md_files,
            opts=opts,
            mode=mode,
            merged_output=merged_output,
            output_dir=output_dir,
            on_progress=on_progress,
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Zero-Token Offline Markdown-to-PDF Converter (Arabic RTL + Mermaid + GFM Alerts)"
    )
    parser.add_argument("inputs", nargs="+", help="Markdown files (.md) or folders")
    parser.add_argument("--theme", choices=["light", "dark"], default="light")
    parser.add_argument("--css-file", type=Path, help="Apply a local stylesheet after the built-in theme")
    parser.add_argument("--orientation", choices=["portrait", "landscape"], default="portrait")
    parser.add_argument("--paper", choices=["A4", "Letter"], default="A4")
    parser.add_argument("--dir", choices=["auto", "rtl", "ltr"], default="auto")
    parser.add_argument("--mode", choices=["individual", "merged", "both"], default="individual")
    parser.add_argument("--merged-out", default=None, help="Output PDF path for merged book")
    parser.add_argument("--out-dir", default=None, help="Optional output folder for individual PDFs")
    parser.add_argument("--cover", action="store_true", help="Add cover page")
    parser.add_argument("--toc", action="store_true", help="Add clickable Table of Contents")
    parser.add_argument("--title", default=None, help="Custom book title")
    parser.add_argument("--subtitle", default=None, help="Custom book subtitle")
    parser.add_argument("--no-page-numbers", action="store_true", help="Disable page numbers")
    parser.add_argument("--no-recursive", action="store_true", help="Do not scan subfolders")
    parser.add_argument("--scale", type=float, default=1.0, help="Font size scale (default 1.0)")

    args = parser.parse_args()
    if args.css_file is not None:
        args.css_file = args.css_file.expanduser()
        if not args.css_file.is_file() or not os.access(args.css_file, os.R_OK):
            parser.error(f"--css-file must be a readable file: {args.css_file}")
    md_files = discover_markdown_files(args.inputs, recursive=not args.no_recursive)
    if not md_files:
        print("No Markdown (.md) files found in the provided paths.", file=sys.stderr)
        return 1

    opts = ConvertOptions(
        theme=args.theme,
        orientation=args.orientation,
        paper=args.paper,
        direction=args.dir,
        page_numbers=not args.no_page_numbers,
        include_cover=args.cover,
        include_toc=args.toc,
        book_title=args.title,
        book_subtitle=args.subtitle,
        font_scale=args.scale,
        css_file=args.css_file,
    )

    def _cli_progress(done: int, total: int, msg: str):
        print(f"[{done}/{total}] {msg}", flush=True)

    results = convert_batch(
        md_files=md_files,
        opts=opts,
        mode=args.mode,
        merged_output=Path(args.merged_out) if args.merged_out else None,
        output_dir=Path(args.out_dir) if args.out_dir else None,
        on_progress=_cli_progress,
    )

    failures = 0
    print("\n--- Summary ---")
    for r in results:
        if r.ok:
            kb = r.size_bytes / 1024.0
            print(f"OK   | {r.pages:>3} pages | {kb:>8.1f} KB | {r.elapsed_sec:>4.2f}s | {r.output_pdf}")
        else:
            failures += 1
            print(f"FAIL | {r.output_pdf} -> {r.error}", file=sys.stderr)

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
