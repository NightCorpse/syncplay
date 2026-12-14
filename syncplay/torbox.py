"""Server-side catalog and cached sources, adapted from NightlyCinema's TorBox integration.

TMDB and Kitsu supply the catalog and season grouping. IMDb ratings come from
Agregarr with Cinemeta fallback. Torrentio credential-bearing URLs stay on the
server; the playlist stores only stable references to its source database.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import re
import secrets
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from pathlib import Path

from syncplay.constants import MAX_FILENAME_LENGTH

TMDB = "https://api.themoviedb.org/3"
IMAGES = "https://image.tmdb.org/t/p/"
TORRENTIO = "https://torrentio.strem.fun"
KITSU = "https://anime-kitsu.strem.fun"
KITSU_TTL = 30 * 60
ARM = "https://arm.haglund.dev/api/v2/themoviedb"  # TMDB id -> its Kitsu entries (anime seasons)
KITSU_API = "https://kitsu.io/api/edge/anime"      # a Kitsu entry's episode count
ANIME_TTL = 6 * 60 * 60
CINEMETA = "https://v3-cinemeta.strem.io"
AGREGARR = "https://api.agregarr.org/api/ratings"
RATINGS_TTL = 6 * 60 * 60
TORRENTIO_OPTIONS = "language=portuguese,japanese"
LANGUAGE = "pt-BR"
MAX_RESULTS = 20
PICK_TTL = 2 * 60 * 60
UHD = re.compile(r"\b(4k|2160p|uhd)\b", re.I)  # 4K sources are left out (the live is 1080p)
RESOLUTION = re.compile(r"\b(\d{3,4}p|4k)\b", re.I)
BELOW_4K = re.compile(r"\b(1440|1080|720|576|480|360)p\b", re.I)
USER_AGENT = "Syncplay"

_picks = {}   # token -> {"url", "info", "time"}
_imdb = {}    # (kind, tmdb id) -> imdb id
_found = {}   # imdb id -> {"movie": tmdb ids, "series": tmdb ids} (TMDB find)
_kitsu = {}   # kitsu id -> (time, meta)
_cinemeta = {}      # (kind, imdb id) -> (time, meta or None)
_agregarr = {}      # imdb id -> (time, rating or None)
_episode_imdb = {}  # (tmdb tv id, season, episode) -> imdb id or None
_anime = {}         # tmdb tv id -> (time, anime seasons or None)
_kitsu_counts = {}  # kitsu id -> (time, episode count or None)
_lock = threading.Lock()


class TorBoxError(RuntimeError):
    pass


def _keys():
    return (os.environ.get("TMDB_API_KEY", ""), os.environ.get("TORBOX_API_KEY", ""),
            os.environ.get("TORRENTIO_OPTIONS", TORRENTIO_OPTIONS))


def isConfigured():
    return all(_keys()[:2])


# ------------------------------------------------------------------- http
def _get(url, timeout=15, accept="application/json"):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())


def _tmdb(path, **params):
    key = _keys()[0]
    if not key:
        raise TorBoxError("Busca no TorBox indisponível: falta TMDB_API_KEY no .env.")
    query = urllib.parse.urlencode({"api_key": key, "language": LANGUAGE, **params})
    try:
        return _get(f"{TMDB}/{path}?{query}")
    except urllib.error.HTTPError as error:
        raise TorBoxError(f"TMDB respondeu {error.code}.") from None
    except (OSError, ValueError):
        raise TorBoxError("TMDB não respondeu. Tente de novo.") from None


def is_kitsu(media_id):
    return str(media_id).startswith("kitsu:")


def _image(path, size):
    if not path:
        return None
    return path if str(path).startswith("https://") else f"{IMAGES}{size}{path}"


def _with_images(items, field, size):
    for item in items:
        item["thumb"] = _image(item.pop(field), size)
    return items


# ----------------------------------------------------------------- search
def _year(date):
    return (date or "")[:4] or None


def _entry(kind, data):
    title = data.get("title") or data.get("name") or data.get("original_title") or data.get("original_name") or "?"
    return {"kind": kind, "id": data["id"], "title": title,
            "year": _year(data.get("release_date") or data.get("first_air_date")),
            "rating": round(data["vote_average"], 1) if data.get("vote_count") else None, "ratingSource": "tmdb",
            "overview": data.get("overview") or "", "poster": data.get("poster_path")}


def _kitsu_entry(meta):
    rating = meta.get("imdbRating")
    try:
        rating = round(float(rating), 1) if rating else None
    except ValueError:
        rating = None
    return {"kind": "movie" if meta.get("type") == "movie" else "series", "id": meta["id"],
            "title": meta.get("name") or "?", "year": _year(str(meta.get("releaseInfo") or meta.get("year") or "")),
            "rating": rating, "ratingSource": "imdb", "overview": meta.get("description") or "",
            "poster": meta.get("poster"), "imdb": meta.get("imdb_id")}


def _kitsu_search(query):
    """Anime Kitsu catalog search (movies included); [] when the addon is down."""
    try:
        data = _get(f"{KITSU}/catalog/series/kitsu-anime-list/search={urllib.parse.quote(query)}.json", timeout=15)
    except (OSError, ValueError):
        return []
    return [_kitsu_entry(m) for m in data.get("metas", []) if is_kitsu(m.get("id"))]


def _tmdb_ids(imdb):
    """TMDB ids of an IMDb title: {"movie": {...}, "series": {...}} (cached)."""
    if imdb not in _found:
        try:
            data = _tmdb(f"find/{imdb}", external_source="imdb_id")
        except TorBoxError:
            return {"movie": set(), "series": set()}
        _found[imdb] = {"movie": {m["id"] for m in data.get("movie_results", [])},
                        "series": {t["id"] for t in data.get("tv_results", [])}}
    return _found[imdb]


def search(query):
    """{"movies": [...], "series": [...]}: TMDB (relevance order) then Kitsu's anime that TMDB
    did not find, each up to MAX_RESULTS."""
    query = str(query).strip()
    if not query:
        return {"movies": [], "series": []}
    with ThreadPoolExecutor(3) as pool:
        movies = pool.submit(_tmdb, "search/movie", query=query, include_adult="false")
        series = pool.submit(_tmdb, "search/tv", query=query, include_adult="false")
        anime = pool.submit(_kitsu_search, query)
        movies = [_entry("movie", m) for m in movies.result().get("results", [])[:MAX_RESULTS]]
        series = [_entry("series", s) for s in series.result().get("results", [])[:MAX_RESULTS]]
        anime = anime.result()
    # Kitsu titles that TMDB already listed (same IMDb title; also Kitsu's later seasons) go away
    found = {"movie": {m["id"] for m in movies}, "series": {s["id"] for s in series}}
    with ThreadPoolExecutor(8) as pool:
        ids = list(pool.map(lambda a: _tmdb_ids(a["imdb"]) if a["imdb"] else None, anime))
    for entry, tmdb in zip(anime, ids):
        entry.pop("imdb")
        if tmdb and (tmdb["movie"] & found["movie"] or tmdb["series"] & found["series"]):
            continue
        target = movies if entry["kind"] == "movie" else series
        if len(target) < MAX_RESULTS:
            target.append(entry)
    _with_images(movies + series, "poster", "w342")
    return {"movies": movies, "series": series}


# ------------------------------------------------------------------ kitsu
def _kitsu_meta(kitsu_id):
    cached = _kitsu.get(kitsu_id)
    if cached and time.time() - cached[0] < KITSU_TTL:
        return cached[1]
    kind = "series"
    try:
        meta = _get(f"{KITSU}/meta/{kind}/{urllib.parse.quote(kitsu_id)}.json", timeout=20).get("meta")
    except (OSError, ValueError):
        raise TorBoxError("O Kitsu não respondeu. Tente de novo.") from None
    if not meta:
        raise TorBoxError("Anime não encontrado no Kitsu.")
    _kitsu[kitsu_id] = (time.time(), meta)
    return meta


def _kitsu_episodes(meta):
    """Released episodes: [(season, episode, video)]."""
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    return [(int(v.get("season") or 1), int(v.get("episode") or 0), v) for v in meta.get("videos", [])
            if v.get("released") and v["released"] <= now and v.get("episode") is not None]


def _minutes(text):
    match = re.match(r"\s*(\d+)", str(text or ""))
    return int(match.group(1)) if match else None


def _kitsu_show(kitsu_id):
    meta = _kitsu_meta(kitsu_id)
    counts = {}
    for season_number, _, _ in _kitsu_episodes(meta):
        counts[season_number] = counts.get(season_number, 0) + 1
    entry = _kitsu_entry(meta)
    entry.pop("imdb")
    _with_images([entry], "poster", "w342")
    seasons = [{"number": n, "name": f"Temporada {n}", "episodes": c, "year": None} for n, c in sorted(counts.items())]
    return {**entry, "seasons": seasons, "imdb": True}


def _kitsu_season(kitsu_id, number):
    meta = _kitsu_meta(kitsu_id)
    episodes = [{"number": e, "season": n, "title": v.get("title") or v.get("name") or f"Episódio {e}",
                 "overview": v.get("overview") or "", "date": (v.get("released") or "")[:10] or None,
                 "runtime": _minutes(v.get("runtime") or meta.get("runtime")), "still": v.get("thumbnail"),
                 "imdbSeason": int(v.get("imdbSeason") or n), "imdbEpisode": int(v.get("imdbEpisode") or e)}
                for n, e, v in _kitsu_episodes(meta) if n == int(number)]
    imdb = meta.get("imdb_id")
    tv = min(_tmdb_ids(imdb)["series"], default=None) if imdb else None
    return episodes, imdb, tv


# ------------------------------------------------------------ anime seasons
# ARVIO's anime seasons: TMDB often merges an anime's official seasons into one (Jujutsu Kaisen:
# one season of 59 episodes, which are seasons 1-3 of 24, 23 and 12), while IMDb/Torrentio and
# Kitsu split them. ARM maps the TMDB id to its Kitsu entries, Kitsu gives each one's episode
# count, and the TMDB episodes are regrouped into one season per Kitsu entry. TMDB stays the
# episodes' identity (metadata, IMDb ids); Kitsu ("kitsu:<id>:<episode>") is the sources' fallback.
def _is_anime(data):
    """ARVIO's test: TMDB's Animation genre and Japanese as the original language."""
    return any(g.get("id") == 16 for g in data.get("genres") or []) and (data.get("original_language") or "").lower() == "ja"


def _kitsu_count(kitsu_id):
    """A Kitsu entry's episode count (None: unknown, e.g. still airing)."""
    cached = _kitsu_counts.get(kitsu_id)
    if cached and time.time() - cached[0] < ANIME_TTL:
        return cached[1]
    try:
        data = _get(f"{KITSU_API}/{int(kitsu_id)}", timeout=15, accept="application/vnd.api+json")
    except (OSError, ValueError):
        return None  # not cached: tried again next time
    count = ((data.get("data") or {}).get("attributes") or {}).get("episodeCount")
    _kitsu_counts[kitsu_id] = (time.time(), count if isinstance(count, int) and count > 0 else None)
    return _kitsu_counts[kitsu_id][1]


