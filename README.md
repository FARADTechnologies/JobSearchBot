# JobSearchBot

A bot that scans **all active listings** on JobSearch.az and notifies the user on
Telegram about jobs matching their profile. Vision and roadmap: [VISION.md](VISION.md) ·
Technical architecture: [ARCHITECTURE.md](ARCHITECTURE.md)

## How it works

- **GitHub Actions** runs it 5 times a day (Baku 09/12/15/18/21) — no local machine
  is required.
- The scraper paginates the site's JSON API and pulls every live listing
  (with retry/backoff).
- Matches can be **applied to automatically**: where the employer published an
  address, the bot writes the letter and sends it from Gmail. Where applying means
  an external form or a phone call, it goes to a manual queue instead — see
  [Applying](#applying) below.
- There are two flows:
  - **Legacy (single user):** rule-based classification (`jobbot/classifier.py`) for
    the `TELEGRAM_CHAT_ID` in `.env`/Secrets.
  - **Phase 1 (multi-user, Supabase):** users send `/start` to the bot and upload a CV
    (PDF); each user receives matches based on their own profile. The listing corpus is
    shared across all users and is analyzed once, then cached.

## Setup (development)

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env   # fill in the values
.\.venv\Scripts\python.exe -m jobbot --dry-run
```

## Phase 1 setup (multi-user)

1. Create a Supabase project → run the contents of `supabase/migrations/001_init.sql`
   in the SQL Editor.
2. Add to `.env` (local) and GitHub Actions Secrets:
   - `SUPABASE_URL`, `SUPABASE_SECRET_KEY`
   - `GROQ_API_KEY` (optional — without it, the CV profile is extracted heuristically)
3. When the bot runs, it processes incoming `/start` + CV uploads on every cron cycle.

Privacy rule: **CVs are personal data** — they are only sent to providers that do not
train on the data (Groq/Cohere). Details: [ARCHITECTURE.md](ARCHITECTURE.md).

## Match quality

Keyword rules only narrow the listings down; an LLM then reads each candidate and
returns yes / maybe / no with a reason. If every model is out of quota the keyword
rules take over for alerts, but such a match is never applied to.

`python -m jobbot.evaluate` scores both on the labelled listings in
[`tests/golden_az.json`](tests/golden_az.json). `python -m unittest discover tests`
runs the offline checks. If a scrape returns almost nothing, the bot sends a
Telegram alert and the run fails instead of finishing green.

## Applying

Most Azerbaijan employers ask for nothing more than a mail: in a 100-listing
sample, **81%** published an application address, 18% pointed at an external form
and 2% gave only a phone number. The first group is work a program can finish; the
rest is not, and pretending otherwise would lose applications silently.

So each match goes into one of two lanes:

- **email** — the bot drafts a letter in the language of the listing (Azerbaijani,
  Russian or English), attaches the CV, and sends it from the user's Gmail.
- **manual** — an external form or a phone number. It waits in the queue with the
  link, the deadline and the reason, and the web UI is where it gets handled.

Letters wait for approval by default (`APPLY_AUTO_SEND=false`). `APPLY_MAX_PER_RUN`
caps how many can leave in one run, so a bad batch cannot become a hundred mails.

### The data stays private

The queue, the profile the letters are built from and the CV itself are personal
data, so they live in a **separate private repository** (`DATA_REPO`), never in this
one. The bot and the web UI both reach it through the GitHub Contents API, which is
compare-and-swap, so neither can overwrite the other. Every change is a commit,
which doubles as the application log.

Sending uses a Gmail **App Password** — mail-scoped, revocable on its own, and
never the account password.

### Web UI

[`webui/`](webui/) is a Streamlit app over the same queue: what needs a person,
what is waiting for approval, what was sent, and what failed. It runs for free on
Streamlit Community Cloud. See [webui/README.md](webui/README.md).

## GitHub Secrets (Actions)

| Secret | Required | Description |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | ✅ | BotFather token |
| `TELEGRAM_CHAT_ID` | ✅ | Legacy single-user chat id |
| `DATA_REPO_TOKEN` | For applying | Fine-grained PAT, Contents read/write on the private data repo |
| `GMAIL_ADDRESS` | For applying | Account the applications are sent from |
| `GMAIL_APP_PASSWORD` | For applying | App Password, not the account password |
| `SUPABASE_URL` | For Phase 1 | Project URL |
| `SUPABASE_SECRET_KEY` | For Phase 1 | service_role secret key |
| `GROQ_API_KEY` | optional | CV profile extraction (LLM) |
| `OPENAI_API_KEY` | optional | Legacy AI classification |

Non-secret settings go in Actions **variables**: `APPLY_ENABLED`, `APPLY_AUTO_SEND`,
`APPLY_MAX_PER_RUN`, `DATA_REPO`, `GMAIL_DISPLAY_NAME`.

## License

Licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE).
