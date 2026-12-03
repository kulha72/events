"""
Tecumseh collector — adapts the existing scrape_events.py scraper to
return a list[Event] via the BaseCollector interface.
"""

import os
import re
import sys
import uuid
from datetime import date, datetime, timedelta
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from dateutil import parser as dateparser
from dateutil.relativedelta import relativedelta

# Allow importing the parent-directory scraper for shared helpers.
# If running daily-digest as a standalone package this path manipulation
# lets us reuse the already-tested parsing logic without duplicating it.
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, _ROOT)

from collectors.base import BaseCollector
from collectors.local import eventpage
from models.event import Event, EventCategory, EventPriority

import errors

LOCAL_TZ = ZoneInfo("America/Detroit")

DOWNTOWN_URL = "https://www.downtowntecumseh.com/events/"
HERALD_BASE = "https://www.tecumsehherald.com"
HERALD_CALENDAR_PATH = "/calendar-node-field-date/month"

_session = requests.Session()
_session.headers.update({
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
    "Accept-Encoding": "gzip, deflate, br",
    "DNT": "1",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
})

# ── Regex helpers (same as the original scraper) ─────────────────────────────

_MONTHS = (
    "January|February|March|April|May|June|"
    "July|August|September|October|November|December"
)
_DAYS_OF_WEEK = "Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday"

# These used to be spelled `(?:am|pm)` hard against the digits, so they matched
# "7pm" and nothing else. Every listing written the ordinary way — "7:00 pm",
# "7 PM", "7 p.m." — fell through as having no time at all, and the collector
# below dropped such an event onto local midnight. That is the 12 AM in the
# digest. Allow the space and the periods.
_MERIDIEM = r"[ap]\.?\s?m\.?"
_CLOCK = rf"\d{{1,2}}(?::\d{{2}})?\s*{_MERIDIEM}"
# Clock times people write as words rather than digits.
_WORD_TIMES = {"noon": "12:00 pm", "midday": "12:00 pm", "midnight": "12:00 am"}
_WORD_TIME_RE = re.compile(r"\b(noon|midday|midnight)\b", re.IGNORECASE)

_TIME_RANGE_RE = re.compile(
    # The opening time may leave its am/pm to the closing one ("10 - 4pm").
    rf"(?<![\d:])(\d{{1,2}}(?::\d{{2}})?\s*(?:{_MERIDIEM})?)\s*(?:[-–—]|to|until)\s*({_CLOCK})",
    re.IGNORECASE,
)
_SINGLE_TIME_RE = re.compile(rf"(?<![\d:])({_CLOCK})", re.IGNORECASE)
_MERIDIEM_RE = re.compile(_MERIDIEM, re.IGNORECASE)
_HOUR_RE = re.compile(r"\d{1,2}")

_YEAR_RE = re.compile(r"\b(20\d{2})\b")
_ORDINAL_RE = re.compile(r"(\d+)(?:st|nd|rd|th)\b", re.IGNORECASE)
_DAY_RANGE_RE = re.compile(
    rf"({_MONTHS})\s+(\d{{1,2}})-(\d{{1,2}}),?\s*(20\d{{2}})?", re.IGNORECASE
)
_AMP_DAYS_RE = re.compile(
    rf"({_MONTHS})\s+(\d{{1,2}})\s*&\s*(\d{{1,2}}),?\s*(20\d{{2}})?", re.IGNORECASE
)
_DATE_IN_LINE_RE = re.compile(
    rf"(?:(?:{_DAYS_OF_WEEK}),?\s+)?({_MONTHS})\s+(\d{{1,2}}),?\s*(20\d{{2}})?",
    re.IGNORECASE,
)
_HERALD_SKIP_RE = re.compile(
    r"classifieds|privacy policy|refund policy|terms of (service|use)|advertis",
    re.IGNORECASE,
)
_HERALD_DT_RE = re.compile(
    rf"(?:\w+,\s+)?(\w+ \d{{1,2}},\s+\d{{4}}),?\s+(?:from\s+)?({_CLOCK})"
    rf"\s*(?:to|[-–—])\s*({_CLOCK})",
    re.IGNORECASE,
)
# A start with no advertised finish — "August 20, 2026 at 7:00 pm".
_HERALD_DATE_TIME_RE = re.compile(
    rf"(?:\w+,\s+)?(\w+ \d{{1,2}},\s+\d{{4}}),?\s+(?:at\s+|from\s+)?({_CLOCK})",
    re.IGNORECASE,
)
_HERALD_DATE_ONLY_RE = re.compile(r"(?:\w+,\s+)?(\w+ \d{1,2},\s+\d{4})", re.IGNORECASE)


