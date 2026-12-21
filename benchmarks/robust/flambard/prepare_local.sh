#!/usr/bin/env bash
# Prepares the authors' code for ./submit.sh --preset flambard --local, as
# setup.sh does on the HPC: clone at the pinned commit, apply cplex.patch,
# resolve and precompile the Julia environment, into local_builds/flambard/.
# Needs git, julia, and CPLEX_STUDIO_BINARIES set to the cplex/bin/<platform>
# directory of a local CPLEX Studio.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/../../.." && pwd)"
COMMIT=$(python3 -c "import sys; sys.path.insert(0, '$SRC'); from analysis import flambard; print(flambard.AUTHOR_COMMIT)")
REPO_URL=$(python3 -c "import sys; sys.path.insert(0, '$SRC'); from analysis import flambard; print(flambard.AUTHOR_REPO)")
DEST="$SRC/local_builds/flambard/$COMMIT"
[[ -n "${CPLEX_STUDIO_BINARIES:-}" ]] || { echo "ERROR: set CPLEX_STUDIO_BINARIES." >&2; exit 1; }
rm -rf "$DEST"
git clone --quiet "$REPO_URL" "$DEST"
git -C "$DEST" checkout --quiet --detach "$COMMIT"
git -C "$DEST" apply -p1 "$HERE/author_code/cplex.patch"
cp "$HERE/author_code/Project.toml" "$DEST/Project.toml"
(cd "$DEST" && julia --project=. -e 'import Pkg; Pkg.instantiate(); Pkg.build("CPLEX"); Pkg.precompile()')
sha256sum "$HERE/author_code/cplex.patch" 2>/dev/null | awk '{print $1}' > "$DEST/.prepared" \
    || shasum -a 256 "$HERE/author_code/cplex.patch" | awk '{print $1}' > "$DEST/.prepared"
echo "Prepared $DEST"
