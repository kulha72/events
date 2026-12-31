# Configuration

[← README](../README.md)

Two places, and they never mix:

```mermaid
flowchart LR
    c["config.yaml<br/>in git, public"] --> m["main.py"]
    s["GitHub repository secrets"] --> w["digest.yml env block"] --> m
    e[".env on your machine<br/>never committed"] --> m
```

**This repository is public. Never put a key in `config.yaml`.**

## Secrets

| Variable | For | Without it |
|---|---|---|
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | the Telegram message | message skipped |
| `GOOGLE_API_KEY` | the AI summary | no summary; reported as a failure |
| `PANDASCORE_API_KEY` | CS2 | no CS2 events |
| `STARTGG_API_KEY` | Smash | no Smash events |
| `GMAIL_APP_PASSWORD` | the email | email skipped (the current state) |
| `FOOTBALL_DATA_API_KEY`, `API_FOOTBALL_KEY` | dormant sources | nothing changes |

- **In production:** GitHub → Settings → Secrets and variables → Actions.
- **Locally:** `.env`. `.env.example` is missing the two Telegram variables and
  `GOOGLE_API_KEY`; add them yourself if you want them.
- **A brand-new secret needs two edits:** create it on GitHub *and* list it in
  the `env:` block of `.github/workflows/digest.yml`. Also add it to
  `_SECRET_ENV_VARS` in `errors.py` so it can never appear in an error message.

### Getting a Telegram bot and chat id

1. Message @BotFather, send `/newbot`, copy the token.
2. Send your new bot any message.
3. Open `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `chat.id`.

## config.yaml

| Setting | Does |
|---|---|
| `timezone` | how times are displayed |
| `lookahead_days` | how many days ahead to collect (7) |
| `local.sources` | switch each local calendar on or off |
| `sports.teams` | teams to follow |
| `sports.standings`, `playoffs`, `tours`, `tournaments` | other ESPN sections |
| `esports.games` | games, tiers and leagues |
| `ai_summary` | on or off, and the Gemini model |
| `quick_links` | the links on the page |
| `priority_rules` | what gets marked HIGH |
| `github_pages` | the link in Telegram, and where a local deploy pushes |
| `email.to`, `email.from` | placeholders today; must be real before turning email on |
| `email.send_time` | **nothing reads this.** The schedule is in `digest.yml` |
| `api_keys` | **nothing reads this.** Keys come from the environment |

## Recipes

### Add a team that ESPN covers

```mermaid
flowchart TD
    a["Find the team's page<br/>on espn.com"] --> b["Copy the id<br/>from the URL"]
    b --> c{"League in<br/>LEAGUE_MAP?"}
    c -- yes --> d["Add to sports.teams"]
    c -- no --> e["Add it to LEAGUE_MAP and<br/>SPORT_EMOJI in espn.py"] --> d
    d --> f["python main.py --dry-run"]
```

The id is the number in the team's address: `espn.com/nfl/team/_/id/9/...` is 9.

```yaml
    - name: "Lions"
      league: "nfl"
      espn_team_id: 8
      source: "espn"
```

Leagues already mapped: `nfl`, `mlb`, `nba`, `nhl`, `ncaaf`, `ncaamb`, `epl`,
`laliga`, `bundesliga`, `seriea`, `ligue1`, `mls`, `liga_betplay`,
`conmebol.libertadores`, `conmebol.sudamericana`, `uefa.champions`,
`uefa.europa`, `uefa.europa.conference`, `fifa.world`, `pga`.

For a soccer club that also plays in cups, add `extra_leagues: [...]`.

### Add standings for a league

Add `- league: "laliga"` under `sports.standings`. The league has to be in
`STANDINGS_LEAGUE_MAP` in `standings.py`. Use `group_by: "conference"` or
`"division"` to choose the grouping, and `conference_group` for one college
conference.

### Add an esports game

Uncomment one of the examples in `config.yaml`. League of Legends, VALORANT, CS2
and Dota 2 are already mapped in `pandascore.py`.

### Mark something as important

Add a word to `high_keywords`, or a pair of names to `rivalry_matchups`. Both
are plain text matches, ignoring case. Short keywords match inside longer words,
so keep them specific.

### Change when it runs

Edit the `cron` line in `.github/workflows/digest.yml`. It is in **UTC** and does
not follow daylight saving. See [Operations](OPERATIONS.md#the-schedule) for why
it runs late.

### Turn email on

1. In `config.yaml`, set `email.to` and `email.from` to real addresses. This is a
   public repository, so they will be visible to anyone.
2. Create a Gmail app password (Google Account → Security → App passwords).
3. Only then add it as the `GMAIL_APP_PASSWORD` secret.

Do it in that order. A password combined with the placeholder addresses makes
the login fail, which stops Telegram and the page deploy too.