# ── Utility ───────────────────────────────────────────────────────────────────

def _fetch(url: str) -> BeautifulSoup:
    resp = _session.get(url, timeout=15)
    resp.raise_for_status()
    return BeautifulSoup(resp.text, "html.parser")


# Any of these appearing means the events page has actually drawn its content.
_DOWNTOWN_WAIT_SELECTORS = (
    "div.event",
    ".event__title",
    "[class*='event-item']",
    "script[type='application/ld+json']",
)


def _fetch_with_playwright(url: str) -> BeautifulSoup:
    """Render the page and wait for its events to appear.

    This used to return `page.content()` the moment DOMContentLoaded fired,
    which on a client-rendered page is the empty shell — indistinguishable
    from a site with no events on it.
    """
    return eventpage.render_page(url, wait_selectors=_DOWNTOWN_WAIT_SELECTORS, timeout_ms=20_000)


def _hour_of(time_str: str) -> int:
    found = _HOUR_RE.search(time_str or "")
    return int(found.group(0)) if found else 0


def _infer_meridiem(start_t: str, end_t: str) -> str:
    """Give an opening time the am/pm its closing time implies.

    "10 - 4pm" is a daytime range: an opening hour that reads later on the
    clock than the closing one means the two straddle noon, so the open is am.
    """
    end_meridiem = _MERIDIEM_RE.search(end_t)
    if not end_meridiem:
        return start_t
    meridiem = end_meridiem.group(0)
    if meridiem.lower().startswith("p") and _hour_of(start_t) > _hour_of(end_t):
        meridiem = "am"
    return f"{start_t.strip()} {meridiem}"


def _line_times(line: str):
    tm = _TIME_RANGE_RE.search(line)
    if tm:
        start_t, end_t = tm.group(1).strip(), tm.group(2).strip()
        if not _MERIDIEM_RE.search(start_t):
            start_t = _infer_meridiem(start_t, end_t)
        return start_t, end_t
    sm = _SINGLE_TIME_RE.search(line)
    if sm:
        return sm.group(1).strip(), None
    wm = _WORD_TIME_RE.search(line)
    if wm:
        return _WORD_TIMES[wm.group(1).lower()], None
    return None, None


def _parse_time_str(time_str: str, ref_date: date):
    if not time_str:
        return None
    try:
        dt = dateparser.parse(f"{ref_date.strftime('%Y-%m-%d')} {time_str}")
        return dt.replace(tzinfo=LOCAL_TZ)
    except Exception:
        return None


def _parse_downtown_when(when_text: str) -> list[dict]:
    text = _ORDINAL_RE.sub(r"\1", when_text.strip())
    year_m = _YEAR_RE.search(text)
    year = int(year_m.group(1)) if year_m else date.today().year
    results = []
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    for line in lines:
        dr = _DAY_RANGE_RE.search(line)
        if dr:
            month_str, d1, d2 = dr.group(1), int(dr.group(2)), int(dr.group(3))
            yr = int(dr.group(4)) if dr.group(4) else year
            try:
                start_d = dateparser.parse(f"{month_str} {d1}, {yr}").date()
                end_d = dateparser.parse(f"{month_str} {d2}, {yr}").date()
                start_t, end_t = _line_times(line)
                results.append({"start_date": start_d, "end_date": end_d,
                                 "start_time_str": start_t, "end_time_str": end_t})
            except Exception:
                pass
            continue

        am = _AMP_DAYS_RE.search(line)
        if am:
            month_str, d1, d2 = am.group(1), int(am.group(2)), int(am.group(3))
            yr = int(am.group(4)) if am.group(4) else year
            start_t, end_t = _line_times(line)
            for d_num in (d1, d2):
                try:
                    d = dateparser.parse(f"{month_str} {d_num}, {yr}").date()
                    results.append({"start_date": d, "end_date": None,
                                    "start_time_str": start_t, "end_time_str": end_t})
                except Exception:
                    pass
            continue

        dm = _DATE_IN_LINE_RE.search(line)
        if dm:
            month_str, day_str = dm.group(1), dm.group(2)
            yr = int(dm.group(3)) if dm.group(3) else year
            try:
                d = dateparser.parse(f"{month_str} {day_str}, {yr}").date()
            except Exception:
                continue
            start_t, end_t = _line_times(line)
            results.append({"start_date": d, "end_date": None,
                            "start_time_str": start_t, "end_time_str": end_t})
            continue

        if results and not results[-1]["start_time_str"]:
            start_t, end_t = _line_times(line)
            if start_t:
                results[-1]["start_time_str"] = start_t
                results[-1]["end_time_str"] = end_t

    return results


