#!/usr/bin/env python3
"""
Diagnostic: why do the soccer scoreboard, Walleye and Lenawee News feeds fail
from a GitHub Actions runner?

  * ESPN soccer scoreboards answer 400 to ?dates=YYYYMMDD-YYYYMMDD (every day
    since at least 2026-09-16) while other ESPN endpoints work.
  * toledowalleye.com answers 405 to the runner but 200 to other networks.
  * mylenaweenews.com (where tecumsehherald.com now redirects) answers 429 to
    the first calendar request of the run.

Prints a status line per request. Sends nothing, deploys nothing.

Run: python scripts/feed_probe.py
"""

import sys
import time
from datetime import date, timedelta

import requests

DELAY = 3
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BROWSER = {
    "User-Agent": BROWSER_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def probe(label: str, url: str, headers: dict | None = None) -> None:
    time.sleep(DELAY)
    try:
        r = requests.get(url, headers=headers or {}, timeout=20, allow_redirects=True)
        extra = ""
        if r.status_code >= 400:
            extra = "  body: " + r.text[:200].replace("\n", " ").strip()
        elif "json" in r.headers.get("content-type", ""):
            try:
                extra = f"  events={len(r.json().get('events', []))}"
            except Exception:
                pass
        hops = " -> ".join(str(h.status_code) for h in r.history)
        print(f"  {label:<44} {r.status_code} {len(r.content)}B "
              f"{'[' + hops + '] ' if hops else ''}server={r.headers.get('server')}"
              f" retry-after={r.headers.get('retry-after')}{extra}", flush=True)
    except Exception as exc:
        print(f"  {label:<44} ERROR {exc}", flush=True)


def main() -> int:
    today = date.today()
    d = lambda n: (today + timedelta(days=n)).strftime("%Y%m%d")
    sb = "https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/scoreboard"

    print("=== ESPN soccer scoreboard (eng.1)")
    probe("no dates", sb)
    probe("single day (today)", f"{sb}?dates={d(0)}")
    probe("range 2 days", f"{sb}?dates={d(0)}-{d(1)}")
    probe("range 7 days", f"{sb}?dates={d(-1)}-{d(5)}")
    probe("range 8 days", f"{sb}?dates={d(-1)}-{d(6)}")
    probe("range 9 days (what the collector sends)", f"{sb}?dates={d(-1)}-{d(7)}")
    probe("range 9 days + limit=100", f"{sb}?dates={d(-1)}-{d(7)}&limit=100")
    probe("month YYYYMM", f"{sb}?dates={d(0)[:6]}")
    probe("nba range 9 days (comparison)",
          f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={d(-1)}-{d(7)}")
    probe("arsenal team schedule",
          "https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/teams/359/schedule")
    probe("arsenal team schedule fixture=true",
          "https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/teams/359/schedule?fixture=true")

    print("\n=== Toledo Walleye")
    for label, h in (("default UA", None), ("browser headers", BROWSER)):
        probe(f"ics, {label}", "https://www.toledowalleye.com/schedule-all.ics", h)
        probe(f"home, {label}", "https://www.toledowalleye.com/", h)

    print("\n=== Lenawee News (ex-Tecumseh Herald)")
    month = today.strftime("%Y-%m")
    for label, h in (("default UA", None), ("browser headers", BROWSER)):
        probe(f"month via old host, {label}",
              f"https://www.tecumsehherald.com/calendar-node-field-date/month/{month}", h)
        probe(f"month direct, {label}",
              f"https://www.mylenaweenews.com/calendar-node-field-date/month/{month}/", h)
        probe(f"home, {label}", "https://www.mylenaweenews.com/", h)

    return 0


if __name__ == "__main__":
    sys.exit(main())
