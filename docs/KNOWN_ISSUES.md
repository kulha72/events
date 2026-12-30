# Known issues

[← README](../README.md)

Found while writing these docs on 30 December 2026. Nothing here has been fixed.

```mermaid
quadrantChart
    title What to fix first
    x-axis Easy --> Hard
    y-axis Minor --> Matters
    quadrant-1 Plan it
    quadrant-2 Do first
    quadrant-3 When bored
    quadrant-4 Maybe never
    "Tests hide failures": [0.22, 0.82]
    "Escape Telegram titles": [0.10, 0.66]
    "Summary all-day bug": [0.14, 0.56]
    "Ann Arbor blocked": [0.84, 0.88]
    "TCA blocked": [0.78, 0.74]
    "Late schedule": [0.55, 0.60]
    "Email off": [0.36, 0.38]
    "Unused cache": [0.40, 0.18]
```

## Affects what you see

| Issue | Where | Fix |
|---|---|---|
| **Ann Arbor returns nothing.** The site shows GitHub's servers "Access Denied" | `collectors/local/annarbor.py` | find another feed, or run at home |
| **TCA returns nothing.** VBO Tickets answers 403 | `collectors/local/tca.py` | same |
| **Yodel (Lenawee County) is blocked.** Library and city feeds cover part of it | `collectors/local/adrian.py` | same |
| **The AI summary gets times wrong.** It guesses "all day" from the UTC hour, so all-day events are described as 12:00 AM and a game at 7 PM Eastern in winter (midnight UTC) as "All day" | `formatters/ai_summary.py`, `_build_context` | use `event.all_day`, as `telegram_formatter._fmt_time` does |
| **The digest arrives hours late** | GitHub's scheduler | see [Operations](OPERATIONS.md#the-schedule) |
| **Email is off.** No password is set, and the addresses are placeholders | `config.yaml` | see [Configuration](CONFIGURATION.md#turn-email-on) |

## Could bite later

| Issue | Where | Fix |
|---|---|---|
| **`pytest` reports success when checks fail.** The `check()` helper records a failure but never raises. Confirmed by breaking one on purpose: `pytest` said "3 passed" | six of the seven `test_*.py` files | make `check()` raise `AssertionError` |
| **A `<` in an event title would break the Telegram message**, because titles, locations and results are not escaped (error text is). A failed send stops the run before the page is deployed | `_fmt_event` and "Coming Up" in `formatters/telegram_formatter.py` | wrap them in `_esc()` |
| **One failed delivery stops the later ones** | end of `main.py` | wrap each delivery in `try` |
| **"Today" follows the machine's clock (UTC)**, not the configured timezone | `date.today()` in `main.py` and the formatters | `datetime.now(tz).date()` |
| **Estate sale fetch errors are only printed**, so an outage looks like a quiet week | `_fetch_html` in `estatesales.py` | call `errors.record` |

## Clutter

- **The cache does nothing.** Six collectors read it, but only the dormant
  Liquipedia one writes to it, and Actions runners start with an empty disk
  anyway. It can be deleted. If you want it working instead, `Event` values need
  converting to and from JSON first.
- `_apply_priority` is copied into `espn.py`, `football_data.py` and
  `api_football.py`. Change one, change all three.
- The comment above `_session` in `espn.py` says it presents browser headers. It
  does the opposite; `espn_session.py` is right.
- `estatesales.py` says 15 miles at the top; the code uses 30.
- `email.send_time` and `api_keys` in `config.yaml` are not read by anything.
- `debug_espn_playoffs.py` and `collectors/local/tca_debug.html` are leftovers
  from debugging.
- `.env.example` is missing three variables.
- Many merged branches were never deleted.
