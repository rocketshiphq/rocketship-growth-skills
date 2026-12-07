#!/usr/bin/env python3
"""Pull the three monthly tables for the Meta scale audit straight from the
Marketing API, using the user's own read-only access token.

Writes CSVs in the same shape as Ads Manager exports, so meta_scale_audit.py
reads them unchanged:

  ads_by_month.csv        Month, Ad name, Ad ID, Ad created, Media type, Amount spent, Results
  placement_by_month.csv  Month, Platform, Placement, Amount spent
  age_by_month.csv        Month, Age, Amount spent

Credentials come from the environment (or a .env file in the working folder):
  FB_ACCESS_TOKEN          token with ads_read on the account (never printed or saved)
  FACEBOOK_AD_ACCOUNT_ID   act_123... or 123...

Standard library only. Calls go from the user's machine to graph.facebook.com.
"""
from __future__ import annotations

import calendar
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

API_VERSION = "v25.0"
BASE = f"https://graph.facebook.com/{API_VERSION}"
ALL_AD_STATUSES = ["ACTIVE", "PAUSED", "DELETED", "ARCHIVED", "CAMPAIGN_PAUSED",
                   "ADSET_PAUSED", "PENDING_REVIEW", "DISAPPROVED", "PREAPPROVED",
                   "PENDING_BILLING_INFO", "IN_PROCESS", "WITH_ISSUES"]
# Meta error codes that mean "slow down" (user, app, account and ads-insights throttles).
THROTTLE_CODES = {4, 17, 32, 613, 80000, 80004}


class ApiError(Exception):
    """A Meta API problem the user must resolve (token, permission, account id)."""


# ---------------------------------------------------------------- credentials

def load_dotenv(path: Path) -> None:
    """Set variables from a simple KEY=VALUE .env file without overriding the environment."""
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def credentials(env_file: Path | None = None) -> tuple[str, str]:
    load_dotenv(env_file or Path(".env"))
    token = os.environ.get("FB_ACCESS_TOKEN") or os.environ.get("META_ACCESS_TOKEN")
    acct = os.environ.get("FACEBOOK_AD_ACCOUNT_ID") or os.environ.get("META_AD_ACCOUNT_ID")
    if not token:
        raise ApiError("FB_ACCESS_TOKEN is not set. Add a token with ads_read to .env "
                       "or the environment (see the skill's 'Token mode' section).")
    if not acct:
        raise ApiError("FACEBOOK_AD_ACCOUNT_ID is not set (format act_1234567890).")
    acct = acct.strip()
    if not acct.startswith("act_"):
        acct = "act_" + acct
    return token.strip(), acct


# ---------------------------------------------------------------- http

def _explain(err: dict) -> str:
    code = err.get("code")
    msg = err.get("message", "")
    if code == 190:
        return f"The access token is invalid or expired ({msg}). Generate a new one."
    if code in (10, 200, 294) or "permission" in msg.lower():
        return f"The token cannot read this ad account ({msg}). It needs ads_read on this ad account."
    if code == 100:
        return f"Meta rejected the request ({msg}). Check the ad account id."
    return f"Meta API error {code}: {msg}"


def get_json(url: str, params: dict | None = None, opener=urllib.request.urlopen,
             retries: int = 5) -> dict:
    """GET with backoff on throttling and 5xx. The token is never included in errors."""
    full = url + ("?" + urllib.parse.urlencode(params) if params else "")
    delay = 5
    for attempt in range(retries):
        try:
            with opener(full, timeout=120) as resp:
                return json.loads(resp.read().decode())
        except urllib.error.HTTPError as e:
            try:
                err = json.loads(e.read().decode()).get("error", {})
            except Exception:
                err = {"code": e.code, "message": e.reason}
            throttled = err.get("code") in THROTTLE_CODES or e.code == 429 or e.code >= 500
            if throttled and attempt < retries - 1:
                time.sleep(delay)
                delay = min(delay * 2, 120)
                continue
            raise ApiError(_explain(err)) from None
        except urllib.error.URLError as e:
            if attempt < retries - 1:
                time.sleep(delay)
                delay = min(delay * 2, 120)
                continue
            raise ApiError(f"Could not reach graph.facebook.com ({e.reason}). "
                           "This environment may block outbound network calls.") from None
    raise ApiError("Meta API kept throttling; try again in a few minutes.")


def paged(url: str, params: dict, opener=urllib.request.urlopen) -> list[dict]:
    out: list[dict] = []
    data = get_json(url, params, opener)
    while True:
        out.extend(data.get("data", []))
        nxt = data.get("paging", {}).get("next")
        if not nxt:
            return out
        data = get_json(nxt, None, opener)


# ---------------------------------------------------------------- window

def month_window(months: int, today: date | None = None,
                 include_current: bool = False) -> list[tuple[date, date]]:
    """The last `months` complete calendar months (plus month-to-date if asked)."""
    today = today or date.today()
    y, m = today.year, today.month
    spans = []
    if include_current and today.day > 1:
        spans.append((date(y, m, 1), date(y, m, today.day - 1)))
    for _ in range(months):
        m -= 1
        if m == 0:
            y, m = y - 1, 12
        spans.append((date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])))
    return sorted(spans)