def _anime_seasons(tv, data=None):
    """{display season: [(tmdb season, tmdb episode, kitsu id, kitsu episode)]} of an anime whose
    Kitsu entries split its TMDB seasons, or None (keep TMDB's seasons). `data`: TMDB's tv/<id>."""
    cached = _anime.get(tv)
    if cached and time.time() - cached[0] < ANIME_TTL:
        return cached[1]
    data = data or _tmdb(f"tv/{tv}")
    result = None
    if _is_anime(data):
        try:
            entries = _get(f"{ARM}?id={int(tv)}", timeout=15)
        except (OSError, ValueError):
            return None  # not cached: tried again next time
        entries = [e for e in entries if isinstance(e, dict) and e.get("kitsu")]
        with ThreadPoolExecutor(8) as pool:
            counts = list(pool.map(lambda e: _kitsu_count(e["kitsu"]), entries))
        providers = [(int(e["kitsu"]), e.get("themoviedb-season"), count) for e, count in zip(entries, counts) if count]
        tmdb_counts = {s["season_number"]: s.get("episode_count") or 0 for s in data.get("seasons", [])
                       if s.get("season_number", 0) > 0 and (s.get("episode_count") or 0) > 0}
        result = _build_anime_seasons(tmdb_counts, providers)
    _anime[tv] = (time.time(), result)
    return result


