---
name: meta-scale-audit
description: Use monthly Meta Ads Manager exports or read-only Meta access to chart spend by ad freshness, format, placement and age. Apply four concentration checks before increasing budget.
---

# Meta scale audit

Use this audit when the question is what carries spend as budget rises. For the deepest structural diagnosis of campaign setup, ad sets, bidding and conversion events, use the separate [Meta Account Structure Audit](https://github.com/rocketshiphq/rocketship-growth-skills/tree/main/skills/account-structure-audit).

## 1. Get monthly data

### Ads Manager exports

Ask for (or accept) three exports from Meta Ads Manager covering the last six months (up to twelve if the user wants the longer view), each with a **monthly** time breakdown and amount spent:

1. **By ad:** ad name, ad ID if available, amount spent, results (and the result indicator), plus the ad's start or created date if the export offers it.
2. **By placement:** amount spent broken down by placement (platform and placement columns).
3. **By age:** amount spent broken down by age.

Describe this generically. Do not quote Meta menu paths or button names unless you have checked Meta's current help pages in this session; the menus change. One file per month is fine, CSV or XLSX. For partial months, include the reporting end date. The user can include the current month; the script treats a partial final month as partial.

Never ask for passwords or ad account access, and never ask the user to paste a token into the chat.

### Optional read-only Meta pull

If the environment already has `FB_ACCESS_TOKEN` (a Meta access token with `ads_read` on the account) and `FACEBOOK_AD_ACCOUNT_ID` (`act_...`), or a `.env` file in the working folder holds them, run:

```bash
python scripts/meta_scale_audit.py --from-api --out meta_scale_audit_output
```

- It pulls the last 6 complete months (`--months 12` for a year; `--include-current` to add the month to date, shown as partial) and saves the pulled tables in `<out>/data/`, then builds the report from them.
- Calls go straight from this machine to graph.facebook.com. The token is read from the environment, never printed, written to the output or sent anywhere else.
- If the user chooses the API route, have them place their own token and account ID in their private environment.
- **Exit code 3 ("META API PROBLEM")**: the message says whether the token expired, lacks access to the account, or the account id is wrong. If it says graph.facebook.com could not be reached, this environment blocks outbound calls: switch to exports.

## 2. Run the script (exports)

```bash
python scripts/meta_scale_audit.py \
  --ads <by-ad files...> --placement <by-placement files...> --age <by-age files...> \
  --out meta_scale_audit_output [--formats formats.csv]
```

Run it from this skill's folder (or give the full path to `scripts/meta_scale_audit.py`). Python 3.9+, standard library only; XLSX needs `openpyxl` (otherwise save as CSV). It writes `report.html` (the four charts, flags, checks), `report.md` and `summary.json` (every number behind the charts).

The script reads real export headers tolerantly: `Amount spent (USD)`, `Spend`, `Month`, `Reporting starts`/`Reporting ends`, `Ad name`, `Ad ID`, `Starts`/`Ad start date`/`Date created`, `Results`, `Result indicator`, `Placement`/`platform_position`, `Platform`/`publisher_platform`, `Age`.

- **Exit code 2 ("INPUT PROBLEM")**: read the message, open the file headers and fix the mapping (rename a column in a copy, or ask the user for the missing export). Only when columns are genuinely ambiguous, reason it out yourself, apply the same rules as the script, and say the numbers were computed by hand.
- **No code execution available**: build the same four tables by hand with the rules below and show the tables in place of charts. Say that this is the manual route.

## 3. Resolve format before trusting chart 2

Four formats: Motion graphics, AIGC, UGC, Static. Format comes from ad names; Meta's data has no format column, and it cannot tell the three video formats apart (token mode only knows video versus image).
- AIGC: "aigc", "genai", "aiugc", or "ai" followed by generated / video / ugc / avatar / actor / creator. AI-made creator ads count as AIGC, not UGC. A brand name ending in "AI" does not count.
- UGC: "ugc", "creator", "influencer", "testimonial", "selfie", "unboxing".
- Motion graphics: "motiongraphics", "mograph", "mg", "motion graphics"; weaker: "animation", "animated", "motion", "kinetic", "2d", "3d", "explainer", "gif".
- Static: "static", "image", "display", "banner", "photo", "still"; weaker: "carousel", "text".
- A name that only says "video" (or "reel") stays unclassified: it is a video, but the name does not say which kind. Tell the user that naming decides this chart.

If `summary.json` shows `unclassified_share` above 10% (the verdict then says "provisional"), show the user the `unclassified_ads` list and ask what each one is. Do not guess. Write their answers to a CSV with columns `Ad name,Format` and rerun with `--formats`. A user's own creative register can be passed the same way.

## 4. Check before presenting

1. **Totals:** `totals_mismatches` must be empty. If not, the exports cover different campaigns, dates or attribution settings; resolve with the user before showing charts.
2. **Shares:** every bar adds to 100% (the script guarantees it; check the tables if you computed by hand).
3. **Spot check:** pick three high-spend ads and confirm their launch month and format with the user or from their names.

## 5. Present

Show the four charts (open or attach `report.html`; if you can only show text, show the tables from `report.md`), then:

- **One line per chart** on what it means for scaling past $100k a month. Start from the script's `line`; you may sharpen it with what the user has told you, but keep every number from `summary.json`.
- **The verdict** from the script, adjusted only for context the user gave you.
- **Cost per result by format** (chart 2 detail): show it, and warn if the notes say results mix several result types.

Report what the data shows. Do not guess about causes.

## Optional Gemini write-up

The default report is computed locally. If the user wants Gemini to draft a narrative, explain that Google receives monthly metrics, flags, result-type labels and notes. Ad names, raw placement labels, raw exports, account IDs and Meta tokens are excluded. Use this option only with the user's agreement and their own Gemini API key and model. Their provider's rates apply.

Set `GEMINI_API_KEY` in the environment or local `.env`. From the skill folder run `python3 scripts/gemini_report.py meta_scale_audit_output --model MODEL_ID`, substituting a model available to the user's key. Read `full_report.html` against the charts before sharing. The numeric check finds unfamiliar numbers but cannot verify that a sentence uses a number correctly. Exit code 4 explains provider or configuration errors; the local report remains available.

## Flag rules (fixed; also in the script's `THRESHOLDS`)

Flags use complete months only. A partial final month is charted with `*` and left out.

| Chart | Built from | Flag when |
|---|---|---|
| Spend freshness | Each ad's launch month (start/created date; else first month with spend). Buckets: launched this month / 1-2 months ago / 3+ months ago | Share of spend on ads launched this month is shrinking: fitted change across the window is 5 points or more down |
| Format mix | Motion graphics / AIGC / UGC / Static from ad names or the user's list | One format above 80% of spend in the latest complete month |
| Placement mix | Feed / Reels / Stories / Audience Network / Other | One placement group above 60% in the latest complete month |
| Age mix | Age brackets as exported | A bracket above 30% that grew 3 points or more across the window |

If launch dates are missing, ads already spending in the first month count as 3+ months old, so that month's freshness reads low and is left out of the trend.
If the account only starts spending inside the window and 90% or more of its first month's spend is on ads launched that month, that month is a new account's start, not a trend point: it stays on the chart but is left out of the freshness trend, with a note.

## Interpretation

Use the flags as prompts for investigation. Check delivery on recent concepts, downstream outcomes by format, and creative coverage across placements and age groups. Spend shares alone cannot establish causes, profitability, or what happens after a budget increase.

Keep inputs and outputs in the user's working folder. Token mode reads authorized account data and saves CSVs locally. Use only the bundled synthetic fixtures when demonstrating the workflow publicly.