# ── Scraping functions ────────────────────────────────────────────────────────

def _scrape_downtown() -> list[dict]:
    events = []
    soup = _fetch_with_playwright(DOWNTOWN_URL)

    # div.event is this site's current theme, not a contract. When it stops
    # matching, fall through to the layout-independent layers before declaring
    # the page broken — a re-theme should cost fidelity, not the whole section.
    event_divs = soup.find_all("div", class_="event")
    if not event_divs:
        fallback = _scrape_downtown_fallback(soup)
        if fallback:
            return fallback
        errors.note_suspect(
            "tecumseh",
            f"downtowntecumseh.com: no div.event, and no JSON-LD, microdata or generic "
            f"event markup either — {eventpage.describe_page(soup)}",
        )

    for event_div in event_divs:
        title_tag = event_div.select_one(".event__title h3") or event_div.select_one(".event__title")
        title = title_tag.get_text(strip=True) if title_tag else ""
        if not title:
            continue

        time_div = event_div.select_one(".event__time")
        when_text = where_text = ""
        if time_div:
            for p in time_div.find_all("p"):
                strong = p.find("strong")
                if not strong:
                    continue
                label = strong.get_text(strip=True).upper()
                p_text = re.sub(r"^(?:WHEN|WHERE):\s*", "", p.get_text(strip=True), flags=re.IGNORECASE).strip()
                if "WHEN" in label and not when_text:
                    when_text = p_text
                elif "WHERE" in label and not where_text:
                    where_text = p_text

        if not when_text:
            continue

        desc_div = event_div.select_one(".event__desc")
        description = ""
        if desc_div:
            paras = [p.get_text(strip=True) for p in desc_div.find_all("p") if p.get_text(strip=True)]
            description = " ".join(paras)

        detail_url = DOWNTOWN_URL
        if desc_div:
            link = desc_div.find("a", href=True)
            if link:
                href = link["href"]
                if not href.startswith("http"):
                    href = "https://www.downtowntecumseh.com" + href
                detail_url = href

        for entry in _parse_downtown_when(when_text):
            events.append({
                "title": title,
                "location": where_text,
                "description": description,
                "url": detail_url,
                "source": "downtown_tecumseh",
                **entry,
            })
    return events


def _scrape_downtown_fallback(soup) -> list[dict]:
    """Read the downtown events page without relying on its theme's classes.

    Returns entries carrying a resolved `start_dt`, which the collector
    prefers over the `when`-text parsing the div.event path needs.
    """
    events, how = eventpage.extract_all(
        soup, LOCAL_TZ, "Downtown Tecumseh", eventpage.DEFAULT_ITEM_SELECTORS, DOWNTOWN_URL
    )
    if not events:
        return []

    errors.note_strategy(
        "tecumseh",
        f"downtowntecumseh.com: {len(events)} events from {how} — div.event no longer matches",
        degraded=True,
    )

    return [{
        "title": e["title"],
        "location": e.get("location") or "Downtown Tecumseh",
        "description": "",
        "url": e.get("url") or DOWNTOWN_URL,
        "source": "downtown_tecumseh",
        "start_dt": e["start_dt"],
        "end_dt": e.get("end_dt"),
        "all_day": e.get("all_day", False),
        "start_date": e["start_dt"].date(),
        "end_date": e["end_dt"].date() if e.get("end_dt") else None,
        "start_time_str": None,
        "end_time_str": None,
    } for e in events]


def _herald_moved_to(cal_url: str) -> str | None:
    """The host the Herald's calendar now redirects to, if it left the site.

    In November 2026 tecumsehherald.com became a redirect to mylenaweenews.com,
    a TownNews site that answers the old Drupal calendar paths with 429 on the
    very first request. Its own calendar (/local-events/) is an Evvnt widget
    with the placeholder publisher_id "12345" and no events behind it, so there
    is nothing there to read. Checked without following the redirect so that,
    should the old site come back, the scrape simply resumes.
    """
    resp = _session.get(cal_url, timeout=15, allow_redirects=False)
    if resp.status_code not in (301, 302, 303, 307, 308):
        return None
    target = urlparse(urljoin(cal_url, resp.headers.get("Location", ""))).hostname or ""
    home = urlparse(HERALD_BASE).hostname or ""
    if target.removeprefix("www.") == home.removeprefix("www."):
        return None
    return target