# ---------------------------------------------------------------- pulls

def _results(row: dict) -> float:
    """Results for the ad's optimisation event, when Meta returns them."""
    for item in row.get("results") or []:
        for v in item.get("values") or []:
            try:
                return float(v.get("value", 0))
            except (TypeError, ValueError):
                pass
    return 0.0


def media_type(creative: dict | None, ad_name: str, classify=None) -> str:
    """Static from an image creative; the ad name decides between the three video formats."""
    if classify and classify(ad_name) in ("AIGC", "UGC", "Motion graphics"):
        return classify(ad_name)
    c = creative or {}
    ot = (c.get("object_type") or "").upper()
    if c.get("video_id") or ot == "VIDEO":
        return "Video"  # a hint only: the audit reads the ad name or asks the user
    if ot in ("PHOTO", "IMAGE"):
        return "Static"
    if c.get("image_hash") or c.get("image_url"):
        return "Static"
    return ""  # let the audit read the ad name


def pull(token: str, acct: str, spans: list[tuple[date, date]],
         opener=urllib.request.urlopen, log=print) -> dict[str, list[dict]]:
    ins = f"{BASE}/{acct}/insights"
    base = {"access_token": token, "limit": 500}

    meta = get_json(f"{BASE}/{acct}", {"access_token": token,
                                       "fields": "name,currency,account_status"}, opener)
    currency = meta.get("currency", "USD")
    log(f"Account: {meta.get('name', acct)} ({currency})")

    ads_rows: list[dict] = []
    for s, e in spans:  # one month per call keeps big accounts under Meta's data limits
        rows = paged(ins, {**base, "level": "ad", "fields": "ad_id,ad_name,spend,results",
                           "time_range": json.dumps({"since": s.isoformat(), "until": e.isoformat()})},
                     opener)
        for r in rows:
            r["_start"], r["_end"] = r.get("date_start", s.isoformat()), r.get("date_stop", e.isoformat())
        ads_rows += rows
        log(f"  {s:%b %Y}: {len(rows)} ads with delivery")

    # Ad creation dates and creative type, including paused, archived and deleted ads.
    ad_ids = sorted({r["ad_id"] for r in ads_rows if r.get("ad_id")})
    details: dict[str, dict] = {}
    for i in range(0, len(ad_ids), 50):
        chunk = ad_ids[i:i + 50]
        fields = "created_time,creative{object_type,video_id,image_hash}"
        try:
            details.update(get_json(f"{BASE}/", {"access_token": token, "ids": ",".join(chunk),
                                                 "fields": fields}, opener))
        except ApiError:
            for ad_id in chunk:  # one unreadable (e.g. deleted) ad fails the whole batch
                try:
                    details[ad_id] = get_json(f"{BASE}/{ad_id}", {"access_token": token,
                                                                  "fields": fields}, opener)
                except ApiError:
                    pass  # the audit falls back to the first month the ad spent
    log(f"  {len(details)} of {len(ad_ids)} ads' creation dates read")

    since, until = spans[0][0].isoformat(), spans[-1][1].isoformat()
    window = {**base, "level": "account", "time_increment": "monthly",
              "time_range": json.dumps({"since": since, "until": until}), "fields": "spend"}
    placement = paged(ins, {**window, "breakdowns": "publisher_platform,platform_position"}, opener)
    age = paged(ins, {**window, "breakdowns": "age"}, opener)

    return {"currency": currency, "ads": ads_rows, "details": details,
            "placement": placement, "age": age}


# ---------------------------------------------------------------- write

def write_csvs(data: dict, out: Path, classify=None) -> dict[str, Path]:
    out.mkdir(parents=True, exist_ok=True)
    spend_col = f"Amount spent ({data['currency']})"
    paths = {k: out / f"{k}_by_month.csv" for k in ("ads", "placement", "age")}

    with paths["ads"].open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Reporting starts", "Reporting ends", "Ad name", "Ad ID", "Ad created",
                    "Media type", spend_col, "Results"])
        for r in data["ads"]:
            d = data["details"].get(r.get("ad_id"), {})
            name = r.get("ad_name", "")
            w.writerow([r["_start"], r["_end"], name, r.get("ad_id", ""),
                        (d.get("created_time") or "")[:10],
                        media_type(d.get("creative"), name, classify),
                        r.get("spend", "0"), _results(r)])

    with paths["placement"].open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Reporting starts", "Reporting ends", "Platform", "Placement", spend_col])
        for r in data["placement"]:
            w.writerow([r.get("date_start"), r.get("date_stop"), r.get("publisher_platform", ""),
                        r.get("platform_position", ""), r.get("spend", "0")])

    with paths["age"].open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Reporting starts", "Reporting ends", "Age", spend_col])
        for r in data["age"]:
            w.writerow([r.get("date_start"), r.get("date_stop"), r.get("age", ""),
                        r.get("spend", "0")])
    return paths
