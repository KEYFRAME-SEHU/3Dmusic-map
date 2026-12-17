"""Cultural prominence resolver: the Z (culture) axis.

Z is NOT streams alone. It is "estimated cultural prominence, informed by
commercial reach, cultural influence, and current relevance" (Julian,
2026-11-20), expressed as an equivalent streams per year on the map's
log scale (Z=0 at ~40,000 streams/yr).

V2 (2026-12): evidence, then floors.
  Reach evidence, each turned into its own streams/yr estimate and
  averaged (all free, no key):
    - ListenBrainz listens across every MusicBrainz recording of the song
    - Wikipedia pageviews, trailing 12 months, human only
    - YouTube views per year (popularity.py)
  Floors, which the estimate cannot fall below:
    - Wikipedia peak chart position (1-100) plus certification: a #1 is
      a #1 in 1964 and in 2024, so a landmark keeps its place even when
      its current streams are modest
    - Rolling Stone 500 rank (the canon)
  The exact weights and anchors are next to resolve_prominence below.

Why V2: V1 combined 0.40 x Commercial + 0.30 x Influence + 0.30 x
Relevance. Influence was Rolling Stone 500 only, so the 99.9% of songs
not on that list lost 30% of the scale, and a song with no Wikipedia
article scored ~0. Against the 20 curator-checked reach values V1 was off
by a median 3.2 decades and put 12 of 20 on the wrong side of Z=0; V2 is
off by 0.56 decades with 18 of 20 on the right side.

The 0-1 commercial / influence / relevance / prominence fields are still
stored, so the map can show WHY a song sits where it does.

Caveats: chart and canon lists skew rock/US/UK and English-language;
ListenBrainz users skew toward indie and electronic; Wikipedia is a
transcription (footnotes are stripped before parsing a peak). A source
that cannot be reached is "unknown", never zero.
"""
import json
import math
import os
import re
import time
import unicodedata
from datetime import date, timedelta

import requests

H = {"User-Agent": "3Dmusic-map/1.0 (https://keyframe-sehu.github.io/3Dmusic-map/)"}
RS500_SERIES = "355b26c9-001e-4728-852e-82b4379adb82"
RS500_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rs500.json")
RS500_NAMES_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rs500_names.json")

# ---------------------------------------------------------------- Wikipedia
# Wikimedia rate-limits bursts (HTTP 429 with Retry-After). A refused
# request is NOT "no data": treating it as zero used to push chart hits
# deep underground. So requests are spaced, retried on 429/5xx, cached
# per run, and a lookup that still fails marks the result as unknown.

class LookupFailed(Exception):
    """A source could not be reached; the answer is unknown, not zero."""

_last_call = [0.0]
_MIN_GAP = 1.0  # seconds between Wikimedia requests

def _get(url, params=None, tries=5):
    for attempt in range(tries):
        wait = _MIN_GAP - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        try:
            r = requests.get(url, params=params, headers=H, timeout=20)
        except requests.RequestException:
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code == 429 or r.status_code >= 500:
            try:
                delay = float(r.headers.get("retry-after", ""))
            except ValueError:
                delay = 2 * (attempt + 1)
            time.sleep(min(max(delay, 1.0), 30.0))
            continue
        return r
    raise LookupFailed(url)

_search_cache = {}
_wikitext_cache = {}

def _wiki_search(artist, title):
    """Find the song article title on Wikipedia. Returns the title or None.
    Scores hits by how well the article title matches the requested song
    title, so a search for 'I Feel Love' does not return 'Love to Love
    You Baby' just because both contain 'Love'."""
    def norm(s):
        return re.sub(r'[^a-z0-9]', '', (s or '').lower())
    key = (artist, title)
    if key in _search_cache:
        return _search_cache[key]
    r = _get("https://en.wikipedia.org/w/api.php",
             params={"action": "query", "list": "search",
                     "srsearch": "%s %s song" % (artist, title),
                     "srlimit": 5, "format": "json"})
    try:
        if r.status_code != 200:
            raise LookupFailed("search %s" % r.status_code)
        hits = r.json().get("query", {}).get("search", [])
        target = norm(title)
        best = None
        best_score = -1
        for hit in hits:
            t = hit.get("title", "")
            # Strip the "(... song)" disambiguation for matching.
            base = re.sub(r'\s*\([^)]*\)\s*$', '', t)
            nt = norm(base)
            if nt == target:
                score = 3
            elif target in nt or nt in target:
                score = 2
            elif "song" in t.lower():
                score = 1
            else:
                score = 0
            if score > best_score:
                best_score = score
                best = t
        result = best if best_score > 0 else None
    except LookupFailed:
        raise
    except Exception:
        raise LookupFailed("search parse")
    _search_cache[key] = result
    return result

