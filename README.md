# MD to PDF Press (`md-to-pdf-press`)

[![CI](https://github.com/tarikra1/md-to-pdf-press/actions/workflows/ci.yml/badge.svg)](https://github.com/tarikra1/md-to-pdf-press/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/tarikra1/md-to-pdf-press?include_prereleases)](https://github.com/tarikra1/md-to-pdf-press/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](pyproject.toml)

> Offline, zero-token Markdown-to-PDF desktop studio and CLI with automatic Arabic RTL / English LTR BiDi isolation, vector Mermaid diagrams, GitHub Alerts, and merged book TOCs.

---

## Why `md-to-pdf-press` Exists

Technical authors writing bilingual Arabic/English documentation struggle with existing Markdown-to-PDF converters: cloud converters leak private docs, LaTeX pipelines require gigabytes of TeX packages and fragile BiDi macros, and basic HTML printers scramble inline LTR identifiers inside RTL paragraphs or rasterize Mermaid diagrams. `md-to-pdf-press` runs 100% locally over Chromium CDP with zero cloud calls, automatic RTL/LTR paragraph direction detection, vector Mermaid rendering, GitHub-flavored alert callouts (`[!NOTE]`, `[!IMPORTANT]`, `[!WARNING]`), and multi-chapter book merging.

---

## Architecture

```mermaid
flowchart TD
    A["Markdown Files / Folder"] --> B["RTL/LTR Script Ratio Detector"]
    B --> C["GFM + GitHub Alerts + Mermaid AST Preprocessor"]
    C --> D["BiDi Code & Table Isolation Layer"]
    D --> E["Editorial Light / Dark Screen CSS Typesetter"]
    E --> F["Local Chromium CDP Print-to-PDF Engine"]
    F --> G["Indexed PDF / Merged Book with Cover & Clickable TOC"]
```

---

## Installation

```bash
# Core lightweight CLI & library
pip install git+https://github.com/tarikra1/md-to-pdf-press.git

# Local editable development setup with test suite
git clone https://github.com/tarikra1/md-to-pdf-press.git
cd md-to-pdf-press
pip install -e ".[dev]"
```

Optional runtime extras (when applicable):

```bash
pip install "md-to-pdf-press[cdp]"
```

---

## Quick Start

### Command-Line Interface (`md2pdf-press`)

```bash
# Inspect version and structured package diagnostics
md2pdf-press --version
md2pdf-press --info-json

# Convert a single Markdown document or entire directory (auto RTL/LTR detection)
md2pdf-press report.md

# Render wide tables in Dark Screen theme on Landscape A4
md2pdf-press architecture.md --theme dark --orientation landscape

# Compile multiple Markdown chapters into one indexed book with Cover + Clickable TOC
md2pdf-press ch01.md ch02.md ch03.md --mode merged --cover --toc --title "Systems Handbook" --merged-out handbook.pdf
```

### Custom styles

To replace the built-in page labels with your own header and footer, save the
following as `editorial.css` and run
`md2pdf-press report.md --css-file editorial.css --no-page-numbers`.
The header and footer require Chromium support for CSS page margin boxes.

```css
:root { --accent-brass: #b45309; }
body { font-family: Georgia, serif; }
@page {
  @top-left { content: "Engineering"; }
  @bottom-right { content: counter(page) " / " counter(pages); }
}
```

The stylesheet loads after the light or dark theme for both individual and merged
PDFs. Relative asset paths resolve from the stylesheet's directory. Use a trusted
stylesheet with local assets to keep rendering offline.

### Python API

```python
import md_to_pdf_press

print(md_to_pdf_press.__version__)
```

---

## Maintainer Workflow & OpenAI Codex Automation

This repository includes an explicit [`AGENTS.md`](AGENTS.md) operational contract designed for **OpenAI Codex** and automated maintainer workflows:

- **Automated Pull Request Verification:** Multi-version Python matrix (`3.10`, `3.11`, `3.12`) executes `pytest` on every push and pull request via [`.github/workflows/ci.yml`](.github/workflows/ci.yml).
- **Zero-Touch Tag & Release Publishing:** Merging a version bump into `main` triggers [`.github/workflows/release.yml`](.github/workflows/release.yml) to verify tests, create an annotated Git tag, and publish official GitHub Release notes.
- **Triage & Security Guardrails:** Contributors and Codex agents follow strict zero-PII, cross-platform path portability, and deterministic unit-test coverage rules documented in [`AGENTS.md`](AGENTS.md) and [`CONTRIBUTING.md`](CONTRIBUTING.md).

---

## Running Tests

```bash
pytest
```

## License

Released under the [MIT License](LICENSE). Maintained by [@tarikra1](https://github.com/tarikra1).
