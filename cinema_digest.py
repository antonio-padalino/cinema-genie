#!/usr/bin/env python3
"""
cinema_digest.py — Scrapes Lisbon cinema showtimes from cinecartaz.publico.pt
and builds a weekly HTML digest, aggregated at the movie level.

Optional environment variables:
  TMDB_API_KEY          — themoviedb.org API key (posters, original titles, synopsis)
  OMDB_API_KEY          — omdbapi.com API key (IMDb scores)
"""

import html
import os
import re
import logging
import time
import webbrowser
from datetime import date, datetime, timedelta

import requests
from bs4 import BeautifulSoup

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
log = logging.getLogger(__name__)

BASE_URL = "https://cinecartaz.publico.pt"
TMDB_API_BASE = "https://api.themoviedb.org/3"
TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p/w300"
OMDB_API_BASE = "https://www.omdbapi.com"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

CINEMAS = [
    {"name": "UCI El Corte Inglés", "slug": "uci-cinemas---el-corte-ingles-54418"},
    {"name": "NOS Colombo", "slug": "zon-lusomundo-colombo-17538"},
    {"name": "NOS Vasco da Gama", "slug": "zon-lusomundo-vasco-da-gama-17586"},
    {"name": "Cinema Ideal", "slug": "cine-paraiso-17714"},
    {"name": "Cinemateca Portuguesa", "slug": "cinemateca-portuguesa-17536"},
    {"name": "Cinema Fernando Lopes", "slug": "universidade-lusofona-de-humanidades-e-tecnologias-270072"},
    {"name": "Cinema City Alvalade", "slug": "cinemacity-classic-alvalade-221112"},
    {"name": "Cinema City Campo Pequeno", "slug": "cinemacity-campo-pequeno-169327"},
    {"name": "Medeia Nimas", "slug": "medeia-monumental-17541"},
]

# Portuguese day abbreviations used on the site
PT_DAY_LABELS = {
    "2ª": "Mon",
    "3ª": "Tue",
    "4ª": "Wed",
    "5ª": "Thu",
    "6ª": "Fri",
    "Sab.": "Sat",
    "Dom.": "Sun",
}


# ---------------------------------------------------------------------------
# Scraping
# ---------------------------------------------------------------------------

def scrape_cinema(cinema: dict) -> list[dict]:
    """Fetch and parse the cinema page. Returns a list of movie dicts."""
    url = f"{BASE_URL}/cinema/{cinema['slug']}"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=30)
        resp.raise_for_status()
    except requests.RequestException as exc:
        log.error("Failed to fetch %s: %s", cinema["name"], exc)
        return []

    soup = BeautifulSoup(resp.text, "lxml")
    movies = []

    for card in soup.select(".movie-card"):
        title_el = card.select_one(".movie-card__title")
        if not title_el:
            continue

        title = title_el.get_text(strip=True)
        link_el = card.select_one("a.block-link")
        movie_url = BASE_URL + link_el["href"] if link_el and link_el.get("href") else ""

        info: dict[str, str] = {}
        sessions_raw = ""
        sessions_by_day: dict[str, str] = {}

        for p in card.select(".movie-card__info p"):
            bold = p.find("b")
            if not bold:
                # Bare text — usually rating like "M/12"
                txt = p.get_text(strip=True)
                if txt:
                    info.setdefault("rating", txt)
                continue

            label = bold.get_text(strip=True).rstrip(":")

            if label == "Sessões":
                sessions_raw, sessions_by_day = _parse_sessions_paragraph(p)
            else:
                # Grab text after the first <b> by joining sibling nodes
                parts = []
                for sibling in bold.next_siblings:
                    text = sibling.get_text(strip=True) if hasattr(sibling, "get_text") else str(sibling).strip()
                    if text:
                        parts.append(text)
                info[label] = " ".join(parts).lstrip(": ").strip()

        movies.append(
            {
                "title": title,
                "url": movie_url,
                "director": info.get("De", ""),
                "cast": info.get("Com", ""),
                "rating": info.get("rating", ""),
                "sessions_raw": sessions_raw,
                "sessions_by_day": sessions_by_day,
            }
        )

    log.info("%-30s — %d film(s)", cinema["name"], len(movies))
    return movies