def _wiki_wikitext(page_title):
    """Fetch an article's wikitext. Returns the text or ''."""
    if page_title in _wikitext_cache:
        return _wikitext_cache[page_title]
    r = _get("https://en.wikipedia.org/w/api.php",
             params={"action": "parse", "page": page_title,
                     "prop": "wikitext", "format": "json"})
    if r.status_code != 200:
        raise LookupFailed("wikitext %s" % r.status_code)
    try:
        text = r.json().get("parse", {}).get("wikitext", {}).get("*", "")
    except Exception:
        raise LookupFailed("wikitext parse")
    _wikitext_cache[page_title] = text
    return text

def _strip_tags(s):
    """Remove HTML/ref/sup tags and templates, leaving plain text."""
    s = re.sub(r'<ref[^>]*>.*?</ref>', '', s, flags=re.S)
    s = re.sub(r'<ref[^>]*/>', '', s)
    s = re.sub(r'<sup[^>]*>.*?</sup>', '', s, flags=re.S)
    s = re.sub(r'<[^>]+>', '', s)
    s = re.sub(r'\{\{[^}]*\}\}', '', s)
    s = re.sub(r'\[\[[^\]|]*\|([^\]]*)\]\]', r'\1', s)
    s = re.sub(r'\[\[([^\]]*)\]\]', r'\1', s)
    s = s.replace("''", "")
    return s.strip()

def _chart_section(wt):
    """Return the wikitext of the chart section (Weekly charts / Chart positions)."""
    m = re.search(r'==\s*(Weekly charts|Chart positions|Charts)\s*==', wt, re.I)
    if not m:
        return ""
    start = m.end()
    nxt = re.search(r'\n==[^=]', wt[start:])
    end = start + nxt.start() if nxt else len(wt)
    return wt[start:end]

def _clean_chart_section(sec):
    """Strip table cell attributes (scope, align, colspan, rowspan, style,
    class) that would otherwise become bogus 'cells' when splitting on '|',
    then strip all remaining markup. Handles both '|' data cells and '!'
    header cells."""
    # Remove attribute assignments attached to cell separators, e.g.
    # | scope="row" | US Billboard ... | align="center" | 6
    # ! scope="row" | US Billboard Hot 100
    sec = re.sub(r'[\|!]\s*(?:scope|align|colspan|rowspan|style|class|bgcolor)\s*=\s*"[^"]*"', '|', sec)
    sec = re.sub(r'[\|!]\s*(?:scope|align|colspan|rowspan|style|class|bgcolor)\s*=\s*[^\s|!]+', '|', sec)
    return _strip_tags(sec)

def _singlechart_peaks(wt):
    """Parse {{single chart|CHART|PEAK|...}} templates, the other common
    chart-table format. Returns a list of (peak, chart_name)."""
    out = []
    # Chart code -> readable name (the most common codes).
    names = {
        "billboardhot100": "US Billboard Hot 100",
        "billboarddanceclubplay": "US Billboard Dance Club Songs",
        "billboardrandbhiphop": "US Billboard Hot R&B/Hip-Hop Songs",
        "billboardrandb": "US Billboard Hot R&B Songs",
        "billboardadultcontemporary": "US Billboard Adult Contemporary",
        "billboardmainstreamrock": "US Billboard Mainstream Rock",
        "billboardalternativesongs": "US Billboard Alternative Songs",
        "uk": "UK Singles (OCC)",
        "ukchart": "UK Singles (OCC)",
        "canada": "Canada Top Singles (RPM)",
        "australia": "Australia (ARIA)",
        "germany": "Germany (GfK)",
        "france": "France (SNEP)",
        "netherlands": "Netherlands (Single Top 100)",
        "belgiumflanders": "Belgium (Ultratop 50 Flanders)",
        "belgiumwallonia": "Belgium (Ultratop 50 Wallonia)",
        "ireland": "Ireland (IRMA)",
        "newzealand": "New Zealand (Recorded Music NZ)",
        "spain": "Spain (PROMUSICAE)",
        "italy": "Italy (FIMI)",
        "switzerland": "Switzerland (Schweizer Hitparade)",
        "austria": "Austria (O3 Austria Top 40)",
        "sweden": "Sweden (Sverigetopplistan)",
        "norway": "Norway (VG-lista)",
        "denmark": "Denmark (Tracklisten)",
        "finland": "Finland (Suomen virallinen lista)",
    }
    for m in re.finditer(r'\{\{\s*single chart\s*\|\s*([^|}]+)\s*\|\s*(\d{1,3})\b', wt, re.I):
        code = m.group(1).strip().lower()
        peak = int(m.group(2))
        if peak < 1 or peak > 500:
            continue
        chart = names.get(code, code)
        out.append((peak, chart))
    return out

