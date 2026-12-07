"""Write the full Meta scale audit report with Gemini (Google's API, the user's own key).

The audit script computes every number and draws the four charts. This step sends
the computed summary (excluding unclassified ad names and raw placement labels) to Gemini, which
writes the narrative report. The report is saved next to the charts as full_report.html
and full_report.md. Every number Gemini writes is checked against summary.json; any that
does not match is listed in the report so the reader can see it.

    python gemini_report.py <audit output folder> --model MODEL_ID

Needs GEMINI_API_KEY in the environment or in ./.env. Standard library only.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

INSTRUCTIONS = """You are writing the full report for a Meta ad account's scale audit.
The data below was computed by a script from the account's own Meta data. Four monthly charts
show what the account's spend rests on: spend freshness (share of spend on ads launched that
month, 1-2 months ago, 3+ months ago), format mix (motion graphics, AIGC, UGC, static),
placement mix and age mix. Each chart has a fixed flag rule. The question is whether the spend
mix can carry the account past $100k a month.

Write in Markdown with these sections, in this order:
## Summary
Two or three short sentences: the verdict and the one thing to fix first.
## Spend freshness
## Format mix
## Placement mix
## Age mix
For each chart: what it shows in plain words, what the numbers say (first month, latest
complete month, and the change), whether it is flagged and why, and what to check next.
## Before you raise budget
Three to five bullets, most important first.
## What this report does not cover
One short paragraph: it covers spend mix only. It does not measure profit, retention or
creative quality, and it does not forecast results.

Rules:
- Use only numbers that appear in the data, rounded the same way (percentages to whole
  numbers). Do not compute new figures, totals or averages. Do not invent benchmarks.
- Do not guess causes the data does not show. Say "the data does not say why" when needed.
- If format mix is marked provisional (unclassified share above the threshold), say so and
  say the ad names did not state the format.
- A month marked partial is charted but not used for flags. Say so if there is one.
- Plain American English, short paragraphs of two or three sentences, bullets for lists.
  No em dashes, no tables, no headings other than the ones above.
- Write for the founder or head of growth who owns the budget.

