"""
Toledo Walleye collector (ECHL). ESPN does not carry the ECHL, so this reads
the club's own site, which publishes two things:

  * https://www.toledowalleye.com/schedule-all.ics — every game still to be
    played, with puck-drop time, venue and a link. Games drop out of the feed
    once they are over, so it never holds a score.
  * the calendar grid on the home page — one cell per day of the current
    month; a played game's cell shows "W 4 - 2".

Upcoming games come from the feed, yesterday's score from the grid. The grid
only shows the current month, so on the 1st there is no score for the game
played the night before.

toledowalleye.com answers GitHub's runners with 405, though, so the club site
is now the fallback. The primary source is HockeyTech, which runs the ECHL's
stats: one schedule feed per season holding every game with its puck-drop
time, venue and, once played, the final score. The key is the public one the
league's own pages use.

Config (under sports.teams):

    - name: "Walleye"
      league: "ECHL"
      source: "toledo_walleye"
      hockeytech_team_id: 21    # optional; Toledo's id in the ECHL feed
"""

import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

from collectors.base import BaseCollector
from collectors.sports.espn import _apply_priority
from models.event import Event, EventCategory

import errors

LOCAL_TZ = ZoneInfo("America/Detroit")
SITE = "https://www.toledowalleye.com"
ICS_URL = f"{SITE}/schedule-all.ics"
CLUB = "Toledo Walleye"
EMOJI = "🏒"

# "W 4 - 2", "L 1 - 3", "OTL 2 - 3", "SOW 3 - 2"
_RESULT_RE = re.compile(r"\b((?:OT|SO)?[WL])\s+(\d+)\s*-\s*(\d+)\b")
_ICS_DT_RE = re.compile(r"(\d{8})T(\d{6})(Z?)")

HOCKEYTECH_URL = "https://lscluster.hockeytech.com/feed/index.php"
HOCKEYTECH_KEY = "2c2b89ea7345cae8"
HOCKEYTECH_CLIENT = "echl"
TOLEDO_TEAM_ID = 21

_session = requests.Session()


def _ics_events(text: str) -> list[dict]:
    """Minimal iCalendar reader: unfold lines, return each VEVENT's properties.

    Keys are the property names; a TZID parameter is kept under "<NAME>_TZID".
    """
    unfolded = re.sub(r"\r?\n[ \t]", "", text)
    events, current = [], None
    for line in unfolded.splitlines():
        if line == "BEGIN:VEVENT":
            current = {}
        elif line == "END:VEVENT":
            if current is not None:
                events.append(current)
            current = None
        elif current is not None and ":" in line:
            head, value = line.split(":", 1)
            name, *params = head.split(";")
            value = re.sub(r"\\([,;\\])", r"\1", value).replace("\\n", " ").replace("\\N", " ")
            current[name] = value.strip()
            for p in params:
                if p.upper().startswith("TZID="):
                    current[f"{name}_TZID"] = p[5:]
    return events


def _ics_datetime(raw: str, tzid: str | None) -> datetime | None:
    m = _ICS_DT_RE.fullmatch(raw or "")
    if not m:
        return None
    naive = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
    if m.group(3):
        return naive.replace(tzinfo=timezone.utc)
    try:
        tz = ZoneInfo(tzid) if tzid else LOCAL_TZ
    except Exception:
        tz = LOCAL_TZ
    return naive.replace(tzinfo=tz).astimezone(timezone.utc)


def _matchup(description: str, team_name: str) -> str | None:
    """"Rapid City Rush at Toledo Walleye" -> "Walleye vs Rapid City Rush"."""
    away, sep, home = description.partition(" at ")
    if not sep:
        return None
    away, home = away.strip(), home.strip()
    if home == CLUB:
        return f"{team_name} vs {away}"
    if away == CLUB:
        return f"{team_name} @ {home}"
    return None