def get_chart_peak(artist, title):
    """Best (lowest) peak chart position across all charts in the article.
    Returns (peak, chart_name) or (None, None). Prefers the main national
    singles chart (Hot 100, UK Singles) over a genre/indie chart."""
    page = _wiki_search(artist, title)
    if not page:
        return None, None
    wt = _wiki_wikitext(page)
    # 1. Singlechart templates (common format).
    peaks = _singlechart_peaks(wt)
    # 2. Wikitable rows in the chart section.
    sec = _chart_section(wt)
    if sec:
        sec = _clean_chart_section(sec)
        for row in re.split(r'\|\-', sec):
            cells = [c.strip() for c in row.split('|') if c.strip()]
            if len(cells) < 2:
                continue
            chart = cells[0]
            if not chart or chart.lower().startswith("chart"):
                continue
            if "album" in chart.lower():
                continue
            if "year-end" in chart.lower() or "decade" in chart.lower():
                continue
            # Skip template fragments that survived cleaning.
            if chart.startswith("{{") or chart.startswith("!"):
                continue
            peak = None
            for cell in cells[1:]:
                m = re.search(r'\b(\d{1,3})\b', cell)
                if m:
                    peak = int(m.group(1))
                    break
            if peak is None or peak < 1 or peak > 500:
                continue
            peaks.append((peak, chart))
    if not peaks:
        # Some articles put the peak in prose ("rose to No. 11 on ...").
        m = re.search(r'(?:No\.|number|peaked at)\s*(\d{1,3})\s+on', wt, re.I)
        if m:
            return int(m.group(1)), "Wikipedia prose"
        return None, None
    def _rank(chart):
        c = chart.lower()
        if "hot 100" in c:
            return 0
        if "uk singles" in c or "uk top 40" in c:
            return 1
        if "canada" in c or "australia" in c or "germany" in c or "france" in c:
            return 2
        if "indie" in c or "dance" in c or "soul" in c or "r&b" in c or "hip-hop" in c or "rock" in c:
            return 4
        return 3
    # Prefer the main chart; among equal preference, take the lowest peak.
    peaks.sort(key=lambda p: (_rank(p[1]), p[0]))
    return peaks[0]

def get_certification_level(artist, title):
    """Certification level from the article's Certifications table.
    Returns 0.0 (none) to 1.0 (Diamond / multi-Platinum)."""
    page = _wiki_search(artist, title)
    if not page:
        return 0.0
    wt = _wiki_wikitext(page)
    m = re.search(r'==\s*Certifications\s*==', wt, re.I)
    if not m:
        return 0.0
    sec = wt[m.end():m.end() + 4000]
    text = _strip_tags(sec).lower()
    if "diamond" in text:
        return 1.0
    # Count platinum mentions (multi-platinum counts higher).
    plat = len(re.findall(r'platinum', text))
    if plat >= 2:
        return 0.9
    if plat == 1:
        return 0.75
    if "gold" in text:
        return 0.5
    if "silver" in text:
        return 0.25
    return 0.0

def get_pageviews(artist, title):
    """Mean monthly Wikipedia pageviews (human only) over the trailing 12 months.
    Returns the mean, or None."""
    page = _wiki_search(artist, title)
    if not page:
        return None
    end = date.today()
    start = end - timedelta(days=365)
    url = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/"
           "en.wikipedia/all-access/user/%s/monthly/%s/%s"
           % (page.replace(" ", "_"), start.strftime("%Y%m%d"), end.strftime("%Y%m%d")))
    r = _get(url)
    if r.status_code == 404:
        return None  # no views recorded: a real zero
    if r.status_code != 200:
        raise LookupFailed("pageviews %s" % r.status_code)
    try:
        views = [it.get("views", 0) for it in r.json().get("items", [])]
        if not views:
            return None
        return sum(views) / len(views)
    except Exception:
        raise LookupFailed("pageviews parse")

