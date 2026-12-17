"""Add a track to the shared map from an approved GitHub issue.

Reads the issue-form body from the ISSUE_BODY environment variable (never
from the command line, so its text is not interpreted by a shell), runs
the cascade, and adds the track to today's snapshot. Prints one JSON line
with the outcome, which the workflow posts back on the issue.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from recompute import place_track, add_to_snapshot


def parse_form(body):
    """Issue forms render as '### Label\\n\\nvalue' sections."""
    fields = {}
    for m in re.finditer(r"^###\s+(.+?)\s*\n+(.*?)(?=\n###\s|\Z)", body or "", re.S | re.M):
        label, value = m.group(1).strip().lower(), m.group(2).strip()
        if value == "_No response_":
            value = ""
        fields[label] = value
    def pick(prefix):
        for k, v in fields.items():
            if k.startswith(prefix):
                return v
        return ""
    return {
        "artist": pick("artist"),
        "track": pick("track"),
        "bpm": pick("tempo"),
        "date": pick("release date"),
    }


def clean(s, limit=200):
    s = re.sub(r"[\x00-\x1f\x7f]", " ", s or "").strip()
    return s[:limit]


def main():
    f = parse_form(os.environ.get("ISSUE_BODY", ""))
    artist, track = clean(f["artist"]), clean(f["track"])
    if not artist or not track:
        print(json.dumps({"ok": False, "reason": "The issue needs both an artist and a track."}))
        return 1
    bpm = None
    if re.fullmatch(r"\d{2,3}", f["bpm"].strip()) and 30 <= int(f["bpm"]) <= 400:
        bpm = int(f["bpm"])
    date_hint = f["date"].strip() if re.fullmatch(r"\d{4}-\d{2}-\d{2}", f["date"].strip()) else None
    track_dict = place_track(artist, track, bpm_hint=bpm, date_hint=date_hint)
    _, added = add_to_snapshot(track_dict)
    print(json.dumps({"ok": True, "added": added, "artist": artist, "track": track,
                      "date": track_dict["date"], "bpm": track_dict["bpm"],
                      "popularity": track_dict["popularity"], "n": track_dict.get("n")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
