"""Tests for meta_scale_audit.py. Fixtures are synthetic (see make_fixtures.py)."""
import calendar
import csv
import importlib.util
import json
from pathlib import Path

import pytest

HERE = Path(__file__).parent
FIX = HERE / "fixtures"
spec = importlib.util.spec_from_file_location("msa", HERE.parent / "scripts" / "meta_scale_audit.py")
msa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(msa)


def fixture_audit(**kw):
    return msa.run_audit([FIX / "ads_by_month.csv"], [FIX / "placement_by_month.csv"],
                         [FIX / "age_by_month.csv"], **kw)


def chart(res, cid):
    return next(c for c in res["charts"] if c["id"] == cid)


def write_csv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return path


def healthy_exports(tmp_path, months=(1, 2, 3, 4, 5, 6), ads_header=None, partial_last=False):
    """Stable, spread-out mixes: no rule should fire."""
    ads, plc, age = [], [], []
    for m in months:
        end_day = 15 if (partial_last and m == months[-1]) else calendar.monthrange(2025, m)[1]
        s, e = f"2025-{m:02d}-01", f"2025-{m:02d}-{end_day}"
        for i, (fmt, lag, sp) in enumerate([("Video", 0, 300), ("Static", 0, 100), ("UGC", 1, 200),
                                            ("Video", 2, 200), ("Static", 4, 200)]):
            lm = m - lag
            launched = f"2025-{lm:02d}-02" if lm >= 1 else f"2024-{lm + 12:02d}-02"
            ads.append([s, e, f"Brand_{fmt}_{lm}_{i}", f"{m}{i}", launched, sp, sp // 10])
        for p, sp in (("Feed", 400), ("Instagram Reels", 300), ("Stories", 200), ("Explore", 100)):
            plc.append([s, e, p, sp])
        for a, sp in (("18-24", 200), ("25-34", 280), ("35-44", 270), ("45-54", 250)):
            age.append([s, e, a, sp])
    hdr = ads_header or ["Reporting starts", "Reporting ends", "Ad name", "Ad ID", "Ad start date",
                         "Amount spent (EUR)", "Results"]
    return (write_csv(tmp_path / "ads.csv", hdr, ads),
            write_csv(tmp_path / "plc.csv", ["Reporting starts", "Reporting ends", "Placement",
                                             "Amount spent (EUR)"], plc),
            write_csv(tmp_path / "age.csv", ["Reporting starts", "Reporting ends", "Age",
                                             "Amount spent (EUR)"], age))


# ------------------------------------------------------------ fixture: all four flags

def test_fixture_fires_all_four_flags():
    res = fixture_audit()
    assert res["months"] == ["2025-06", "2025-07", "2025-08", "2025-09", "2025-10", "2025-11"]
    assert res["flags"] == ["Spend freshness", "Format mix", "Placement mix", "Age mix"]
    assert chart(res, "freshness")["values"]["This month"] == [45, 40, 32, 25, 18, 12]
    assert chart(res, "format")["values"]["Static"][-1] == 82
    assert chart(res, "placement")["values"]["Reels"][-1] == 78
    assert chart(res, "age")["values"]["45-54"][-1] == 34
    assert "45-54" in chart(res, "age")["flag_text"]
    assert res["verdict"].startswith("4 of 4 spend-mix checks flagged")


def test_every_bar_sums_to_100_and_totals_agree():
    res = fixture_audit()
    for c in res["charts"]:
        for i in range(len(res["months"])):
            assert sum(c["values"][s][i] for s in c["series"]) == pytest.approx(100, abs=0.5)
    assert res["totals_mismatches"] == []
    assert set(res["totals"]["By ad"].values()) == {100000.0}


def test_cost_per_result_by_format():
    cpr = chart(fixture_audit(), "format")["cost_per_result"]
    assert cpr["Static"][0] == pytest.approx(20, abs=0.1)
    assert cpr["UGC"][-1] == pytest.approx(30, abs=0.2)


def test_launch_dates_used_when_present():
    res = fixture_audit()
    assert res["launch_source"] == "ad start/created date"


# ------------------------------------------------------------ healthy account

def test_healthy_account_has_no_flags(tmp_path):
    res = msa.run_audit(*([p] for p in healthy_exports(tmp_path)))
    assert res["flags"] == []
    assert res["currency"] == "EUR"
    assert res["verdict"].startswith("All four spend-mix checks")


def test_partial_last_month_is_charted_but_not_flagged(tmp_path):
    ads, plc, age = healthy_exports(tmp_path, partial_last=True)
    # Make the partial month look terrible: all spend on one placement.
    rows = list(csv.reader(open(plc)))
    rows = [r for r in rows if not r[0].startswith("2025-06")] + [["2025-06-01", "2025-06-15", "Feed", "1000"]]
    write_csv(plc, rows[0], rows[1:])
    res = msa.run_audit([ads], [plc], [age])
    assert res["partial_months"] == ["2025-06"]
    assert chart(res, "placement")["values"]["Feed"][-1] == 100
    assert not chart(res, "placement")["flag"]
    assert any("Partial month" in n for n in res["notes"])


def test_launch_inferred_from_first_spend_without_dates(tmp_path):
    ads, plc, age = healthy_exports(tmp_path)
    rows = list(csv.reader(open(ads)))
    write_csv(ads, [h for i, h in enumerate(rows[0]) if i != 4], [[v for i, v in enumerate(r) if i != 4]
                                                                   for r in rows[1:]])
    res = msa.run_audit([ads], [plc], [age])
    assert res["launch_source"] == "first month with spend"
    # Undated ads running in the first month count as launched before the window.
    assert chart(res, "freshness")["values"]["3+ months"][0] == 100


# ------------------------------------------------------------ classifiers

@pytest.mark.parametrize("name,expected", [
    ("Brand_B23_Jun12_Display_Text_Dates_V6", "Static"),
    ("Fixture_Video_AIGC_Demo", "AIGC"),
    ("Brand_Video_15S_UGC_Creator_Testimonial", "UGC"),
    ("hook-static-v2", "Static"),
    ("SummerSaleImage", "Static"),
    ("Brand_Display_Animation_Lake", "Static"),
    ("Brand_Animation_Lake", "Motion graphics"),
    ("Brand_Video_ChecklistCarousel", "Unclassified"),  # a video, kind not in the name
    ("Brand_MotionGraphics_Explainer", "Motion graphics"),
    ("B12_MG_Price", "Motion graphics"),
    ("Brand_AI_Generated_Hook", "AIGC"),
    ("Brand_AI_UGC_v2", "AIGC"),  # AI-made creator ad counts as AIGC
    ("ExampleAI_Static_Offer", "Static"),  # a brand name ending in AI is not AIGC
    ("Brand_Reel_Creator", "UGC"),
    ("Brand_Video_15s", "Unclassified"),
    ("Brand_Static_Video_Mashup", "Unclassified"),
    ("Brand_Concept7", "Unclassified"),
])
def test_classify_format(name, expected):
    assert msa.classify_format(name) == expected


@pytest.mark.parametrize("placement,platform,expected", [
    ("instagram_reels", "instagram", "Reels"),
    ("Facebook Reels", "", "Reels"),
    ("feed", "facebook", "Feed"),
    ("Instagram Stories", "", "Stories"),
    ("rewarded_video", "audience_network", "Audience Network"),
    ("Native, banner and interstitial", "Audience Network", "Audience Network"),
    ("an_classic", "", "Audience Network"),
    ("instream_video", "facebook", "Other"),
    ("Explore home", "Instagram", "Other"),
])
def test_placement_group(placement, platform, expected):
    assert msa.placement_group(placement, platform) == expected


@pytest.mark.parametrize("value,expected", [
    ("2025-06-01 - 2025-06-30", "2025-06"),
    ("6/3/2025", "2025-06"),
    ("June 2025", "2025-06"),
    ("2025-06", "2025-06"),
])
def test_parse_month_values(value, expected):
    assert msa.ym(msa.parse_date(value)) == expected


# ------------------------------------------------------------ input handling

def test_unclassified_ads_and_format_map(tmp_path):
    ads, plc, age = healthy_exports(tmp_path)
    rows = list(csv.reader(open(ads)))
    for r in rows[1:]:
        r[2] = r[2].replace("Static", "Concept")
    write_csv(ads, rows[0], rows[1:])
    res = msa.run_audit([ads], [plc], [age])
    assert chart(res, "format")["needs_input"]
    assert "provisional" in res["verdict"]
    fmap = write_csv(tmp_path / "formats.csv", ["Ad name", "Format"],
                     [[n, "static"] for n, _ in res["unclassified_ads"]])
    res2 = msa.run_audit([ads], [plc], [age], format_map_path=fmap)
    assert res2["unclassified_share"] == 0
    assert not chart(res2, "format")["needs_input"]


def test_missing_spend_column_is_a_clear_error(tmp_path):
    ads, plc, age = healthy_exports(tmp_path)
    bad = write_csv(tmp_path / "bad.csv", ["Reporting starts", "Placement", "Impressions"],
                    [["2025-01-01", "Feed", "10"]])
    with pytest.raises(msa.AuditError, match="spend"):
        msa.run_audit([ads], [bad], [age])


def test_totals_mismatch_is_reported(tmp_path):
    ads, plc, age = healthy_exports(tmp_path)
    rows = list(csv.reader(open(age)))
    rows[1][3] = "5000"
    write_csv(age, rows[0], rows[1:])
    res = msa.run_audit([ads], [plc], [age])
    assert any("By age" in m for m in res["totals_mismatches"])


def test_monthly_files_can_be_passed_separately(tmp_path):
    ads, plc, age = healthy_exports(tmp_path)
    rows = list(csv.reader(open(ads)))
    a = write_csv(tmp_path / "a1.csv", rows[0], [r for r in rows[1:] if r[0] < "2025-04"])
    b = write_csv(tmp_path / "a2.csv", rows[0], [r for r in rows[1:] if r[0] >= "2025-04"])
    res = msa.run_audit([a, b], [plc], [age])
    assert len(res["months"]) == 6 and res["totals_mismatches"] == []


def test_xlsx_input(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    ads, plc, age = healthy_exports(tmp_path)
    wb = openpyxl.Workbook()
    for r in csv.reader(open(age)):
        wb.active.append([float(v) if v.isdigit() else v for v in r])
    xl = tmp_path / "age.xlsx"
    wb.save(xl)
    res = msa.run_audit([ads], [plc], [xl])
    assert res["totals_mismatches"] == []


# ------------------------------------------------------------ CLI and outputs

def test_cli_writes_report(tmp_path):
    out = tmp_path / "out"
    code = msa.main(["--ads", str(FIX / "ads_by_month.csv"), "--placement",
                     str(FIX / "placement_by_month.csv"), "--age", str(FIX / "age_by_month.csv"),
                     "--out", str(out)])
    assert code == 0
    page = (out / "report.html").read_text()
    assert page.count("<svg") == 4 and "#d97757" in page
    assert "Can this account scale past $100k a month?" in page
    summary = json.loads((out / "summary.json").read_text())
    assert len(summary["flags"]) == 4
    assert "FLAG" in (out / "report.md").read_text()


def test_cli_input_problem_exit_code(tmp_path, capsys):
    empty = write_csv(tmp_path / "e.csv", ["Ad name"], [])
    assert msa.main(["--ads", str(empty), "--placement", str(empty), "--age", str(empty),
                     "--out", str(tmp_path / "o")]) == 2
    assert "INPUT PROBLEM" in capsys.readouterr().err


def test_new_account_first_month_is_not_a_freshness_drop(tmp_path):
    """Account starts spending in March: March is 100% new ads, then a normal ~40% each month."""
    ads, plc, age = [], [], []
    for m in (3, 4, 5, 6):
        s, e = f"2025-{m:02d}-01", f"2025-{m:02d}-{calendar.monthrange(2025, m)[1]}"
        mix = ([(0, 1000)] if m == 3 else [(0, 400), (1, 300), (m - 3, 300)])
        for i, (lag, sp) in enumerate(mix):
            lm = m - lag
            ads.append([s, e, f"Brand_{['Video', 'Static', 'UGC'][i]}_{lm}_{i}", f"{m}{i}",
                        f"2025-{lm:02d}-02", sp, sp // 10])
        for p, sp in (("Feed", 400), ("Instagram Reels", 300), ("Stories", 200), ("Explore", 100)):
            plc.append([s, e, p, sp])
        for a, sp in (("18-24", 250), ("25-34", 250), ("35-44", 250), ("45-54", 250)):
            age.append([s, e, a, sp])
    a = write_csv(tmp_path / "ads.csv", ["Reporting starts", "Reporting ends", "Ad name", "Ad ID",
                                         "Ad start date", "Amount spent (EUR)", "Results"], ads)
    p = write_csv(tmp_path / "plc.csv", ["Reporting starts", "Reporting ends", "Placement",
                                         "Amount spent (EUR)"], plc)
    g = write_csv(tmp_path / "age.csv", ["Reporting starts", "Reporting ends", "Age",
                                         "Amount spent (EUR)"], age)
    res = msa.run_audit([a], [p], [g])
    fresh = chart(res, "freshness")
    assert fresh["values"]["This month"][0] == 100  # still charted
    assert not fresh["flag"]
    assert any("looks new" in n for n in res["notes"])
    # Without the guard the same data would have flagged.
    old = dict(msa.THRESHOLDS)
    try:
        msa.THRESHOLDS["new_account_share"] = 101.0
        assert chart(msa.run_audit([a], [p], [g]), "freshness")["flag"]
    finally:
        msa.THRESHOLDS.clear(); msa.THRESHOLDS.update(old)


@pytest.mark.parametrize("label,expected", [
    ("AIGC", "AIGC"), ("ai video", "AIGC"), ("Motion graphics", "Motion graphics"),
    ("animation", "Motion graphics"), ("UGC", "UGC"), ("Static", "Static"), ("video", None),
])
def test_normalise_format_labels(label, expected):
    assert msa.normalise_format(label) == expected


def test_twelve_months_no_short_note(tmp_path):
    res = msa.run_audit(*([p] for p in healthy_exports(tmp_path, months=tuple(range(1, 13)))))
    assert len(res["months"]) == 12
    assert not any("expects" in n for n in res["notes"])
