#!/usr/bin/env python3
"""Meta scale audit: four monthly spend-mix charts from Ads Manager exports.

Reads three exports covering the same months (by ad, by placement, by age),
builds four 100% stacked monthly charts (spend freshness, format mix,
placement mix, age mix), applies fixed flag rules and writes:

  report.html   self-contained page with the four charts, flags and checks
  report.md     the same findings as text
  summary.json  every number behind the charts

Standard library only. XLSX input needs openpyxl; otherwise save as CSV.

Usage:
  python meta_scale_audit.py --ads ads.csv --placement placement.csv \
      --age age.csv --out audit_output [--formats formats.csv]
  python meta_scale_audit.py --from-api --out audit_output     # token mode
      (needs FB_ACCESS_TOKEN with ads_read and FACEBOOK_AD_ACCOUNT_ID in .env or the environment)
"""
from __future__ import annotations

import argparse
import calendar
import csv
import html
import json
import re
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

# ---------------------------------------------------------------- settings

FRESH_BUCKETS = ["This month", "1-2 months", "3+ months"]
FORMATS = ["Motion graphics", "AIGC", "UGC", "Static"]
UNCLASSIFIED = "Unclassified"
PLACEMENT_GROUPS = ["Feed", "Reels", "Stories", "Audience Network", "Other"]

THRESHOLDS = {
    "fresh_drop_pts": 5.0,       # new-ad share fitted change across the window
    "new_account_share": 90.0,   # first-month new-ad share that marks a newly started account
    "format_max_share": 80.0,    # one format above this share
    "placement_max_share": 60.0, # one placement group above this share
    "age_max_share": 30.0,       # an age bracket above this share ...
    "age_growth_pts": 3.0,       # ... that grew at least this much
    "unclassified_max_share": 10.0,
    "totals_tolerance_pct": 1.0,
}

# Format tokens read from ad names. Four formats: Motion graphics, AIGC, UGC, Static.
# AIGC beats UGC (an AI-made creator ad is AIGC); strong tokens beat weak ones.
# A name that only says "video" does not say which kind: it stays unclassified and the
# user is asked, because Meta's data cannot tell motion graphics, AIGC and UGC apart.
AIGC_TOKENS = {"aigc", "genai", "aiugc", "aivideo", "aigen", "aigenerated", "aiavatar", "aiactor"}
AI_PAIR_TOKENS = {"generated", "gen", "video", "ugc", "avatar", "actor", "creator", "made"}
UGC_TOKENS = {"ugc", "creator", "creators", "influencer", "testimonial",
              "talkinghead", "selfie", "unboxing"}
MG_TOKENS = {"motiongraphics", "motiongraphic", "mograph", "mg"}
WEAK_MG_TOKENS = {"animation", "animated", "anim", "motion", "kinetic", "gif", "2d", "3d", "explainer"}
VIDEO_TOKENS = {"video", "videos", "vid", "vdo", "mp4", "mov", "reel", "reels"}
STATIC_TOKENS = {"static", "statics", "image", "images", "img", "display",
                 "banner", "jpg", "jpeg", "png", "still", "photo"}
WEAK_STATIC_TOKENS = {"carousel", "text"}

# Tolerant header aliases (lower-cased, stripped of punctuation).
ALIASES = {
    "ad_name": ["ad name", "ad_name", "ad"],
    "ad_id": ["ad id", "ad_id"],
    "month": ["month", "reporting month"],
    "start": ["reporting starts", "reporting start", "date_start", "date start",
              "day", "date"],
    "end": ["reporting ends", "reporting end", "date_stop", "date stop"],
    "launch": ["ad start date", "starts", "start date", "start time", "start_time",
               "ad start time", "date created", "created", "created time",
               "created_time", "ad created", "ad creation date", "ad created date",
               "launch date", "first delivery"],
    "results": ["results", "result", "conversions"],
    "result_type": ["result indicator", "result type", "result_type"],
    "placement": ["placement", "platform_position", "platform position", "position"],
    "platform": ["platform", "publisher_platform", "publisher platform"],
    "age": ["age", "age bracket", "age range"],
    "format": ["format", "creative format", "ad format", "media type"],
}
SPEND_RE = re.compile(r"^(amount[ _]spent|spend|amount_spent|cost)\b", re.I)


class AuditError(Exception):
    """Input problem the user must resolve (missing column, no rows...)."""


# ---------------------------------------------------------------- reading

def _norm(h: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9_ ]", " ", h.lower())).strip()