def _parse_sessions_paragraph(p) -> tuple[str, dict[str, str]]:
    """
    Parse a <p> element whose first <b> is 'Sessões:'.

    The remaining content alternates between bold day-labels and plain text
    containing the actual showtime strings:

        <b>5ª 6ª Sab. Dom. 2ª 3ª</b>: 13h20, 15h50, 18h40, 21h20
        <b>4ª</b>: 13h20, 16h20, 18h50, 21h20

    Returns:
        (raw_text, {day_key: times_string})
    """
    by_day: dict[str, str] = {}
    raw_parts: list[str] = []

    current_days: list[str] = []
    current_times: list[str] = []

    def _flush():
        if current_days and current_times:
            times_str = "".join(current_times).lstrip(": ").strip()
            for d in current_days:
                by_day[d] = times_str

    for child in p.children:
        if getattr(child, "name", None) == "b":
            label = child.get_text(strip=True).rstrip(":")
            if label == "Sessões":
                continue
            # New day group — flush previous
            _flush()
            current_days = label.split()
            current_times = []
            raw_parts.append(f"**{label}**")
        else:
            text = str(child)
            current_times.append(text)
            raw_parts.append(text)

    _flush()
    return "".join(raw_parts).strip(), by_day


# ---------------------------------------------------------------------------
# HTML rendering
# ---------------------------------------------------------------------------

def _count_screenings(showings: list[dict]) -> int:
    """Count total individual time slots across all cinemas and days."""
    total = 0
    for showing in showings:
        for times in showing["sessions_by_day"].values():
            total += len([t for t in times.split(",") if t.strip()])
    return total


def _aggregate_by_movie(
    all_data: list[tuple[dict, list[dict]]],
) -> list[dict]:
    """
    Pivot from cinema-centric to movie-centric.

    Returns a list of movie dicts sorted by number of screenings (most popular first),
    each with an extra 'showings' key:
        showings: [{"cinema": ..., "sessions_by_day": ..., "sessions_raw": ..., "url": ...}]
    TMDB/OMDb fields are initialised to empty and filled later by _enrich_with_tmdb().
    """
    movies_map: dict[str, dict] = {}

    for cinema, movies in all_data:
        for m in movies:
            title = m["title"]
            if title not in movies_map:
                movies_map[title] = {
                    "title": title,
                    "director": m["director"],
                    "cast": m["cast"],
                    "rating": m["rating"],
                    "showings": [],
                    # enriched later
                    "english_title": "",
                    "poster_url": "",
                    "overview": "",
                    "imdb_score": "",
                    "imdb_id": "",
                }
            movies_map[title]["showings"].append(
                {
                    "cinema": cinema,
                    "sessions_by_day": m["sessions_by_day"],
                    "sessions_raw": m["sessions_raw"],
                    "url": m["url"],
                }
            )

    for movie in movies_map.values():
        movie["screening_count"] = _count_screenings(movie["showings"])

    return sorted(movies_map.values(), key=lambda x: x["screening_count"], reverse=True)


