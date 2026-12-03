#!/usr/bin/env python3
"""
Tests for the four local sources after each of them broke in a different way.

What actually happened, and what these pin down:

  tecumseh  Cloudflare answered Playwright's default headless User-Agent with
            an interstitial, so the scraper parsed 392 characters of "Just a
            moment..." — a challenge page has to be recognised and waited out.
  tca       The wrapper page's `load` event does not fire within 15s once
            reCAPTCHA is on it, so the collector gave up before the iframe it
            was waiting for existed. The widget's list endpoint answers a
            plain request, and its session key is resolvable.
  annarbor  The calendar is not in the page at all; it arrives as JSON from a
            Simpleview API, timestamped as the end of the local day.
  adrian    The calendar moved into a third-party Yodel iframe, so the events
            were never in the document the scraper was reading.

Run: python test_local_sources.py
"""

import sys
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

import errors

from collectors.local import adrian, annarbor, eventpage, tca, tecumseh

TZ = ZoneInfo("America/Detroit")

_failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  PASS {label}")
    else:
        print(f"  FAIL {label}{': ' + detail if detail else ''}")
        _failures.append(label)


# ── Bot challenges ───────────────────────────────────────────────────────────

def test_challenge_pages_are_recognised():
    print("\n[test_challenge_pages_are_recognised]")
    check("Cloudflare's interstitial", eventpage._is_challenge_title("Just a moment..."))
    check("the other wording", eventpage._is_challenge_title("Attention Required! | Cloudflare"))
    check("case does not matter", eventpage._is_challenge_title("CHECKING YOUR BROWSER"))
    check(
        "a real page is not mistaken for one",
        not eventpage._is_challenge_title("Events | Downtown Tecumseh in Michigan"),
    )
    check("an empty title is not a challenge", not eventpage._is_challenge_title(""))


def test_renders_present_a_real_browser():
    print("\n[test_renders_present_a_real_browser]")
    # The bug was the default "HeadlessChrome" UA, which Cloudflare 403s.
    check("no HeadlessChrome in the User-Agent", "Headless" not in eventpage.BROWSER_UA)
    check("claims a desktop Chrome", "Chrome/" in eventpage.BROWSER_UA)


# ── Ann Arbor: the Simpleview events API ─────────────────────────────────────

API_PAYLOAD = {
    "docs": {
        "count": 252,
        "docs": [
            {
                "_id": "6a8d6458349da43599a98a12",
                "location": "Bløm Meadworks",
                "date": "2026-08-26T03:59:59.000Z",
                "startDate": "2023-12-12T05:00:00.000Z",
                "recurrence": "Recurring weekly on Tuesday",
                "recid": "13751",
                "title": "Babies & Brews",
                "url": "/event/babies-%26-brews/13751/",
                "city": "Ann Arbor",
                "listing": {"title": "Bløm Meadworks", "city": "Ann Arbor"},
            },
            {
                "_id": "6a849a77349da435996bf005",
                "location": "Chelsea Community Fairgrounds",
                "date": "2026-08-27T03:59:59.000Z",
                "startDate": "2026-08-25T04:00:00.000Z",
                "endDate": "2026-08-30T03:59:59.000Z",
                "recid": "25168",
                "title": "Chelsea Community Fair",
                "url": "/event/chelsea-community-fair/25168/",
                "city": "Chelsea",
            },
        ],
    }
}


def test_api_envelope_unwraps():
    print("\n[test_api_envelope_unwraps]")
    check("the nested docs envelope", len(annarbor._docs_of(API_PAYLOAD)) == 2)
    check("a flat docs list", len(annarbor._docs_of({"docs": [{"title": "x"}]})) == 1)
    check("nothing at all", annarbor._docs_of(None) == [])
    check("an error body", annarbor._docs_of({"error": "Invalid credentials"}) == [])


def test_end_of_local_day_timestamps_land_on_the_right_day():
    print("\n[test_end_of_local_day_timestamps_land_on_the_right_day]")
    # 2026-08-26T03:59:59Z is 11:59:59pm on the 25th in Detroit. Reading it as
    # a UTC date would file the event a day late, every time.
    check(
        "the 26th at 03:59:59 UTC is the 25th here",
        annarbor._local_day("2026-08-26T03:59:59.000Z") == date(2026, 8, 25),
    )
    check(
        "and the next one is the 26th",
        annarbor._local_day("2026-08-27T03:59:59.000Z") == date(2026, 8, 26),
    )
    check("junk is not a date", annarbor._local_day("not a date") is None)
    check("nor is nothing", annarbor._local_day(None) is None)


