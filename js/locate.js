// Locate any published track, in the browser, with free no-key sources.
//
//   search(term)            iTunes Search: suggestions with artwork and a 30 s preview
//   bestMatch(hits, a, t)   pick the original recording, not a remix, live or cover
//   measureTempo(url)       decode the preview and estimate BPM (js/bpm.js)
//   placeTrack(a, t, hit)   the cascade: chronology, then tempo, then culture
//
// Chronology: MusicBrainz earliest release date; iTunes release date if
//   MusicBrainz has none (often a reissue date, so flagged low).
// Tempo: measured from the iTunes preview; 120 BPM as a flagged guess if none.
// Culture: the same reach evidence as the shared map's resolver
//   (resolvers/prominence.py, V2), as far as a browser can get it:
//   ListenBrainz listens x100 (weight 1) and Wikipedia pageviews/month
//   x15,000 (weight 0.8), averaged on a log scale. The shared map adds
//   chart-peak and canon floors and YouTube. Z=0 as a flagged guess if
//   there is no signal. The daily update refines all of it.

import { detectBPM } from './bpm.js';

const ORIGIN = Date.UTC(1974, 6, 6);
const LB_TO_STREAMS = 100, LB_MIN = 50;
const PV_TO_STREAMS = 15000;

export function normName(s) {
  return (s || '').toLowerCase()
    .normalize('NFKD').replace(/[\u0300-\u036f]/g, '')
    .replace(/&/g, 'and').replace(/[^a-z0-9]/g, '');
}
// Title without bracketed qualifiers: "On & On (Single Version)" -> "onandon".
export function coreTitle(s) {
  return normName((s || '').replace(/\s*[\(\[].*?[\)\]]\s*/g, ' ').replace(/\s+-\s+.*$/, ''));
}
export function mainArtist(s) {
  return normName((s || '').split(/\s*(?:,|&| and | feat\.? | ft\.? | featuring | x | with )\s*/i)[0]);
}

// One key per song across sources: "Sade|smoothoperator".
export function keyOf(artist, title) { return mainArtist(artist) + '|' + coreTitle(title); }
// Drop store qualifiers: "Blue Monday (2023 Digital Master)" -> "Blue Monday".
export function cleanTitle(s) {
  return (s || '').replace(/\s*[\(\[][^\)\]]*\b(version|remaster(ed)?|master|mono|stereo|from |single|soundtrack)[^\)\]]*[\)\]]/gi, '').trim() || s;
}

export function daysFromOrigin(iso) {
  const [y, m, d] = iso.split('-').map(Number);
  return Math.round((Date.UTC(y, m - 1, d) - ORIGIN) / 86400000);
}
function normDate(d) {
  if (!d) return null;
  if (d.length === 4) return d + '-07-01';
  if (d.length === 7) return d + '-01';
  return d.slice(0, 10);
}

// ---------- iTunes ----------
export async function search(term, limit = 8) {
  const url = 'https://itunes.apple.com/search?media=music&entity=song&limit=' + limit +
    '&term=' + encodeURIComponent(term);
  const r = await fetch(url);
  if (!r.ok) throw new Error('iTunes search ' + r.status);
  const d = await r.json();
  return (d.results || []).filter(x => x.kind === 'song').map(x => ({
    artist: x.artistName,
    title: x.trackName,
    album: x.collectionName,
    releaseDate: x.releaseDate ? x.releaseDate.slice(0, 10) : null,
    previewUrl: x.previewUrl || null,
    artwork: x.artworkUrl100 ? x.artworkUrl100.replace('100x100bb', '300x300bb') : null,
    itunesUrl: x.trackViewUrl || null,
  }));
}

const VERSION_WORDS = /\b(remix|mix|live|edit|version|cover|karaoke|instrumental|acoustic|tribute|demo|rework|dub|re-?recorded|re-?eq|in the style of)(e?s)?\b/i;

