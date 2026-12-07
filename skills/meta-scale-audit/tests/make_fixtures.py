"""Write the SYNTHETIC fixture exports used by the tests.

All data for June through November 2025 is invented.
Run: python tests/make_fixtures.py
"""
import calendar
import csv
from datetime import date
from pathlib import Path

OUT = Path(__file__).parent / "fixtures"
YEAR, MONTHS = 2025, [6, 7, 8, 9, 10, 11]
TOTAL = 100_000.0
FRESH = {"new": [45, 40, 32, 25, 18, 12], "mid": [35, 35, 36, 35, 32, 28], "old": [20, 25, 32, 40, 50, 60]}
FORMAT = {"Static": [35, 45, 55, 65, 75, 82], "MotionGraphics": [20, 18, 14, 11, 8, 5],
          "AIGC": [20, 17, 14, 11, 7, 5], "UGC": [25, 20, 17, 13, 10, 8]}
CPR = {"Static": 20.0, "MotionGraphics": 25.0, "AIGC": 24.0, "UGC": 30.0}
PLACEMENT = [  # (platform, placement, shares)
    ("Instagram", "Instagram Reels", [28, 35, 41, 46, 50, 55]),
    ("Facebook", "Facebook Reels", [12, 15, 17, 20, 22, 23]),
    ("Facebook", "Feed", [22, 19, 16, 13, 11, 9]),
    ("Instagram", "Feed", [16, 13, 11, 9, 7, 6]),
    ("Instagram", "Instagram Stories", [22, 18, 15, 12, 10, 7]),
]
AGE = {"18-24": [24, 22, 21, 20, 18, 17], "25-34": [34, 33, 31, 29, 27, 25],
       "35-44": [28, 28, 27, 26, 25, 24], "45-54": [14, 17, 21, 25, 30, 34]}


def month_bounds(m):
    return date(YEAR, m, 1), date(YEAR, m, calendar.monthrange(YEAR, m)[1])


def shift(d, months):
    y, mo = d.year, d.month - months
    while mo < 1:
        mo += 12
        y -= 1
    return date(y, mo, 3)


def main():
    OUT.mkdir(exist_ok=True)
    with open(OUT / "ads_by_month.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Month", "Ad name", "Ad ID", "Starts", "Amount spent (USD)", "Results",
                    "Result indicator", "Cost per result"])
        ad_id = 9_000_000
        for i, m in enumerate(MONTHS):
            start, end = month_bounds(m)
            for bucket, lag in (("new", 0), ("mid", 1), ("old", 4)):
                for fmt, shares in FORMAT.items():
                    ad_id += 1
                    spend = TOTAL * FRESH[bucket][i] / 100 * shares[i] / 100
                    res = round(spend / CPR[fmt])
                    launched = shift(start, lag)
                    name = f"Fixture_{calendar.month_abbr[launched.month]}_{fmt}_Concept{ad_id % 100}"
                    w.writerow([f"{start} - {end}", name, ad_id, launched.isoformat(), f"{spend:.2f}",
                                res, "actions:mobile_app_install", f"{spend / res:.2f}"])
    with open(OUT / "placement_by_month.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Month", "Platform", "Placement", "Amount spent (USD)", "Impressions"])
        for i, m in enumerate(MONTHS):
            start, end = month_bounds(m)
            for plat, plc, sh in PLACEMENT:
                spend = TOTAL * sh[i] / 100
                w.writerow([f"{start} - {end}", plat, plc, f"{spend:.2f}", int(spend * 80)])
    with open(OUT / "age_by_month.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Reporting starts", "Reporting ends", "Age", "Amount spent (USD)"])
        for i, m in enumerate(MONTHS):
            start, end = month_bounds(m)
            for age, sh in AGE.items():
                w.writerow([start.isoformat(), end.isoformat(), age, f"{TOTAL * sh[i] / 100:.2f}"])


if __name__ == "__main__":
    main()