def test_api_docs_become_events():
    print("\n[test_api_docs_become_events]")
    events = annarbor._events_from_docs(annarbor._docs_of(API_PAYLOAD))
    check("both docs became events", len(events) == 2, str(events))
    if len(events) != 2:
        return

    first = events[0]
    check("title kept", first["title"] == "Babies & Brews")
    check(
        "filed on the local day, as all-day",
        first["start_dt"].date() == date(2026, 8, 25) and first["start_dt"].hour == 0,
        str(first["start_dt"]),
    )
    check(
        "relative url made absolute",
        first["url"] == "https://www.annarbor.org/event/babies-%26-brews/13751/",
        first["url"],
    )
    check(
        "town appended to a venue that does not name it",
        first["location"] == "Bløm Meadworks, Ann Arbor",
        first["location"],
    )
    check(
        "but not to a venue that already does",
        events[1]["location"] == "Chelsea Community Fairgrounds",
        events[1]["location"],
    )


def test_the_same_occurrence_is_not_listed_twice():
    print("\n[test_the_same_occurrence_is_not_listed_twice]")
    # The page's own first-screen call and the widened one overlap; merging
    # them must not double every event the reader sees.
    docs = annarbor._docs_of(API_PAYLOAD)
    events = annarbor._events_from_docs(docs + docs)
    check("duplicates collapsed", len(events) == 2, str(len(events)))


def test_a_doc_with_no_usable_date_is_dropped():
    print("\n[test_a_doc_with_no_usable_date_is_dropped]")
    events = annarbor._events_from_docs([
        {"title": "No date here", "url": "/event/x/1/"},
        {"date": "2026-08-26T03:59:59.000Z", "url": "/event/y/2/"},
    ])
    check("neither survives", events == [], str(events))


def test_the_ann_arbor_scrape_runs_end_to_end():
    print("\n[test_the_ann_arbor_scrape_runs_end_to_end]")
    # The parsing tests above all call helpers directly, so they stayed green
    # through a rewrite that left _scrape_events referring to a name that no
    # longer existed — a NameError the digest only found in production. Drive
    # the whole function with the browser stubbed out.
    calls = {}

    captured = [{"url": "https://www.annarbor.org/includes/rest_v2/"
                        "plugins_events_events_by_date/find/?json=%7B%7D&token=abc",
                 "json": API_PAYLOAD}]

    def fake_render(url, capture_pattern, wait_selectors=(), evaluate=None,
                    evaluate_args=None, init_script=None, **kwargs):
        calls["url"] = url
        calls["wait_selectors"] = wait_selectors
        calls["evaluate_args"] = (
            evaluate_args(captured) if callable(evaluate_args) else evaluate_args
        )
        return (
            soup_of("<html><body></body></html>"),
            captured,
            {"data": {"docs": {"docs": [{
                "title": "A later screen event",
                "date": "2026-08-28T03:59:59.000Z",
                "url": "/event/later/99/",
            }]}}},
        )

    original = annarbor.eventpage.render_page_capturing
    original_fetch = annarbor._fetch_detail
    annarbor.eventpage.render_page_capturing = fake_render
    annarbor._fetch_detail = lambda session, url: ""  # no network in tests
    try:
        errors.clear()
        events = annarbor._scrape_events(date(2026, 8, 25), 7)
        health = errors.summary()
    finally:
        annarbor.eventpage.render_page_capturing = original
        annarbor._fetch_detail = original_fetch
        errors.clear()

    check("the calendar page was rendered", calls.get("url") == annarbor.BASE_URL)
    check(
        "paging was handed the signed url the page used",
        calls.get("evaluate_args") and "token=abc" in calls["evaluate_args"][0],
        str(calls.get("evaluate_args"))[:120],
    )
    check(
        "and told where the window ends",
        calls.get("evaluate_args") and calls["evaluate_args"][1].startswith("2026-09-01"),
        str(calls.get("evaluate_args"))[:120],
    )
    check(
        "first screen and later screens are merged",
        len(events) == 3,
        str([e["title"] for e in events]),
    )
    check("no failure reported", health["failures"] == [], str(health["failures"]))
    check("not reported as degraded", health["degraded"] == [], str(health["degraded"]))


def test_a_refused_page_two_still_delivers_the_first_screen():
    print("\n[test_a_refused_page_two_still_delivers_the_first_screen]")

    def fake_render(url, capture_pattern, **kwargs):
        return (soup_of("<html><body></body></html>"),
                [{"url": "https://www.annarbor.org/x?token=abc", "json": API_PAYLOAD}],
                {"error": "status 403 on page 1"})

    original = annarbor.eventpage.render_page_capturing
    original_fetch = annarbor._fetch_detail
    annarbor.eventpage.render_page_capturing = fake_render
    annarbor._fetch_detail = lambda session, url: ""  # no network in tests
    try:
        errors.clear()
        events = annarbor._scrape_events(date(2026, 8, 25), 7)
        health = errors.summary()
    finally:
        annarbor.eventpage.render_page_capturing = original
        annarbor._fetch_detail = original_fetch
        errors.clear()

    check("the first screen still arrives", len(events) == 2, str(len(events)))
    check("not a failure", health["failures"] == [])
    check("flagged as degraded", len(health["degraded"]) == 1, str(health["degraded"]))
    check(
        "and the note says what stopped it",
        health["degraded"] and "403" in health["degraded"][0]["reason"],
        str(health["degraded"]),
    )


def soup_of(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "html.parser")


