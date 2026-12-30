# Sources

[← README](../README.md)

Where every event comes from, how it is fetched, and what usually goes wrong.
"State" is what the run on 30 December 2026 reported.

| Source (`source_name`) | File | Reads | Key needed | State |
|---|---|---|---|---|
| `tecumseh` | `local/tecumseh.py` | downtowntecumseh.com, Tecumseh Herald | no | ⚪ idle, 0 events |
| `annarbor` | `local/annarbor.py` | annarbor.org events API, via a browser | no | 🔴 bot wall ("Access Denied"), 0 events |
| `adrian` | `local/adrian.py` | Lenawee library RSS, City of Adrian, Yodel | no | 🟡 19 events; Yodel blocked |
| `tca` | `local/tca.py` | Tecumseh Center for the Arts, VBO Tickets | no | 🔴 HTTP 403, 0 events |
| `estatesales` | `local/estatesales.py` | estatesales.net | no | 🟢 1 event |
| `espn` | `sports/espn.py` | ESPN's undocumented JSON API | no | 🟢 15 events |
| `playoffs` | `sports/espn.py` | same | no | ⚪ off season |
| `standings` | `sports/standings.py` | same | no | 🟢 6 leagues |
| `sidearm` | `sports/sidearm.py` | adrianbulldogs.com | no | 🟢 2 events |
| `toledo_walleye` | `sports/walleye.py` | ECHL HockeyTech feed | public key in code | 🟢 4 events |
| `pandascore` | `esports/pandascore.py` | PandaScore API (CS2) | `PANDASCORE_API_KEY` | 🟢 7 events |
| `startgg` | `esports/startgg.py` | start.gg GraphQL (Smash) | `STARTGG_API_KEY` | 🟢 5 events |
| `football_data` | `sports/football_data.py` | football-data.org | `FOOTBALL_DATA_API_KEY` | 💤 dormant |
| `api_football` | `sports/api_football.py` | API-Football (RapidAPI) | `API_FOOTBALL_KEY` | 💤 dormant |
| `liquipedia` | `esports/liquipedia.py` | Liquipedia wiki HTML | no | 💤 dormant |

The page also fetches NPR headlines (`formatters/static_formatter.py`) and asks
Gemini for the summary (`formatters/ai_summary.py`, needs `GOOGLE_API_KEY`).

```mermaid
pie showData title Events collected on 30 December 2026
    "Adrian" : 19
    "ESPN" : 15
    "PandaScore" : 7
    "start.gg" : 5
    "Walleye" : 4
    "Sidearm" : 2
    "Estate sales" : 1
```

## Local calendars

### Tecumseh

```mermaid
flowchart TD
    A["downtowntecumseh.com/events<br/>rendered with Playwright"] --> B{"div.event blocks?"}
    B -- yes --> C["Parse date and time text"]
    B -- no --> D["Fallback: eventpage.extract_all"]
    E["tecumsehherald.com calendar"] --> F{"Redirects elsewhere?"}
    F -- "yes, today" --> G["Report idle"]
    F -- no --> H["Follow each event page"]
    C & D & H --> I["Window filter"]
```

- The Herald now redirects to mylenaweenews.com, which has no equivalent
  calendar. The code detects this (`_herald_moved_to`) and reports idle rather
  than failing.
- Two different `Event.source` values come from this file: `downtown_tecumseh`
  and `tecumseh_herald`. Both share the "Tecumseh" chip on the page.
- Times are written by hand on that site ("5 to 8 pm", "noon"), so
  `_line_times` and `_infer_meridiem` do the guessing.

### Ann Arbor

```mermaid
sequenceDiagram
    participant C as annarbor.py
    participant B as Chromium
    participant S as visitannarbor.org
    C->>B: open the events page
    B->>S: page load
    S-->>B: page calls events_by_date API
    B-->>C: captured API request and response
    loop up to 12 more pages
        C->>B: repeat the same call with a larger skip
        B->>S: events_by_date
        S-->>C: more events
    end
    C->>S: fetch each event page for its clock time, 6 at once, max 120
```

- The API gives dates but no times, which is why each event page is read too.
- **Currently blocked:** the site answers GitHub's servers with "Access Denied".
  The parser is probably fine; a run from a home connection will tell you.