def _build_anime_seasons(tmdb_counts, providers):
    """ARVIO's buildAnimeSeasonStructure. providers: [(kitsu id, its TMDB season or None, episode
    count)] in ARM's order. None unless 2+ entries whose counts add up to TMDB's episodes."""
    canonical = [(s, e) for s in sorted(tmdb_counts) for e in range(1, tmdb_counts[s] + 1)]
    valid = list(dict.fromkeys(p for p in providers if p[0] > 0 and p[2] > 0))
    if not canonical or len(valid) < 2 or sum(p[2] for p in valid) != len(canonical):
        return None
    if all(p[1] is not None for p in valid):  # ARM's TMDB seasons, if they fit TMDB's
        groups, result, display = {}, {}, 1
        for p in valid:
            groups.setdefault(p[1], []).append(p)
        for tmdb_season in sorted(groups):
            entries = groups[tmdb_season]
            if tmdb_counts.get(tmdb_season) is None or sum(p[2] for p in entries) > tmdb_counts[tmdb_season]:
                break
            episode = 1
            for kitsu_id, _, count in entries:
                result[display] = [(tmdb_season, episode + i, kitsu_id, i + 1) for i in range(count)]
                episode += count
                display += 1
        else:
            return result if len(result) > 1 else None
    # TMDB merged the official seasons: they take TMDB's episodes in order
    result, index = {}, 0
    for n, (kitsu_id, _, count) in enumerate(valid):
        result[n + 1] = [(*canonical[index + i], kitsu_id, i + 1) for i in range(count)]
        index += count
    return result if len(result) > 1 else None