# ── Adrian: the Yodel embed ──────────────────────────────────────────────────

LENAWEE_PAGE = """
<html><head><title>Events Archive - Lenawee</title></head><body>
  <a href="https://events.yodel.today/y/widget/699331672d0ab3b826bf79e5/submit_event">
    Submit an event</a>
  <div id="yodel2-embed" data-src="https://events.yodel.today/y/widget/699331672d0ab3b826bf79e5"></div>
</body></html>
"""


def test_the_widget_id_is_read_off_the_bureau_page():
    print("\n[test_the_widget_id_is_read_off_the_bureau_page]")
    found = adrian._WIDGET_ID_RE.search(LENAWEE_PAGE)
    check("an embed is found", found is not None)
    check(
        "and it is the widget's id",
        found and found.group(1) == "699331672d0ab3b826bf79e5",
        found.group(1) if found else "",
    )
    check(
        "a page with no embed reports none",
        adrian._WIDGET_ID_RE.search("<html><body>no calendar here</body></html>") is None,
    )


YODEL_WIDGET = """
<html><head><title>Yodel - Lenawee, MI Event Calendar</title>
<script type="application/ld+json">
{"@context":"https://schema.org","@type":"ItemList","itemListElement":[
 {"@type":"ListItem","position":1,"item":{
   "@type":"Event","name":"Michigan Watercolor Society Annual Exhibit",
   "startDate":"2026-08-26T10:00:00-04:00","endDate":"2026-08-30T17:00:00-04:00",
   "url":"https://events.yodel.today/y/event/Adrian-Center-for-the-Arts/x/6a5211a9",
   "location":{"@type":"Place","name":"Adrian Center for the Arts",
               "address":{"@type":"PostalAddress","addressLocality":"Adrian","addressRegion":"MI"}}}}
]}
</script></head><body><div id="eventContainer"></div></body></html>
"""


def test_the_widget_is_read_through_its_json_ld():
    print("\n[test_the_widget_is_read_through_its_json_ld]")
    events, how = eventpage.extract_all(
        BeautifulSoup(YODEL_WIDGET, "html.parser"),
        TZ, adrian.DEFAULT_LOCATION, eventpage.DEFAULT_ITEM_SELECTORS,
        "https://events.yodel.today/y/widget/699331672d0ab3b826bf79e5",
    )
    check("one event", len(events) == 1, str(events))
    check("through the durable layer", how == "JSON-LD", how)
    if not events:
        return
    check("title kept", events[0]["title"] == "Michigan Watercolor Society Annual Exhibit")
    check("start time kept", events[0]["start_dt"].hour == 10, str(events[0]["start_dt"]))
    check(
        "venue and town",
        events[0]["location"] == "Adrian Center for the Arts, Adrian, MI",
        events[0]["location"],
    )


CHALLENGE_PAGE = """
<html><head><title>Just a moment...</title></head>
<body><div>Verifying you are human. This may take a few seconds.</div></body></html>
"""


def _run_adrian_against(rendered_html: str, library=None, city=None):
    """Run the Adrian scrape with Yodel rendering `rendered_html`.

    `library` and `city` are what the two backup calendars return: a list of
    raw events, or an exception to raise. Both default to failing, so these
    tests see the Yodel verdict on its own.
    """
    errors.clear()
    originals = (adrian._discover_widget_id, adrian.eventpage.render_page,
                 adrian._library_events, adrian._city_events)

    def answer(value):
        def fetch(*_a, **_k):
            if isinstance(value, Exception):
                raise value
            return value
        return fetch

    adrian._discover_widget_id = lambda: (adrian.KNOWN_WIDGET_ID, "")
    adrian.eventpage.render_page = lambda *a, **k: BeautifulSoup(rendered_html, "html.parser")
    adrian._library_events = answer(library if library is not None else OSError("offline"))
    adrian._city_events = answer(city if city is not None else OSError("offline"))
    try:
        return adrian._scrape_events(date(2026, 11, 14), 7), errors.summary()
    finally:
        (adrian._discover_widget_id, adrian.eventpage.render_page,
         adrian._library_events, adrian._city_events) = originals


def test_the_cloudflare_wall_is_named_when_the_backups_cover_it():
    print("\n[test_the_cloudflare_wall_is_named_when_the_backups_cover_it]")
    # Used to be reported as `blocked` with an empty section. With the library
    # and city calendars filling in, the wall is a degraded path, not an empty
    # source, so it moves to the degraded list (with the wall still named).
    events, health = _run_adrian_against(CHALLENGE_PAGE, library=[], city=[])
    check("no events", events == [])
    check("not reported as blocked", health["blocked"] == [], str(health["blocked"]))
    check("degraded, naming Cloudflare",
          health["degraded"] and "blocked: " in health["degraded"][0]["reason"]
          and "Cloudflare" in health["degraded"][0]["reason"], str(health["degraded"]))
    check("not reported as suspect", health["suspect"] == [], str(health["suspect"]))


