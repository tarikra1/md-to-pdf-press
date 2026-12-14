"""v0.2.0 Extensions: Cross-platform browser locator (Windows/macOS/Linux) and Markdown preflight diagnostics."""

from __future__ import annotations
import re
import shutil
from pathlib import Path

MERMAID_BLOCK_RE = re.compile(r"```mermaid\s+[\s\S]*?```", re.MULTILINE)
ALERT_BLOCK_RE = re.compile(r"^>\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]", re.MULTILINE)
TABLE_ROW_RE = re.compile(r"^\|.+#*\|\s*$", re.MULTILINE)

CROSS_PLATFORM_BROWSERS = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/snap/bin/chromium",
]


def discover_chromium_candidates() -> list[str]:
    found: list[str] = []
    for p in CROSS_PLATFORM_BROWSERS:
        if Path(p).is_file():
            found.append(p)
    for binary in ("msedge", "google-chrome", "chrome", "chromium", "chromium-browser"):
        resolved = shutil.which(binary)
        if resolved and resolved not in found:
            found.append(resolved)
    return found


def preflight_inspect_markdown(markdown_text: str) -> dict[str, int | str | bool]:
    from .engine import detect_direction

    direction = detect_direction(markdown_text, "auto")
    mermaid_count = len(MERMAID_BLOCK_RE.findall(markdown_text))
    alerts_count = len(ALERT_BLOCK_RE.findall(markdown_text))
    headings = len(re.findall(r"^#{1,6}\s+.+$", markdown_text, re.MULTILINE))
    wide_tables = sum(1 for line in markdown_text.splitlines() if line.strip().startswith("|") and line.count("|") >= 7)
    return {
        "direction": direction,
        "headings": headings,
        "mermaid_diagrams": mermaid_count,
        "github_alerts": alerts_count,
        "recommend_landscape": wide_tables > 0,
    }