### Adrian

```mermaid
flowchart LR
    Y["visitlenawee.com<br/>Yodel widget"] -- "Cloudflare challenge" --> X["Reported as degraded"]
    L["Lenawee District Library<br/>RSS feed"] --> D["_dedupe<br/>title and start"]
    C["City of Adrian calendar<br/>Revize JSON with repeat rules"] --> S["Skip government meetings"]
    S --> D
    D --> E["Events"]
```

The library and city feeds were added because Yodel is behind a bot challenge.
Together they carry the source. The regular expressions that skip board
meetings and closures are near the top of each section in `adrian.py`.

### Tecumseh Center for the Arts (TCA)

```mermaid
flowchart TD
    A["Find the VBO site key<br/>on the ticket page"] --> B{"Found?"}
    B -- yes --> C["Fetch the plugin's event list"]
    B -- no --> K["Use KNOWN_SITE_KEY"] --> C
    C --> D{"Cards returned?"}
    D -- yes --> P["_parse_cards"]
    D -- no --> E["Open the page in Chromium<br/>and read the iframe"]
    E --> P
```

**Currently blocked:** VBO Tickets answers 403 to the runner on every path.

### Estate sales

estatesales.net is rendered with Playwright and its JSON-LD `SaleEvent` blocks
are read. Each sale's zip code is looked up in a small table of coordinates and
kept if it is within `MAX_MILES` (30) of Tecumseh. **A zip that isn't in the
table has no distance**, so if a town you expect never shows up, check the table
first.

## Sports

### ESPN

```mermaid
flowchart TD
    cfg["config.yaml sports"] --> t{"Kind"}
    t -- "teams, not soccer" --> a["Team schedule endpoint"]
    t -- "teams, soccer" --> b["League scoreboard,<br/>one call per calendar month"]
    t -- "tours" --> c["Scoreboard calendar"]
    t -- "tournaments" --> d["Every match, all HIGH"]
    t -- "playoffs" --> e["One call per day,<br/>postseason only"]
    a & b --> w["Keep yesterday to cutoff"]
    w --> r["Yesterday: add result W/L/D"]
```

Hard-won details. Leave these alone unless you have tested a change:

- **The user agent matters.** `espn_session.py` sends the plain
  `python-requests` one because ESPN answers 403 to browser-like ones.
- **Soccer dates are queried as whole months** (`?dates=202612`). Date ranges
  return HTTP 400.
- **The Conference League slug is `uefa.europa.conf`.** It looks like a typo
  and isn't.
- Playoff queries sometimes return regular-season games, so each game's own
  season type is checked.

If ESPN starts refusing requests, run the **ESPN Probe** workflow. It tries
several header sets and shows which get through.

### Standings

Returns dictionaries, not Events, and is drawn only on the web page. Leagues,
labels and columns are the tables at the top of `standings.py`. Rows are sorted
by playoff seed when every row has one.

### Sidearm (Adrian College hockey)

Most US college athletics sites run on Sidearm, so this works for other schools.
Set `sidearm_site` and `sidearm_sport_id` on a team in the config.

### Walleye

```mermaid
flowchart LR
    A["ECHL HockeyTech feed"] -- works --> E["Events"]
    A -- fails --> B["Club .ics file"]
    A -- fails --> C["Club home page scores"]
    B & C --> E
    B -. "405 for GitHub runners" .-> X["Reported as blocked"]
```

The fallback normally can't be reached from Actions, so if HockeyTech changes
its key or address, expect zero events until `walleye.py` is updated.

### football_data and api_football (dormant)

ESPN covers all the soccer. To use one of these, give a team
`source: "football_data"` with `football_data_team_id`, or
`source: "api_football"` with `api_football_team_id`.

## Esports

**PandaScore** reads upcoming matches (up to 4 pages of 50) and filters leagues
itself. If a name in `leagues:` doesn't match any real league, it reports
suspect, which usually means a league was renamed.

**start.gg** asks for upcoming Smash tournaments and keeps those with 300 or
more entrants. 750 or more counts as a supermajor and is marked HIGH.

**Liquipedia** is dormant. It scrapes wiki tables and needs a game in the config
with `source: "liquipedia"`.