# ---------------------------------------------------------------- RS500
def _load_rs500():
    """Return {recording_mbid: rank} from the local cache.
    The list is static (2021 edition, rev. 2024), so it is cached in the
    repo as rs500.json (built once from the MusicBrainz series page,
    which lists the 500 recordings in rank order). Returns {} if the
    cache is missing; the fetch is not retried at runtime because the
    MusicBrainz API browse endpoint does not expose series contents."""
    if os.path.exists(RS500_CACHE):
        try:
            with open(RS500_CACHE) as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def get_rs500_rank(mbid, artist=None, title=None):
    """Rolling Stone 500 rank (1-500) for a recording, or None.
    Tries the recording MBID first (exact), then falls back to a
    normalized artist+title match, because the chronology resolver's
    MBID is often a different release/remaster of the same song than
    the one the RS500 series links to."""
    if mbid:
        rank = _load_rs500().get(mbid)
        if rank:
            return rank
    if artist and title:
        try:
            with open(RS500_NAMES_CACHE) as f:
                names = json.load(f)
        except Exception:
            return None
        key = re.sub(r'[^a-z0-9]', '', (artist or '').lower()) + '|' + re.sub(r'[^a-z0-9]', '', (title or '').lower())
        return names.get(key)
    return None

# ---------------------------------------------------------------- Covers
# Cover count via SecondHandSongs was dropped: the API returns 403 for
# automated access. A MusicBrainz work-recording count is the planned
# replacement (no new dependency), but it adds two rate-limited
# MusicBrainz requests per track, so it is deferred to a later pass.
# Influence is RS500-only for now; the composite weights below account
# for that sparsity (Influence 0.30, not 0.35).

# ---------------------------------------------------------------- ListenBrainz
# Listening counts from ListenBrainz (free, no key), summed across every
# MusicBrainz recording of the song. Optional: ListenBrainz is a small,
# taste-skewed audience and its API is tightening, so a failure here is
# simply a missing signal, never a zero.
MB_H = {"User-Agent": "3Dmusic-map/1.0 (https://keyframe-sehu.github.io/3Dmusic-map/)"}

