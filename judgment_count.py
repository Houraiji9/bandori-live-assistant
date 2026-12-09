"""Judgment totals are official visible hits, never SSMC motion-row counts.

The bundled public catalog keeps normal local-chart users fully offline.
Unknown/custom identities fail to None. This module never compiles or retimes input.
"""
import json
from functools import lru_cache
from pathlib import Path
from songbook import DIFFICULTIES, bestdori_hit_nodes


def _positive(value):
    return value if type(value) is int and value > 0 else None


@lru_cache(maxsize=1)
def _catalog():
    try:
        return json.loads((Path(__file__).parent/'presets/song_notes.json').read_text('utf-8'))['songs']
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _json_count(path):
    try:
        raw = json.loads(Path(path).read_text('utf-8-sig'))
        events = raw.get('chart', raw.get('notes')) if isinstance(raw, dict) else raw
        if not isinstance(events, list) or any(
                not isinstance(e, dict) or e.get('type') not in
                ('BPM', 'System', 'Single', 'Long', 'Slide', 'Directional') for e in events):
            return None
        return _positive(len(bestdori_hit_nodes(raw)))
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None


def judgment_count(book, song_id, difficulty):
    """Return a proved positive count or None; no network/device access.

    JSON-only/custom charts use their own visible nodes. Local SSMC charts use
    public song metadata; hidden and visible intermediate nodes share row types
    in SSMC, so their header/row count cannot establish a judgment total.
    """
    if difficulty not in DIFFICULTIES:
        return None
    key = (int(song_id), difficulty)
    online = getattr(book, '_online_charts', {}).get(key)
    if key not in getattr(book, '_charts', {}) and online:
        return _json_count(online)
    meta = getattr(book, '_metadata', {}).get(str(song_id), {})
    index = str(DIFFICULTIES.index(difficulty))
    notes = meta.get('notes', meta.get('noteCount', {}))
    if isinstance(notes, dict) and _positive(notes.get(index)) is not None:
        return notes[index]
    entry = _catalog().get(str(song_id), {})
    # Do not apply a public ID's number to an unrelated private/custom song.
    titles = {t for t in meta.get('musicTitle', []) if isinstance(t, str) and t}
    if titles.intersection(entry.get('musicTitle', [])):
        return _positive(entry.get('notes', {}).get(index))
    return None
