"""hdl-scope report: Markdown with WaveDrom blocks and live commands, to HTML and PDF."""

import os
import shutil

import pytest

pytest.importorskip("markdown")

from hdl_scope import report  # noqa: E402
from hdl_scope.cli import run  # noqa: E402

HERE = os.path.dirname(__file__)
WAVE = os.path.join(HERE, "..", "wave", "fixtures")

SOURCE = """---
title: acc_q is short by 2
severity: high
status: open
---

Some *prose* with `code`.

```wavedrom caption="by hand"
{ signal: [ { name: 'clk', wave: 'p...' } ] }
```

```hdl-scope
wave export acc_q @4..8 --wavedrom -
wave value @11 acc_q
```

```hdl-scope hide
wave diff mutant.vcd --first
```

```hdl-scope
wave value @11 no_such_signal
```

```python
print("left alone")
```
"""


@pytest.fixture
def folder(tmp_path):
    shutil.copy(os.path.join(WAVE, "icarus.vcd"), tmp_path / "run.vcd")
    shutil.copy(os.path.join(WAVE, "icarus_mutant.vcd"), tmp_path / "mutant.vcd")
    here = os.getcwd()
    os.chdir(tmp_path)
    try:
        assert run(["wave", "build", "--trace", "run.vcd"]) == 0
    finally:
        os.chdir(here)
    (tmp_path / "r.md").write_text(SOURCE)
    return tmp_path


def test_html_has_the_figures_the_outputs_and_the_errors(folder):
    doc, blocks, meta = report.to_html(SOURCE, str(folder))
    assert meta["title"] == "acc_q is short by 2"
    assert blocks.figures == 2
    assert doc.count("<svg") == 2
    assert "by hand" in doc and "wave export acc_q @4..8" in doc  # captions
    assert "tb.dut.u_acc.acc_q = 0x12 @11" in doc  # a command's text output
    assert "$ hdl-scope wave value @11 acc_q" in doc
    assert "first difference @11" in doc and "$ hdl-scope wave diff" not in doc  # hide
    assert len(blocks.errors) == 1 and "no_such_signal" in blocks.errors[0]
    assert 'class="badge high"' in doc and "<em>prose</em>" in doc
    assert "print(&quot;left alone&quot;)" in doc or "left alone" in doc


def test_command_writes_html(folder, capsys):
    out = folder / "r.html"
    assert run(["report", str(folder / "r.md"), "-o", str(out)]) == 0
    assert "wrote" in capsys.readouterr().out
    assert out.read_text().startswith("<!DOCTYPE html>")
    assert run(["report", str(folder / "r.md"), "-o", str(out), "--strict"]) == 1


def test_command_writes_pdf(folder):
    try:
        import weasyprint  # noqa: F401
    except Exception:
        if report.find_browser() is None:
            pytest.skip("no PDF engine here")
    out = folder / "r.pdf"
    assert run(["report", str(folder / "r.md"), "-o", str(out)]) == 0
    assert out.read_bytes()[:5] == b"%PDF-"


def test_a_report_cannot_run_report(folder):
    code, _, err = report.run_command("report x.md", str(folder))
    assert code == 2 and "cannot" in err