// Score how likely a hit is the original recording of artist - title.
function matchScore(h, artist, title) {
  const a = normName(artist), t = coreTitle(title);
  const ha = normName(h.artist), hm = mainArtist(h.artist);
  let s = 0;
  if (ha === a || hm === a) s += 4;
  else if (ha.includes(a) || a.includes(hm)) s += 2;
  else return -1;
  const ht = coreTitle(h.title);
  if (ht === t) s += 4;
  else if (ht.startsWith(t) || t.startsWith(ht)) s += 2;
  else return -1;
  const extra = (h.title + ' ' + (h.album || '')).replace(new RegExp(title.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'i'), '');
  if (VERSION_WORDS.test(extra) && !VERSION_WORDS.test(title)) s -= 3;
  if (/single version|original/i.test(h.title)) s += 1;
  if (/remaster/i.test(h.title)) s -= 0.5;
  if (h.previewUrl) s += 1;
  return s;
}
export function bestMatch(hits, artist, title) {
  let best = null, bestS = 0;
  for (const h of hits) {
    const s = matchScore(h, artist, title);
    if (s > bestS || (s === bestS && best && h.releaseDate && h.releaseDate < best.releaseDate)) { best = h; bestS = s; }
  }
  return best;
}
export async function findOnITunes(artist, title) {
  try { return bestMatch(await search(artist + ' ' + title, 15), artist, title); }
  catch (e) { return null; }
}

// ---------- tempo from the preview ----------
const tempoCache = new Map();
export async function measureTempo(previewUrl) {
  if (!previewUrl) return null;
  if (tempoCache.has(previewUrl)) return tempoCache.get(previewUrl);
  const job = (async () => {
    const buf = await (await fetch(previewUrl)).arrayBuffer();
    const sr = 22050;
    const Ctx = window.OfflineAudioContext || window.webkitOfflineAudioContext;
    const ctx = new Ctx(1, sr * 31, sr);
    const audio = await ctx.decodeAudioData(buf);
    const n = audio.length, mono = new Float32Array(n);
    for (let c = 0; c < audio.numberOfChannels; c++) {
      const ch = audio.getChannelData(c);
      for (let i = 0; i < n; i++) mono[i] += ch[i] / audio.numberOfChannels;
    }
    return detectBPM(mono, audio.sampleRate);
  })().catch(() => null);
  tempoCache.set(previewUrl, job);
  return job;
}

// ---------- MusicBrainz + ListenBrainz ----------
async function mbSearch(query, limit) {
  for (let attempt = 0; attempt < 3; attempt++) {
    const r = await fetch('https://musicbrainz.org/ws/2/recording/?fmt=json&limit=' + limit + '&query=' + encodeURIComponent(query));
    if (r.status === 503) { await new Promise(res => setTimeout(res, 1100 * (attempt + 1))); continue; }
    if (!r.ok) return [];
    return (await r.json()).recordings || [];
  }
  return [];
}
// Earliest release date and every matching recording id.
export async function musicBrainz(artist, title) {
  const a = normName(artist), t = coreTitle(title);
  const pick = recs => {
    let date = null, mbid = null; const ids = [];
    for (const rec of recs) {
      const ac = (rec['artist-credit'] || []).map(c => c.name || (c.artist && c.artist.name) || '').join(' ');
      if (normName(ac) !== a && mainArtist(ac) !== a && !normName(ac).startsWith(a)) continue;
      if (coreTitle(rec.title) !== t) continue;
      ids.push(rec.id);
      const d = normDate(rec['first-release-date']);
      if (d && (!date || d < date)) { date = d; mbid = rec.id; }
    }
    return { date, mbid, ids };
  };
  const q = s => s.replace(/["\\]/g, ' ');
  let found = pick(await mbSearch('artist:"' + q(artist) + '" AND recording:"' + q(title) + '"', 50));
  if (!found.ids.length) found = pick(await mbSearch('recording:"' + q(title) + '"', 100));
  return found;
}
export async function listenBrainzListens(mbids) {
  if (!mbids || !mbids.length) return null;
  const r = await fetch('https://api.listenbrainz.org/1/popularity/recording', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ recording_mbids: mbids.slice(0, 100) }),
  });
  if (!r.ok) return null;
  const rows = await r.json();
  let listens = 0, users = 0;
  for (const x of rows) { listens += x.total_listen_count || 0; users = Math.max(users, x.total_user_count || 0); }
  return listens ? { listens, users } : null;
}

