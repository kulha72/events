# Architecture

[← README](../README.md)

## The whole system

```mermaid
flowchart TB
    subgraph GH["GitHub"]
        cron["Schedule<br/>08:00 UTC daily"] --> wf["digest.yml"]
        manual["Run workflow button"] --> wf
        secrets["Repository secrets"] --> wf
        ghp["gh-pages branch"] --> pages["GitHub Pages"]
    end
    subgraph Runner["Actions runner"]
        main["python main.py --no-deploy"]
        out["output/index.html"]
        main --> out
    end
    wf --> main
    web["Source sites and APIs"] --> main
    npr["NPR RSS headlines"] --> main
    gemini["Google Gemini<br/>daily summary"] --> main
    main --> tg["Telegram Bot API"]
    main -. "skipped today" .-> gmail["Gmail SMTP"]
    out -- "peaceiris/actions-gh-pages" --> ghp
    pages --> reader["You, in a browser"]
    tg --> reader
```

Two things to remember:

1. **Nothing persists between runs.** Yesterday's scores are fetched again today.
2. **The page is deployed by a workflow step, not by Python.** `delivery/ghpages.py`
   is only for running on your own machine.

## One run, step by step

```mermaid
flowchart TD
    A["Load config.yaml and .env"] --> B["Build 13 collectors"]
    B --> C{"Local source with<br/>enabled: false?"}
    C -- yes --> D["Skip it"]
    C -- no --> E["collect(today, lookahead)"]
    E -- "raises" --> F["errors.record<br/>carry on"]
    E -- "returns events" --> G["errors.note_count"]
    D & F & G --> H["Playoffs: NBA, NHL"]
    H --> I["Standings: 6 leagues"]
    I --> J["compute_flags<br/>is_today, is_past"]
    J --> K["Sort by start, then priority"]
    K --> L["Split: today / results / upcoming"]
    L --> M["AI summary"]
    M --> N["Render email HTML"]
    N --> O["Render page to output/index.html"]
    O --> P["Print source health"]
    P --> Q{"--dry-run?"}
    Q -- yes --> R["Stop"]
    Q -- no --> S["Email, then Telegram, then Pages"]
```

The key design rule is at step E: **one broken source never breaks the digest.**
Delivery has no such safety net. An exception while sending email stops
Telegram and fails the job before the page is deployed.

```mermaid
sequenceDiagram
    participant W as digest.yml
    participant M as main.py
    participant C as Collectors
    participant E as errors.py
    participant F as Formatters
    participant T as Telegram
    participant P as gh-pages
    W->>M: python main.py --no-deploy
    loop each collector
        M->>C: collect(today, 7)
        alt works
            C->>E: note_strategy, note_idle...
            C-->>M: list of Event
        else raises
            C--xM: exception
            M->>E: record(source, message)
        end
    end
    M->>F: summary, email, page
    F->>E: summary() for the health boxes
    F-->>M: HTML
    M->>T: sendMessage, split at 4096 characters
    M-->>W: exit 0
    W->>P: publish ./output
```

## The Event

Every collector turns its source into this one shape, and everything downstream
only knows this shape. Defined in `models/event.py`.

```mermaid
classDiagram
    class Event {
        str id
        str title
        EventCategory category
        datetime start  "UTC"
        datetime end  "UTC, optional"
        str location
        str source
        str url
        EventPriority priority
        list tags
        str subtitle
        str result
        bool is_today
        bool is_past
        bool all_day
    }
    class EventCategory {
        <<enumeration>>
        LOCAL
        ESTATE_SALES
        SPORTS
        PLAYOFFS
        ESPORTS
    }
    class EventPriority {
        <<enumeration>>
        HIGH
        NORMAL
        LOW
    }
    class BaseCollector {
        <<abstract>>
        +source_name
        +collect(today, lookahead_days) list
    }
    Event --> EventCategory
    Event --> EventPriority
    BaseCollector ..> Event : produces
```

Rules worth knowing:

- **`start` and `end` are always UTC.** Convert to local time only to display.
- **`all_day=True` means the source gave a date with no time.** `start` is then
  local midnight as a placeholder. Never print that midnight as a time.
- `result` (`"W 4–2"`) is what makes a past event show under yesterday's results.
  Past events with no result are dropped.
- `is_today` and `is_past` are set by `compute_flags`, not by collectors.

### Where an event ends up

```mermaid
flowchart TD
    E["Event"] --> A{"Starts today,<br/>or running through today?"}
    A -- yes --> T["Today"]
    A -- no --> B{"Ended before today?"}
    B -- no --> U["Upcoming"]
    B -- yes --> C{"Has a result?"}
    C -- yes --> Y["Yesterday's results"]
    C -- no --> X["Dropped"]
```

### How priority is decided

Team-sport collectors check the title and subtitle against `high_keywords`, and the
title alone against `rivalry_matchups` (both in `config.yaml`).

