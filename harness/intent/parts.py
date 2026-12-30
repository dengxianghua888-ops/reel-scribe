"""A change of level for all the sounds, "整体降3dB", in two: one sound by itself and the others. The words for each tell
all that it is of, so that one part can be changed or taken out while the rest stays: "除了音乐以外的整体声音降3dB,整条音乐
降4dB". The clips' own sound can be told clip by clip as well.
"""

OWN = {"track": "voice", "own": True}
MUSIC = {"track": "music"}
_VOICES = {"own": OWN, "over": {"track": "voice", "own": False}, "any": {"track": "voice"}}
_CALLED = {"音乐": MUSIC, "原声": OWN, "旁白": _VOICES["over"], "人声": _VOICES["any"]}


def called(sound):
    """What a segment holds for a sound by its name, ``None`` for "声音"."""
    return _CALLED.get(sound)


def every_sound(op):
    """Whether a change is of the level of all the sounds, none left out."""
    segment = op["params"].get("segment") or {}
    whole = "speed" not in op["params"] and segment.get("whole") and segment.get("track") == "audio"
    return bool(whole) and "audio_id" not in segment and not segment.get("without")


def all_but_music(op):
    """Whether a change is "除了音乐整体降3dB"."""
    return (op["params"].get("segment") or {}).get("without") == MUSIC


def sounds(segment):
    """The sounds that a segment for all of the piece is of, or leaves out: ``[]`` for all of them and for any other."""
    if not segment.get("whole") or "audio_id" in segment:
        return []
    named = segment.get("without") or {k: segment[k] for k in ("track", "own") if k in segment}
    voice = {k: named[k] for k in ("track", "own") if k in named} if named.get("track") == "voice" else None
    music = named.get("track") == "music" or named.get("music")
    return [one for one in (voice, MUSIC if music else None) if one]


def of_a_clip(segment):
    """The sound that a change of a clip is of, where the same of all of the piece can be told clip by clip."""
    return next((sound for sound in (OWN, _VOICES["over"]) if sound.items() <= segment.items()), None)


def apart_from_one_another(sounds):
    """The sounds with "人声" as "原声" and "旁白" where one of these goes its own way as well."""
    one, both = _VOICES["any"], [_VOICES["own"], _VOICES["over"]]
    if one not in sounds or not any(each in sounds for each in both):
        return sounds
    return [each for each in sounds if each != one and each not in both] + both


def may_be_own(segment):
    """Whether a change of level all through the piece is of the clips' own sound too, or may be: "整条人声" is."""
    left_out = segment.get("without")
    if left_out:
        return left_out.get("track") != "voice" or left_out.get("own") is False
    return "audio_id" not in segment and segment.get("track") != "music" and segment.get("own") is not False


def apart(ops, sound, clip_by_clip=False):
    """The changes with every "整体降3dB" as one of all but ``sound`` and one of ``sound``, and "除了音乐以外的整体声音降
    3dB" as one of all but both; with ``clip_by_clip`` "整条原声降3dB" is "每段原声降3dB", and so is a narration, which one
    clip can be taken out of."""
    out = [part for op in ops for part in _by_sound(op, sound)]
    return [_each_clip(op, sound) for op in out] if clip_by_clip else out


def told_by_clip(op, segments):
    """ "整体降5dB" as one of the other sounds and one "每段原声降5dB" for each sound that these segments of clips are of."""
    ops = [op]
    for segment in (row for row in segments if "audio_id" not in row and row.get("track") != "music"):
        sound = {k: segment[k] for k in ("track", "own") if k in segment} if segment.get("track") == "voice" else OWN
        rest = [part for row in ops for part in _by_sound(row, sound)]
        ops = [_each_clip(row, sound) for row in rest] if len(rest) > len(ops) else ops
    return ops


def beside_a_fixed_clip(ops):
    """The changes without that of the other sounds, where the clips' own went apart from them: the music goes on under a
    clip that is to stay, so "整体降3dB,第2段别动" is of the clips alone, and so is what became of it in a plan."""
    rows = [op["params"].get("segment") or {} for op in ops]
    if not any(row.get("own") is True and (row.get("but") or row.get("places") == [[1, -1]]) for row in rows):
        return ops
    return [op for op, row in zip(ops, rows, strict=True) if not (row.get("without") and OWN in sounds(row))]


def _by_sound(op, sound):
    whole = op["params"].get("segment") or {}
    left_out = _and(whole.get("without"), sound) if every_sound(op) or whole.get("without") else None
    if not left_out or "speed" in op["params"]:
        return [op]
    segment = {k: v for k, v in whole.items() if k not in ("track", "without")}
    return [
        dict(op, params=dict(op["params"], segment=dict(segment, **aim)))
        for aim in ({"track": "audio", "without": left_out}, sound)
    ]


def _and(left_out, sound):
    """What is left out with one more sound, ``None`` where it is already or only the Work tells: "人声" may be "原声"."""
    if not left_out:
        return sound
    if sound == MUSIC:
        return None if left_out == MUSIC or left_out.get("music") else dict(left_out, music=True)
    if left_out == MUSIC:
        return dict(sound, music=True)
    mine, more = left_out.get("own"), sound.get("own")
    if mine is None or more is None or mine is more:
        return None
    return {k: v for k, v in left_out.items() if k != "own"}  # "原声" and "旁白" are the voices


def _each_clip(op, sound):
    segment = op["params"].get("segment") or {}
    if not segment.get("whole") or {k: segment[k] for k in ("track", "own") if k in segment} != sound:
        return op
    each = {**{k: v for k, v in segment.items() if k != "whole"}, "places": [[1, -1]], "but": False}
    return dict(op, params=dict(op["params"], segment=each))
