#!/usr/bin/env bash
# setup.sh <hash-or-tag>
# Resolve the idol SHA, synchronize/stage inputs on HPC, verify dependencies,
# compile all adapters (CPLEX, GCG, Coluna, idol). No job submission.
# Success (exit 0) means the campaign is fully ready to submit.
# Any required failure exits nonzero and removes the .ready marker.
set -euo pipefail

# ------------------------------------------------------------------
# Implemented in task 09. Stub only until then.
# ------------------------------------------------------------------

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <idol-hash-or-tag>" >&2
  exit 1
fi

echo "setup.sh: not yet implemented (task 09)." >&2
echo "Requested ref: $1" >&2
exit 1
