#!/usr/bin/env bash
# analyze.sh [--no-download]
# Default: download statistics from HPC and build the static website in site/.
# --no-download: build entirely from locally retained statistics; no HPC access,
#   no solver dependency, no job execution. Used by CI and offline analysis.
# Never publishes or pushes.
set -euo pipefail

# ------------------------------------------------------------------
# Implemented in task 14. Stub only until then.
# ------------------------------------------------------------------

NO_DOWNLOAD=0
for arg in "$@"; do
  [[ "$arg" == "--no-download" ]] && NO_DOWNLOAD=1
done

if [[ $NO_DOWNLOAD -eq 1 ]]; then
  echo "analyze.sh --no-download: not yet implemented (task 14)." >&2
else
  echo "analyze.sh: not yet implemented (task 14)." >&2
fi
exit 1