def _anime_episode(tv, season_number, episode):
    """(tmdb season, tmdb episode, kitsu id or None, kitsu episode) of a shown episode."""
    seasons = _anime_seasons(tv) if int(season_number) > 0 else None
    found = next((i for i in (seasons or {}).get(int(season_number), []) if i[3] == int(episode)), None)
    return found or (int(season_number), int(episode), None, None)


def show(tmdb_id):
    """A series: title, poster and its seasons (specials last; an anime's as Kitsu splits them)."""
    if is_kitsu(tmdb_id):
        return _kitsu_show(str(tmdb_id))
    data = _tmdb(f"tv/{int(tmdb_id)}", append_to_response="external_ids")
    imdb = (data.get("external_ids") or {}).get("imdb_id")
    if imdb:
        _imdb[("series", int(tmdb_id))] = imdb
    seasons = [{"number": s["season_number"], "name": s.get("name") or f"Temporada {s['season_number']}",
                "episodes": s.get("episode_count") or 0, "year": _year(s.get("air_date"))}
               for s in data.get("seasons", []) if (s.get("episode_count") or 0) > 0]
    anime = _anime_seasons(int(tmdb_id), data)
    if anime:
        seasons = [s for s in seasons if s["number"] == 0] + [
            {"number": n, "name": f"Temporada {n}", "episodes": len(episodes), "year": None}
            for n, episodes in anime.items()]
    seasons.sort(key=lambda s: (s["number"] == 0, s["number"]))
    entry = _entry("series", data)
    rating = title_rating("series", imdb) if imdb else None
    if rating:
        entry.update(rating=rating, ratingSource="imdb")
    _with_images([entry], "poster", "w342")
    return {**entry, "seasons": seasons, "imdb": bool(imdb)}


def season(tmdb_id, number):
    """The aired episodes of a season (IMDb ratings already known come along; the rest: episode_ratings)."""
    episodes, imdb, tv = _season(tmdb_id, number)
    ratings = _episode_ratings(episodes, imdb, tv)
    for episode in episodes:
        if episode["number"] in ratings:
            episode["rating"] = ratings[episode["number"]]
        del episode["imdbSeason"], episode["imdbEpisode"]
    _with_images(episodes, "still", "w300")
    return {"id": tmdb_id if is_kitsu(tmdb_id) else int(tmdb_id), "season": int(number), "episodes": episodes}


