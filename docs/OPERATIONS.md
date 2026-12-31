# Operations

[← README](../README.md)

## A quick check

1. **Telegram:** a message arrived today. A "⚠️ Feed problems" block at the top
   lists anything wrong.
2. **The page:** <https://kulha72.github.io/events> shows today's date.
3. **Actions → Daily Digest:** the last run is green.

A green run does **not** mean every source worked. Failed sources are reported,
not fatal. To see the detail, open the run, then the "Run digest pipeline" step,
and scroll to `Source health:`.

## Something is wrong

```mermaid
flowchart LR
    S["Something is wrong"] --> A{"Did a run happen today?"}
    A -- no --> A1{"Is the workflow disabled<br/>on the Actions page?"}
    A1 -- yes --> A2["Click Enable workflow"]
    A1 -- no --> A3["Probably just late.<br/>Click Run workflow"]
    A -- yes --> B{"Is it green?"}
    B -- no --> B1{"Which step failed?"}
    B1 -- "Install" --> B2["A dependency changed.<br/>Read the pip or playwright error"]
    B1 -- "Run digest" --> B3["Telegram or email raised.<br/>Check that secret"]
    B1 -- "Deploy" --> B4["gh-pages push problem.<br/>Check workflow permissions"]
    B -- yes --> C{"What is missing?"}
    C -- "One source" --> D["See: fixing a source"]
    C -- "The Telegram message" --> E["Token or chat id not set"]
    C -- "The AI summary" --> F["GOOGLE_API_KEY, quota,<br/>or the model was retired"]
    C -- "The page is old" --> G["Settings, Pages:<br/>source must be gh-pages"]
```

## Reading source health

| Log line | Do something? |
|---|---|
| `FAIL espn (x3): 403 ...` | Yes. Something raised or refused |
| `SUSPECT annarbor: ...` | Yes. The page loaded but its format wasn't recognised |
| `EMPTY ...` | Look. Zero events and no reason given |
| `blocked ...` | Maybe. The site refuses GitHub's servers; often no code fix exists |
| `DEGRADED ...` | Not yet. It works, but through a fallback |
| `idle ...`, `not configured ...` | No. Expected |

## Fixing a source

```mermaid
flowchart TD
    A["Source returns nothing"] --> B["Open the site in your browser"]
    B --> C{"Are there events on it?"}
    C -- no --> D["Nothing to fix"]
    C -- yes --> E["Run locally:<br/>python main.py --dry-run"]
    E --> F{"Works on your machine?"}
    F -- yes --> G["The site blocks GitHub's servers"]
    G --> G1["Find another feed: RSS, .ics,<br/>library or city calendar"]
    G --> G2["Or run the digest at home"]
    F -- no --> H["The site changed"]
    H --> I["Run Local Sources Probe or<br/>ESPN Probe from the Actions tab"]
    I --> J["Update selectors or the URL<br/>in that collector"]
    J --> K["Add a test using the new markup"]
```

To try one collector on its own:

```bash
python - <<'PY'
import yaml
from datetime import date
from collectors.local.adrian import AdrianCollector
import errors

config = yaml.safe_load(open("config.yaml"))
for e in AdrianCollector(config).collect(date.today(), 7):
    print(e.start, e.all_day, e.title, "|", e.location)
print(errors.summary())
PY
```

### Probes

| Tool | Run it | Shows |
|---|---|---|
| Local Sources Probe | Actions tab, or `python scripts/local_probe.py collect` | what each town site really serves to a runner |
| One site | `python scripts/local_probe.py tecumseh` (or `adrian`, `annarbor`, `tca`) | endpoints, structured data, markup |
| ESPN Probe | Actions tab, or `python scripts/espn_probe.py` | which request headers ESPN accepts |

Probes deliver nothing and are safe to run at any time.

## The schedule

`digest.yml` asks for 08:00 UTC (3 AM Eastern in winter, 4 AM in summer). GitHub
runs scheduled jobs when it has capacity, and in December 2026 most runs really
started between about 13:50 and 18:40 UTC, which is late morning to early
afternoon Eastern.

If you need it on time:

```mermaid
flowchart LR
    A["Need it by breakfast"] --> B["Schedule it earlier and off the hour,<br/>e.g. 23 5 * * *"]
    A --> C["Trigger the workflow from an outside<br/>scheduler with the GitHub API"]
    A --> D["Run it from cron on a home machine"]
```

Running at home also gets around sites that block GitHub's servers. There,
`python main.py` without `--no-deploy` pushes the page itself and needs git
push access.

**GitHub switches off scheduled workflows in public repositories after 60 days
without repository activity.** If the digest stops one day and nothing failed,
look for an "Enable workflow" button on the Actions page.

## Routine jobs

| When | What |
|---|---|
| Monthly | Read `Source health` in one run. Look for new `DEGRADED` lines |
| Each season | Check teams, playoffs and standings in `config.yaml` |
| Yearly | Bump the Python version and Actions versions in all three workflows |
| When a key leaks | Revoke it at the provider first, then replace the GitHub secret |

### Updating dependencies

```bash
pip install -U -r requirements.txt
for t in test_*.py; do python "$t" || break; done
python main.py --dry-run
```

Check the AI summary in particular: `ai_summary.py` pins the Gemini API version
to `v1beta` because a library upgrade once broke it.

## Undoing a bad deploy

The page is rebuilt from scratch every run, so fix or revert the commit on `main`
and click **Run workflow**. To restore an old page by hand, revert the latest
commit on the `gh-pages` branch.
