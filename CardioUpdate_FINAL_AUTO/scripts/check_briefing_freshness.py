#!/usr/bin/env python3
"""Check that today's briefing is present in both GitHub and the published site."""
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = os.environ["GITHUB_REPOSITORY"]
TOKEN = os.environ["GH_TOKEN"]
TODAY = datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date().isoformat()
LOCAL = Path("CardioUpdate_FINAL_AUTO/data/briefings.json")


def latest_date(payload):
    if not isinstance(payload, list):
        return ""
    return max((x.get("date", "") for x in payload if isinstance(x, dict)), default="")


def fetch_json(url, authenticated=False):
    headers = {"Accept": "application/vnd.github+json" if authenticated else "application/json",
               "User-Agent": "CardioUpdate-watchdog"}
    if authenticated:
        headers["Authorization"] = f"Bearer {TOKEN}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=25) as response:
        return json.load(response)


def main():
    try:
        local_date = latest_date(json.loads(LOCAL.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        print(f"Local briefing unreadable: {exc}")
        local_date = ""

    site_url = f"https://{REPO.split('/')[0]}.github.io/{REPO.split('/')[1]}/data/briefings.json"
    try:
        pages = fetch_json(f"https://api.github.com/repos/{REPO}/pages", authenticated=True)
        site_url = pages["html_url"].rstrip("/") + "/data/briefings.json"
        published_date = latest_date(fetch_json(site_url + "?watchdog=" + TODAY))
    except (KeyError, ValueError, urllib.error.URLError, TimeoutError, OSError) as exc:
        print(f"Cannot verify published briefing: {exc}")
        published_date = ""

    # Report gaps even when today's briefing is available.
    today_date = datetime.now(ZoneInfo("America/Argentina/Buenos_Aires")).date()
    saturday = today_date - timedelta(days=(today_date.weekday() - 5) % 7)
    try:
        entries = json.loads(LOCAL.read_text(encoding="utf-8"))
        available = {x.get("date") for x in entries if isinstance(x, dict)}
    except (OSError, ValueError):
        available = set()
    missing = []
    day = saturday
    while day < today_date:
        if day.isoformat() not in available:
            missing.append(day.isoformat())
        day += timedelta(days=1)

    # Saturday's weekly edition covers the preceding Saturday-Friday.
    expected_friday = today_date - timedelta(days=(today_date.weekday() - 4) % 7)
    # Do not require the new edition before Saturday.
    if today_date.weekday() == 4:
        expected_friday -= timedelta(days=7)
    try:
        main_meta = json.loads(Path("CardioUpdate_FINAL_AUTO/data/meta.json").read_text(encoding="utf-8"))
        main_week = main_meta.get("edition_end", "")
    except (OSError, ValueError):
        main_week = ""
    try:
        published_meta = fetch_json(site_url.replace("/data/briefings.json", "/data/meta.json") + "?watchdog=" + TODAY)
        published_week = published_meta.get("edition_end", "")
    except (ValueError, urllib.error.URLError, TimeoutError, OSError, KeyError):
        published_week = ""
    weekly_stale = main_week < expected_friday.isoformat() or published_week < expected_friday.isoformat()
    print(f"Expected weekly edition end: {expected_friday}; main: {main_week}; published: {published_week}")
    stale = local_date < TODAY or published_date < TODAY or weekly_stale
    print(f"Today (Buenos Aires): {TODAY}; main: {local_date or 'missing'}; published: {published_date or 'missing'}")
    print(f"Missing dates in current cycle: {', '.join(missing) or 'none'}")
    print("Recovery required." if stale else "Briefing up to date; no recovery required.")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        out.write(f"recover={'true' if stale else 'false'}\n")
        component = "all" if local_date < TODAY and main_week < expected_friday.isoformat() else "briefing" if local_date < TODAY else "studies" if main_week < expected_friday.isoformat() else "deploy"
        out.write(f"component={component}\n")
        out.write(f"missing_dates={','.join(missing)}\n")


if __name__ == "__main__":
    main()
