"""Material brief from real files (roadmap batch 3): measure each file with runtime operations.

Every measurement runs through ``editing_runtime.run`` and leaves a receipt: ``media-inspect`` for
streams and duration, ``media-signal-scan`` over the first ``scan_seconds`` for audio RMS windows
and frame-to-frame luma changes. The brief stays heuristic (``material_brief.HEURISTIC``); it orders
retrieval and fills plan parameters, it never judges content. Text inside the files is not read.
"""

from pathlib import Path

from harness import runtime_bridge
from harness.intent import material_brief

MEDIA_KINDS = ("video", "audio", "image")


def _scan(rt, tools, folder, ref, probe, seconds):
    has_video = any(s.get("codec_type") == "video" for s in probe["streams"])
    has_audio = any(s.get("codec_type") == "audio" for s in probe["streams"])
    if not (has_video or has_audio):
        return {}, None
    end = min(probe["duration"], seconds)
    request = {
        "operation": "media-signal-scan",
        "source": ref,
        "start": 0,
        "end": end,
        "max_rows": 200000,
        "video": {"width": 16, "height": 16, "delta_threshold": 20} if has_video else None,
        "audio": {"sample_rate": 16000, "window_samples": 1600, "rms_threshold_db": material_brief.SILENCE_DB}
        if has_audio
        else None,
    }
    receipt = rt.run(request, folder, tools)
    if receipt["status"] != "SUCCEEDED":
        return {}, receipt
    result = receipt["result"]
    signals = {}
    if result["audio"] and result["audio"]["status"] == "MEASURED":
        signals["audio_rms_db"] = [
            w["rms_dbfs"] if w["rms_dbfs"] is not None else -160.0 for w in result["audio"]["windows"]
        ]
    if result["video"]:
        signals["frame_diff_hits"] = len(result["video"]["threshold_crossings"])
        signals["video_seconds"] = end
    return signals, receipt


def from_files(paths, folder, tools=None, *, attachments=(), scan_seconds=60):
    """Return ``(brief, materials)``; ``materials`` hold each file's ref, probe and receipt paths."""
    bridge = runtime_bridge.load()
    rt = bridge.rt
    tools = tools or runtime_bridge.tools()
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    assets, materials = [], []
    for i, path in enumerate(paths):
        path = Path(path).resolve()
        ref = {"path": str(path), "sha256": rt.sha256(path)}
        entry = {"name": path.name, "ref": ref, "probe": None, "receipts": []}
        if material_brief.kind_of(path.name) in MEDIA_KINDS:
            inspect = rt.run({"operation": "media-inspect", "source": ref}, folder / f"inspect-{i:02d}", tools)
            entry["receipts"].append(str(folder / f"inspect-{i:02d}" / "receipt.json"))
            if inspect["status"] == "SUCCEEDED":
                entry["probe"] = inspect["result"]["media"]
                signals, scan = _scan(rt, tools, folder / f"signals-{i:02d}", ref, entry["probe"], scan_seconds)
                if scan is not None:
                    entry["receipts"].append(str(folder / f"signals-{i:02d}" / "receipt.json"))
                entry["signals"] = signals
        assets.append({"name": path.name, "probe": entry["probe"], "signals": entry.get("signals")})
        materials.append(entry)
    attached = [Path(a).resolve() for a in attachments]
    brief = material_brief.build(assets, attachments=[str(a) for a in attached])
    brief["measurement"] = {
        "scan_seconds": scan_seconds,
        "receipts": [r for m in materials for r in m["receipts"]],
        "method": material_brief.HEURISTIC,
    }
    for a in attached:
        materials.append(
            {
                "name": a.name,
                "ref": {"path": str(a), "sha256": rt.sha256(a)},
                "probe": None,
                "receipts": [],
                "attachment": True,
            }
        )
    return brief, materials