def test_a_widget_with_nothing_on_it_is_still_called_out():
    print("\n[test_a_widget_with_nothing_on_it_is_still_called_out]")
    events, health = _run_adrian_against(
        "<html><head><title>Yodel - Lenawee, MI Event Calendar</title></head><body></body></html>",
        library=[], city=[],
    )
    check("no events", events == [])
    check("degraded as suspect, not blocked",
          health["degraded"] and "suspect: " in health["degraded"][0]["reason"],
          str(health["degraded"]))
    check("not reported as blocked", health["blocked"] == [], str(health["blocked"]))


def test_every_calendar_failing_is_one_failure_that_keeps_the_yodel_diagnosis():
    print("\n[test_every_calendar_failing_is_one_failure_that_keeps_the_yodel_diagnosis]")
    events, health = _run_adrian_against(CHALLENGE_PAGE)
    check("no events", events == [])
    check("one failure line", len(health["failures"]) == 1 and health["failures"][0]["count"] == 1,
          str(health["failures"]))
    first = health["failures"][0]["first"] if health["failures"] else ""
    check("names both backups", "library feed" in first and "city calendar" in first, first)
    check("and still says what is in Yodel's way", "Cloudflare" in first, first)

LIBRARY_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss xmlns:ev="http://purl.org/rss/1.0/modules/event/" version="2.0">
<channel>
  <title>Upcoming Events RSS Feed</title>
  <item>
    <title>Main Weavers Group</title>
    <pubDate>Sat, 14 Nov 2026 10:00:00 -0500</pubDate>
    <ev:endDate>Sat, 14 Nov 2026 14:00:00 -0500</ev:endDate>
    <link>https://lenawee.lib.mi.us/main-weavers-group-52</link>
    <ev:location>Lenawee District Library - Main Branch</ev:location>
  </item>
  <item>
    <title>Clayton Game Night</title>
    <pubDate>Mon, 16 Nov 2026 17:00:00 -0500</pubDate>
    <ev:endDate>Mon, 16 Nov 2026 19:00:00 -0500</ev:endDate>
    <link>https://lenawee.lib.mi.us/clayton-game-night</link>
  </item>
  <item>
    <title>Board Meeting</title>
    <pubDate>Tue, 17 Nov 2026 16:00:00 -0500</pubDate>
    <link>https://lenawee.lib.mi.us/board-meeting</link>
  </item>
  <item>
    <title>Undated</title>
    <link>https://lenawee.lib.mi.us/undated</link>
  </item>
