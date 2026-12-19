from pathlib import Path

import pytest

from md_to_pdf_press import engine
from md_to_pdf_press.cli import main


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_css_file_in_individual_and_merged_html(tmp_path, monkeypatch, theme):
    monkeypatch.chdir(tmp_path)
    Path("one.md").write_text("# First", encoding="utf-8")
    Path("two.md").write_text("# Second", encoding="utf-8")
    css = Path("طباعة #1.css")
    css.write_text(":root { --ink-primary: navy; }", encoding="utf-8")
    documents = []

    class RecordingPrinter:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def render_html_to_pdf(self, html_path, output_pdf, *args):
            documents.append(html_path.read_text(encoding="utf-8"))
            output_pdf.touch()

    monkeypatch.setattr(engine, "HeadlessPdfPrinter", RecordingPrinter)
    args = ["one.md", "two.md", "--theme", theme, "--mode", "both"]
    assert main([*args, "--css-file", css.name]) == 0
    assert len(documents) == 3
    link = f'<link rel="stylesheet" href="{css.resolve().as_uri()}">'
    for document in documents:
        assert (
            document.index("</style>")
            < document.index(link)
            < document.index("</head>")
        )


def test_no_stylesheet_link_by_default(tmp_path):
    document, _, _ = engine.build_html_document(
        [(tmp_path / "report.md", "# Report")], engine.ConvertOptions()
    )
    assert '<link rel="stylesheet"' not in document


@pytest.mark.parametrize("path", ["missing.css", "."])
def test_css_file_must_be_a_file(tmp_path, monkeypatch, capsys, path):
    monkeypatch.chdir(tmp_path)
    Path("report.md").write_text("# Report", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        main(["report.md", "--css-file", path])
    assert exc.value.code == 2
    assert "--css-file must be a readable file" in capsys.readouterr().err
