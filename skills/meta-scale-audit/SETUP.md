# Meta Scale Audit setup

Use Python 3.9 or newer. Monthly CSV exports work offline with the standard library. XLSX needs the optional openpyxl package. Commands below run from the extracted skill folder.

## Try the synthetic example

```bash
python3 scripts/meta_scale_audit.py --ads tests/fixtures/ads_by_month.csv \
  --placement tests/fixtures/placement_by_month.csv \
  --age tests/fixtures/age_by_month.csv --out sample_output
```

Open `sample_output/report.html` to see the four charts, or read `report.md` and `summary.json`. The invented June–November data should flag all four charts. In November, 12% of spend went to new ads, 82% to static creative, 78% to Reels and 34% to ages 45–54.

For a real audit, replace the fixture paths with your three monthly exports and choose a fresh output folder. Use six to twelve months with the same account, dates, currency and filters. Supply a format register using `--formats` when ad names omit the creative format.

Alternatively, set `FB_ACCESS_TOKEN` and `FACEBOOK_AD_ACCOUNT_ID` in your environment or a private working-directory `.env` and run `python3 scripts/meta_scale_audit.py --from-api --out meta_scale_audit_output`. Use your own Meta token with read permission on the account. The optional Gemini narrative requires your own key, a supported model and permission to send summarized metrics. See [the workflow](SKILL.md).

To run the bundled tests, use a Python environment with pytest and run `python3 -m pytest tests`. The API tests use simulated responses.
