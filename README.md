# Daily Digest (`events`)

A Python pipeline that runs once a day, collects events from about a dozen
sources (local calendars, sports, esports), and publishes them three ways:

- a web page at <https://kulha72.github.io/events>
- a Telegram message
- an email (written, but **not currently switched on**; see [Known issues](docs/KNOWN_ISSUES.md))

There is no server and no database. Each run starts from nothing, collects,
formats, delivers and exits.

```mermaid
flowchart LR
    cron["GitHub Actions<br/>daily schedule"] --> main["main.py"]
    subgraph Sources
        local["Local calendars<br/>Tecumseh, Ann Arbor, Adrian,<br/>TCA, estate sales"]
        sports["Sports<br/>ESPN, Sidearm, ECHL"]
        esports["Esports<br/>PandaScore, start.gg"]
    end
    Sources --> main
    main --> page["GitHub Pages"]
    main --> tg["Telegram"]
    main -. "off: no password set" .-> mail["Gmail"]
```

## Documentation

| Read this | When you want to |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | understand how a run works, end to end |
| [docs/SOURCES.md](docs/SOURCES.md) | know where each event comes from and how each source breaks |
| [docs/CONFIGURATION.md](docs/CONFIGURATION.md) | add a team, change the lookahead, set a secret |
| [docs/OPERATIONS.md](docs/OPERATIONS.md) | check on it, or fix it when something is missing |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | change the code: new source, new category, tests |
| [docs/KNOWN_ISSUES.md](docs/KNOWN_ISSUES.md) | see what is already known to be broken or odd |

## Quick start

Needs Python 3.12 (what CI uses).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium        # local calendars need a real browser
cp .env.example .env               # optional: fill in what you have

python main.py --dry-run           # collect and format, deliver nothing
open output/index.html             # xdg-open on Linux
```

A missing key never stops the run. That source reports itself as not
configured or failed, and everything else carries on.

> **Without `--dry-run`, a local run really delivers**: it sends Telegram and
> email if their variables are set, and pushes to `gh-pages`.

| Flag | Skips |
|---|---|
| `--dry-run` | all delivery (still writes `output/index.html`) |
| `--no-email` | Gmail |
| `--no-telegram` | Telegram |
| `--no-deploy` | the push to GitHub Pages |

## Tests

```bash
for t in test_*.py; do python "$t" || { echo "FAILED: $t"; break; }; done
```

They use saved samples, need no network, and finish in seconds.

> **Don't rely on `pytest` here.** Most of these files count failures themselves
> and only report them when run as scripts. Under `pytest` a broken check still
> shows as passed.

## Layout

```text
main.py                 the pipeline: collect, flag, format, deliver
config.yaml             teams, leagues, sources, keywords (no secrets)
errors.py               source health: what failed, what is blocked, what is idle
cache.py                JSON file cache (effectively unused, see Known issues)
models/event.py         the Event dataclass everything passes around
collectors/
  base.py               the interface every source implements
  local/                town calendars, estate sales; eventpage.py = shared parsing
  sports/               ESPN, standings, Sidearm, Walleye, two dormant football APIs
  esports/              PandaScore, start.gg, Liquipedia (dormant)
formatters/             email, web page, Telegram, AI summary
delivery/               gmail, telegram, ghpages
templates/              page.html, email.html (Jinja2)
scripts/                manual probes for when a source changes
.github/workflows/      digest.yml (daily), espn-probe.yml, local-probe.yml (manual)
```
