# Development

[← README](../README.md)

## The loop

```mermaid
flowchart TD
    A["Branch"] --> B["Change code"]
    B --> C["python main.py --dry-run"]
    C --> D["Open output/index.html"]
    D --> E["Run the test scripts"]
    E --> F["git checkout output/index.html"]
    F --> G["Commit, pull request, merge"]
    G --> H["Run workflow on main,<br/>or wait for tomorrow"]
```

`output/index.html` is tracked by git and rewritten by every run, so put it back
before committing. **Merging does not deploy anything by itself**; the next run
of the digest uses the new code.

## Add a new source

```mermaid
flowchart TD
    A["Find the best feed"] --> A1["Best: JSON API or RSS or .ics"]
    A1 --> A2["Next: JSON-LD in the page"]
    A2 --> A3["CSS selectors, last resort"]
    A3 --> B["Write the collector"]
    B --> C["Register it in main.py"]
    C --> D{"Local source?"}
    D -- yes --> E["Add to config local.sources,<br/>the name check in main.py,<br/>and LOCAL_AREAS"]
    D -- no --> F["Add to the sports or esports config"]
    E & F --> G["Add a test with a saved sample"]
```

### 1. Write the collector

```python
# collectors/local/library.py
from datetime import date, timezone
from zoneinfo import ZoneInfo

import requests

import errors
from collectors.base import BaseCollector
from collectors.local.eventpage import parse_start
from models.event import Event, EventCategory

LOCAL_TZ = ZoneInfo("America/Detroit")
FEED = "https://example.org/events.json"


class LibraryCollector(BaseCollector):
    def __init__(self, config: dict):
        self.config = config

    @property
    def source_name(self) -> str:
        return "library"

    def collect(self, today: date, lookahead_days: int = 7) -> list[Event]:
        resp = requests.get(FEED, timeout=20)
        resp.raise_for_status()          # an exception becomes a FAIL line
        items = resp.json()
        if not items:
            errors.note_idle("library", "feed read; nothing listed")

        events = []
        for item in items:
            start, all_day = parse_start(item["start"], LOCAL_TZ)
            if not start:
                continue
            day = start.astimezone(LOCAL_TZ).date()
            if not (0 <= (day - today).days <= lookahead_days):
                continue
            events.append(Event(
                id=f"library:{item['id']}",
                title=item["title"],
                category=EventCategory.LOCAL,
                start=start.astimezone(timezone.utc),  # always store UTC
                all_day=all_day,         # True when there was no clock time
                location="Library",
                source="library",
                url=item.get("url"),
            ))
        return events
```

`parse_start` returns local time plus whether it was a date only. `Event.start`
is always UTC, hence the conversion.

### 2. Register it

| Where | What |
|---|---|
| `main.py` | import it and add it to the `collectors` list |
| `main.py` | local only: add the name to the tuple that checks `local_enabled` |
| `config.yaml` | local only: add it to `local.sources`. **If you add it to the tuple but not here, it is skipped** |
| `formatters/static_formatter.py` | local only: add it to `LOCAL_AREAS`, keyed by the `Event.source` value |

### 3. Explain an empty result

Always tell `errors` why there is nothing, or the source will be listed as
`EMPTY` every quiet day.

```mermaid
flowchart TD
    Z["Zero events"] --> A{"Key or team missing?"}
    A -- yes --> A1["note_not_configured"]
    A -- no --> B{"Site refused us?"}
    B -- yes --> B1["note_blocked"]
    B -- no --> C{"Page looks different<br/>from expected?"}
    C -- yes --> C1["note_suspect"]
    C -- no --> D["note_idle"]
```

## Add a category

1. `EventCategory` in `models/event.py`
2. `CATEGORY_LABEL` and `CATEGORY_ORDER` in `formatters/email_formatter.py`
   (the web page uses these too)
3. The category list in the JavaScript of `templates/page.html` (search `ALL_CATS`)

## Change how things look

| To change | Edit |
|---|---|
| Web page | `templates/page.html` (HTML, CSS and JavaScript in one file) |
| Email | `templates/email.html`. Email clients need simple HTML and inline styles |
| Telegram | `formatters/telegram_formatter.py`. Only a few HTML tags are allowed |
| Summary's tone | `_SYSTEM` in `formatters/ai_summary.py` |

## Tests

| File | Covers |
|---|---|
| `test_event_times.py` | all-day and midnight handling |
| `test_feed_parsing.py` | the layered page parsing |
| `test_hockey_sources.py` | Sidearm and Walleye |
| `test_local_areas.py` | the town chips on the page |
| `test_local_sources.py` | Tecumseh, Ann Arbor, Adrian, TCA |
| `test_playoffs_saturday.py` | playoff season filtering |
| `test_source_health.py` | health classification and ESPN league names |

Run them as scripts, because `pytest` hides failures in every file except
`test_playoffs_saturday.py`:

```bash
for t in test_*.py; do python "$t" || { echo "FAILED: $t"; break; }; done
```

When a source changes, save a small piece of the real new markup in a test
**before** fixing the parser. No workflow runs the tests for you.
