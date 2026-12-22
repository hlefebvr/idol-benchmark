#!/usr/bin/env bash
# Prepares the reference codes for ./submit.sh --preset lefebvre --local, as
# setup.sh does on the HPC, into local_builds/lefebvre/:
#   sources/  the repositories at their pinned commits (fetch_sources.sh);
#   refs/     the authors' branch-and-cut codes (build_refs.sh);
#   ccg/code  the CCG code with the edits of author_code/cplex_switch.py;
#   ccg/env   the Julia environment of the driver solve.jl, with ccg/code developed.
# Needs git with access to the private repositories, cmake, a C++ compiler,
# julia, CPLEX_STUDIO_DIR set to a local CPLEX Studio and, on macOS, FLP_CXX
# set to a GCC C++ compiler (see build_refs.sh).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/../../.." && pwd)"
DEST="$SRC/local_builds/lefebvre"
[[ -n "${CPLEX_STUDIO_DIR:-}" ]] || { echo "ERROR: set CPLEX_STUDIO_DIR." >&2; exit 1; }
CPLEX_BINS=$(ls -d "$CPLEX_STUDIO_DIR"/cplex/bin/* | head -1)
mkdir -p "$DEST"
"$HERE/fetch_sources.sh" "$DEST/sources"
"$HERE/build_refs.sh" "$DEST/sources" "$DEST/refs" "$CPLEX_STUDIO_DIR"
rm -rf "$DEST/ccg"
mkdir -p "$DEST/ccg/env"
cp -R "$DEST/sources/compare_RobustOptLagrangianDual.jl" "$DEST/ccg/code"
python3 "$HERE/author_code/cplex_switch.py" compare_RobustOptLagrangianDual.jl "$DEST/ccg/code"
cp "$HERE/author_code/Project.toml" "$HERE/author_code/solve.jl" "$DEST/ccg/env/"
CPLEX_STUDIO_BINARIES="$CPLEX_BINS" julia --project="$DEST/ccg/env" -e "
    import Pkg; Pkg.develop(path=\"$DEST/ccg/code\"); Pkg.instantiate(); Pkg.build(\"CPLEX\"); Pkg.precompile(); using RobustOptLagrangianDual"
cat "$HERE"/author_code/* "$HERE/build_refs.sh" | { sha256sum 2>/dev/null || shasum -a 256; } | awk '{print $1}' \
    > "$DEST/.prepared"
echo "Prepared $DEST"
