"""Tests for the Gemini write-up step. No network: the HTTP opener is faked."""
import io
import json
import sys
import urllib.error
from pathlib import Path

import pytest

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import gemini_report as gr  # noqa: E402
import meta_scale_audit as msa  # noqa: E402

FIX = HERE / "fixtures"


@pytest.fixture()
def out(tmp_path):
    rc = msa.main(["--ads", str(FIX / "ads_by_month.csv"), "--placement", str(FIX / "placement_by_month.csv"),
                   "--age", str(FIX / "age_by_month.csv"), "--out", str(tmp_path)])
    assert rc == 0
    return tmp_path


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def opener_returning(text, seen=None):
    def opener(req, timeout=0):
        if seen is not None:
            seen.append(req)
        body = {"candidates": [{"content": {"parts": [{"text": text}]}}]}
        return FakeResp(json.dumps(body).encode())
    return opener


GOOD = """## Summary
Spend is narrowing. Fix spend freshness first.
## Spend freshness
- Ads launched in the month took 45% of Jun spend and 12% of Nov spend.
## Format mix
Static took 82% of Nov spend, above the 80% line.
## Before you raise budget
- Brief new concepts every month for the 4 charts to move past $100k a month.
"""


def test_write_report_builds_full_html(out, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen = []
    path, bad = gr.write_report(out, model="fixture-model", opener=opener_returning(GOOD, seen))
    html = path.read_text()
    assert bad == []
    assert "written by fixture-model" in html
    assert "<h3>Spend freshness</h3>" in html and html.index("writeup") < html.index('<div class="grid">')
    assert "matches the audit data" in html
    assert (out / "full_report.md").read_text().startswith("# Meta scale audit: full report")
    req = seen[0]
    assert "fixture-model:generateContent" in req.full_url
    assert req.headers["X-goog-api-key"] == "test-key"
    assert "test-key" not in req.data.decode()  # key goes in a header, never the body


def test_prompt_sends_numbers_not_ids(out):
    summary = json.loads((out / "summary.json").read_text())
    summary["unclassified_ads"] = [["private-ad-label", 17]]
    p = gr.build_prompt(summary)
    assert "private-ad-label" not in p
    assert summary["verdict"] in p
    assert "raw_placements" not in p
    assert "9000001" not in p  # fixture ad ids never leave the machine


def test_invented_numbers_are_flagged(out, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    text = GOOD + "\nCost per install rose to $37.50, a 23% jump.\n"
    path, bad = gr.write_report(out, model="fixture-model", opener=opener_returning(text))
    assert "$37.50" in bad and "23%" in bad
    assert "Check these numbers" in path.read_text()


def test_model_override_and_404_message(out, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")

    def opener(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, io.BytesIO(b'{"error":{"message":"no"}}'))
    with pytest.raises(gr.GeminiError, match="not available to this key"):
        gr.write_report(out, model="gemini-x", opener=opener)


def test_missing_key(out, monkeypatch, tmp_path):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(gr.GeminiError, match="GEMINI_API_KEY is not set"):
        gr.write_report(out, env_file=tmp_path / "none.env", opener=opener_returning(GOOD))


def test_md_to_html_escapes():
    h = gr.md_to_html("## A <b>\n- one **two**\n\ntext")
    assert "&lt;b&gt;" in h and "<strong>two</strong>" in h and "<ul>" in h