def parse_ics(text: str, team_cfg: dict) -> list[Event]:
    """Every game in the club's calendar feed, as Events."""
    team_name = team_cfg["name"]
    league = team_cfg.get("league", "ECHL")
    events = []
    for ve in _ics_events(text):
        start = _ics_datetime(ve.get("DTSTART", ""), ve.get("DTSTART_TZID"))
        if not start:
            continue
        summary = ve.get("SUMMARY", "")
        # Home games are titled after the night's promotion ("Golf Night");
        # the matchup itself is only in the description.
        matchup = _matchup(ve.get("DESCRIPTION", ""), team_name)
        promo = None
        if matchup:
            if CLUB not in summary:
                promo = summary
        else:
            matchup = summary.replace(CLUB, team_name)
        if not matchup:
            continue

        venue = ve.get("LOCATION") or None
        # The venue goes in `location`, which the page prints beside the subtitle.
        subtitle = " · ".join(p for p in (league, promo) if p)
        url = ve.get("URL") or ve.get("UID") or SITE
        events.append(Event(
            id=f"toledo_walleye:{ve.get('UID') or start.isoformat()}",
            title=f"{EMOJI} {matchup}",
            category=EventCategory.SPORTS,
            start=start,
            location=venue,
            source="toledo_walleye",
            url=url,
            subtitle=subtitle,
            tags=["echl", "walleye", "hockey", "sports"],
        ))
    return events


def parse_results(html: str, team_cfg: dict) -> list[Event]:
    """Played games from the home page's month grid, as all-day Events with a result."""
    team_name = team_cfg["name"]
    league = team_cfg.get("league", "ECHL")
    soup = BeautifulSoup(html, "lxml")
    events = []
    for stamp in soup.select("time[datetime]"):
        try:
            day = date.fromisoformat(stamp["datetime"][:10])
        except ValueError:
            continue
        cell = stamp.parent
        for link in cell.find_all("a", href=True):
            if "/games/" not in link["href"]:
                continue
            text = " ".join(link.get_text(" ").split())
            m = _RESULT_RE.search(text)
            if not m:
                continue
            logo = link.find("img", alt=True)
            opponent = (logo["alt"].strip() if logo else "") or "Opponent"
            away = "@" in text.split(m.group(0))[0]
            # The grid prints the two scores in a fixed away–home order.
            # Read them through the W/L instead: the winner has the larger.
            a, b = int(m.group(2)), int(m.group(3))
            won = m.group(1).endswith("W")
            ours, theirs = (max(a, b), min(a, b)) if won else (min(a, b), max(a, b))
            start = datetime(day.year, day.month, day.day, tzinfo=LOCAL_TZ)
            events.append(Event(
                id=f"toledo_walleye:{link['href']}",
                title=f"{EMOJI} {team_name} {'@' if away else 'vs'} {opponent}",
                category=EventCategory.SPORTS,
                start=start.astimezone(timezone.utc),
                source="toledo_walleye",
                url=link["href"],
                subtitle=league,
                result=f"{m.group(1)} {ours}–{theirs}",
                tags=["echl", "walleye", "hockey", "sports"],
                all_day=True,
            ))
    return events


def _hockeytech(view: str, **params) -> dict:
    resp = _session.get(HOCKEYTECH_URL, params={
        "feed": "modulekit", "view": view, "key": HOCKEYTECH_KEY,
        "client_code": HOCKEYTECH_CLIENT, "fmt": "json", **params,
    }, timeout=20)
    resp.raise_for_status()
    return resp.json()["SiteKit"]


def _hockeytech_result(game: dict, ours_home: bool) -> str | None:
    if game.get("final") != "1":
        return None
    home, away = int(game.get("home_goal_count") or 0), int(game.get("visiting_goal_count") or 0)
    ours, theirs = (home, away) if ours_home else (away, home)
    extra = "SO" if game.get("shootout") == "1" else "OT" if game.get("overtime") == "1" else ""
    return f"{extra}{'W' if ours > theirs else 'L'} {ours}–{theirs}"


def parse_hockeytech(games: list[dict], team_cfg: dict) -> list[Event]:
    """Every game of ours in a HockeyTech schedule feed, as Events."""
    team_name = team_cfg["name"]
    league = team_cfg.get("league", "ECHL")
    team_id = str(team_cfg.get("hockeytech_team_id", TOLEDO_TEAM_ID))
    events = []
    for g in games:
        ours_home = str(g.get("home_team")) == team_id
        if not ours_home and str(g.get("visiting_team")) != team_id:
            continue
        try:
            start = datetime.fromisoformat(g["GameDateISO8601"])
        except (KeyError, ValueError):
            continue
        all_day = g.get("time_tbd") == "1"
        if all_day:
            start = datetime(start.year, start.month, start.day, tzinfo=LOCAL_TZ)
        opponent = g.get("visiting_team_name") if ours_home else g.get("home_team_name")
        events.append(Event(
            id=f"toledo_walleye:hockeytech:{g.get('game_id')}",
            title=f"{EMOJI} {team_name} {'vs' if ours_home else '@'} {opponent or 'Opponent'}",
            category=EventCategory.SPORTS,
            start=start.astimezone(timezone.utc),
            location=g.get("venue_name") or None,
            source="toledo_walleye",
            url=f"{SITE}/#schedule",
            subtitle=league,
            result=_hockeytech_result(g, ours_home),
            all_day=all_day,
            tags=["echl", "walleye", "hockey", "sports"],
        ))
    return events