def read_table(path: Path) -> list[dict]:
    """Read CSV/TSV/XLSX into a list of dicts with original headers."""
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        try:
            import openpyxl  # type: ignore
        except ImportError as exc:  # pragma: no cover - environment dependent
            raise AuditError(f"{path.name}: install openpyxl or save it as CSV") from exc
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb.worksheets[0]
        rows = list(ws.iter_rows(values_only=True))
        if not rows:
            return []
        header = [str(h).strip() if h is not None else "" for h in rows[0]]
        out = []
        for r in rows[1:]:
            if r is None or all(v in (None, "") for v in r):
                continue
            out.append({header[i]: ("" if v is None else v) for i, v in enumerate(r) if i < len(header)})
        return out
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    sample = text[:4096]
    delim = "\t" if sample.count("\t") > sample.count(",") else ","
    reader = csv.DictReader(text.splitlines(), delimiter=delim)
    return [r for r in reader if any((v or "").strip() for v in r.values() if isinstance(v, str))]


def find_col(headers: list[str], key: str) -> str | None:
    normed = {_norm(h): h for h in headers}
    for alias in ALIASES[key]:
        if alias in normed:
            return normed[alias]
    return None


def find_spend_col(headers: list[str]) -> tuple[str, str]:
    for h in headers:
        if SPEND_RE.match(h.strip()):
            m = re.search(r"\(([A-Z]{3})\)", h)
            return h, (m.group(1) if m else "")
    raise AuditError("no spend column (expected something like 'Amount spent (USD)')")


def to_float(v) -> float:
    if v is None:
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "").replace("$", "").replace("€", "").replace("£", "")
    if s in ("", "-", "--"):
        return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


MONTH_NAMES = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
MONTH_NAMES.update({m.lower(): i for i, m in enumerate(calendar.month_name) if m})


def parse_date(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m:  # Ads Manager US style M/D/YYYY; fall back to D/M if invalid
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        try:
            return date(y, a, b)
        except ValueError:
            return date(y, b, a)
    m = re.match(r"(\d{4})-(\d{1,2})$", s)
    if m:
        return date(int(m[1]), int(m[2]), 1)
    m = re.match(r"([A-Za-z]+)\.?\s+(\d{4})", s)
    if m and m[1].lower() in MONTH_NAMES:
        return date(int(m[2]), MONTH_NAMES[m[1].lower()], 1)
    return None


def ym(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def month_diff(a: str, b: str) -> int:
    ya, ma = map(int, a.split("-"))
    yb, mb = map(int, b.split("-"))
    return (ya - yb) * 12 + (ma - mb)


_LABEL_YEARS = {"multi": False}


def month_label(m: str) -> str:
    y, mo = map(int, m.split("-"))
    return f"{calendar.month_abbr[mo]} '{str(y)[2:]}" if _LABEL_YEARS["multi"] else calendar.month_abbr[mo]


class Export:
    """One export normalised to rows of {month, spend, ...}."""

    def __init__(self, name: str, paths: list[Path], kind: str):
        self.name = name
        self.rows: list[dict] = []
        self.currency = ""
        self.partial_months: set[str] = set()
        self.notes: list[str] = []
        for p in paths:
            self._load(p, kind)
        if not self.rows:
            raise AuditError(f"{name} export: no rows with spend")

    def _load(self, path: Path, kind: str) -> None:
        table = read_table(path)
        if not table:
            raise AuditError(f"{path.name}: empty file")
        headers = list(table[0].keys())
        spend_col, cur = find_spend_col(headers)
        self.currency = self.currency or cur
        month_col = find_col(headers, "month")
        start_col = find_col(headers, "start")
        end_col = find_col(headers, "end")
        if not month_col and not start_col:
            raise AuditError(f"{path.name}: no month column (export with a monthly time breakdown, "
                             "or include 'Reporting starts')")
        cols = {k: find_col(headers, k) for k in ALIASES}
        if kind == "ads" and not (cols["ad_name"] or cols["ad_id"]):
            raise AuditError(f"{path.name}: no 'Ad name' column")
        if kind == "placement" and not cols["placement"]:
            raise AuditError(f"{path.name}: no 'Placement' column")
        if kind == "age" and not cols["age"]:
            raise AuditError(f"{path.name}: no 'Age' column")
        for r in table:
            first_cell = str(next(iter(r.values()), "") or "")
            if first_cell.lower().startswith("total"):
                continue  # summary rows some exports add
            d = parse_date(r.get(month_col)) if month_col else None
            if d is None and start_col:
                d = parse_date(r.get(start_col))
            if d is None:
                continue
            m = ym(d)
            if end_col:
                e = parse_date(r.get(end_col))
                if e and ym(e) == m and e.day < calendar.monthrange(e.year, e.month)[1]:
                    self.partial_months.add(m)
            spend = to_float(r.get(spend_col))
            if spend <= 0:
                continue
            row = {"month": m, "spend": spend}
            for k in ("ad_name", "ad_id", "launch", "results", "result_type",
                      "placement", "platform", "age", "format"):
                if cols[k]:
                    row[k] = r.get(cols[k])
            self.rows.append(row)

    def months(self) -> list[str]:
        return sorted({r["month"] for r in self.rows})

    def totals(self) -> dict[str, float]:
        t: dict[str, float] = defaultdict(float)
        for r in self.rows:
            t[r["month"]] += r["spend"]
        return dict(t)


# ---------------------------------------------------------------- classifiers

def _tokens(name: str) -> list[str]:
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", name or "")
    return [t for t in re.split(r"[^a-z0-9]+", s.lower()) if t]


def classify_format(name: str) -> str:
    seq = _tokens(name)
    toks = set(seq)
    ai_pair = any(a == "ai" and b in AI_PAIR_TOKENS for a, b in zip(seq, seq[1:]))
    if toks & AIGC_TOKENS or ai_pair:
        return "AIGC"
    if toks & UGC_TOKENS:
        return "UGC"
    pairs = set(zip(seq, seq[1:]))
    if toks & MG_TOKENS or ("motion", "graphics") in pairs or ("motion", "graphic") in pairs:
        return "Motion graphics"
    has_v, has_s = bool(toks & VIDEO_TOKENS), bool(toks & STATIC_TOKENS)
    if has_s and not has_v:
        return "Static"
    if has_v and has_s:
        return UNCLASSIFIED
    weak_mg, weak_s = bool(toks & WEAK_MG_TOKENS), bool(toks & WEAK_STATIC_TOKENS)
    if weak_mg and not weak_s:
        return "Motion graphics"
    if has_v:
        return UNCLASSIFIED  # a video, but the name does not say which kind
    if weak_s and not weak_mg:
        return "Static"
    return UNCLASSIFIED


def normalise_format(v: str) -> str | None:
    s = (v or "").strip().lower()
    if not s:
        return None
    s = re.sub(r"[^a-z0-9 ]+", " ", s).strip()
    if s in ("aigc", "ai", "ai video", "ai generated", "genai", "ai ugc", "ai avatar"):
        return "AIGC"
    if s in ("ugc", "creator", "creator video", "influencer"):
        return "UGC"
    if s in ("motion graphics", "motion graphic", "motion", "mg", "mograph", "animation", "animated"):
        return "Motion graphics"
    if s in ("static", "image", "display", "carousel", "photo", "still", "statics"):
        return "Static"
    return None  # "video" alone does not say which of the three video formats


def placement_group(placement: str, platform: str = "") -> str:
    s = f"{platform} {placement}".lower()
    if ("audience" in s or s.split()[-1:] and s.split()[-1].startswith("an_")
            or "rewarded" in s or "native, banner" in s):
        return "Audience Network"
    if "reel" in s:
        return "Reels"
    if "stor" in s or "status" in s:
        return "Stories"
    if "feed" in s:
        return "Feed"
    return "Other"


def age_label(v) -> str:
    s = str(v or "").strip()
    return s or "Unknown"


# ---------------------------------------------------------------- analysis

def shares(by_month: dict[str, dict[str, float]], months: list[str],
           series: list[str]) -> dict[str, list[float]]:
    out = {s: [] for s in series}
    for m in months:
        tot = sum(by_month.get(m, {}).values())
        for s in series:
            v = by_month.get(m, {}).get(s, 0.0)
            out[s].append(round(100.0 * v / tot, 1) if tot else 0.0)
    return out


def fitted_change(values: list[float]) -> float:
    """Least-squares change from first to last point, in the values' units."""
    n = len(values)
    if n < 2:
        return 0.0
    xs = range(n)
    mx, my = (n - 1) / 2, sum(values) / n
    den = sum((x - mx) ** 2 for x in xs)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, values)) / den
    return slope * (n - 1)