```mermaid
flowchart LR
    G["Game"] --> K{"Matches a<br/>high_keywords entry?"}
    K -- yes --> H["HIGH"]
    K -- no --> R{"Both names from a<br/>rivalry_matchups pair?"}
    R -- yes --> H
    R -- no --> N["NORMAL"]
    T["Tournament or playoff game"] --> H
    S["start.gg, 750+ entrants"] --> H
    P["PandaScore, tier S"] --> H
```

## Collectors

```mermaid
flowchart LR
    subgraph local["collectors/local"]
        tec["tecumseh"]
        aa["annarbor"]
        adr["adrian"]
        tca["tca"]
        est["estatesales"]
        ep["eventpage.py<br/>shared parsing and browser"]
    end
    subgraph sports["collectors/sports"]
        espn["espn"]
        st["standings"]
        side["sidearm"]
        wal["walleye"]
        fd["football_data<br/>dormant"]
        af["api_football<br/>dormant"]
        es["espn_session.py"]
    end
    subgraph esports["collectors/esports"]
        ps["pandascore"]
        sg["startgg"]
        lq["liquipedia<br/>dormant"]
    end
    tec & aa & adr & tca --> ep
    espn & st --> es
```

"Dormant" means the code runs but nothing in `config.yaml` points at it, so it
reports itself as not configured and returns nothing. Per-source detail is in
[SOURCES.md](SOURCES.md).

### How a local calendar page is read

Town websites change without notice, so `eventpage.py` tries the most reliable
format first:

```mermaid
flowchart TD
    P["Page HTML"] --> C{"Bot challenge page?"}
    C -- yes --> BL["Report blocked"]
    C -- no --> J{"JSON-LD events?"}
    J -- found --> OK["Events"]
    J -- none --> M{"Microdata events?"}
    M -- found --> OK
    M -- none --> S{"CSS selectors match?"}
    S -- found --> OK
    S -- none --> SU["Report suspect,<br/>with a page description"]
    OK --> W["within_window filter"]
```

## Source health

`errors.py` exists because "0 events" is ambiguous: nothing on, or broken? Each
collector says which.

```mermaid
stateDiagram-v2
    [*] --> Collecting
    Collecting --> Healthy: events returned
    Collecting --> Failed: errors.record
    Collecting --> Suspect: page loaded, format not recognised
    Collecting --> Blocked: site refuses our requests
    Collecting --> Idle: genuinely nothing on
    Collecting --> NotConfigured: no key or no team
    Collecting --> Empty: zero events and no explanation
    Healthy --> Degraded: a fallback did the work
```

| Kind | Call | Meaning | In Telegram? |
|---|---|---|---|
| Failure | `errors.record` | an exception or bad response | yes |
| Suspect | `errors.note_suspect` | page loaded but no longer looks right; probably needs a code fix | yes |
| Empty | (automatic) | zero events, nobody explained why | yes |
| Blocked | `errors.note_blocked` | the site refuses the runner | yes |
| Degraded | `errors.note_strategy(degraded=True)` | working through a fallback | page and log only |
| Idle | `errors.note_idle` | read fine, nothing in the window | page and log only |
| Not configured | `errors.note_not_configured` | missing key or config | page and log only |

If a source reports several, the most serious wins:
suspect, then blocked, then idle, then not configured. Messages have secret
values removed and are cut to 240 characters before being stored.

## Output

```mermaid
flowchart LR
    ev["Today / results / upcoming"] --> ai["ai_summary.py<br/>Gemini"]
    ev --> em["email_formatter.py<br/>templates/email.html"]
    ev --> st["static_formatter.py<br/>templates/page.html"]
    ev --> te["telegram_formatter.py"]
    ai --> em & st
    stand["Standings"] --> st
    npr["NPR headlines"] --> st
    links["quick_links"] --> st
    health["errors.summary()"] --> em & st & te
```

The page is a single self-contained file. Its Preferences panel is plain
JavaScript that stores choices in the visitor's own browser:

| `localStorage` key | Holds |
|---|---|
| `digest_hidden_cats` | hidden categories |
| `digest_hidden_areas` | hidden towns |
| `digest_standings_league` | the league last shown |

`output/index.html` is committed on `main`, but that copy is only a leftover
sample. The live page is whatever is on `gh-pages`.

## Time

```mermaid
flowchart LR
    s["Source time<br/>any zone"] --> u["Stored as UTC<br/>in Event.start"]
    u --> d["Displayed in<br/>config timezone"]
    r["Runner clock: UTC"] --> t["date.today()"]
    t --> f["compute_flags compares it with<br/>local dates"]
```

`date.today()` uses the **machine's** clock, not the configured timezone. On the
runner that is UTC, so a run started after 7 PM Eastern (8 PM in summer) would
treat tomorrow as "today". The normal schedule never lands there.
