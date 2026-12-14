from md_to_pdf_press.v2_extensions import discover_chromium_candidates, preflight_inspect_markdown


def test_preflight_rtl_mermaid_and_alerts():
    doc = """# دليل النظام المعماري

شرح مفصل باللغة العربية حول البنية التحتية والمخططات الهندسية.

> [!IMPORTANT]
> يجب عزل الأكواد اللاتينية في أسطر مستقلة.

```mermaid
flowchart LR
    A --> B
```
"""
    info = preflight_inspect_markdown(doc)
    assert info["direction"] == "rtl"
    assert info["mermaid_diagrams"] == 1
    assert info["github_alerts"] == 1
    assert isinstance(discover_chromium_candidates(), list)