def load_format_map(path: Path | None) -> dict[str, str]:
    if not path:
        return {}
    out = {}
    for r in read_table(path):
        keys = {_norm(k): v for k, v in r.items()}
        key = keys.get("ad id") or keys.get("ad name") or keys.get("ad")
        fmt = normalise_format(str(keys.get("format", "")))
        if key and fmt:
            out[str(key).strip()] = fmt
    return out


def run_audit(ads_paths, placement_paths, age_paths, format_map_path=None,
              thresholds=None) -> dict:
    th = dict(THRESHOLDS, **(thresholds or {}))
    ads = Export("By ad", ads_paths, "ads")
    plc = Export("By placement", placement_paths, "placement")
    age = Export("By age", age_paths, "age")
    fmap = load_format_map(format_map_path)

    months = sorted(set(ads.months()) | set(plc.months()) | set(age.months()))
    _LABEL_YEARS["multi"] = len({m[:4] for m in months}) > 1
    # Only the latest month can be partial (an export run mid-month).
    partial = [m for m in months[-1:]
               if m in (ads.partial_months | plc.partial_months | age.partial_months)]
    # Trend window: complete months only (a partial final month still charts).
    trend_months = [m for m in months if m not in partial]
    if not trend_months:
        raise AuditError("At least one complete month is required to evaluate the flags.")
    currency = ads.currency or plc.currency or age.currency
    notes: list[str] = []
    if len(months) < 6:
        notes.append(f"Only {len(months)} months in the exports; the audit expects 6 to 12.")
    if partial:
        notes.append("Partial month(s) charted but left out of the flag rules: "
                     + ", ".join(month_label(m) for m in partial) + ".")

    # ---- totals check across the three exports
    totals = {e.name: e.totals() for e in (ads, plc, age)}
    mismatches = []
    for m in months:
        vals = {n: t.get(m, 0.0) for n, t in totals.items()}
        base = vals["By ad"] or max(vals.values())
        for n, v in vals.items():
            if base and abs(v - base) / base * 100 > th["totals_tolerance_pct"]:
                mismatches.append(f"{month_label(m)}: {n} total {v:,.0f} vs by-ad {base:,.0f}")

    # ---- chart 1: spend freshness
    key = lambda r: str(r.get("ad_id") or r.get("ad_name") or "").strip()
    first_spend: dict[str, str] = {}
    launch: dict[str, str] = {}
    for r in ads.rows:
        k = key(r)
        if k not in first_spend or r["month"] < first_spend[k]:
            first_spend[k] = r["month"]
        d = parse_date(r.get("launch"))
        if d and (k not in launch or ym(d) < launch[k]):
            launch[k] = ym(d)
    inferred = 0
    first_month = months[0]
    for k, fm in first_spend.items():
        if k not in launch:
            inferred += 1
            # Running in the first month with no date: launched before the window.
            launch[k] = "0000-01" if fm == first_month else fm
    n_ads = len(first_spend)
    launch_source = ("ad start/created date" if inferred == 0 else
                     "first month with spend" if inferred == n_ads else
                     f"start/created date for {n_ads - inferred} ads, first spend month for {inferred}")
    if inferred:
        notes.append(f"Launch month inferred from first spend for {inferred} of {n_ads} ads; "
                     f"undated ads already spending in {month_label(first_month)} count as 3+ months.")
    fresh_by: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in ads.rows:
        lm = launch[key(r)]
        age_m = 99 if lm == "0000-01" else max(0, month_diff(r["month"], lm))
        b = FRESH_BUCKETS[0] if age_m == 0 else FRESH_BUCKETS[1] if age_m <= 2 else FRESH_BUCKETS[2]
        fresh_by[r["month"]][b] += r["spend"]
    fresh = shares(fresh_by, months, FRESH_BUCKETS)
    fm_total = sum(r["spend"] for r in ads.rows if r["month"] == first_month)
    fm_inferred = sum(r["spend"] for r in ads.rows if r["month"] == first_month
                      and launch[key(r)] == "0000-01")
    first_biased = fm_total > 0 and fm_inferred / fm_total > 0.10
    fresh_trend_months = [m for m in trend_months if not (first_biased and m == first_month)]
    # An account that started spending inside the window: its first month is all new ads by
    # definition, so the falling share after it is the account aging, not a dying pipeline.
    spend_months = [m for m in months if any(r["month"] == m and r["spend"] > 0 for r in ads.rows)]
    account_start = spend_months[0] if spend_months else None
    if (account_start and account_start in fresh_trend_months
            and fresh["This month"][months.index(account_start)] >= th["new_account_share"]):
        fresh_trend_months = [m for m in fresh_trend_months if m > account_start]
        notes.append(f"Ad spend starts in {month_label(account_start)} with nearly all of it on ads "
                     "launched that month, so the account looks new; that month is left out of "
                     "the freshness trend.")
    new_trend = [fresh["This month"][months.index(m)] for m in fresh_trend_months]
    fresh_change = fitted_change(new_trend)
    fresh_flag = len(new_trend) >= 3 and fresh_change <= -th["fresh_drop_pts"]

    # ---- chart 2: format mix (+ cost per result by format)
    fmt_by: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    res_by: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    spend_by_ad_fmt: dict[tuple[str, str], float] = defaultdict(float)
    result_types = set()
    has_results = any("results" in r for r in ads.rows)
    for r in ads.rows:
        k = key(r)
        name = str(r.get("ad_name") or k)
        f = (fmap.get(k) or fmap.get(name) or normalise_format(str(r.get("format") or ""))
             or classify_format(name))
        fmt_by[r["month"]][f] += r["spend"]
        res_by[r["month"]][f] += to_float(r.get("results"))
        spend_by_ad_fmt[(name, f)] += r["spend"]
        if r.get("result_type"):
            result_types.add(str(r["result_type"]).strip())
    fmt_series = FORMATS + ([UNCLASSIFIED] if any(UNCLASSIFIED in v for v in fmt_by.values()) else [])
    fmt = shares(fmt_by, months, fmt_series)
    total_spend = sum(r["spend"] for r in ads.rows)
    uncl_spend = sum(v for (n, f), v in spend_by_ad_fmt.items() if f == UNCLASSIFIED)
    uncl_share = 100 * uncl_spend / total_spend if total_spend else 0.0
    unclassified = sorted(((n, round(v, 2)) for (n, f), v in spend_by_ad_fmt.items()
                           if f == UNCLASSIFIED), key=lambda x: -x[1])
    cpr = {f: [] for f in FORMATS}
    for m in months:
        for f in FORMATS:
            res = res_by[m].get(f, 0.0)
            cpr[f].append(round(fmt_by[m].get(f, 0.0) / res, 2) if res else None)
    if len(result_types) > 1:
        notes.append("Results mix several result types (" + ", ".join(sorted(result_types))
                     + "); cost per result by format compares unlike events.")
    last = trend_months[-1] if trend_months else months[-1]
    li = months.index(last)
    fmt_top = max(FORMATS, key=lambda f: fmt[f][li])
    fmt_flag = fmt[fmt_top][li] > th["format_max_share"]
    fmt_needs_input = uncl_share > th["unclassified_max_share"]

    # ---- chart 3: placement mix
    plc_by: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    raw_plc: dict[str, float] = defaultdict(float)
    for r in plc.rows:
        g = placement_group(str(r.get("placement") or ""), str(r.get("platform") or ""))
        plc_by[r["month"]][g] += r["spend"]
        label = " / ".join(x for x in (str(r.get("platform") or "").strip(),
                                         str(r.get("placement") or "").strip()) if x)
        raw_plc[f"{label} -> {g}"] += r["spend"]
    plc_sh = shares(plc_by, months, PLACEMENT_GROUPS)
    plc_top = max(PLACEMENT_GROUPS, key=lambda g: plc_sh[g][li])
    plc_flag = plc_sh[plc_top][li] > th["placement_max_share"]

    # ---- chart 4: age mix
    age_by: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in age.rows:
        age_by[r["month"]][age_label(r.get("age"))] += r["spend"]
    brackets = sorted({b for v in age_by.values() for b in v},
                      key=lambda b: (b.lower() == "unknown", b))
    age_sh = shares(age_by, months, brackets)
    tidx = [months.index(m) for m in trend_months]
    age_growth = {b: fitted_change([age_sh[b][i] for i in tidx]) for b in brackets}
    age_flagged = [b for b in brackets if b.lower() != "unknown"
                   and age_sh[b][li] > th["age_max_share"]
                   and age_growth[b] >= th["age_growth_pts"] and len(tidx) >= 3]
    age_top = max((b for b in brackets if b.lower() != "unknown"),
                  key=lambda b: age_sh[b][li], default=brackets[0])

    # ---- lines and verdict
    L = month_label
    f0 = fresh_trend_months[0] if fresh_trend_months else months[0]
    new_first = fresh["This month"][months.index(f0)]
    new_last = fresh["This month"][li]
    charts = [
        {
            "id": "freshness", "title": "Spend freshness",
            "subtitle": "Share of spend by ad launch month",
            "series": FRESH_BUCKETS, "values": fresh, "highlight": "This month",
            "flag": fresh_flag,
            "flag_text": (f"New-ad share is shrinking: {new_first:.0f}% in {L(f0)}, "
                          f"{new_last:.0f}% in {L(last)}.") if fresh_flag else "",
            "line": (f"Ads launched in the month took {new_last:.0f}% of {L(last)} spend, "
                     f"compared with {new_first:.0f}% in {L(f0)}. Check how many new concepts received delivery."
                     if fresh_flag else
                     f"Ads launched in the month took {new_last:.0f}% of {L(last)} spend "
                     f"compared with {new_first:.0f}% in {L(f0)}."),
        },
        {
            "id": "format", "title": "Format mix",
            "subtitle": "Share of spend by format (read from ad names)",
            "series": fmt_series, "values": fmt, "highlight": fmt_top,
            "flag": fmt_flag,
            "flag_text": (f"{fmt_top} took {fmt[fmt_top][li]:.0f}% of {L(last)} spend "
                          f"(above {th['format_max_share']:.0f}%).") if fmt_flag else "",
            "needs_input": fmt_needs_input,
            "line": (f"{fmt_top} carries {fmt[fmt_top][li]:.0f}% of spend: the account scales on one "
                     "format, so check that format's downstream quality (retention, payback), "
                     "not just its cost per result, before adding budget."
                     if fmt_flag else
                     f"No format above {th['format_max_share']:.0f}% ({fmt_top} leads at "
                     f"{fmt[fmt_top][li]:.0f}% in {L(last)}): spend is not resting on one format."),
            "cost_per_result": cpr,
        },
        {
            "id": "placement", "title": "Placement mix",
            "subtitle": "Share of spend by placement group",
            "series": PLACEMENT_GROUPS, "values": plc_sh, "highlight": plc_top,
            "flag": plc_flag,
            "flag_text": (f"{plc_top} took {plc_sh[plc_top][li]:.0f}% of {L(last)} spend "
                          f"(above {th['placement_max_share']:.0f}%).") if plc_flag else "",
            "line": (f"{plc_top} takes {plc_sh[plc_top][li]:.0f}% of spend. Check costs and creative coverage by placement."
                     if plc_flag else
                     f"No placement group above {th['placement_max_share']:.0f}% ({plc_top} leads at "
                     f"{plc_sh[plc_top][li]:.0f}%): delivery has more than one surface to grow into."),
            "raw_placements": {k: round(v, 2) for k, v in sorted(raw_plc.items(), key=lambda x: -x[1])},
        },
        {
            "id": "age", "title": "Age mix",
            "subtitle": "Share of spend by age bracket",
            "series": brackets, "values": age_sh,
            "highlight": age_flagged[0] if age_flagged else age_top,
            "flag": bool(age_flagged),
            "flag_text": ("; ".join(f"{b} at {age_sh[b][li]:.0f}% and up {age_growth[b]:.0f} pts"
                                    for b in age_flagged) + ".") if age_flagged else "",
            "line": (f"The {age_flagged[0]} bracket grew and accounts for more than {th['age_max_share']:.0f}% of spend."
                     if age_flagged else
                     (f"{age_top} is the largest bracket at {age_sh[age_top][li]:.0f}% but is not growing "
                      f"({age_growth[age_top]:+.0f} pts): concentrated, yet Meta is not narrowing further."
                      if age_sh[age_top][li] > th["age_max_share"] else
                      f"No age bracket above {th['age_max_share']:.0f}% ({age_top} is largest at "
                      f"{age_sh[age_top][li]:.0f}%): delivery is spread across ages.")),
            "growth_pts": {b: round(v, 1) for b, v in age_growth.items()},
        },
    ]
    flagged = [c["title"] for c in charts if c["flag"]]
    if flagged:
        verdict = f"{len(flagged)} of 4 spend-mix checks flagged ({', '.join(flagged)}). Review these before raising budget."
    else:
        verdict = "All four spend-mix checks are within the audit thresholds."
    verdict += " These charts do not measure profitability or predict performance at a higher budget."
    if fmt_needs_input:
        verdict += (f" Format mix is provisional: {uncl_share:.0f}% of spend sits on ads whose names "
                    "do not say motion graphics, AIGC, UGC or static.")

    return {
        "months": months, "month_labels": [L(m) for m in months],
        "partial_months": partial, "trend_months": trend_months, "currency": currency,
        "launch_source": launch_source, "ads_count": n_ads,
        "totals": {n: {L(m): round(v, 2) for m, v in sorted(t.items())} for n, t in totals.items()},
        "totals_mismatches": mismatches,
        "unclassified_share": round(uncl_share, 1), "unclassified_ads": unclassified[:40],
        "has_results": has_results,
        "thresholds": th, "charts": charts, "flags": flagged, "verdict": verdict, "notes": notes,
    }