def _season(tmdb_id, number):
    """(episodes with their IMDb season/episode numbers and the ratings already known, series
    imdb id, TMDB tv id or None)."""
    if is_kitsu(tmdb_id):
        episodes, imdb, tv = _kitsu_season(str(tmdb_id), number)
    else:
        tv = int(tmdb_id)
        anime = _anime_seasons(tv) if int(number) > 0 else None
        # (tmdb season, tmdb episode) -> the shown episode number (an anime's season: Kitsu's)
        wanted = ({(s, e): k for s, e, _, k in anime.get(int(number), [])} if anime
                  else None)
        tmdb_seasons = sorted({s for s, _ in wanted}) if wanted is not None else [int(number)]
        today = time.strftime("%Y-%m-%d")
        episodes = []
        for tmdb_season in tmdb_seasons:
            for e in _tmdb(f"tv/{tv}/season/{tmdb_season}").get("episodes", []):
                key = (tmdb_season, e["episode_number"])
                if wanted is not None and key not in wanted or not (e.get("air_date") and e["air_date"] <= today):
                    continue
                shown = wanted[key] if wanted is not None else e["episode_number"]
                # imdbSeason/imdbEpisode: TMDB's numbers (each episode's IMDb id comes from TMDB)
                episodes.append({"number": shown, "season": int(number),
                                 "title": e.get("name") or f"Episódio {shown}",
                                 "overview": e.get("overview") or "", "date": e.get("air_date"),
                                 "runtime": e.get("runtime"), "still": e.get("still_path"),
                                 "imdbSeason": tmdb_season, "imdbEpisode": e["episode_number"]})
        imdb = _imdb_or_none("series", tv)
    for episode in episodes:
        episode["rating"] = _known_episode_rating(tv, episode["imdbSeason"], episode["imdbEpisode"]) if tv else None
    return episodes, imdb, tv


# ---------------------------------------------------------------- ratings
def _rating(raw):
    """A 0-10 rating (one decimal), or None."""
    try:
        value = float(str(raw).strip().replace(",", "."))
    except ValueError:
        return None
    return round(value, 1) if 0 < value <= 10 else None


def _cinemeta_meta(kind, imdb):
    cached = _cinemeta.get((kind, imdb))
    if cached and time.time() - cached[0] < RATINGS_TTL:
        return cached[1]
    try:
        meta = _get(f"{CINEMETA}/meta/{kind}/{urllib.parse.quote(imdb)}.json").get("meta")
    except (OSError, ValueError, AttributeError):
        return None  # not cached: tried again next time
    _cinemeta[(kind, imdb)] = (time.time(), meta)
    return meta


def _cinemeta_rating(meta):
    """A title's IMDb rating in Cinemeta's meta (imdbRating, rating or the IMDb link)."""
    if not meta:
        return None
    for raw in (meta.get("imdbRating"), meta.get("rating")):
        if raw and _rating(raw):
            return _rating(raw)
    link = next((l for l in meta.get("links") or [] if str(l.get("category")).lower() == "imdb"), None)
    return _rating(link.get("name")) if link else None


def _cinemeta_episode_ratings(imdb):
    """{(season, episode): rating} of a series (IMDb numbering), from Cinemeta."""
    meta = _cinemeta_meta("series", imdb) if imdb else None
    ratings = {}
    for video in (meta or {}).get("videos") or []:
        season_number, episode = video.get("season"), video.get("episode") or video.get("number")
        rating = _rating(video.get("rating")) if video.get("rating") else None
        if isinstance(season_number, int) and season_number >= 0 and episode and rating:
            ratings[(season_number, int(episode))] = rating
    return ratings


def _agregarr_ratings(ids):
    """{imdb id: rating} from agregarr (batches of 100, cached)."""
    ids = [i for i in dict.fromkeys(ids) if i and str(i).startswith("tt")]
    now, result, missing = time.time(), {}, []
    for imdb in ids:
        cached = _agregarr.get(imdb)
        if cached and now - cached[0] < RATINGS_TTL:
            if cached[1]:
                result[imdb] = cached[1]
        else:
            missing.append(imdb)
    for start in range(0, len(missing), 100):
        part = missing[start:start + 100]
        try:
            data = _get(f"{AGREGARR}?{urllib.parse.urlencode([('id', i) for i in part])}")
        except (OSError, ValueError):
            continue
        found = {d.get("imdbId"): _rating(d.get("rating")) for d in data
                 if isinstance(d, dict) and d.get("rating") is not None}
        for imdb in part:
            _agregarr[imdb] = (now, found.get(imdb))
            if found.get(imdb):
                result[imdb] = found[imdb]
    return result


