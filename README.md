# prothom-alo-fetch

Runs the Prothom Alo e-paper API fetch on a GitHub Actions runner (fresh IP,
no egress proxy) and uploads the fetched work dir as an artifact. The VM then
downloads the artifact and builds the EPUB from it.

- `fetch_epaper.py` — the VM builder with one change: the account token for
  the DIndex fallback page comes from the `PA_UEMAIL` repo secret (env var),
  never from the file. Stdlib only, no installs needed.
- `.github/workflows/fetch.yml` — workflow_dispatch only (measurement runs).
  The daily `cron: '5 0 * * *'` (06:05 Dhaka) schedule is added only after
  the user approves the runner as the production fetch path.

## Secrets

- `PA_UEMAIL` — the account token for the DIndex page fallback. Set via the
  API with a sealed-box encrypted value (see the Team RUNNER report).
  The primary path (`Home/GetAllpages`) needs no token; the secret only
  covers the DIndex fallback if GetAllpages fails.

## Handoff (VM side)

Download the artifact for a run, verify `report.json` (pages/articles/photos,
audit `missing_articles`/`missing_pictures` empty) and `raw.epub`, then run
the normal print pass + restyle + gates from that work dir.
