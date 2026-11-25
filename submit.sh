#!/usr/bin/env bash
# submit.sh [--local]
# Without flags: submit the prepared campaign as SLURM job arrays (run on HPC).
# --local: run a fixed small subset locally without SSH/SLURM (smoke test).
# Requires a valid .ready marker from setup.sh.
# No compilation, no downloads, no git pulls.
set -euo pipefail

# ------------------------------------------------------------------
# Implemented in task 10. Stub only until then.
# ------------------------------------------------------------------

LOCAL=0
for arg in "$@"; do
  [[ "$arg" == "--local" ]] && LOCAL=1
done

if [[ $LOCAL -eq 1 ]]; then
  echo "submit.sh --local: not yet implemented (task 10)." >&2
else
  echo "submit.sh: not yet implemented (task 10)." >&2
fi
exit 1