</channel></rss>
"""


def test_the_library_feed_keeps_its_times():
    print("\n[test_the_library_feed_keeps_its_times]")
    events = adrian._parse_library_feed(LIBRARY_RSS)
    check("two events, board meeting and undated dropped",
          [e["title"] for e in events] == ["Main Weavers Group", "Clayton Game Night"],
          str([e["title"] for e in events]))
    if len(events) != 2:
        return
    weavers = events[0]
    check("start at 10 AM local",
          weavers["start_dt"] == datetime(2026, 11, 14, 10, 0, tzinfo=TZ), str(weavers["start_dt"]))
    check("end at 2 PM local",
          weavers["end_dt"] == datetime(2026, 11, 14, 14, 0, tzinfo=TZ), str(weavers["end_dt"]))
    check("timed, not all-day", weavers["all_day"] is False)
    check("branch as location", weavers["location"] == "Lenawee District Library - Main Branch")
    check("links to the event", weavers["url"] == "https://lenawee.lib.mi.us/main-weavers-group-52")
    check("a branchless item still has a location",
          events[1]["location"] == "Lenawee District Library", events[1]["location"])


CITY_DOCS = [
    {"title": "Adrian City Commission Meeting", "start": "2026-11-17T18:00:00",
     "end": "2026-11-17T20:00:00", "url": "", "location": "159 E Maumee St."},
    {"title": "Adrian First Friday", "start": "2026-02-06T17:00:00",
     "end": "2026-02-06T20:00:00", "url": "", "location": "Downtown Adrian",
     "rrule": "DTSTART:20260206T170000\nRDATE:20260206T170000\n"
              "RRULE:FREQ=MONTHLY;INTERVAL=1;BYSETPOS=1;BYDAY=FR"},
    {"title": "Downtown Holiday Market", "start": "2026-11-21T09:00:00",
     "end": "2026-11-21T14:00:00", "url": "https://example.org/market", "location": ""},
    {"title": "Small Business Saturday", "start": "2026-11-28T00:00:00",
     "url": "", "location": "", "allDay": True},
    {"title": "Long gone", "start": "2021-06-01T10:00:00", "url": "", "location": ""},
]


def test_the_city_calendar_skips_meetings_and_expands_repeats():
    print("\n[test_the_city_calendar_skips_meetings_and_expands_repeats]")
    events = adrian._parse_city_calendar(CITY_DOCS, date(2026, 11, 14), 21)
    titles = [(e["title"], e["start_dt"].date()) for e in events]
    check("meetings left out", all("Meeting" not in t for t, _ in titles), str(titles))
    check("a one-off public event kept",
          ("Downtown Holiday Market", date(2026, 11, 21)) in titles, str(titles))
    check("a monthly repeat lands on its first Friday",
          ("Adrian First Friday", date(2026, 12, 4)) in titles, str(titles))
    check("and only inside the window",
          sum(t == "Adrian First Friday" for t, _ in titles) == 1, str(titles))
    check("old entries ignored", all(t != "Long gone" for t, _ in titles))
    ff = next((e for e in events if e["title"] == "Adrian First Friday"), None)
    check("repeat keeps its time and length",
          ff and ff["start_dt"] == datetime(2026, 12, 4, 17, 0, tzinfo=TZ)
          and ff["end_dt"] == datetime(2026, 12, 4, 20, 0, tzinfo=TZ), str(ff))
    market = next((e for e in events if e["title"] == "Downtown Holiday Market"), None)
    check("an event's own link is kept", market and market["url"] == "https://example.org/market")
    check("no location falls back to the town", market and market["location"] == "Adrian, MI")
    sbs = next((e for e in events if e["title"] == "Small Business Saturday"), None)
    check("all-day stays all-day", sbs and sbs["all_day"] is True and sbs["end_dt"] is None, str(sbs))


def test_a_walled_yodel_is_degraded_when_the_backups_deliver():
    print("\n[test_a_walled_yodel_is_degraded_when_the_backups_deliver]")
    library = adrian._parse_library_feed(LIBRARY_RSS)
    events, health = _run_adrian_against(CHALLENGE_PAGE, library=library, city=[])
    check("the library's events arrive", len(events) == 2, str(len(events)))
    check("not blocked", health["blocked"] == [], str(health["blocked"]))
    check("not a failure", health["failures"] == [], str(health["failures"]))
    check("degraded, naming the wall and what filled in",
          health["degraded"] and "Cloudflare" in health["degraded"][0]["reason"]
          and "library" in health["degraded"][0]["reason"],
          str(health["degraded"]))


def test_a_failing_backup_is_reported_even_when_the_other_works():
    print("\n[test_a_failing_backup_is_reported_even_when_the_other_works]")
    library = adrian._parse_library_feed(LIBRARY_RSS)
    events, health = _run_adrian_against(
        CHALLENGE_PAGE, library=library, city=OSError("503 Service Unavailable"))
    check("the library's events still arrive", len(events) == 2, str(len(events)))
    check("the city calendar is a failure",
          len(health["failures"]) == 1 and "city calendar" in health["failures"][0]["first"],
          str(health["failures"]))


def test_the_same_event_from_two_calendars_is_listed_once():
    print("\n[test_the_same_event_from_two_calendars_is_listed_once]")
    one = {"title": "First Friday", "start_dt": datetime(2026, 12, 4, 17, 0, tzinfo=TZ),
           "end_dt": None, "all_day": False, "location": "x", "url": "a"}
    two = dict(one, title="first friday", url="b")
    check("deduped", len(adrian._dedupe([one, two])) == 1)


# ── TCA: the VBO widget ──────────────────────────────────────────────────────

VBO_LIST = """
<html><body>
<div class="EventListWrapper EventListBgd clearfix EID203788 EDID718825" id="EDID718825">
  <div class="EventListDetails EventListColRight"><div class="EventListText">
    <h2 class="HeaderEventName">
      <a href="https://plugin.vbotickets.com/v5.0/event.asp?eid=203788">The Magic of Motown</a>
    </h2>
  </div></div>
  <div class="EventListExtra"><div class="EventListExtraText clearfix">
    <div class="TextEventDate FloatLeft">Fri, 9/18/2026 @ 7:30 PM</div>
    <div class="TextVenueName">Tecumseh Center for the Arts</div>
  </div></div>
</div>
<div class="EventListWrapper EventListBgd clearfix EID207363" id="EDID718900">
  <div class="EventListText">
    <h2 class="HeaderEventName"><a href="#">COMEDY NIGHT with John Heffron</a></h2>
  </div>
  <div class="TextEventDate FloatLeft">Sat, 10/17/2026 @ 7:30 PM</div>
</div>
<div class="EventListWrapper" id="EDID999999">
  <div class="EventListText"><h2 class="HeaderEventName"><a href="#">On sale soon</a></h2></div>
