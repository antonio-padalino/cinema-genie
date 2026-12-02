# CLAUDE.md — cinema-genie

See [README.md](README.md) for what this tool does and how to run it — this file is the AI-agent-facing complement: decisions behind non-obvious code, and gotchas worth knowing before touching this repo again.

Personal deployment details (hosts, paths, how the live copy is synced) live in `CLAUDE.local.md`, which is gitignored and only exists on the maintainer's machine.

## History worth knowing

- This tool **originally emailed the digest via Gmail API**; that entire delivery mechanism (OAuth setup, `setup_gmail.py`, the Gmail-specific env vars) was deliberately ripped out in favor of local-file / nginx-served output. If you see any reference to email delivery in an old commit or a stale doc, it's dead history, not a feature to restore.
- The digest was originally organized cinema-by-cinema; it's now aggregated **by movie** (one entry per film, cinemas/showtimes nested underneath) — this was an explicit design choice, not an oversight, and shouldn't be "simplified" back to per-cinema listing.
- **Medeia Nimas**'s slug is `medeia-monumental-17541` — cinecartaz.publico.pt kept the venue's old name in the URL after a rename; the live page title is "Medeia Nimas" despite the slug. cinecartaz has no cinema directory/index page, only a search box — if adding another cinema in the future, that's the only way to find its slug, and always double check the resulting page title actually matches the cinema you meant, since a stale slug can silently point at the wrong (or a renamed) venue.

## Gotchas if you're modifying this

- `webbrowser.open()` in `main()` is wrapped in `try/except webbrowser.Error` — it's expected to fail silently on a headless server (no browser available), not a bug to "fix" by removing the guard.
- `deploy.sh`'s atomic-publish step does `mktemp` (defaults to mode `600`, owner-only) then `mv` — a `chmod 644` on the temp file **before** the move is load-bearing, or nginx's `www-data` user can't read the published file (a real 403 was hit and fixed this way). Don't remove it as "unnecessary."
- `deploy.sh` uses `flock` for concurrency safety between the daily systemd timer and the manual-refresh trigger — this only works on Linux; local testing on macOS will silently no-op the lock (no `flock` binary), which looks like a false "already running" skip. That's a platform gap in local testing, not an app bug.
- `get_omdb_api_key()`/TMDB enrichment degrade gracefully when the corresponding env var is unset (skips enrichment, logs it, digest still builds) — this is intentional, not an error path to make stricter.
- The venv has broken before (`pip` shebang pointing at a stale absolute path) after the project directory was renamed/moved. If `pip`/`venv/bin/python` starts failing mysteriously, recreate the venv from scratch (`rm -rf venv && python3 -m venv venv && venv/bin/pip install -r requirements.txt`) rather than trying to patch it.