def _scrape_herald(months_ahead: int = 3) -> list[dict]:
    events = []
    seen_paths: set[str] = set()
    per_month: list[set[str]] = []
    today = date.today()
    months_failed = 0

    first_url = f"{HERALD_BASE}{HERALD_CALENDAR_PATH}/{today.strftime('%Y-%m')}"
    try:
        moved_to = _herald_moved_to(first_url)
    except Exception as e:
        errors.record("tecumseh", f"herald calendar {today:%Y-%m} fetch failed: {e}")
        return events
    if moved_to:
        errors.note_idle(
            "tecumseh",
            f"the Tecumseh Herald's calendar now redirects to {moved_to}, which "
            f"publishes no event listings to read",
        )
        return events

    for i in range(months_ahead + 1):
        month_date = today + relativedelta(months=i)
        cal_url = f"{HERALD_BASE}{HERALD_CALENDAR_PATH}/{month_date.strftime('%Y-%m')}"
        try:
            soup = _fetch(cal_url)
        except Exception as e:
            # Previously swallowed outright: the Herald could be down for
            # every month of the window and the digest would say nothing.
            months_failed += 1
            errors.record("tecumseh", f"herald calendar {month_date:%Y-%m} fetch failed: {e}")
            continue

        month_paths = {a["href"] for a in soup.find_all("a", href=True)
                       if a["href"].startswith("/content/")}
        per_month.append(month_paths)

        for path in sorted(month_paths - seen_paths):
            seen_paths.add(path)
            event = _parse_herald_event_page(HERALD_BASE + path)
            if event:
                events.append(event)

    if events or months_failed:
        return events

    # Every month offering the identical set of links means those links are the
    # site's own navigation — subscriptions, classifieds, the current sports
    # write-ups — and the calendar view itself is empty. That is a newspaper
    # with nothing booked, not a scraper that broke, and calling it "markup may
    # have changed" every morning is how a health block gets ignored.
    if per_month and all(paths == per_month[0] for paths in per_month):
        errors.note_idle(
            "tecumseh",
            f"the Herald's calendar has no entries — each of {len(per_month)} months "
            f"returns the same {len(seen_paths)} site links",
        )
    else:
        errors.note_suspect(
            "tecumseh",
            f"herald calendar fetched for {months_ahead + 1} months but yielded 0 events "
            f"({len(seen_paths)} /content/ links seen) — calendar markup may have changed",
        )
    return events


def _parse_herald_datetimes(full_text: str):
    """Read a Herald listing's start and end out of its page text.

    Returns `(start, end, all_day)`. Tried widest first: a full range, then a
    lone start time, then the bare date — so an event that advertises "at
    7:00 pm" is not filed as all-day just because it named no finish.
    """
    m = _HERALD_DT_RE.search(full_text)
    if m:
        date_str, start_t, end_t = m.group(1), m.group(2), m.group(3)
        try:
            return (dateparser.parse(f"{date_str} {start_t}").replace(tzinfo=LOCAL_TZ),
                    dateparser.parse(f"{date_str} {end_t}").replace(tzinfo=LOCAL_TZ),
                    False)
        except Exception:
            pass

    m = _HERALD_DATE_TIME_RE.search(full_text)
    if m:
        date_str, start_t = m.group(1), m.group(2)
        try:
            return dateparser.parse(f"{date_str} {start_t}").replace(tzinfo=LOCAL_TZ), None, False
        except Exception:
            pass

    m = _HERALD_DATE_ONLY_RE.search(full_text)
    if m:
        try:
            return dateparser.parse(m.group(1)).date(), None, True
        except Exception:
            pass

    return None, None, False


def _parse_herald_event_page(url: str) -> dict | None:
    try:
        soup = _fetch(url)
    except Exception:
        return None

    title_tag = soup.find("h1")
    title = title_tag.get_text(strip=True) if title_tag else "Herald Event"
    if _HERALD_SKIP_RE.search(title):
        return None

    full_text = soup.get_text(" ", strip=True)
    start_dt, end_dt, all_day = _parse_herald_datetimes(full_text)

    if not start_dt:
        return None

    start_date = start_dt if isinstance(start_dt, date) and not isinstance(start_dt, datetime) else start_dt.date()
    if start_date < date.today() - timedelta(days=7):
        return None

    description = ""
    for selector in (".field-items", ".node-content", "article", ".content"):
        el = soup.select_one(selector)
        if el:
            paras = [p.get_text(strip=True) for p in el.find_all("p") if p.get_text(strip=True)]
            description = " ".join(paras)
            if description:
                break

    location = ""
    loc_m = re.search(r"(?:Location|Where|Venue)[:\s]+([^\n.]{3,80})", full_text, re.IGNORECASE)
    if loc_m:
        location = loc_m.group(1).strip()

    return {
        "title": title,
        "start_dt": start_dt,
        "end_dt": end_dt,
        "all_day": all_day,
        "location": location,
        "description": description,
        "url": url,
        "source": "tecumseh_herald",
    }