# ---------------------------------------------------------------- output

INK, BG, CORAL, MUTED = "#141413", "#faf9f5", "#d97757", "#6b6a66"
GREYS = ["#5e5d59", "#9a9993", "#c4c2ba", "#dedcd4", "#ebe9e2", "#b0aea6", "#7d7c77", "#d2d0c8"]


def series_colors(series: list[str], highlight: str) -> dict[str, str]:
    out, gi = {}, 0
    for s in series:
        if s == highlight:
            out[s] = CORAL
        else:
            out[s] = GREYS[gi % len(GREYS)]
            gi += 1
    return out


def chart_svg(chart: dict, labels: list[str], partial_idx: set[int]) -> str:
    series, vals = chart["series"], chart["values"]
    colors = series_colors(series, chart["highlight"])
    n = len(labels)
    X0, T, W, H = 46, 10, 340, 190
    bw = min(40, W / max(n, 1) * 0.62)
    step = W / max(n, 1)
    e = html.escape
    parts = [f'<svg viewBox="0 0 {X0 + W + 150} {T + H + 40}" role="img" '
             f'aria-label="{e(chart["title"])}" xmlns="http://www.w3.org/2000/svg">']
    for v in (0, 50, 100):
        y = T + H - v / 100 * H
        parts.append(f'<line x1="{X0 - 4}" x2="{X0 + W}" y1="{y}" y2="{y}" stroke="#e6e3da"/>'
                     f'<text x="{X0 - 8}" y="{y + 4}" text-anchor="end" class="ax">{v}%</text>')
    for i, lab in enumerate(labels):
        x = X0 + i * step + (step - bw) / 2
        acc = 0.0
        for s in series:
            v = vals[s][i] or 0.0
            h = v / 100 * H
            if h > 0:
                parts.append(f'<rect x="{x:.1f}" y="{T + H - acc - h:.1f}" width="{bw:.1f}" '
                             f'height="{h:.1f}" fill="{colors[s]}"><title>{e(s)} {lab}: {v:.1f}%'
                             f'</title></rect>')
                if s == chart["highlight"] and v >= 9:
                    parts.append(f'<text x="{x + bw / 2:.1f}" y="{T + H - acc - h / 2 + 4:.1f}" '
                                 f'text-anchor="middle" class="val">{v:.0f}%</text>')
            acc += h
        mark = "*" if i in partial_idx else ""
        parts.append(f'<text x="{x + bw / 2:.1f}" y="{T + H + 18}" text-anchor="middle" '
                     f'class="ax">{e(lab)}{mark}</text>')
    for k, s in enumerate(reversed(series)):  # legend top-to-bottom = stack top-to-bottom
        y = T + 12 + k * 22
        parts.append(f'<rect x="{X0 + W + 16}" y="{y - 10}" width="12" height="12" rx="2" '
                     f'fill="{colors[s]}"/><text x="{X0 + W + 34}" y="{y + 1}" class="lg">{e(s)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def render_html(res: dict, title: str) -> str:
    e = html.escape
    labels = res["month_labels"]
    pidx = {res["months"].index(m) for m in res["partial_months"]}
    cards = []
    for c in res["charts"]:
        flag = (f'<p class="flag">Flag: {e(c["flag_text"])}</p>' if c["flag"]
                else '<p class="ok">No flag</p>')
        extra = ""
        if c["id"] == "format" and res["has_results"]:
            rows = "".join(
                f"<tr><td>{e(f)}</td>" + "".join(
                    f"<td>{'' if v is None else f'{v:,.2f}'}</td>" for v in c["cost_per_result"][f])
                + "</tr>" for f in FORMATS)
            extra = (f'<details><summary>Cost per result by format</summary><table><tr><th></th>'
                     + "".join(f"<th>{e(l)}</th>" for l in labels) + f"</tr>{rows}</table></details>")
        cards.append(f'<section class="card"><h2>{e(c["title"])}</h2><p class="sub">{e(c["subtitle"])}'
                     f'</p>{chart_svg(c, labels, pidx)}{flag}<p class="line">{e(c["line"])}</p>{extra}'
                     "</section>")
    notes = "".join(f"<li>{e(n)}</li>" for n in res["notes"] + res["totals_mismatches"])
    tot_rows = "".join(f"<tr><td>{e(n)}</td>" + "".join(
        f"<td>{t.get(l, 0):,.0f}</td>" for l in labels) + "</tr>" for n, t in res["totals"].items())
    uncl = ""
    if res["unclassified_ads"]:
        uncl = ("<details><summary>Ads with no format in the name "
                f"({res['unclassified_share']:.0f}% of spend)</summary><ul>"
                + "".join(f"<li>{e(n)}: {v:,.0f}</li>" for n, v in res["unclassified_ads"])
                + "</ul></details>")
    partial_note = ('<p class="sub">* partial month: charted, not used for flags.</p>'
                    if pidx else "")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)}</title>