// ---------- Wikipedia pageviews (CORS-enabled, no key) ----------
export async function wikipediaViews(artist, title) {
  const api = 'https://en.wikipedia.org/w/api.php?origin=*&format=json&action=query&list=search&srlimit=5&srsearch=' +
    encodeURIComponent(artist + ' ' + title + ' song');
  const r = await fetch(api);
  if (!r.ok) return null;
  const want = coreTitle(title);
  let page = null, best = 0;
  for (const h of ((await r.json()).query || {}).search || []) {
    const base = coreTitle(h.title.replace(/\s*\([^)]*\)\s*$/, ''));
    const score = base === want ? 3 : (base.includes(want) || want.includes(base)) ? 2 : 0;
    if (score > best) { best = score; page = h.title; }
  }
  if (!page) return null;
  const end = new Date(), start = new Date(Date.now() - 365 * 86400000);
  const ymd = d => d.toISOString().slice(0, 10).replace(/-/g, '');
  const pv = await fetch('https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/' +
    encodeURIComponent(page.replace(/ /g, '_')) + '/monthly/' + ymd(start) + '/' + ymd(end));
  if (!pv.ok) return null;
  const items = (await pv.json()).items || [];
  if (!items.length) return null;
  return { page, perMonth: items.reduce((s, x) => s + x.views, 0) / items.length };
}

// ---------- the cascade ----------
// onStep(text) reports progress for the UI.
export async function placeTrack(artist, title, hit, onStep = () => {}) {
  hit = hit || await findOnITunes(artist, title);
  const conf = {}, prov = {};

  onStep('Finding the first release date…');
  let mb = { date: null, mbid: null, ids: [] };
  try { mb = await musicBrainz(artist, title); } catch (e) {}
  let date = mb.date;
  if (date) { conf.chrono = 'medium'; prov.chrono = 'MusicBrainz earliest release'; }
  else if (hit && hit.releaseDate) { date = hit.releaseDate; conf.chrono = 'low'; prov.chrono = 'iTunes release date (may be a reissue)'; }
  else { date = new Date().toISOString().slice(0, 10); conf.chrono = 'low'; prov.chrono = 'no date found; placed at today'; }

  onStep('Listening to the preview for the tempo…');
  let bpm = 120, tempo = null;
  if (hit && hit.previewUrl) tempo = await measureTempo(hit.previewUrl);
  if (tempo && tempo.bpm) {
    bpm = tempo.bpm;
    conf.tempo = tempo.confidence >= 0.65 ? 'medium' : 'medium-low';
    prov.tempo = 'measured from the 30 s preview (confidence ' + tempo.confidence + ')';
  } else { conf.tempo = 'low'; prov.tempo = 'no preview; placed at the 120 BPM origin'; }

  onStep('Estimating cultural reach…');
  let streams = 40000;
  const [lb, wp] = await Promise.all([
    listenBrainzListens(mb.ids).catch(() => null),
    wikipediaViews(artist, title).catch(() => null),
  ]);
  const ests = [], notes = [];
  if (lb && lb.listens >= LB_MIN) {
    ests.push([Math.log10(lb.listens * LB_TO_STREAMS), 1.0]);
    notes.push('ListenBrainz ' + lb.listens.toLocaleString() + ' listens by ' + lb.users.toLocaleString() + ' people');
  }
  if (wp && wp.perMonth > 0) {
    ests.push([Math.log10(wp.perMonth * PV_TO_STREAMS), 0.8]);
    notes.push('Wikipedia ~' + Math.round(wp.perMonth).toLocaleString() + ' views/month');
  }
  if (ests.length) {
    const w = ests.reduce((s, e) => s + e[1], 0);
    streams = Math.pow(10, ests.reduce((s, e) => s + e[0] * e[1], 0) / w);
    conf.culture = ests.length >= 2 ? 'medium-low' : 'low';
    prov.culture = notes.join('; ') + ' (no chart or canon floor in the browser)';
  } else { conf.culture = 'low'; prov.culture = 'no listening or Wikipedia data; placed at Z=0'; }

  const alts = tempo ? tempo.candidates.filter(c => c.bpm !== bpm && c.score >= 0.6).map(c => c.bpm) : [];
  return {
    artist: hit ? hit.artist : artist, title, date, day_offset: daysFromOrigin(date),
    bpm, bpm_alternates: alts,
    streams_per_year: Math.round(streams),
    popularity: '~' + Math.round(streams).toLocaleString() + ' streams/yr equivalent (browser estimate)',
    confidence: 'chrono: ' + conf.chrono + ' (' + prov.chrono + '); tempo: ' + conf.tempo + ' (' + prov.tempo + '); culture: ' + conf.culture + ' (' + prov.culture + ')',
    conf, mbid: mb.mbid,
    artwork: hit ? hit.artwork : null, previewUrl: hit ? hit.previewUrl : null, itunesUrl: hit ? hit.itunesUrl : null,
  };
}