DATA (JSON):
"""


class GeminiError(Exception):
    """A problem the user must resolve (missing key, model not available, quota)."""


def load_key(env_file: Path | None = None) -> str:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    path = env_file or Path(".env")
    if not key and path.exists():
        for line in path.read_text().splitlines():
            if line.strip().startswith("GEMINI_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key:
        raise GeminiError("GEMINI_API_KEY is not set. Put GEMINI_API_KEY=<your key> in .env "
                          "(get a key at Google AI Studio). Do not paste it into the chat.")
    return key


def slim(summary: dict) -> dict:
    """What Gemini needs: the numbers, flags and notes. Never ids or raw rows."""
    s = {k: v for k, v in summary.items() if k != "unclassified_ads"}
    s["charts"] = [{k: v for k, v in chart.items() if k != "raw_placements"}
                   for chart in summary.get("charts", [])]
    return s


def build_prompt(summary: dict) -> str:
    return INSTRUCTIONS + json.dumps(slim(summary), indent=1)


def call_gemini(key: str, model: str, prompt: str, opener=urllib.request.urlopen,
                timeout: int = 180) -> str:
    body = json.dumps({
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2},
    }).encode()
    req = urllib.request.Request(ENDPOINT.format(model=model), data=body, method="POST",
                                 headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with opener(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = json.loads(exc.read().decode()).get("error", {}).get("message", "")
        except Exception:
            pass
        if exc.code in (401, 403):
            raise GeminiError(f"Gemini refused the key ({exc.code}). Check GEMINI_API_KEY. {detail}")
        if exc.code == 404:
            raise GeminiError(f"Model '{model}' is not available to this key. Try --model with a "
                              f"model your key can use. {detail}")
        if exc.code == 429:
            raise GeminiError(f"Gemini quota or rate limit reached (429). {detail}")
        raise GeminiError(f"Gemini returned HTTP {exc.code}. {detail}")
    except urllib.error.URLError as exc:
        raise GeminiError(f"Could not reach Gemini ({exc.reason}). This environment may block "
                          "outbound calls; the charts in report.html are still complete.")
    parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
    if not text:
        reason = (data.get("candidates") or [{}])[0].get("finishReason") or data.get("promptFeedback")
        raise GeminiError(f"Gemini returned no text ({reason}).")
    return text


# ---------------------------------------------------------------- number check

NUM_RE = re.compile(r"(?<![\w.])\$?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s*(k\b|%)?", re.I)
ALWAYS_OK = {0, 1, 2, 3, 4, 5, 6, 12, 100, 100_000}  # chart count, month spans, "$100k a month"


def _walk_numbers(obj, out: set) -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        for d in (0, 1, 2):
            out.add(round(float(obj), d))
        return
    if isinstance(obj, dict):
        for v in obj.values():
            _walk_numbers(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _walk_numbers(v, out)
    elif isinstance(obj, str):
        for m in NUM_RE.finditer(obj):
            out.add(_value(m))


def _value(m: re.Match) -> float:
    v = float(m.group(1).replace(",", "") + ("." + m.group(2) if m.group(2) else ""))
    return v * 1000 if (m.group(3) or "").lower() == "k" else v


def unverified_numbers(text: str, summary: dict) -> list[str]:
    known: set = set(ALWAYS_OK)
    _walk_numbers(summary, known)
    for m in summary.get("months", []):  # years and month numbers in labels
        known.update({float(m[:4]), float(int(m[5:7]))})
    bad = []
    for m in NUM_RE.finditer(text):
        v = _value(m)
        if v in known:
            continue
        bad.append(m.group(0).strip())
    return sorted(set(bad), key=bad.index)


# ---------------------------------------------------------------- rendering

def md_to_html(md: str) -> str:
    out, in_list = [], False

    def inline(s: str) -> str:
        s = html.escape(s)
        return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)

    for raw in md.splitlines():
        line = raw.rstrip()
        bullet = re.match(r"^\s*[-*]\s+(.*)", line)
        if bullet:
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{inline(bullet.group(1))}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if not line.strip():
            continue
        h = re.match(r"^(#{1,4})\s+(.*)", line)
        if h:
            out.append(f"<h3>{inline(h.group(2))}</h3>")
        else:
            out.append(f"<p>{inline(line)}</p>")
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


def writeup_section(text: str, model: str, bad: list[str]) -> str:
    check = (f'<p class="flag">Check these numbers against the charts: {html.escape(", ".join(bad))}. '
             "They do not appear in the audit data.</p>" if bad else
             '<p class="sub">Every number in this write-up matches the audit data below.</p>')
    return (f'<section class="card writeup" style="margin:0 0 18px"><p class="eyebrow">Full report · '
            f'written by {html.escape(model)} from the numbers below</p>{md_to_html(text)}{check}</section>'
            '<style>.writeup h3{font-family:Spectral,Georgia,serif;font-size:19px;margin:16px 0 4px}'
            '.writeup p,.writeup li{max-width:760px}</style>')


def build_full_report(out: Path, text: str, model: str, summary: dict) -> list[str]:
    bad = unverified_numbers(text, summary)
    base = (out / "report.html").read_text()
    section = writeup_section(text, model, bad)
    full = base.replace('<div class="grid">', section + '<div class="grid">', 1)
    (out / "full_report.html").write_text(full)
    note = (f"\n\n> Check these numbers against the charts: {', '.join(bad)}." if bad else "")
    (out / "full_report.md").write_text(
        f"# Meta scale audit: full report\n\n_Written by {model} from summary.json._\n\n{text}{note}\n\n"
        + (out / "report.md").read_text())
    return bad


def write_report(out: Path, model: str | None = None, env_file: Path | None = None,
                 opener=urllib.request.urlopen) -> tuple[Path, list[str]]:
    key = load_key(env_file)
    model = model or os.environ.get("GEMINI_MODEL")
    if not model:
        raise GeminiError("Choose a model available to your key with --model or GEMINI_MODEL.")
    summary = json.loads((out / "summary.json").read_text())
    text = call_gemini(key, model, build_prompt(summary), opener=opener)
    bad = build_full_report(out, text, model, summary)
    return out / "full_report.html", bad


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path, help="audit output folder (has summary.json and report.html)")
    ap.add_argument("--model", help="Gemini model available to your key (or set GEMINI_MODEL)")
    ap.add_argument("--env-file", type=Path)
    a = ap.parse_args(argv)
    try:
        path, bad = write_report(a.out, a.model, a.env_file)
    except GeminiError as exc:
        print(f"GEMINI PROBLEM: {exc}", file=sys.stderr)
        return 4
    print(f"Wrote {path} and full_report.md")
    if bad:
        print("Numbers to check (not in the audit data): " + ", ".join(bad))
    return 0


if __name__ == "__main__":
    sys.exit(main())
