"""Load the editing runtime for harness code that plans and runs work (the vertical slice).

Routing alone needs only ``editing``, and only when it measures material files: the plan modules that
``load`` adds are not part of the installed package.
"""

import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / "runtime"


def editing():
    """The operation runtime alone."""
    if str(RUNTIME) not in sys.path:
        sys.path.insert(0, str(RUNTIME))
    import editing_runtime

    return editing_runtime


def load():
    editing_runtime = editing()
    import acceptance
    import color_ops
    import content_checks
    import judgments
    import media_ops
    import memo_cache
    import plan_check
    import plan_executor
    import scheduler

    return SimpleNamespace(
        rt=editing_runtime,
        judgments=judgments,
        plan_check=plan_check,
        executor=plan_executor,
        scheduler=scheduler,
        memo_cache=memo_cache,
        acceptance=acceptance,
        content_checks=content_checks,
        color_ops=color_ops,
        media_ops=media_ops,
    )


def tools():
    rt = editing()
    ffmpeg = os.environ.get("EDITING_FFMPEG") or shutil.which("ffmpeg")
    ffprobe = os.environ.get("EDITING_FFPROBE") or shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise RuntimeError("FFMPEG_REQUIRED: set EDITING_FFMPEG and EDITING_FFPROBE or put both on PATH")
    return rt.Tools(ffmpeg, ffprobe)