def _collect_hockeytech(team_cfg: dict, start: date, end: date) -> list[Event]:
    """Our games between start and end from every ECHL season overlapping them.

    Raises if the feed cannot be read, so the caller can fall back.
    """
    seasons = _hockeytech("seasons").get("Seasons") or []
    wanted = [
        s["season_id"] for s in seasons
        if s.get("start_date") and s.get("end_date")
        and s["start_date"] <= end.isoformat() and s["end_date"] >= start.isoformat()
    ]
    team_id = team_cfg.get("hockeytech_team_id", TOLEDO_TEAM_ID)
    events = []
    for season_id in wanted:
        games = _hockeytech("schedule", team_id=team_id, season_id=season_id).get("Schedule") or []
        events += parse_hockeytech(games, team_cfg)
    return [e for e in events if start <= e.start.astimezone(LOCAL_TZ).date() <= end]


def _runner_blocked(exc: Exception) -> bool:
    """The site's 405 "Not Allowed" wall.

    Since the collector was added, toledowalleye.com has answered every request
    from GitHub's runners with nginx's 405 page, while answering the same
    requests from other networks with 200. That is a network block, not a fault
    in this code, so it is reported as one rather than as a daily failure.
    """
    resp = getattr(exc, "response", None)
    return resp is not None and resp.status_code == 405


class WalleyeCollector(BaseCollector):
    """Upcoming Walleye games plus yesterday's score."""

    def __init__(self, config: dict):
        self.config = config
        self.team = next(
            (t for t in config.get("sports", {}).get("teams", [])
             if t.get("source") == "toledo_walleye"),
            None,
        )

    @property
    def source_name(self) -> str:
        return "toledo_walleye"

    def collect(self, today: date, lookahead_days: int = 7) -> list[Event]:
        if not self.team:
            errors.note_not_configured(
                "toledo_walleye", "no team in config sets source: toledo_walleye"
            )
            return []

        yesterday = today - timedelta(days=1)
        cutoff = today + timedelta(days=lookahead_days)

        try:
            events = [
                e for e in _collect_hockeytech(self.team, yesterday, cutoff)
                # Yesterday only matters for its score.
                if e.result or e.start.astimezone(LOCAL_TZ).date() >= today
            ]
        except Exception as e:
            print(f"  [toledo_walleye] HockeyTech feed failed ({e}); trying the club site")
        else:
            errors.note_strategy("toledo_walleye", "ECHL HockeyTech feed")
            for event in events:
                _apply_priority(event, self.config)
            if not events:
                errors.note_idle("toledo_walleye", "ECHL feed read; no games in the window")
            return events

        errors.note_strategy("toledo_walleye", "club site (HockeyTech failed)", degraded=True)
        events: list[Event] = []
        fetched = 0
        blocked = False

        try:
            resp = _session.get(ICS_URL, timeout=20)
            resp.raise_for_status()
            fetched += 1
            feed = parse_ics(resp.text, self.team)
            if "BEGIN:VCALENDAR" not in resp.text:
                errors.note_suspect("toledo_walleye", "schedule feed is not a calendar")
            events += [
                e for e in feed
                if today <= e.start.astimezone(LOCAL_TZ).date() <= cutoff
            ]
        except Exception as e:
            if _runner_blocked(e):
                blocked = True
            else:
                errors.record("toledo_walleye", f"schedule feed fetch failed: {e}")

        try:
            resp = _session.get(SITE + "/", timeout=20)
            resp.raise_for_status()
            fetched += 1
            # Today's game stays in the feed until it ends, so only take
            # scores for days the feed no longer covers.
            events += [
                e for e in parse_results(resp.text, self.team)
                if e.start.astimezone(LOCAL_TZ).date() == yesterday
            ]
        except Exception as e:
            if _runner_blocked(e):
                blocked = True
            else:
                errors.record("toledo_walleye", f"results page fetch failed: {e}")

        if blocked:
            errors.note_blocked(
                "toledo_walleye",
                "toledowalleye.com answers this network with 405 Not Allowed "
                "(it serves the same URLs to other networks, so it is an IP block)",
            )

        for event in events:
            _apply_priority(event, self.config)

        if fetched and not events:
            errors.note_idle("toledo_walleye", "site fetched; no games in the window")
        return events
