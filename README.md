# 3Dmusic-map

Every recorded song is one point in a 3D landscape you fly through and listen to. Songs move daily and leave glowing trails.

## The axes

- **X = Chronology**, in days from first official release date. Origin (0,0,0) is July 6, 1974, the beginning of disco ("Rock the Boat," first disco #1). Pre-disco is negative X. The leading edge is always today.
- **Y = Tempo**, plain BPM, 0 to 1000. Origin is 120 BPM. The floor is the base plane at 0 BPM.
- **Z = Cultural prominence**, mainstream (front) to underground (deep), shown as an equivalent streams per year on a log scale. Z=0 is about 40,000 streams a year: a song with a real audience of thousands, known in its world, unknown outside it. Not streams alone: each reach signal (ListenBrainz listens, Wikipedia pageviews, YouTube views) gives its own estimate and they are averaged, then chart peak, certification and the Rolling Stone 500 act as floors the estimate cannot fall below. A 1984 landmark can sit mainstream of the origin even with modest current streams, because its chart peak and influence count. Details and weights in `resolvers/prominence.py`.

## The system

The guess is the unit of the map, not the fact. The system places each track in a cascade, one axis at a time, in order:

1. **Chronology first.** Find the first release date (MusicBrainz, then web search). An approximation; it recalculates tomorrow.
2. **Tempo second, confined to the chronology placement.** Measure the BPM with AcousticBrainz (free, no key), using the MusicBrainz recording ID from step 1. One integer; a simple estimation that will change tomorrow.
3. **Culture last, confined to both prior placements.** Estimate cultural prominence from reach evidence (ListenBrainz listens, Wikipedia pageviews, YouTube views per year), with chart peak, certifications and Rolling Stone 500 rank as floors. Estimate, drop it in; the axis resets the next day and recomputes all tracks.

Every day all tracks move dynamically. The daily engine re-runs the three resolvers for every track and saves one snapshot per day. Trails come from the snapshots.

## The data

- `data/snapshots/YYYY-MM-DD.json` — one snapshot per day. `2026-11-20.json` is the first hand-trained snapshot: 20 tracks, each with its date, BPM, popularity estimate, axis pixels, screen position, and confidence/provenance. Each daily run adds a new file and never rewrites an earlier one.
- `data/snapshots/index.json` — the list of snapshot dates. The viewer reads it to load the history.
- `docs/layout-spec.md` — the full layout spec (V7).
- `music-map-10-tracks.svg` / `.png` — graph 1, tracks 1-10, numbers on the dots, key on the side.
- `music-map-20-tracks.svg` / `.png` — graph 2, tracks 1-20, numbers on the dots, key on the side.

## The site

GitHub Pages serves `index.html`, a real 3D viewer (Three.js).

- **Locate any track.** The search box (press `/`) finds any published song through Apple's iTunes Search API (free, no key). Pick one and the camera flies to it; if it is not on the map yet, it is placed live, one axis at a time:
  1. Chronology: MusicBrainz earliest release date (iTunes date as a flagged fallback).
  2. Tempo: measured in the browser from the 30-second preview (`js/bpm.js`, spectral-flux onset detection plus autocorrelation). It reports a confidence and the tempos a listener could also hear (half-time, double-time). Checked against the 20 hand-trained tracks: 15 of 19 within 4%, and 3 more with the curated value among the alternates.
  3. Culture: ListenBrainz listens across every matching MusicBrainz recording, x100 as a rough streams/yr equivalent, flagged low.
- **Track card.** Artwork, release date, tempo, reach, a confidence bar per axis, how far the track has moved, a preview player, a share link, and (for your tracks) "Add to the shared map".
- **Share links.** The address bar holds the open track (`#t=Artist/Title`); opening that link places and opens the track for anyone.
- **Halos.** The soft glow around each point is how unsure the map still is: the less certain its axes, the wider it glows.
- **Fly and listen.** Drag to orbit, scroll to zoom, W A S D to fly, Q / E down and up, Shift for speed. "Listen while you fly" plays the song nearest the centre of the view, crossfading as you move.
- **Time.** The timeline scrubs through every daily snapshot; play animates the history with fading trails.

The three planes are drawn in color: blue Chronology, red Tempo, green Popularity. The flat 2D graph is still in the repo (`music-map-20-tracks.png`) and linked from the page.

No paid APIs. MusicBrainz, ListenBrainz, Wikipedia, Wikimedia and iTunes Search are free with no key. YouTube is read from the public page (yt-dlp).

Spotify is no longer used. Spotify removed the audio-features endpoints for Development Mode apps on Nov 27, 2024, and removed the `popularity` field for Development Mode apps in Feb/Mar 2026. Extended Quota (the only way to get them back) is granted only to registered businesses with 250,000+ monthly active users, so an individual project cannot get it. The resolvers were rewired to free sources instead; no Spotify secrets are needed.

## Add a track to the shared map

Tracks placed from the site are saved in that browser. To add one for everyone, open it and click "Add to the shared map": that opens a pre-filled "Map a track" issue on GitHub (the browser's measured BPM and date ride along). A maintainer approves it by adding the `map-approved` label (create that label once under Issues, Labels). The `Map a submitted track` workflow then places it with the full cascade (`resolvers/add_from_issue.py`), commits it to today's snapshot, comments the result, and closes the issue. Only people with triage access can add labels, so nothing reaches the shared map unreviewed.

The resolvers live in `resolvers/`:
- `chronology.py` — MusicBrainz earliest release date (free, no key). Handles artist names with punctuation (e.g. Run-D.M.C.) by normalizing names and falling back from the exact-phrase search to an artist-MBID search to a title-only search.
- `tempo.py` — AcousticBrainz BPM (free, no key), using the MusicBrainz recording ID from the chronology step. AcousticBrainz stopped collecting in 2022, so for newer tracks the browser-measured BPM from the submission is used instead.
- `popularity.py` — YouTube views per year via yt-dlp (no key).
- `prominence.py` — cultural prominence (V2): ListenBrainz listens, Wikipedia pageviews and YouTube views averaged as reach evidence, with Wikipedia chart peak and certifications and the Rolling Stone 500 as floors. Against the 20 curator-checked reach values it is off by a median 0.56 decades (V1: 3.2). Wikimedia requests are spaced, retried on rate limits and cached per run; if Wikipedia still cannot be reached the result is "unknown", and the daily run keeps that track's previous place instead of scoring zeros.
- `recompute.py` — the cascade orchestrator. `python resolvers/recompute.py "Artist" "Title"` places one track; `python resolvers/recompute.py --daily` re-runs every track and writes `data/snapshots/<today>.json`.
- `add_from_issue.py` — places a track from an approved issue.
- `requirements.txt` — `requests`, `yt-dlp`.

No secrets are needed. The daily workflow (`.github/workflows/daily.yml`, 12:00 UTC) and the submission workflow (`.github/workflows/map-track.yml`) need no credentials beyond the built-in token.

## Status

Hand-training first, then scale up. 20 tracks mapped by hand (Nov 20, 2026) and curator-checked: 9 of 10 passed as-is in the first set; one correction (Mike Love, Babylon Control, whose 13M-view YouTube video moved it ~200 px from deep underground to mainstream of the origin). The 3D viewer is live. The user-input form and the full-cascade resolvers are built; the daily engine (`.github/workflows/daily.yml`, 12:00 UTC) re-runs every track once a day.
