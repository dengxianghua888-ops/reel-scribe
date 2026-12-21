"""Install conda-forge FFmpeg 7.1 into a prefix for the golden-baseline version matrix (CI only).

The solve is pinned by package version and by publication date, so a rerun picks the same builds:
    python .github/ci/install_conda_ffmpeg.py "$RUNNER_TEMP/ffmpeg-7.1"
Prints the resolved ffmpeg, libass, x264 and fontconfig builds. Needs ``py-rattler`` (see
.github/ci/ffmpeg71-requirements.txt). Nothing here is used at runtime.
"""

import asyncio
import datetime
import sys

SPECS = ["ffmpeg ==7.1.1", "fonts-conda-ecosystem"]
PUBLISHED_BEFORE = datetime.datetime(2026, 12, 21, tzinfo=datetime.timezone.utc)
SHOWN = ("ffmpeg", "libass", "x264", "fontconfig")


async def install(prefix):
    from rattler import VirtualPackage, install as rattler_install, solve

    records = await solve(
        sources=["conda-forge"],
        specs=SPECS,
        platforms=["linux-64", "noarch"],
        virtual_packages=VirtualPackage.detect(),
        exclude_newer=PUBLISHED_BEFORE,
    )
    for record in records:
        if record.name.normalized in SHOWN:
            print(record.name.normalized, record.version, record.build, record.url, flush=True)
    await rattler_install(records, target_prefix=prefix, show_progress=False)


if __name__ == "__main__":
    asyncio.run(install(sys.argv[1]))