def title_rating(kind, imdb):
    """A movie's or series' IMDb rating: agregarr, else Cinemeta (or None)."""
    return _agregarr_ratings([imdb]).get(imdb) or _cinemeta_rating(_cinemeta_meta(kind, imdb))


def _imdb_or_none(kind, tmdb_id):
    try:
        return _imdb_id(kind, tmdb_id)
    except TorBoxError:
        return None


def ratings(items):
    """IMDb ratings of TMDB search results [{"kind", "id"}]: {"<kind>:<id>": rating or None}
    (None: keep TMDB's vote). Kitsu's results already carry IMDb's."""
    items = [i for i in items if i.get("kind") in ("movie", "series") and not is_kitsu(i.get("id"))][:4 * MAX_RESULTS]

    def one(item):
        try:
            imdb = _imdb_or_none(item["kind"], int(item["id"]))
        except (TypeError, ValueError):
            return None
        return title_rating(item["kind"], imdb) if imdb else None
    with ThreadPoolExecutor(8) as pool:
        values = list(pool.map(one, items))
    return {f"{i['kind']}:{i['id']}": v for i, v in zip(items, values)}


def _episode_imdb_id(tv, season_number, episode):
    key = (tv, season_number, episode)
    if key not in _episode_imdb:
        try:
            _episode_imdb[key] = _tmdb(f"tv/{tv}/season/{season_number}/episode/{episode}/external_ids").get("imdb_id")
        except TorBoxError:
            return None  # not cached: tried again next time
    return _episode_imdb[key]


def _episode_ratings(episodes, imdb, tv):
    """IMDb ratings of a season's episodes not sent with it: {episode number: rating}, from
    agregarr (each episode's IMDb id from TMDB), else Cinemeta."""
    missing = [e for e in episodes if not e["rating"]]
    if not missing:
        return {}
    ids = [None] * len(missing)
    if tv:
        with ThreadPoolExecutor(8) as pool:
            ids = list(pool.map(lambda e: _episode_imdb_id(tv, e["imdbSeason"], e["imdbEpisode"]), missing))
    found = _agregarr_ratings([i for i in ids if i])
    old = _cinemeta_episode_ratings(imdb) if any(i not in found for i in ids) else {}
    result = {}
    for episode, imdb_id in zip(missing, ids):
        rating = found.get(imdb_id) or old.get((episode["imdbSeason"], episode["imdbEpisode"]))
        if rating:
            result[episode["number"]] = rating
    return result


def _known_episode_rating(tv, season_number, episode):
    """An episode's agregarr rating if already looked up (no request)."""
    imdb = _episode_imdb.get((tv, season_number, episode))
    cached = _agregarr.get(imdb) if imdb else None
    return cached[1] if cached and time.time() - cached[0] < RATINGS_TTL else None


# ---------------------------------------------------------------- sources
def _imdb_id(kind, tmdb_id):
    key = (kind, int(tmdb_id))
    if key not in _imdb:
        if kind == "movie":
            _imdb[key] = _tmdb(f"movie/{int(tmdb_id)}").get("imdb_id")
        else:
            _imdb[key] = (_tmdb(f"tv/{int(tmdb_id)}/external_ids") or {}).get("imdb_id")
    if not _imdb[key]:
        raise TorBoxError("Esse título não tem IMDb no TMDB: o Torrentio não o encontra.")
    return _imdb[key]


def _base():
    _, torbox, options = _keys()
    if not torbox:
        raise TorBoxError("TorBox indisponível: falta TORBOX_API_KEY no .env.")
    return f"{TORRENTIO}/{options + '|' if options else ''}torbox={torbox}"


def _parse(stream):
    """Torrentio stream -> what the picker shows."""
    name_lines = stream.get("name", "").split("\n")
    lines = stream.get("title", "").split("\n")
    info_index = next((i for i, l in enumerate(lines) if "💾" in l or "👤" in l), len(lines))
    stats = lines[info_index] if info_index < len(lines) else ""
    seeders = re.search(r"👤\s*(\d+)", stats)
    size = re.search(r"💾\s*([\d.,]+\s*[KMGT]?B)", stats)
    site = re.search(r"⚙️\s*(.+)$", stats)
    hints = stream.get("behaviorHints") or {}
    quality = (name_lines[1] if len(name_lines) > 1 else "").strip()
    return {"release": lines[0].strip(),
            "file": hints.get("filename") or (lines[1].strip() if info_index > 1 else None),
            "quality": quality or "?", "seeders": int(seeders.group(1)) if seeders else None,
            "size": size.group(1) if size else None, "site": site.group(1).strip() if site else None,
            "languages": " ".join(lines[info_index + 1:]).strip() if info_index < len(lines) else ""}