def _enrich_with_tmdb(movies: list[dict]) -> None:
    """
    Mutates each movie dict in-place with TMDB + OMDb data.
    Silently skips if the respective API key env var is not set.
    """
    tmdb_key = os.environ.get("TMDB_API_KEY")
    omdb_key = os.environ.get("OMDB_API_KEY")

    if not tmdb_key:
        log.info("TMDB_API_KEY not set — skipping poster/metadata enrichment")
        return

    # Quick connectivity check for both APIs before processing all movies
    try:
        r = requests.get(
            f"{TMDB_API_BASE}/configuration",
            params={"api_key": tmdb_key},
            timeout=10,
        )
        r.raise_for_status()
        log.info("TMDB API ✓")
    except Exception as exc:
        log.error("TMDB API ✗ — %s", exc)
        return

    if omdb_key:
        try:
            r = requests.get(
                OMDB_API_BASE,
                params={"apikey": omdb_key, "i": "tt0111161"},  # The Shawshank Redemption
                timeout=10,
            )
            r.raise_for_status()
            if r.json().get("Response") == "True":
                log.info("OMDb API ✓")
            else:
                log.error("OMDb API ✗ — %s", r.json().get("Error", "unexpected response"))
        except Exception as exc:
            log.error("OMDb API ✗ — %s", exc)

    for movie in movies:
        try:
            # 1. Find the movie on TMDB.
            # Strategy A: title search (Portuguese, then English).
            # Only accept the result if it has a poster — stub TMDB entries with no
            # poster are often mismatches that the director fallback resolves better.
            tmdb_id = None
            for lang in ("pt-PT", "en-US"):
                search = requests.get(
                    f"{TMDB_API_BASE}/search/movie",
                    params={"api_key": tmdb_key, "query": movie["title"], "language": lang},
                    timeout=10,
                )
                search.raise_for_status()
                results = search.json().get("results", [])
                if results and results[0].get("poster_path"):
                    tmdb_id = results[0]["id"]
                    break

            # Strategy B: director filmography lookup (handles untranslated PT titles
            # and stub entries with no poster from strategy A).
            if not tmdb_id and movie.get("director"):
                director_name = movie["director"].split(",")[0].strip()
                ps = requests.get(
                    f"{TMDB_API_BASE}/search/person",
                    params={"api_key": tmdb_key, "query": director_name},
                    timeout=10,
                )
                ps.raise_for_status()
                persons = ps.json().get("results", [])
                if persons:
                    person_id = persons[0]["id"]
                    credits = requests.get(
                        f"{TMDB_API_BASE}/person/{person_id}/movie_credits",
                        params={"api_key": tmdb_key},
                        timeout=10,
                    )
                    credits.raise_for_status()
                    cutoff = date.today() - timedelta(days=548)  # ~18 months
                    recent = [
                        c for c in credits.json().get("crew", [])
                        if c.get("job") == "Director"
                        and c.get("release_date", "") >= cutoff.isoformat()
                    ]
                    if len(recent) == 1:
                        tmdb_id = recent[0]["id"]
                    elif len(recent) > 1:
                        # pick the most recent
                        recent.sort(key=lambda c: c.get("release_date", ""), reverse=True)
                        tmdb_id = recent[0]["id"]

            if not tmdb_id:
                log.debug("TMDB: no match for '%s'", movie["title"])
                continue

            # 2. Fetch English details — `title` is the English release title,
            #    `original_title` is the native-language title (which we don't use).
            details = requests.get(
                f"{TMDB_API_BASE}/movie/{tmdb_id}",
                params={"api_key": tmdb_key, "language": "en-US"},
                timeout=10,
            )
            details.raise_for_status()
            d = details.json()

            movie["english_title"] = d.get("title", "")
            movie["overview"] = d.get("overview", "")
            movie["imdb_id"] = d.get("imdb_id", "")
            if d.get("poster_path"):
                movie["poster_url"] = f"{TMDB_IMAGE_BASE}{d['poster_path']}"

            # 3. IMDb score via OMDb
            if omdb_key and movie["imdb_id"]:
                omdb = requests.get(
                    OMDB_API_BASE,
                    params={"apikey": omdb_key, "i": movie["imdb_id"]},
                    timeout=10,
                )
                omdb.raise_for_status()
                od = omdb.json()
                if od.get("imdbRating") and od["imdbRating"] != "N/A":
                    movie["imdb_score"] = od["imdbRating"]

            time.sleep(0.05)  # stay well within TMDB's 50 req/s limit

        except Exception as exc:
            log.warning("Enrichment failed for '%s': %s", movie["title"], exc)


def _week_range() -> tuple[date, date]:
    today = date.today()
    # Start from this Monday
    monday = today - timedelta(days=today.weekday())
    sunday = monday + timedelta(days=6)
    return monday, sunday


def _format_sessions_html(sessions_by_day: dict[str, str], sessions_raw: str) -> str:
    """Format sessions as a compact HTML string."""
    if not sessions_by_day and not sessions_raw:
        return "<em>No sessions found</em>"

    if sessions_by_day:
        parts = []
        # Ordered week days
        day_order = ["2ª", "3ª", "4ª", "5ª", "6ª", "Sab.", "Dom."]
        rendered = set()
        # Group consecutive days with identical schedules
        for day in day_order:
            if day in sessions_by_day and day not in rendered:
                times = sessions_by_day[day]
                # Find all days sharing this exact schedule
                same = [d for d in day_order if sessions_by_day.get(d) == times and d not in rendered]
                day_label = " ".join(same)
                rendered.update(same)
                # Translate to EN abbreviations
                en_labels = [PT_DAY_LABELS.get(d, d) for d in same]
                parts.append(
                    f"<span class='day-label'>{'/'.join(en_labels)}</span>"
                    f"<span class='sep'>•</span>"
                    f"<span class='times'>{_e(_clean_times(times))}</span>"
                )
        return "<br>".join(parts)

    # Fallback: render raw text, translating PT abbreviations
    txt = sessions_raw
    for pt, en in PT_DAY_LABELS.items():
        txt = txt.replace(f"**{pt}**", f"<b>{en}</b>")
    return txt


def _clean_times(times_str: str) -> str:
    """Remove leading colon/whitespace from a raw times string."""
    return times_str.lstrip(": ").strip()


THEME_CSS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "theme.css")