<style>
:root{{--bg:{BG};--ink:{INK};--coral:{CORAL};--muted:{MUTED}}}
body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 'Open Sans',system-ui,sans-serif}}
main{{max-width:1100px;margin:0 auto;padding:28px 16px 48px}}
h1,h2{{font-family:Spectral,Georgia,serif;font-weight:600;margin:0}}
h1{{font-size:30px}} h2{{font-size:21px}}
.eyebrow,.sub,.ax,.lg{{font-family:'IBM Plex Mono',ui-monospace,monospace}}
.eyebrow{{font-size:12px;letter-spacing:.08em;text-transform:uppercase;color:var(--muted)}}
.verdict{{font-family:Spectral,Georgia,serif;font-size:21px;border-left:4px solid var(--coral);padding:4px 0 4px 14px;margin:16px 0 22px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,480px),1fr));gap:18px}}
.card{{background:#fff;border:1px solid #e6e3da;border-radius:10px;padding:16px}}
.sub{{font-size:12px;color:var(--muted);margin:2px 0 8px}}
svg{{width:100%;height:auto}} .ax{{font-size:12px;fill:var(--muted)}} .lg{{font-size:12px;fill:var(--ink)}}
.val{{font:700 12px 'Open Sans',sans-serif;fill:#fff}}
.flag{{color:#b4512f;font-weight:700;margin:6px 0 2px}} .ok{{color:var(--muted);margin:6px 0 2px}}
.line{{margin:2px 0 6px}} table{{border-collapse:collapse;font-size:13px;margin-top:6px;display:block;overflow-x:auto}}
td,th{{padding:3px 8px;border-bottom:1px solid #eee;text-align:right}} td:first-child,th:first-child{{text-align:left}}
details{{margin-top:8px}} summary{{cursor:pointer;color:var(--muted)}}
</style></head><body><main>
<p class="eyebrow">Meta scale audit · {e(labels[0])} to {e(labels[-1])} · spend in {e(res['currency'] or 'account currency')}</p>
<h1>Can this account scale past $100k a month?</h1>
<p class="verdict">{e(res['verdict'])}</p>
<div class="grid">{''.join(cards)}</div>
{partial_note}
<section class="card" style="margin-top:18px"><h2>Checks</h2>
<p class="sub">Launch month from: {e(res['launch_source'])} · {res['ads_count']} ads</p>
<table><tr><th>Monthly spend</th>{''.join(f'<th>{e(l)}</th>' for l in labels)}</tr>{tot_rows}</table>
<ul>{notes or '<li>Monthly totals agree across the three exports.</li>'}</ul>{uncl}
</section></main></body></html>"""


def render_md(res: dict) -> str:
    out = [f"# Meta scale audit: {res['month_labels'][0]} to {res['month_labels'][-1]}", "",
           f"**Verdict:** {res['verdict']}", ""]
    for c in res["charts"]:
        out.append(f"## {c['title']}")
        out.append(f"- {'FLAG: ' + c['flag_text'] if c['flag'] else 'No flag'}")
        out.append(f"- {c['line']}")
        out.append("")
        out.append("| Series | " + " | ".join(res["month_labels"]) + " |")
        out.append("|---|" + "---|" * len(res["month_labels"]))
        for s in c["series"]:
            out.append(f"| {s} | " + " | ".join(f"{v:.0f}%" for v in c["values"][s]) + " |")
        out.append("")
    out.append("## Checks")
    out.append(f"- Launch month from: {res['launch_source']}")
    for n in res["notes"] + res["totals_mismatches"]:
        out.append(f"- {n}")
    if not res["totals_mismatches"]:
        out.append("- Monthly totals agree across the three exports.")
    if res["unclassified_ads"]:
        out.append(f"- {res['unclassified_share']:.1f}% of spend on ads with no format in the name; top ones:")
        out.extend(f"  - {n}" for n, _ in res["unclassified_ads"][:15])
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from-api", action="store_true",
                    help="pull the data with FB_ACCESS_TOKEN + FACEBOOK_AD_ACCOUNT_ID instead of exports")
    ap.add_argument("--months", type=int, default=6, help="complete months to pull (token mode)")
    ap.add_argument("--include-current", action="store_true",
                    help="also pull the current month to date (token mode; shown as partial)")
    ap.add_argument("--env-file", type=Path, help="token mode: .env file to read (default ./.env)")
    ap.add_argument("--ads", nargs="+", type=Path, help="by-ad export(s), monthly")
    ap.add_argument("--placement", nargs="+", type=Path, help="by-placement export(s)")
    ap.add_argument("--age", nargs="+", type=Path, help="by-age export(s)")
    ap.add_argument("--formats", type=Path, help="optional CSV: 'Ad name' or 'Ad ID', 'Format'")
    ap.add_argument("--out", type=Path, default=Path("meta_scale_audit_output"))
    ap.add_argument("--title", default="Meta scale audit")
    ap.add_argument("--write-report", action="store_true",
                    help="after the charts, have Gemini write the full report (needs GEMINI_API_KEY)")
    ap.add_argument("--gemini-model", help="Gemini model for --write-report (or set GEMINI_MODEL)")
    args = ap.parse_args(argv)
    if args.from_api:
        if args.months < 1:
            ap.error("--months must be positive")
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import meta_api_pull as api
        try:
            token, acct = api.credentials(args.env_file)
            spans = api.month_window(args.months, include_current=args.include_current)
            print(f"Pulling {spans[0][0]:%b %Y} to {spans[-1][1]:%b %Y} from {acct} ...")
            data = api.pull(token, acct, spans)
        except api.ApiError as exc:
            print(f"META API PROBLEM: {exc}", file=sys.stderr)
            return 3
        paths = api.write_csvs(data, args.out / "data", classify=classify_format)
        args.ads, args.placement, args.age = [paths["ads"]], [paths["placement"]], [paths["age"]]
        print(f"Saved the pulled tables in {args.out / 'data'} (no token stored)")
    elif not (args.ads and args.placement and args.age):
        ap.error("give --ads, --placement and --age exports, or use --from-api")
    try:
        res = run_audit(args.ads, args.placement, args.age, args.formats)
    except AuditError as exc:
        print(f"INPUT PROBLEM: {exc}", file=sys.stderr)
        return 2
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "summary.json").write_text(json.dumps(res, indent=2))
    (args.out / "report.md").write_text(render_md(res))
    (args.out / "report.html").write_text(render_html(res, args.title))
    print(render_md(res))
    print(f"Wrote {args.out / 'report.html'}, report.md, summary.json")
    if args.write_report:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import gemini_report
        try:
            path, bad = gemini_report.write_report(args.out, args.gemini_model, args.env_file)
        except gemini_report.GeminiError as exc:
            print(f"GEMINI PROBLEM: {exc} The charts in report.html are complete.", file=sys.stderr)
            return 4
        print(f"Wrote {path} (full report written by Gemini) and full_report.md")
        if bad:
            print("Numbers to check (not in the audit data): " + ", ".join(bad))
    return 0


if __name__ == "__main__":
    sys.exit(main())