# ── Converter ─────────────────────────────────────────────────────────────────

def _to_utc(dt) -> datetime:
    """Convert a tz-aware local datetime or date to a UTC datetime."""
    from datetime import timezone
    if isinstance(dt, datetime):
        return dt.astimezone(timezone.utc)
    # All-day: use midnight local time
    midnight = datetime(dt.year, dt.month, dt.day, tzinfo=LOCAL_TZ)
    return midnight.astimezone(timezone.utc)


# ── Collector ─────────────────────────────────────────────────────────────────

class TecumsehCollector(BaseCollector):

    def __init__(self, config: dict):
        self.config = config

    @property
    def source_name(self) -> str:
        return "tecumseh"

    def collect(self, today: date, lookahead_days: int = 7) -> list[Event]:
        import cache

        cached = cache.get("tecumseh", ttl_seconds=3600 * 12)
        if cached:
            return [Event(**e) for e in cached]

        cutoff = today + timedelta(days=lookahead_days)
        events: list[Event] = []

        # The two halves are independent sites. Letting a Playwright failure on
        # the downtown page propagate would take the Herald listings down with
        # it and report the whole source as dead.
        try:
            downtown_raw = _scrape_downtown()
        except Exception as e:
            errors.record("tecumseh", f"downtown scrape failed: {e}")
            downtown_raw = []

        for raw in downtown_raw:
            sd = raw["start_date"]
            if sd < today - timedelta(days=1) or sd > cutoff:
                continue
            end = None
            if raw.get("start_dt"):
                # The structured fallback already resolved an exact time.
                start = raw["start_dt"]
                end = raw.get("end_dt")
                all_day = raw.get("all_day", False)
            elif raw["start_time_str"]:
                start = _parse_time_str(raw["start_time_str"], sd)
                end = _parse_time_str(raw["end_time_str"], sd) if raw["end_time_str"] else None
                # A time we matched but could not parse is a reason to show the
                # event without one, not to drop the event.
                all_day = start is None
                if start is None:
                    start = datetime(sd.year, sd.month, sd.day, tzinfo=LOCAL_TZ)
            else:
                start = datetime(sd.year, sd.month, sd.day, tzinfo=LOCAL_TZ)
                all_day = True
                if raw.get("end_date"):
                    ed = raw["end_date"]
                    end = datetime(ed.year, ed.month, ed.day, 23, 59, tzinfo=LOCAL_TZ)

            events.append(Event(
                id=f"tecumseh:downtown:{uuid.uuid5(uuid.NAMESPACE_URL, raw['url'] + str(sd))}",
                title=raw["title"],
                category=EventCategory.LOCAL,
                start=_to_utc(start),
                end=_to_utc(end) if end else None,
                all_day=all_day,
                location=raw.get("location") or "Downtown Tecumseh",
                source="downtown_tecumseh",
                url=raw.get("url"),
                tags=["local", "tecumseh"],
            ))

        try:
            herald_raw = _scrape_herald(months_ahead=3)
        except Exception as e:
            errors.record("tecumseh", f"herald scrape failed: {e}")
            herald_raw = []

        for raw in herald_raw:
            dt = raw["start_dt"]
            sd = dt if isinstance(dt, date) and not isinstance(dt, datetime) else dt.date()
            if sd < today - timedelta(days=1) or sd > cutoff:
                continue
            start_utc = _to_utc(dt)
            end_utc = _to_utc(raw["end_dt"]) if raw.get("end_dt") else None

            events.append(Event(
                id=f"tecumseh:herald:{uuid.uuid5(uuid.NAMESPACE_URL, raw['url'])}",
                title=raw["title"],
                category=EventCategory.LOCAL,
                start=start_utc,
                end=end_utc,
                all_day=raw.get("all_day", False),
                location=raw.get("location") or "Tecumseh, MI",
                source="tecumseh_herald",
                url=raw.get("url"),
                tags=["local", "tecumseh"],
            ))

        return events