</div>
</body></html>
"""


def test_vbo_cards_parse():
    print("\n[test_vbo_cards_parse]")
    cards = BeautifulSoup(VBO_LIST, "html.parser").select(".EventListWrapper")
    check("three cards in the fixture", len(cards) == 3)
    events = tca._parse_cards(cards)
    check("the dateless card is dropped", len(events) == 2, str(len(events)))
    if len(events) != 2:
        return

    first = events[0]
    check("title kept", first["title"] == "The Magic of Motown", first["title"])
    check(
        "date and time read",
        (first["start_dt"].year, first["start_dt"].month, first["start_dt"].day,
         first["start_dt"].hour, first["start_dt"].minute) == (2026, 9, 18, 19, 30),
        str(first["start_dt"]),
    )
    check("local zone applied", first["start_dt"].tzinfo is not None)
    check("venue kept", first["location"] == "Tecumseh Center for the Arts")
    check(
        "links to the theatre, not the booking tab",
        first["url"] == tca.TICKETS_URL,
        first["url"],
    )
    check(
        "a card with no venue falls back to the theatre's address",
        events[1]["location"] == tca.DEFAULT_LOCATION,
        events[1]["location"],
    )


def test_structured_fallback_entries_pass_through_untouched():
    print("\n[test_structured_fallback_entries_pass_through_untouched]")
    # The JSON-LD fallback hands _parse_cards dicts rather than markup.
    already = {
        "title": "A Play",
        "start_dt": datetime(2026, 9, 18, 19, 30, tzinfo=TZ),
        "url": tca.TICKETS_URL,
        "location": "TCA",
    }
    check("passed straight through", tca._parse_cards([already]) == [already])
    check(
        "but one with no date is still dropped",
        tca._parse_cards([dict(already, start_dt=None)]) == [],
    )


LOADPLUGIN_BODY = """
<!DOCTYPE html><html><head><script type="text/javascript">
document.addEventListener("DOMContentLoaded", function () {
  window.parent.postMessage(JSON.stringify({
    type: "userSessionID", orgID: "3766",
    value: "0f0a024c-778a-42bb-b730-06793e983350" }), "*");
  window.location.href =
    "https://plugin.vbotickets.com/plugin/events?s=0f0a024c-778a-42bb-b730-06793e983350";
});
</script></head><body>&nbsp;</body></html>
"""

VBO_WRAPPER = """
<html><body><script>
var SiteID = "77C91F6E-127F-4F2A-825A-AC98BBE2743F"; var OrgID = "3766";
var Page = "ListEvents";
</script></body></html>
"""


def test_the_widget_key_is_resolvable():
    print("\n[test_the_widget_key_is_resolvable]")
    site = tca._SITE_ID_RE.search(VBO_WRAPPER)
    org = tca._ORG_ID_RE.search(VBO_WRAPPER)
    check("SiteID found", site and site.group(1) == "77C91F6E-127F-4F2A-825A-AC98BBE2743F")
    check("OrgID found", org and org.group(1) == "3766")

    key = tca._GUID_RE.search(LOADPLUGIN_BODY)
    check(
        "the session key comes back out of loadplugin",
        key and key.group(0) == "0f0a024c-778a-42bb-b730-06793e983350",
        key.group(0) if key else "",
    )
    check(
        "and it is what the list endpoint is asked for",
        "s=0f0a024c-778a-42bb-b730-06793e983350"
        in tca._list_url("0f0a024c-778a-42bb-b730-06793e983350"),
    )


# ── Tecumseh: the Herald half ────────────────────────────────────────────────

HERALD_MONTH = """
<html><head><title>| The Tecumseh Herald</title></head><body>
<div class="view-content">
  <div class="views-row views-row-odd views-row-first">
    <a href="/content/clinton-boys-soccer-aiming-big-season">Clinton boys soccer</a>
  </div>
</div>
<footer>
  <a href="/content/subscriptions">Subscriptions</a>
  <a href="/content/classifieds">Classifieds</a>
  <a href="/content/refund-policy">Refund policy</a>