def sources(kind, tmdb_id, season_number=None, episode=None):
    """Cached Torrentio streams of a movie or episode, Torrentio's order (language, quality, seeds);
    no 4K."""
    kind = "series" if kind == "series" else "movie"
    if is_kitsu(tmdb_id):
        paths = [_kitsu_path(kind, str(tmdb_id), season_number, episode)]
    elif kind == "movie":
        paths = [f"movie/{_imdb_id(kind, tmdb_id)}"]
    else:
        # as ARVIO: IMDb with TMDB's numbers first, then the anime episode's Kitsu id (TMDB's
        # season 1 episode 25 of Jujutsu Kaisen is IMDb's S2E1: only kitsu:45857:1 finds it)
        tmdb_season, tmdb_episode, kitsu_id, kitsu_episode = _anime_episode(int(tmdb_id), season_number, episode)
        imdb = _imdb_or_none(kind, tmdb_id)
        paths = [f"series/{imdb}:{tmdb_season}:{tmdb_episode}"] if imdb else []
        if kitsu_id:
            paths.append(f"series/kitsu:{kitsu_id}:{kitsu_episode}")
        if not paths:
            _imdb_id(kind, tmdb_id)  # raises its error
    streams = []
    for path in paths:  # the first that has streams
        try:
            streams = _get(f"{_base()}/stream/{path}.json", timeout=40).get("streams", [])
        except (OSError, ValueError):
            raise TorBoxError("O Torrentio não respondeu. Tente de novo.") from None
        if streams:
            break
    title = _title(kind, tmdb_id, season_number, episode)
    now, results = time.time(), []
    with _lock:
        for token in [t for t, p in _picks.items() if now - p["time"] > PICK_TTL]:
            del _picks[token]
        for stream in streams:
            if not stream.get("name", "").startswith("[TB+]") or not stream.get("url"):
                continue  # not cached in TorBox
            source = _parse(stream)
            if _is_4k(source):
                continue
            token = secrets.token_urlsafe(12)
            meta = " · ".join(filter(None, [source["quality"], source["size"]]))
            _picks[token] = {"url": stream["url"], "time": now, "quality": source["quality"],
                             "info": {"name": title["name"], "thumb": title["thumb"], "meta": meta,
                                      "duration": title["duration"], "live": False}}
            results.append({"token": token, **source})
    return {"title": title["name"], "sources": results}


def _is_4k(source):
    """4K by Torrentio's quality; by the release name only when the quality has no resolution
    ("1080p UHD BluRay" is a 1080p)."""
    if RESOLUTION.search(source["quality"]):
        return bool(UHD.search(source["quality"]))
    return bool(UHD.search(source["release"])) and not BELOW_4K.search(source["release"])


def _kitsu_path(kind, kitsu_id, season_number, episode):
    """Torrentio path of a Kitsu movie or episode ("kitsu:<id>:<episode>")."""
    if kind == "movie":
        return f"movie/{kitsu_id}"
    video = _kitsu_video(kitsu_id, season_number, episode)
    return f"series/{video['id'] if video else f'{kitsu_id}:{int(episode)}'}"


def _kitsu_video(kitsu_id, season_number, episode):
    return next((v for n, e, v in _kitsu_episodes(_kitsu_meta(kitsu_id))
                 if n == int(season_number) and e == int(episode)), None)


