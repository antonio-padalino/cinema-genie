# cinema-genie 🎬

A weekly "what's on" page for Lisbon cinemas: one entry per film, with every cinema and showtime underneath.

It scrapes [cinecartaz.publico.pt](https://cinecartaz.publico.pt) for showtimes across Lisbon cinemas and builds an HTML digest, aggregated at the movie level (one entry per film, with all its cinemas and session times underneath), enriched with posters/synopsis from TMDB and ratings from OMDb.

## Cinemas covered

UCI El Corte Inglés, NOS Colombo, NOS Vasco da Gama, Cinema Ideal, Cinemateca Portuguesa, Cinema Fernando Lopes, Cinema City Alvalade, Cinema City Campo Pequeno, Medeia Nimas.

## Running it standalone

This works as a plain local tool — clone it anywhere, no web server required:

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
./run.sh
```

`run.sh` runs the scraper and writes `digest_preview.html` in the project directory, opening it in your browser if one's available (it no-ops quietly on a headless machine). That's the entire dependency graph — `requests`, `beautifulsoup4`, `lxml`. The page's styling (`theme.css`) is inlined into the output, so the file works anywhere on its own.

Optionally, add a `.env` file to enable enrichment:

```
TMDB_API_KEY=your-themoviedb-key
OMDB_API_KEY=your-omdbapi-key
```

Without these, the digest still generates fine — just without posters, original titles, synopses, or IMDb scores.

## Publishing to a web server (optional layer)

`deploy.sh` is a separate, optional layer on top of the above — it runs the scraper and then atomically publishes the result into a directory served by something like nginx:

```bash
./deploy.sh
```

By default it publishes to `/var/www/html/cinema-genie/now_screening.html`. Override with `CINEMA_GENIE_DEPLOY_PATH` (in `.env` or the environment) if you want a different location:

```
CINEMA_GENIE_DEPLOY_PATH=/srv/www/mysite/cinema.html
```

The target directory must already exist and be writable by the user running the script — `deploy.sh` checks this upfront and fails with a clear message rather than a cryptic one if it isn't. The move itself is atomic (temp file + `mv` on the same filesystem), so a web server never serves a half-written file.

The digest page also has a "🔄 Refresh now" button — see `trigger_server.py` below for what makes that work.

## Automating it on a server (Raspberry Pi setup)

The `systemd/` directory has the units used for the always-on deployment:

- **`cinema-genie-deploy.timer`** — runs `deploy.sh` daily at 05:00 (`Persistent=true`, so a missed run due to downtime fires on next boot).
- **`cinema-genie-deploy.service`** — the oneshot service the timer triggers.
- **`cinema-genie-trigger.service`** — a tiny stdlib-only HTTP listener (`trigger_server.py`) bound to `127.0.0.1:8787`, which the digest page's "Refresh now" button calls (via an nginx proxy) to trigger an on-demand deploy. `deploy.sh` uses `flock` internally, so the timer and a manual trigger can never run concurrently regardless of which one starts it.

The units use placeholders: replace `YOUR_USER` and `/path/to/cinema-genie` with your user and clone location first. Then, on a systemd-based Linux host:

```bash
sudo cp systemd/*.service systemd/*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now cinema-genie-deploy.timer
sudo systemctl enable --now cinema-genie-trigger.service
```

If you're using the manual-refresh button, add these to your nginx server block (proxying to the trigger listener):

```nginx
location /cinema-genie/refresh {
    proxy_pass http://127.0.0.1:8787/refresh;
}
location /cinema-genie/status {
    proxy_pass http://127.0.0.1:8787/status;
}
```

The button only appears when the page is served over HTTP; it's hidden when you open the file locally.

None of this — `trigger_server.py`, the systemd units, or the nginx config — is required for basic use. They only matter if you're replicating the always-on, auto-refreshing deployment; a plain clone-and-`run.sh` doesn't touch any of it.

## Adapting it to another city

cinecartaz.publico.pt covers all of Portugal. Swap the `CINEMAS` list at the top of `cinema_digest.py` for the venues you care about; each slug is the last part of the cinema's page URL on cinecartaz (search for the cinema there, open its page, and copy the slug).

## License

[MIT](LICENSE). Showtimes come from cinecartaz.publico.pt, movie data from [TMDB](https://www.themoviedb.org) and [OMDb](https://www.omdbapi.com). This product uses the TMDB API but is not endorsed or certified by TMDB.
