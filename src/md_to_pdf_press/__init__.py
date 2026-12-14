"""MD to PDF Press — Offline, zero-token Markdown-to-PDF desktop studio and CLI with automatic Arabic RTL / English LTR BiDi isolation, vector Mermaid diagrams, GitHub Alerts, and merged book TOCs."""

__version__ = "0.2.0"
from . import v2_extensions
__all__ = ['engine', 'gui', 'shortcuts', 'v2_extensions', '__version__']