def _e(value: str) -> str:
    """HTML-escape scraped/API text before it goes into the page."""
    return html.escape(value or "", quote=True)


def build_html_digest(movies: list[dict]) -> str:
    """Build the HTML digest from a pre-aggregated, pre-enriched movie list."""
    # theme.css is inlined so the page is styled even when opened as a local
    # file; a server copy at /shared/theme.css (if any) loads after it and wins.
    with open(THEME_CSS_PATH, encoding="utf-8") as f:
        theme_css = f.read()
    monday, sunday = _week_range()
    week_label = f"{monday.strftime('%d %b')} – {sunday.strftime('%d %b %Y')}"
    generated_at = datetime.now().strftime("%d %b %Y, %H:%M")

    movie_blocks = []
    for movie in movies:
        # --- Titles ---
        display_title = _e(movie["english_title"] if movie["english_title"] else movie["title"])
        pt_subtitle = (
            f"<div class='pt-title'>{_e(movie['title'])}</div>"
            if movie["english_title"] and movie["english_title"].lower() != movie["title"].lower()
            else ""
        )

        # --- Badges ---
        rating = f"<span class='badge'>{_e(movie['rating'])}</span>" if movie["rating"] else ""
        if movie.get("imdb_score"):
            score_html = (
                f'<a href="https://www.imdb.com/title/{movie["imdb_id"]}/" class="badge warn" target="_blank">'
                f'IMDb ★ {movie["imdb_score"]}</a>'
                if movie.get("imdb_id")
                else f"<span class='badge warn'>IMDb ★ {movie['imdb_score']}</span>"
            )
        else:
            score_html = ""

        # --- Meta ---
        director = f"<div class='meta'>Dir: {_e(movie['director'])}</div>" if movie["director"] else ""
        cast = f"<div class='meta'>With: {_e(movie['cast'])}</div>" if movie["cast"] else ""
        overview = f"<div class='overview'>{_e(movie['overview'])}</div>" if movie.get("overview") else ""

        # --- Poster ---
        if movie.get("poster_url"):
            poster_html = f'<div class="poster"><img src="{_e(movie["poster_url"])}" alt="{display_title} poster" loading="lazy"></div>'
        else:
            poster_html = '<div class="poster"><div class="poster-placeholder"></div></div>'

        # --- Cinema rows ---
        cinema_rows = []
        for showing in movie["showings"]:
            cinema = showing["cinema"]
            cinema_page_url = f"{BASE_URL}/cinema/{cinema['slug']}"
            sessions_html = _format_sessions_html(showing["sessions_by_day"], showing["sessions_raw"])
            cinema_rows.append(
                f"""<div class="cinema-row">
                  <a href="{cinema_page_url}" class="cinema-link">{cinema['name']}</a>
                  <div class="sessions">{sessions_html}</div>
                </div>"""
            )

        movie_blocks.append(
            f"""<section class="card movie-block">
  <div class="movie-inner">
    {poster_html}
    <div class="movie-content">
      <div class="movie-header">
        <span class="title">{display_title}</span>
        <span class="badges">{score_html}{rating}</span>
      </div>
      {pt_subtitle}
      {director}
      {cast}
      {overview}
    </div>
  </div>
  <div class="cinemas-list">{"".join(cinema_rows)}</div>
</section>"""
        )

    all_blocks = "\n".join(movie_blocks)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Lisbon Cinema Digest — {week_label}</title>