def _title(kind, tmdb_id, season_number, episode):
    """{name, thumb, duration} for the queue (episode still, else the poster)."""
    if is_kitsu(tmdb_id):
        meta = _kitsu_meta(str(tmdb_id))
        if kind == "movie":
            return {"name": meta.get("name") or "?", "thumb": _image(meta.get("poster"), "w342"),
                    "duration": (_minutes(meta.get("runtime")) or 0) * 60 or None}
        video = _kitsu_video(str(tmdb_id), season_number, episode) or {}
        name = f"{meta.get('name') or '?'} E{int(episode)}"
        if video.get("title"):
            name += f" · {video['title']}"
        return {"name": name, "thumb": _image(video.get("thumbnail"), "w300") or _image(meta.get("poster"), "w342"),
                "duration": (_minutes(video.get("runtime") or meta.get("runtime")) or 0) * 60 or None}
    if kind == "movie":
        data = _tmdb(f"movie/{int(tmdb_id)}")
        year = _year(data.get("release_date"))
        name = f"{data.get('title') or data.get('original_title')}{f' ({year})' if year else ''}"
        return {"name": name, "thumb": _image(data.get("poster_path"), "w342"),
                "duration": (data.get("runtime") or 0) * 60 or None}
    data = _tmdb(f"tv/{int(tmdb_id)}")
    show_name = data.get("name") or data.get("original_name")
    tmdb_season, tmdb_episode, _, _ = _anime_episode(int(tmdb_id), season_number, episode)
    try:
        ep = _tmdb(f"tv/{int(tmdb_id)}/season/{tmdb_season}/episode/{tmdb_episode}")
    except TorBoxError:
        ep = {}
    name = f"{show_name} T{int(season_number)}E{int(episode)}"
    if ep.get("name"):
        name += f" · {ep['name']}"
    return {"name": name, "thumb": _image(ep.get("still_path"), "w300") or _image(data.get("poster_path"), "w342"),
            "duration": (ep.get("runtime") or 0) * 60 or None}


def pick(token):
    """(Torrentio url, queue info) of a source shown by sources()."""
    with _lock:
        chosen = _picks.get(str(token))
    if not chosen or time.time() - chosen["time"] > PICK_TTL:
        raise TorBoxError("Essa fonte expirou: abra o título de novo.")
    return chosen["url"], dict(chosen["info"]), chosen["quality"]


def request(room, action, payload):
    """Dispatch a validated room member's request on a server worker."""
    if action == "search":
        query = payload.get("query")
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 200:
            raise TorBoxError("Digite um título de até 200 caracteres.")
        data = search(query)
        entries = data["movies"] + data["series"]
        imdb = ratings(entries)
        for entry in entries:
            rating = imdb.get(f"{entry['kind']}:{entry['id']}")
            if rating is not None:
                entry.update(rating=rating, ratingSource="imdb")
        return data
    if action in ("show", "season", "sources"):
        media = payload.get("media")
        if type(media) is not int and not (isinstance(media, str) and re.fullmatch(r"kitsu:\d+", media)):
            raise TorBoxError("Título inválido.")
        if action == "show":
            return show(media)
        number = payload.get("season")
        if action == "season":
            return season(media, int(number))
        kind = payload.get("kind")
        if kind == "movie":
            return sources(kind, media)
        if kind == "series":
            return sources(kind, media, int(number), int(payload.get("episode")))
        raise TorBoxError("Tipo de mídia inválido.")
    if action not in ("add", "resolve"):
        raise TorBoxError("Operação desconhecida.")

    directory = Path(os.environ.get("SYNCPLAY_TORBOX_DATA", Path.home() / ".syncplay-torbox"))
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(directory / "sources.sqlite3")) as database, database:
        database.execute("CREATE TABLE IF NOT EXISTS sources (room TEXT, item TEXT, url TEXT, PRIMARY KEY (room, item))")
        if action == "add":
            token = payload.get("token")
            url, info, _ = pick(token)
            prefix = f"torbox://{token}/"
            title = " ".join(info["name"].split())[:100] or "TorBox"
            while len(prefix + urllib.parse.quote(title, safe="")) > MAX_FILENAME_LENGTH:
                title = title[:-1]
            item = prefix + urllib.parse.quote(title, safe="")
            database.execute("INSERT OR IGNORE INTO sources VALUES (?, ?, ?)", (room, item, url))
            return {"item": item}
        row = database.execute("SELECT url FROM sources WHERE room = ? AND item = ?",
                               (room, payload.get("item"))).fetchone()
    if not row:
        raise TorBoxError("Fonte indisponível nesta sala.")
    return {"upstream": row[0]}
