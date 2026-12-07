"""Token mode: fake Meta API in, export-shaped CSVs out, audit runs on them."""
import io
import json
import sys
import urllib.error
import urllib.parse
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import meta_api_pull as api  # noqa: E402
import meta_scale_audit as audit  # noqa: E402

TOKEN = "SECRET-TOKEN-123"
SPANS = api.month_window(3, today=date(2026, 11, 18))


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def fake_meta(calls):
    """Answers the calls pull() makes; records each parsed request."""
    months = [(s.isoformat(), e.isoformat()) for s, e in SPANS]

    def opener(url, timeout=None):
        u = urllib.parse.urlparse(url)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        calls.append((u.path, q))
        path = u.path
        if path.endswith("/act_42"):
            body = {"name": "Test app", "currency": "EUR"}
        elif path.endswith("/act_42/insights") and q.get("level") == "ad":
            since = json.loads(q["time_range"])["since"]
            i = [m[0] for m in months].index(since)
            body = {"data": [
                {"ad_id": "1", "ad_name": "Old_Static_A", "spend": "500",
                 "date_start": months[i][0], "date_stop": months[i][1],
                 "results": [{"indicator": "x", "values": [{"value": "10"}]}]},
                {"ad_id": f"n{i}", "ad_name": f"New_{i}_creator_ugc", "spend": "100",
                 "date_start": months[i][0], "date_stop": months[i][1]},
            ]}
        elif path.endswith("/act_42/insights") and q.get("breakdowns") == "age":
            body = {"data": [{"date_start": s, "date_stop": e, "age": a, "spend": "300"}
                             for s, e in months for a in ("18-24", "25-34")]}
        elif path.endswith("/act_42/insights"):
            body = {"data": [{"date_start": s, "date_stop": e, "publisher_platform": "instagram",
                              "platform_position": p, "spend": "300"}
                             for s, e in months for p in ("instagram_reels", "feed")]}
        elif q.get("ids"):
            body = {i: {"id": i, "created_time": "2026-01-05T10:00:00+0000",
                        "creative": {"object_type": "PHOTO", "image_hash": "h"}} if i == "1"
                    else {"id": i, "created_time": f"{months[int(i[1:])][0]}T09:00:00+0000",
                          "creative": {"object_type": "VIDEO", "video_id": "v"}}
                    for i in q["ids"].split(",")}
        else:
            raise AssertionError(f"unexpected call {path} {q}")
        return Resp(json.dumps(body).encode())

    return opener


def test_month_window_complete_months():
    assert SPANS == [(date(2026, 8, 1), date(2026, 8, 31)), (date(2026, 9, 1), date(2026, 9, 30)),
                     (date(2026, 10, 1), date(2026, 10, 31))]
    cur = api.month_window(1, today=date(2026, 11, 18), include_current=True)
    assert cur[-1] == (date(2026, 11, 1), date(2026, 11, 17))


def test_credentials_from_env_file(tmp_path, monkeypatch):
    monkeypatch.delenv("FB_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("FACEBOOK_AD_ACCOUNT_ID", raising=False)
    env = tmp_path / ".env"
    env.write_text('FB_ACCESS_TOKEN="abc"\nFACEBOOK_AD_ACCOUNT_ID=12345\n')
    assert api.credentials(env) == ("abc", "act_12345")


def test_missing_token_is_a_clear_error(tmp_path, monkeypatch):
    monkeypatch.delenv("FB_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("META_ACCESS_TOKEN", raising=False)
    with pytest.raises(api.ApiError, match="FB_ACCESS_TOKEN"):
        api.credentials(tmp_path / "none.env")


def test_pull_writes_export_shaped_csvs_and_audit_runs(tmp_path):
    calls = []
    data = api.pull(TOKEN, "act_42", SPANS, opener=fake_meta(calls), log=lambda *_: None)
    paths = api.write_csvs(data, tmp_path, classify=audit.classify_format)
    ads_csv = paths["ads"].read_text()
    assert "Amount spent (EUR)" in ads_csv and "Ad created" in ads_csv
    assert TOKEN not in ads_csv + paths["placement"].read_text() + paths["age"].read_text()
    # one ad-level call per month, monthly breakdown calls for placement and age
    ad_calls = [q for p, q in calls if q.get("level") == "ad"]
    assert len(ad_calls) == 3
    assert {q.get("breakdowns") for p, q in calls if q.get("level") == "account"} == {
        "publisher_platform,platform_position", "age"}

    res = audit.run_audit([paths["ads"]], [paths["placement"]], [paths["age"]])
    charts = {c["id"]: c for c in res["charts"]}
    assert set(charts) >= {"freshness", "format", "placement", "age"}
    assert res["launch_source"] == "ad start/created date"
    # creator/ugc names stay UGC even though the creative is a video
    assert "UGC" in charts["format"]["series"]


def test_bad_token_message_does_not_leak_token():
    def opener(url, timeout=None):
        body = json.dumps({"error": {"code": 190, "message": "Invalid OAuth access token."}})
        raise urllib.error.HTTPError(url, 400, "Bad Request", {}, io.BytesIO(body.encode()))

    with pytest.raises(api.ApiError) as exc:
        api.get_json(f"{api.BASE}/act_1", {"access_token": TOKEN}, opener=opener)
    assert "expired" in str(exc.value) and TOKEN not in str(exc.value)


def test_media_type():
    assert api.media_type({"video_id": "1"}, "x") == "Video"
    assert api.media_type({"object_type": "PHOTO"}, "x") == "Static"
    assert api.media_type({"object_type": "VIDEO"}, "Jane_UGC_hook", audit.classify_format) == "UGC"
    assert api.media_type({}, "x") == ""
