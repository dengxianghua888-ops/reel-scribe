"""Synthetic material archetypes for routing evals: deterministic ``material-brief/1`` inputs.

These stand in for what media-inspect / media-signal-scan / sync-offset-measure would report on
real files. They exercise R2 priors; they say nothing about how real footage measures.
"""

from harness.intent import material_brief as mb


def _video(name, seconds, width=1920, height=1080, channels=2, audio=True):
    streams = [{"codec_type": "video", "width": width, "height": height, "avg_frame_rate": "30/1"}]
    if audio:
        streams.append({"codec_type": "audio", "channels": channels})
    return {"duration": seconds, "streams": streams}


def _speech_rms(n=120):
    # phrases of 3-6 loud windows separated by 1-2 near-silent windows, varied level
    out, i = [], 0
    while len(out) < n:
        out += [-18 - (i * 7 % 9) for _ in range(3 + i % 4)] + [-55] * (1 + i % 2)
        i += 1
    return out[:n]


def _music_rms(n=120):
    return [-14 - (i % 3) * 0.5 for i in range(n)]


def _mixed_rms(n=120):
    return [(-55 if i % 9 == 0 else -22 - (i * 5 % 11)) for i in range(n)]


def archetype(name):
    assets, sync, attachments = [], [], []
    if name == "generic-video":
        assets = [{"name": "素材.mp4", "probe": _video("素材.mp4", 120)}]
    elif name == "document":
        attachments = ["文稿.docx"]
    elif name == "talking":
        assets = [
            {
                "name": "口播0412.mp4",
                "probe": _video("", 420, 1080, 1920, 1),
                "signals": {"audio_rms_db": _speech_rms(), "frame_diff_hits": 8, "video_seconds": 420},
            }
        ]
    elif name == "multicam":
        for cam in "ABC":
            assets.append(
                {
                    "name": f"cam_{cam}.mp4",
                    "probe": _video("", 1800 + "ABC".index(cam) * 0.4),
                    "signals": {"audio_rms_db": _speech_rms(), "frame_diff_hits": 30, "video_seconds": 1800},
                }
            )
        sync = [
            {"a": "cam_A.mp4", "b": "cam_B.mp4", "correlation": 0.82},
            {"a": "cam_A.mp4", "b": "cam_C.mp4", "correlation": 0.77},
        ]
    elif name == "music":
        for i in range(6):
            assets.append(
                {
                    "name": f"clip{i + 1:02d}.mp4",
                    "probe": _video("", 25 + i * 3, 1080, 1920),
                    "signals": {"audio_rms_db": _music_rms(), "frame_diff_hits": 18, "video_seconds": 25 + i * 3},
                }
            )
    elif name == "screen":
        assets = [
            {
                "name": "录屏2026-12-01.mp4",
                "probe": _video("", 900, 2560, 1440),
                "signals": {"audio_rms_db": _speech_rms(), "frame_diff_hits": 20, "video_seconds": 900},
            }
        ]
    elif name == "feature":
        assets = [
            {
                "name": "feature.mkv",
                "probe": _video("", 6600, 3840, 1606, 6),
                "signals": {"audio_rms_db": _mixed_rms(), "frame_diff_hits": 1500, "video_seconds": 6600},
            }
        ]
    elif name == "images":
        assets = [{"name": f"photo{i}.jpg"} for i in range(1, 7)]
    elif name == "clips":
        for i in range(9):
            assets.append(
                {
                    "name": f"IMG_{4100 + i * 7}.mov",
                    "probe": _video("", 15 + i * 4, 1080, 1920),
                    "signals": {"audio_rms_db": _mixed_rms(), "frame_diff_hits": 6, "video_seconds": 15 + i * 4},
                }
            )
    elif name not in (None, ""):
        raise ValueError("MATERIAL_ARCHETYPE_UNKNOWN:" + name)
    return mb.build(assets, sync, attachments)


NAMES = ("generic-video", "document", "talking", "multicam", "music", "screen", "feature", "images", "clips")
