# Web UI

A Streamlit app over the application queue. It reads and writes the same private
data repository the bot does, so a letter approved here is the same record the
workflow sends.

## Running it locally

```
pip install -r webui/requirements.txt
streamlit run webui/app.py
```

With no `DATA_REPO` configured it falls back to the gitignored local store, which
is enough to see the layout but is not the shared queue.

## Hosting it for free

Streamlit Community Cloud serves it straight from this repository:

1. Sign in at share.streamlit.io with the GitHub account that owns this repo.
2. Create an app pointing at `webui/app.py` on `main`.
3. Under **Settings > Secrets**, paste the values from `.env.example`'s web UI
   block: `APP_PASSWORD`, `DATA_REPO`, `DATA_REPO_TOKEN`, `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`
   and `GMAIL_DISPLAY_NAME`.

`APP_PASSWORD` is a password you make up for this page (12 characters or more). An
app deployed from a public repository has a public address, so without it the page
refuses to open.

The code is public; the secrets and everything they reach are not.