<link rel="icon" type="image/png" sizes="32x32" href="favicon-32x32.png">
<link rel="icon" type="image/png" sizes="16x16" href="favicon-16x16.png">
<link rel="apple-touch-icon" sizes="180x180" href="apple-touch-icon.png">
<link rel="shortcut icon" href="favicon.ico">
<style>
{theme_css}
</style>
<link rel="stylesheet" href="/shared/theme.css">
<style>
  /* Digest-specific layout only — colors/typography/spacing come from theme.css */
  .movie-inner {{ display: flex; gap: 14px; align-items: flex-start; }}
  .poster {{ flex: 0 0 100px; }}
  .poster img {{ width: 100px; border-radius: var(--radius-sm); display: block; }}
  .poster-placeholder {{
    width: 100px;
    height: 150px;
    border-radius: var(--radius-sm);
    background: var(--surface-2);
  }}
  .movie-content {{ flex: 1; min-width: 0; }}
  .movie-header {{
    display: flex;
    align-items: baseline;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 4px;
  }}
  .title {{ font-size: 15px; font-weight: 700; color: #fff; }}
  .badges {{ display: flex; gap: 5px; align-items: center; flex-shrink: 0; }}
  a.badge {{ text-decoration: none; }}
  .pt-title {{ font-size: 11px; color: var(--text-faint); margin-bottom: 3px; font-style: italic; }}
  .meta {{ font-size: 11px; color: var(--text-muted); margin-bottom: 2px; }}
  .overview {{
    font-size: 11px;
    color: var(--text-muted);
    margin: 5px 0 0;
    line-height: 1.45;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }}
  .cinemas-list {{ margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--border); }}
  .cinema-row {{ border-top: 1px solid var(--border); padding: 6px 0; }}
  .cinema-row:first-child {{ border-top: none; padding-top: 0; }}
  a.cinema-link {{
    font-size: 12px;
    font-weight: 600;
    text-decoration: none;
    display: block;
    margin-bottom: 3px;
  }}
  a.cinema-link:hover {{ text-decoration: underline; }}
  .sessions {{ font-size: 11px; color: var(--text-muted); padding-left: 2px; }}
  .day-label {{ font-weight: 600; color: var(--warn); }}
  .sep {{ color: var(--text-faint); margin: 0 6px; }}
  .times {{ color: var(--text); }}
  .refresh-row {{ display: flex; align-items: center; gap: 8px; margin-top: 8px; }}
  #refresh-status {{ font-size: 12px; color: var(--text-muted); }}
  @media (max-width: 480px) {{
    .movie-inner {{ gap: 10px; }}
    .poster {{ flex-basis: 76px; }}
    .poster img {{ width: 76px; }}
    .poster-placeholder {{ width: 76px; height: 114px; }}
    .title {{ font-size: 14px; }}
  }}
</style>
</head>
<body>
<div class="wrapper">
  <header class="page-header">
    <h1>🎬 Lisbon Cinema Digest</h1>
    <p>Week of {week_label}</p>
    <p class="muted">Source: <a href="{BASE_URL}">cinecartaz.publico.pt</a></p>
    <p class="faint">Last updated: {generated_at}</p>
    <div class="refresh-row">
      <button id="refresh-btn" class="btn" onclick="triggerRefresh()">🔄 Refresh now</button>
      <span id="refresh-status"></span>
    </div>
  </header>
  {all_blocks}
  <footer class="page-footer">
    Generated by cinema-genie &nbsp;·&nbsp;
    <a href="{BASE_URL}">cinecartaz.publico.pt</a>
  </footer>
</div>
<script>
// The refresh button needs trigger_server.py behind a web server; hide it for local files.
if (!location.protocol.startsWith('http')) document.querySelector('.refresh-row').remove();

async function triggerRefresh() {{
  const btn = document.getElementById('refresh-btn');
  const status = document.getElementById('refresh-status');
  btn.disabled = true;
  status.textContent = 'Refreshing…';
  try {{
    const res = await fetch('/cinema-genie/refresh');
    const data = await res.json();
    if (data.status === 'cooldown') {{
      status.textContent = 'Just refreshed — try again in a bit.';
      btn.disabled = false;
      return;
    }}
    pollStatus();
  }} catch (e) {{
    status.textContent = 'Could not reach refresh service.';
    btn.disabled = false;
  }}
}}

function pollStatus() {{
  const status = document.getElementById('refresh-status');
  const interval = setInterval(async () => {{
    try {{
      const res = await fetch('/cinema-genie/status');
      const data = await res.json();
      if (!data.running) {{
        clearInterval(interval);
        if (data.last_result === 'ok') {{
          status.textContent = 'Done! Reloading…';
          setTimeout(() => location.reload(), 1000);
        }} else {{
          status.textContent = 'Refresh failed — check server logs.';
          document.getElementById('refresh-btn').disabled = false;
        }}
      }}
    }} catch (e) {{
      clearInterval(interval);
      status.textContent = 'Lost connection to refresh service.';
      document.getElementById('refresh-btn').disabled = false;
    }}
  }}, 2000);
}}
</script>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    all_data: list[tuple[dict, list[dict]]] = []
    for cinema in CINEMAS:
        movies = scrape_cinema(cinema)
        all_data.append((cinema, movies))

    movies = _aggregate_by_movie(all_data)
    _enrich_with_tmdb(movies)

    html_body = build_html_digest(movies)

    output_path = os.path.abspath("digest_preview.html")
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html_body)
    log.info("HTML saved to %s", output_path)

    try:
        webbrowser.open(f"file://{output_path}")
    except webbrowser.Error:
        pass  # No browser available (e.g. running headless on a server)


if __name__ == "__main__":
    main()