def _fold(s):
    """Accent- and punctuation-insensitive key: 'La Bohème' -> 'laboheme'."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower().replace("&", "and")
    return re.sub(r"[^a-z0-9]", "", s)

def _core_title(s):
    return _fold(re.sub(r"\s*[\(\[].*?[\)\]]\s*", " ", s or ""))

def get_listenbrainz_listens(artist, title):
    """Total ListenBrainz listens across matching recordings, or None."""
    q = 'artist:"%s" AND recording:"%s"' % (artist.replace('"', " "), title.replace('"', " "))
    try:
        r = None
        for attempt in range(4):
            r = requests.get("https://musicbrainz.org/ws/2/recording/",
                             params={"query": q, "fmt": "json", "limit": 100},
                             headers=MB_H, timeout=30)
            time.sleep(1.1)  # MusicBrainz: about one request per second
            if r.status_code != 503:
                break
            time.sleep(2 * (attempt + 1))
        if r is None or r.status_code != 200:
            return None
        a, t = _fold(artist), _core_title(title)
        ids = []
        for rec in r.json().get("recordings", []):
            credit = _fold(" ".join(c.get("name", "") for c in rec.get("artist-credit", [])))
            if not credit.startswith(a[:6]) or _core_title(rec.get("title")) != t:
                continue
            ids.append(rec["id"])
        if not ids:
            return None
        r = requests.post("https://api.listenbrainz.org/1/popularity/recording",
                          json={"recording_mbids": ids[:100]}, headers=MB_H, timeout=30)
        if r.status_code != 200:
            return None
        return sum((x.get("total_listen_count") or 0) for x in r.json())
    except Exception:
        return None

# ---------------------------------------------------------------- Estimate
# Reworked 2026-12 (V2). Each reach signal gives its own estimate of
# streams per year; they are averaged. Chart peak, certification and the
# Rolling Stone 500 are FLOORS, not weights: a landmark cannot sink below
# what its chart history implies, and a song absent from the canon (almost
# all of them) is no longer penalised for it. Calibrated against the 20
# curator-checked reach values in docs/layout-spec.md: median error 0.56
# decades (was 3.2), 18 of 20 on the right side of Z=0 (was 8).
#
#   ListenBrainz listens x 100      (weight 1.0; ignored under 50 listens)
#   Wikipedia views/month x 15,000  (weight 0.8)
#   YouTube views/year x 1          (weight 1.0)
#   floor, chart peak p (1-100):    10^(5 + 2*(101-p)/100 + 0.3*cert)  (#1 -> 10M, #100 -> 100K)
#   floor, certified, no chart:     10^(5.5 + cert)
#   floor, RS500 rank r:            10^(6.5 + (501-r)/500)             (3M .. 30M)
#   no signal at all:               100 streams/yr (deep underground)
LB_SCALE, PV_SCALE = 100, 15000
LB_MIN = 50

def _log_scale(value, cap_log):
    """Map a count to 0-1 on a log scale: log10(1+value) / cap_log, capped at 1."""
    if value is None or value <= 0:
        return 0.0
    return min(math.log10(1 + value) / cap_log, 1.0)

def resolve_prominence(artist, title, mbid=None, streams_per_year=None):
    """Estimate a track's cultural reach as an equivalent streams/yr.

    streams_per_year is the YouTube views/yr from popularity.py, or None
    if YouTube had nothing. Returns commercial, influence, relevance and
    prominence (0-1, kept for display), streams_per_year, a breakdown, and
    lookup_failed (True when Wikipedia could not be reached)."""
    try:
        peak, chart_name = get_chart_peak(artist, title)
        cert = get_certification_level(artist, title)
        views = get_pageviews(artist, title)
    except LookupFailed as e:
        return {"lookup_failed": True, "reason": "Wikipedia not reachable (%s)" % e}
    if peak is not None and not (1 <= peak <= 100):
        peak = None  # outside a top-100 chart, a peak says little
    rank = get_rs500_rank(mbid, artist, title)
    listens = get_listenbrainz_listens(artist, title)

    ests, weights, parts = [], [], []
    if listens and listens >= LB_MIN:
        ests.append(math.log10(listens * LB_SCALE)); weights.append(1.0)
        parts.append("%s ListenBrainz listens" % format(listens, ","))
    if views:
        ests.append(math.log10(views * PV_SCALE)); weights.append(0.8)
        parts.append("~%d Wikipedia views/mo" % views)
    if streams_per_year:
        ests.append(math.log10(max(1, streams_per_year))); weights.append(1.0)
        parts.append("~%s YouTube views/yr" % format(int(streams_per_year), ","))
    base = sum(e * w for e, w in zip(ests, weights)) / sum(weights) if weights else None

    floors = []
    if peak:
        floors.append(5.0 + 2.0 * (101 - peak) / 100 + 0.3 * cert)
        parts.insert(0, "chart peak #%d (%s)" % (peak, chart_name or ""))
    elif cert:
        floors.append(5.5 + cert)
    if cert:
        parts.append("certified (%.2f)" % cert)
    if rank:
        floors.append(6.5 + (501 - rank) / 500.0)
        parts.append("RS500 #%d" % rank)

    candidates = ([base] if base is not None else []) + floors
    est = max(candidates) if candidates else 2.0
    floor_won = bool(floors) and (base is None or max(floors) > base)

    commercial = 0.7 * ((101 - peak) / 100.0 if peak else 0.0) + 0.3 * cert
    influence = (501 - rank) / 500.0 if rank else 0.0
    relevance = min(1.0, max(0.0, (base - 1) / 8)) if base is not None else 0.0
    # Same 0-1 scale as before: Prominence 0.5 is Z=0 (40,000 streams/yr).
    prominence = min(1.0, max(0.0, 0.5 + (est - 4.6) / 6))
    breakdown = "; ".join(parts) if parts else "no chart/canon/listening signal found"
    if floor_won:
        breakdown += " (held up by its chart/canon floor)"
    return {
        "lookup_failed": False,
        "commercial": round(commercial, 3),
        "influence": round(influence, 3),
        "relevance": round(relevance, 3),
        "prominence": round(prominence, 3),
        "streams_per_year": int(round(10 ** est)),
        "signals": len(ests) + len(floors),
        "breakdown": breakdown,
    }
