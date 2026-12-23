#!/usr/bin/env bash
# Install apt packages on a CI runner: install-packages.sh ffmpeg fonts-noto-cjk
#
# The step normally takes under a minute, but a slow mirror connection can use up the whole time limit (2026-12-23,
# twice, on a 61 MB font package). Each download attempt is cut off and tried again on a new connection; apt keeps
# what it already has. Only the download is cut off, never the installation.
set -euo pipefail

seconds=${APT_ATTEMPT_SECONDS:-180}
for attempt in 1 2 3 4; do
  if sudo timeout "$seconds" apt-get update &&
     sudo timeout "$seconds" apt-get install -y --download-only "$@"; then
    exec sudo apt-get install -y "$@"
  fi
  echo "::warning::apt download attempt $attempt failed or took over $seconds s"
done
echo "::error::apt could not download: $*"
exit 1
