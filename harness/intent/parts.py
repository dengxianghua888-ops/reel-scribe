"""A change of level for all the sounds, "整体降3dB", in two: one sound by itself and the others. The words for each tell
all that it is of, so that one part can be changed or taken out while the rest stays: "除了音乐以外的整体声音降3dB,整条音乐
降4dB". The clips' own sound can be told clip by clip as well.
"""

OWN = {"track": "voice", "own": True}
_CALLED = {
    "音乐": {"track": "music"},
    "原声": OWN,
    "旁白": {"track": "voice", "own": False},
    "人声": {"track": "voice"},
}


def called(sound):
    """What a segment holds for a sound by its name, ``None`` for "声音"."""
    return _CALLED.get(sound)


def every_sound(op):
    """Whether a change is of the level of all the sounds, none left out."""
    segment = op["params"].get("segment") or {}
    whole = "speed" not in op["params"] and segment.get("whole") and segment.get("track") == "audio"
    return bool(whole) and "audio_id" not in segment and not segment.get("without")


def one_sound(segment):
    """The one sound that a segment for all of the piece is of, or leaves out; ``None`` for any other."""
    if not segment.get("whole") or "audio_id" in segment:
        return None
    one = segment.get("without") or {k: segment[k] for k in ("track", "own") if k in segment}
    return one if one.get("track") in ("music", "voice") else None


def may_be_own(segment):
    """Whether a change of level all through the piece is of the clips' own sound too, or may be: "整条人声" is."""
    left_out = segment.get("without")
    if left_out:
        return left_out.get("track") != "voice" or left_out.get("own") is False
    return "audio_id" not in segment and segment.get("track") != "music" and segment.get("own") is not False


def apart(ops, sound, clip_by_clip=False):
    """The changes with every "整体降3dB" as one of all but ``sound`` and one of ``sound``; with ``clip_by_clip`` "整条
    原声降3dB" is "每段原声降3dB", which one clip can be taken out of."""
    out = [part for op in ops for part in (_by_sound(op, sound) if every_sound(op) else [op])]
    return [_each_clip(op) for op in out] if clip_by_clip else out


def _by_sound(op, sound):
    segment = {k: v for k, v in op["params"]["segment"].items() if k != "track"}
    return [
        dict(op, params=dict(op["params"], segment=dict(segment, **aim)))
        for aim in ({"track": "audio", "without": sound}, sound)
    ]


def _each_clip(op):
    segment = op["params"].get("segment") or {}
    if not segment.get("whole") or segment.get("own") is not True:
        return op
    each = {**{k: v for k, v in segment.items() if k != "whole"}, "places": [[1, -1]], "but": False}
    return dict(op, params=dict(op["params"], segment=each))