</footer>
</body></html>
"""


class _FakeHeraldSession:
    """Serves the same month page for every month, as the Herald really does."""

    def __init__(self, pages, redirect_to=None):
        self.pages = pages
        self.redirect_to = redirect_to
        self.headers = {}
        self.asked: list[str] = []

    def get(self, url, timeout=None, allow_redirects=True):
        self.asked.append(url)
        body = self.pages(url) if callable(self.pages) else self.pages
        location = self.redirect_to

        class Response:
            text = body
            status_code = 301 if location else 200
            headers = {"Location": location} if location else {}

            def raise_for_status(self):
                return None

        return Response()


def _with_herald_session(pages, redirect_to=None):
    original = tecumseh._session
    tecumseh._session = _FakeHeraldSession(pages, redirect_to)
    try:
        errors.clear()
        return tecumseh._scrape_herald(months_ahead=2), errors.summary()
    finally:
        tecumseh._session = original
        errors.clear()


def test_an_empty_herald_calendar_reads_as_idle_not_broken():
    print("\n[test_an_empty_herald_calendar_reads_as_idle_not_broken]")
    # Every month returning the identical link set means those links are the
    # site's nav and the calendar is simply empty.
    events, health = _with_herald_session(HERALD_MONTH)
    check("no events", events == [])
    check("not reported as suspect", health["suspect"] == [], str(health["suspect"]))
    check("reported as idle", [s["source"] for s in health["idle"]] == ["tecumseh"],
          str(health["idle"]))
    check(
        "and says why",
        health["idle"] and "no entries" in health["idle"][0]["reason"],
        str(health["idle"]),
    )
    check("no failures", health["failures"] == [])


def test_a_herald_calendar_that_differs_by_month_is_still_suspect():
    print("\n[test_a_herald_calendar_that_differs_by_month_is_still_suspect]")
    # Different links each month means there is a calendar and we failed to
    # read it — the case that should still raise an eyebrow.
    def pages(url):
        month = url.rsplit("/", 1)[-1]
        return HERALD_MONTH.replace(
            "clinton-boys-soccer-aiming-big-season", f"something-in-{month}"
        )

    events, health = _with_herald_session(pages)
    check("no events", events == [])
    check("reported as suspect", [s["source"] for s in health["suspect"]] == ["tecumseh"],
          str(health["suspect"]))
    check("not reported as idle", health["idle"] == [], str(health["idle"]))


def test_a_herald_that_moved_off_site_reads_as_idle_without_scraping():
    print("\n[test_a_herald_that_moved_off_site_reads_as_idle_without_scraping]")
    # tecumsehherald.com now 301s to mylenaweenews.com, whose old calendar paths
    # answer 429 and whose new calendar holds no events. One request, no errors.
    target = "https://www.mylenaweenews.com/calendar-node-field-date/month/2026-12"
    original = tecumseh._session
    fake = _FakeHeraldSession(HERALD_MONTH, redirect_to=target)
    tecumseh._session = fake
    try:
        errors.clear()
        events, health = tecumseh._scrape_herald(months_ahead=3), errors.summary()
    finally:
        tecumseh._session = original
        errors.clear()
    check("no events", events == [])
    check("asked once", len(fake.asked) == 1, str(fake.asked))
    check("no failures", health["failures"] == [], str(health["failures"]))
    check("reported as idle, naming the new host",
          health["idle"] and "mylenaweenews.com" in health["idle"][0]["reason"],
          str(health["idle"]))


# ── Ann Arbor: start times from the event's own page ─────────────────────────
#
# The API's startDate is local midnight on every listing, so the clock time
# only exists on the event page. Trimmed from the live pages for
# /event/the-verve-pipe/26244/ and /event/babies-%26-brews/13751/.

VERVE_PIPE_PAGE = """
<script>
    var dates = "November 14, 2026";
    var startDate = "Saturday, November 14, 2026 8:00 PM";
    var endDate = "November 14, 2026";

    var time = "8:00 PM";
</script>
<script type="application/ld+json">{"@type":"Event","name":"The Verve Pipe",
 "startDate":"2026-11-14","endDate":"2026-11-14"}</script>
"""

BABIES_AND_BREWS_PAGE = """
<script>
    var dates = "";
    var startDate = "Tuesday, November 17, 2026 4:00 PM";
    var endDate = "Tuesday, November 17, 2026 6:00 PM";

    var time = "4:00 PM to 6:00 PM";
</script>
"""

NO_TIME_PAGE = """
<script>
    var dates = "November 14, 2026";
    var startDate = "November 14, 2026";
    var endDate = "November 14, 2026";
    var time = "";
