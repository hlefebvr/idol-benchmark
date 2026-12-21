#!/usr/bin/env bash
# Prepares the author's code for ./submit.sh --preset subramanyam --local, as
# setup.sh does on the HPC, into local_builds/subramanyam/<commit>/:
#   code/  the author's repository at the pinned commit, with cplex.patch;
#   env/   the Julia environment of the driver solve.jl, with code/ developed.
# Needs git, julia, and CPLEX_STUDIO_BINARIES set to the cplex/bin/<platform>
# directory of a local CPLEX Studio.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/../../.." && pwd)"
py() { python3 -c "import sys; sys.path.insert(0, '$SRC'); from analysis import subramanyam as s; print(s.$1)"; }
COMMIT=$(py AUTHOR_COMMIT)
DEST="$SRC/local_builds/subramanyam/${COMMIT:0:12}"
[[ -n "${CPLEX_STUDIO_BINARIES:-}" ]] || { echo "ERROR: set CPLEX_STUDIO_BINARIES." >&2; exit 1; }
rm -rf "$DEST"
mkdir -p "$DEST/env"
git clone --quiet "$(py AUTHOR_REPO)" "$DEST/code"
git -C "$DEST/code" checkout --quiet --detach "$COMMIT"
git -C "$DEST/code" apply -p1 "$HERE/author_code/cplex.patch"
cp "$HERE/author_code/Project.toml" "$HERE/author_code/solve.jl" "$DEST/env/"
julia --project="$DEST/env" -e "import Pkg; Pkg.develop(path=\"$DEST/code\"); Pkg.instantiate(); Pkg.build(\"CPLEX\"); Pkg.precompile()"
cat "$HERE/author_code/cplex.patch" "$HERE/author_code/Project.toml" "$HERE/author_code/solve.jl" \
    | { sha256sum 2>/dev/null || shasum -a 256; } | awk '{print $1}' > "$DEST/.prepared"
echo "Prepared $DEST"
