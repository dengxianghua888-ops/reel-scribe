"""R2 material brief (``material-brief/1``) and scenario priors.

Built from cheap measurements that existing atomics already provide: ``media-inspect`` (ffprobe
streams and duration), ``media-signal-scan`` (audio RMS windows, frame differences) and
``sync-offset-measure`` (correlation between files). Speech and music likelihoods are
heuristic-v0: they are priors for retrieval ordering, never content judgments.
"""

import json
import math
import re
import statistics
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PRIORS_PATH = ROOT / "registry" / "material-priors.json"
EXT_KIND = {
    "video": {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mxf"},
    "audio": {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"},
    "image": {".png", ".jpg", ".jpeg", ".webp", ".heic", ".tif", ".tiff"},
    "subtitle": {".srt", ".vtt", ".ass", ".ssa"},
    "document": {".txt", ".md", ".docx", ".doc", ".pdf"},
    "lut": {".cube"},
}
SILENCE_DB = -45.0
HEURISTIC = "heuristic-v0"


def kind_of(name, probe=None):
    suffix = Path(name).suffix.lower()
    for kind, suffixes in EXT_KIND.items():
        if suffix in suffixes:
            if (
                kind == "video"
                and probe is not None
                and not any(s.get("codec_type") == "video" for s in probe.get("streams", []))
            ):
                return "audio"
            return kind
    return "unknown"


def _fps(stream):
    try:
        value = Fraction(stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "0/1")
        return round(float(value), 3) if value else None
    except (ValueError, ZeroDivisionError):
        return None


def _audio_features(rms_db):
    if not rms_db:
        return {"silence_ratio": None, "loudness_mean_db": None, "speech_likelihood": None, "music_likelihood": None}
    loud = [v for v in rms_db if v > SILENCE_DB]
    silence = 1 - len(loud) / len(rms_db)
    flips = sum(1 for a, b in zip(rms_db, rms_db[1:], strict=False) if (a > SILENCE_DB) != (b > SILENCE_DB))
    flip_rate = flips / max(1, len(rms_db) - 1)
    spread = statistics.pstdev(loud) if len(loud) > 1 else 0.0
    speech = min(
        1.0,
        max(0.0, (min(silence, 0.45) / 0.45) * 0.5 + min(flip_rate / 0.15, 1.0) * 0.3 + min(spread / 8.0, 1.0) * 0.2),
    )
    music = min(1.0, max(0.0, (1 - min(silence / 0.05, 1.0)) * 0.6 + (1 - min(spread / 6.0, 1.0)) * 0.4))
    if silence > 0.9:
        speech, music = 0.0, 0.0
    return {
        "silence_ratio": round(silence, 3),
        "loudness_mean_db": round(statistics.fmean(loud), 2) if loud else None,
        "speech_likelihood": round(speech, 3),
        "music_likelihood": round(music, 3),
    }


def display_size(stream):
    """``(width, height)`` a video stream is shown at; ffprobe reports the stored picture, before any turn.

    The same rule as ``runtime/media_tools.py``, which routing does not load.
    """
    width, height = int(stream["width"]), int(stream["height"])
    turns = [row["rotation"] for row in stream.get("side_data_list", []) if "rotation" in row]
    turn = float(turns[0] if turns else stream.get("tags", {}).get("rotate", 0))
    return (height, width) if abs(turn % 180 - 90) < 1 else (width, height)


def build_asset(name, probe=None, signals=None):
    """One asset's brief. ``probe`` is ffprobe-like; ``signals`` may hold ``audio_rms_db`` and
    ``frame_diff_hits`` (count over ``video_seconds``)."""
    probe = probe or {}
    streams = probe.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    width, height = display_size(video) if (video or {}).get("width") and video.get("height") else (None, None)
    orientation = None
    if width and height:
        orientation = "portrait" if height > width else "landscape" if width > height else "square"
    duration = probe.get("duration")
    brief = {
        "name": Path(name).name,
        "kind": kind_of(name, probe if probe else None),
        "duration_s": round(float(duration), 3) if duration is not None and math.isfinite(float(duration)) else None,
        "width": width,
        "height": height,
        "orientation": orientation,
        "fps": _fps(video) if video else None,
        "has_video": video is not None,
        "has_audio": bool(audio),
        "audio_channels": max((s.get("channels") or 0) for s in audio) if audio else 0,
        "method": HEURISTIC,
    }
    signals = signals or {}
    brief.update(_audio_features(signals.get("audio_rms_db") or []))
    hits, seconds = signals.get("frame_diff_hits"), signals.get("video_seconds")
    brief["visual_change_per_min"] = round(hits * 60.0 / seconds, 2) if hits is not None and seconds else None
    return brief


_TAKE = re.compile(r"^(.*?)[-_ ]?(?:take|t|镜|条)?[-_ ]?(\d{1,3})$", re.IGNORECASE)


def relations(briefs, sync=()):
    """Multicam candidates (similar duration and high correlation) and numbered take sequences."""
    videos = [b for b in briefs if b["kind"] in ("video", "audio") and b["duration_s"]]
    corr = {}
    for row in sync:
        corr[frozenset((row["a"], row["b"]))] = row.get("correlation", 0.0)
    groups = []
    used = set()
    for i, a in enumerate(videos):
        if a["name"] in used:
            continue
        group = [a["name"]]
        for b in videos[i + 1 :]:
            close = abs(a["duration_s"] - b["duration_s"]) <= max(2.0, 0.01 * a["duration_s"])
            c = corr.get(frozenset((a["name"], b["name"])))
            if close and (c is None or c >= 0.6) and c is not None:
                group.append(b["name"])
        if len(group) >= 2:
            used.update(group)
            groups.append(group)
    stems = {}
    grouped = {name for group in groups for name in group}
    for b in briefs:
        if b["name"] in grouped:
            continue
        m = _TAKE.match(Path(b["name"]).stem)
        if m and m.group(1):
            stems.setdefault(m.group(1).lower(), []).append(b["name"])
    sequences = [sorted(v) for v in stems.values() if len(v) >= 2]
    return {"multicam_groups": groups, "take_sequences": sequences}


def build(assets, sync=(), attachments=()):
    """``material-brief/1`` for the whole request."""
    briefs = [build_asset(a["name"], a.get("probe"), a.get("signals")) for a in assets]
    kinds = [kind_of(x) for x in attachments]
    return {
        "schema": "material-brief/1",
        "assets": briefs,
        "relations": relations(briefs, sync),
        "attachments": [{"name": Path(x).name, "kind": k} for x, k in zip(attachments, kinds, strict=True)],
    }


def load_priors(path=None):
    doc = json.loads(Path(path or PRIORS_PATH).read_text(encoding="utf-8"))
    if doc.get("schema") != "material-priors/1":
        raise ValueError("MATERIAL_PRIORS_SCHEMA_INVALID")
    return doc


def _agg(brief):
    media = [a for a in brief["assets"] if a["kind"] in ("video", "audio")]
    videos = [a for a in brief["assets"] if a["kind"] == "video"]

    def mean(key):
        values = [a[key] for a in media if a.get(key) is not None]
        return statistics.fmean(values) if values else None

    return {
        "media": media,
        "video_count": len(videos),
        "image_count": sum(a["kind"] == "image" for a in brief["assets"]),
        "speech": mean("speech_likelihood"),
        "music": mean("music_likelihood"),
        "visual": mean("visual_change_per_min"),
        "durations": [a["duration_s"] for a in media if a.get("duration_s")],
        "names": " ".join(a["name"] for a in brief["assets"]),
    }


def _holds(cond, brief, agg):
    for key, value in cond.items():
        if key == "no_materials":
            ok = (not brief["assets"]) == value
        elif key == "video_count_min":
            ok = agg["video_count"] >= value
        elif key == "video_count_max":
            ok = agg["video_count"] <= value
        elif key == "image_count_min":
            ok = agg["image_count"] >= value
        elif key in ("speech_min", "music_min", "visual_change_min"):
            v = agg[{"speech_min": "speech", "music_min": "music", "visual_change_min": "visual"}[key]]
            ok = v is not None and v >= value
        elif key in ("speech_max", "visual_change_max"):
            v = agg[{"speech_max": "speech", "visual_change_max": "visual"}[key]]
            ok = v is not None and v <= value
        elif key == "duration_min":
            ok = bool(agg["durations"]) and max(agg["durations"]) >= value
        elif key == "duration_max":
            ok = bool(agg["durations"]) and max(agg["durations"]) <= value
        elif key == "multicam":
            ok = bool(brief["relations"]["multicam_groups"]) == value
        elif key == "attachment_kind":
            ok = any(a["kind"] == value for a in brief["attachments"])
        elif key == "name_pattern":
            ok = re.search(value, agg["names"], re.IGNORECASE) is not None
        else:
            raise ValueError("PRIOR_CONDITION_UNKNOWN:" + key)
        if not ok:
            return False
    return True


def priors(brief, table=None):
    """Multiplicative scenario priors (1.0 = neutral) with the rule IDs that fired."""
    table = table or load_priors()
    agg = _agg(brief)
    scores, fired = {}, []
    for rule in table["rules"]:
        if not _holds(rule["when"], brief, agg):
            continue
        fired.append(rule["id"])
        for target, weight in rule.get("boost", {}).items():
            scores[target] = round(scores.get(target, 1.0) * (1 + weight), 4)
        for target, weight in rule.get("suppress", {}).items():
            scores[target] = round(scores.get(target, 1.0) * (1 - weight), 4)
    return {"scores": scores, "fired": fired, "version": table["version"]}