</script>
"""


def test_the_api_start_date_is_not_a_clock_time():
    print("\n[test_the_api_start_date_is_not_a_clock_time]")
    # Midnight Detroit in winter (05:00Z) and in summer (04:00Z): both are
    # just "the day it began", which used to come out as 12 AM or 1 AM.
    for stamp in ("2026-11-14T05:00:00.000Z", "2023-12-12T05:00:00.000Z",
                  "2026-08-25T04:00:00.000Z"):
        start, all_day = annarbor._doc_start({"startDate": stamp}, date(2026, 11, 14))
        check(f"{stamp} is all-day", all_day is True, str(start))
        check(f"{stamp} filed at local midnight on the listed day",
              start == datetime(2026, 11, 14, 0, 0, tzinfo=TZ), str(start))
    start, all_day = annarbor._doc_start({"startDate": "2026-11-15T01:00:00.000Z"},
                                         date(2026, 11, 14))
    check("a real local time (8 PM) is kept",
          not all_day and start == datetime(2026, 11, 14, 20, 0, tzinfo=TZ), str(start))


def test_event_page_times_are_read():
    print("\n[test_event_page_times_are_read]")
    check("a single start time",
          annarbor._detail_times(VERVE_PIPE_PAGE) == (time(20, 0), None),
          str(annarbor._detail_times(VERVE_PIPE_PAGE)))
    check("a start-to-end range",
          annarbor._detail_times(BABIES_AND_BREWS_PAGE) == (time(16, 0), time(18, 0)),
          str(annarbor._detail_times(BABIES_AND_BREWS_PAGE)))
    check("a page with no time names none",
          annarbor._detail_times(NO_TIME_PAGE) == (None, None),
          str(annarbor._detail_times(NO_TIME_PAGE)))
    check("startDate is the fallback when time is blank",
          annarbor._detail_times('var startDate = "Friday, May 1, 2026 7:30 PM"; var time = "";')
          == (time(19, 30), None))
    check("the way people write it",
          annarbor._clock_times("7 p.m. to 9:15pm, or noon")
          == [time(19, 0), time(21, 15), time(12, 0)],
          str(annarbor._clock_times("7 p.m. to 9:15pm, or noon")))
    check("12 AM is midnight, 12 PM is noon",
          annarbor._clock_times("12:00 AM 12:30 PM") == [time(0, 0), time(12, 30)])


class _PageSession:
    """Answers event-page GETs from a dict; anything else raises."""

    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def get(self, url, timeout=None):
        self.calls.append(url)
        if url not in self.pages:
            raise requests.HTTPError(f"404 for {url}")

        class _Resp:
            text = self.pages[url]

            def raise_for_status(self):
                pass

        return _Resp()


def test_all_day_api_events_get_their_page_time():
    print("\n[test_all_day_api_events_get_their_page_time]")
    verve = "https://www.annarbor.org/event/the-verve-pipe/26244/"
    brews = "https://www.annarbor.org/event/babies-%26-brews/13751/"
    events = annarbor._events_from_docs([
        {"title": "The Verve Pipe", "date": "2026-11-15T04:59:59.000Z",
         "startDate": "2026-11-14T05:00:00.000Z", "url": "/event/the-verve-pipe/26244/"},
        # A weekly event: two occurrences, one page, and the page shows the
        # next occurrence's date, which is not the one being listed.
        {"title": "Babies & Brews", "date": "2026-11-11T04:59:59.000Z",
         "url": "/event/babies-%26-brews/13751/"},
        {"title": "Babies & Brews", "date": "2026-11-18T04:59:59.000Z",
         "url": "/event/babies-%26-brews/13751/"},
        {"title": "Holiday Lights", "date": "2026-11-15T04:59:59.000Z",
         "url": "/event/holiday-lights/1/"},
        {"title": "Gone", "date": "2026-11-15T04:59:59.000Z", "url": "/event/gone/2/"},
    ])
    check("all start as all-day", all(e["all_day"] for e in events))

    session = _PageSession({
        verve: VERVE_PIPE_PAGE,
        brews: BABIES_AND_BREWS_PAGE,
        "https://www.annarbor.org/event/holiday-lights/1/": NO_TIME_PAGE,
    })
    timed, failures = annarbor._add_times(events, session=session)
    by = {(e["title"], e["start_dt"].day): e for e in events}

    v = by[("The Verve Pipe", 14)]
    check("The Verve Pipe is at 8 PM on the 14th",
          v["start_dt"] == datetime(2026, 11, 14, 20, 0, tzinfo=TZ) and not v["all_day"],
          str(v))
    b1, b2 = by[("Babies & Brews", 10)], by[("Babies & Brews", 17)]
    check("each weekly occurrence keeps its own day",
          b1["start_dt"] == datetime(2026, 11, 10, 16, 0, tzinfo=TZ)
          and b2["start_dt"] == datetime(2026, 11, 17, 16, 0, tzinfo=TZ),
          f"{b1['start_dt']} {b2['start_dt']}")
    check("and gets its end time",
          b1["end_dt"] == datetime(2026, 11, 10, 18, 0, tzinfo=TZ), str(b1["end_dt"]))
    check("a shared page is fetched once", session.calls.count(brews) == 1, str(session.calls))
    check("a page with no time leaves it all-day",
          by[("Holiday Lights", 14)]["all_day"] is True)
    check("an unreadable page leaves it all-day", by[("Gone", 14)]["all_day"] is True)
    check("three got a time", timed == 3, str(timed))
    check("the unreadable page is reported", len(failures) == 1 and "gone" in failures[0],
          str(failures))


def test_unreadable_event_pages_degrade_not_fail():
    print("\n[test_unreadable_event_pages_degrade_not_fail]")

    def fake_render(url, capture_pattern, **kwargs):
        return (soup_of("<html><body></body></html>"),
                [{"url": "https://www.annarbor.org/x?token=abc", "json": API_PAYLOAD}],
                {"data": {"docs": {"docs": API_PAYLOAD["docs"]["docs"]}}})

    def refuse(session, url):
        raise requests.HTTPError("403 Forbidden")

    original, original_fetch = annarbor.eventpage.render_page_capturing, annarbor._fetch_detail
    annarbor.eventpage.render_page_capturing = fake_render
    annarbor._fetch_detail = refuse
    try:
        errors.clear()
        events = annarbor._scrape_events(date(2026, 8, 25), 7)
        health = errors.summary()
    finally:
        annarbor.eventpage.render_page_capturing = original
        annarbor._fetch_detail = original_fetch
        errors.clear()

    check("events still arrive", len(events) == 2, str(len(events)))
    check("still all-day", all(e["all_day"] for e in events))
    check("not a failure", health["failures"] == [], str(health["failures"]))
    check("flagged as degraded, saying why",
          health["degraded"] and "unreadable" in health["degraded"][0]["reason"],
          str(health["degraded"]))


if __name__ == "__main__":
    for name, fn in sorted(list(globals().items())):
        if name.startswith("test_") and callable(fn):
            fn()

    print()
    if _failures:
        print(f"{len(_failures)} check(s) failed: {', '.join(_failures)}")
        sys.exit(1)
    print("All checks passed.")
