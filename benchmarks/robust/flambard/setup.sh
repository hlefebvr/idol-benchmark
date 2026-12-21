#!/usr/bin/env bash
# ./setup.sh --preset flambard <hash-or-tag> [--rebuild-refs]
#
# Runs on the local machine. Prepares the HPC for the robust preset
# "flambard" (validation against Flambard, Arslan and Detienne 2026) at one
# idol revision. Success means ./submit.sh --preset flambard can run at once.
#
#   1. Resolve the exact idol SHA and tag.
#   2. Check the local idol-instances files against the frozen manifest.
#   3. Stage on the HPC, under <remote_root>/robust/flambard/: a snapshot of
#      this benchmark's code (src/) and the two idol-instances collections.
#   4. On the HPC login node (hpc_prepare.sh): prepare the authors' code once
#      (clone at the pinned commit, apply author_code/cplex.patch, resolve and
#      precompile its Julia environment), build idol_cl at the SHA, run the
#      smoke cases for 60 s at most, and write ready/idol_<sha12>.json.
#
# --rebuild-refs prepares the authors' code again from scratch.
# A failure exits nonzero and leaves the revision without a ready state.
#
# Configuration: config/hpc.yaml (hpc.host, hpc.remote_root, hpc.results_root,
# cplex.install_dir, julia.binary or julia.install_prefix, robust.idol_instances).

set -euo pipefail
REPO="$(cd "$(dirname "$0")/../../.." && pwd)"
HERE="$REPO/benchmarks/robust/flambard"

REBUILD_REFS=0
IDOL_REF=""
for arg in "$@"; do
    case "$arg" in
        --rebuild-refs) REBUILD_REFS=1 ;;
        -h|--help) sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        -*) echo "Unknown option: $arg" >&2; exit 2 ;;
        *) IDOL_REF="$arg" ;;
    esac
done
[[ -n "$IDOL_REF" ]] || { echo "Usage: ./setup.sh --preset flambard <hash-or-tag> [--rebuild-refs]" >&2; exit 2; }

CONFIG="$REPO/config/hpc.yaml"
[[ -f "$CONFIG" ]] || { echo "ERROR: $CONFIG not found (copy config/hpc.example.yaml)." >&2; exit 1; }
cfg() {
    python3 -c "
import yaml
value = yaml.safe_load(open('$CONFIG'))
for key in '$1'.split('.'):
    value = (value or {}).get(key)
print('' if value is None else value)"
}
HPC_HOST=$(cfg hpc.host)
REMOTE_ROOT=$(cfg hpc.remote_root)
RESULTS_ROOT=$(cfg hpc.results_root)
CPLEX_INSTALL_BASE=$(cfg cplex.install_dir)
JULIA=$(cfg julia.binary)
[[ -n "$JULIA" ]] || JULIA="$(cfg julia.install_prefix)/bin/julia"
IDOL_INSTANCES=$(cfg robust.idol_instances)
IDOL_INSTANCES="${IDOL_INSTANCES/#\~/$HOME}"
FL_ROOT="$REMOTE_ROOT/robust/flambard"
SLURM_JSON=$(python3 -c "
import json, yaml
slurm = yaml.safe_load(open('$CONFIG')).get('slurm', {})
keys = ['partition', 'account', 'qos', 'array_max_concurrent', 'mem_mb', 'cpus_per_task']
print(json.dumps({k: slurm.get(k) for k in keys}))")
SSH=(ssh -o ServerAliveInterval=60 -o ServerAliveCountMax=120 "$HPC_HOST")

echo "=== idol-benchmark setup (preset flambard) ==="

# ── idol revision ─────────────────────────────────────────────────────────────
IDOL_REPO="https://github.com/hlefebvr/idol.git"
# Prefer the commit of an annotated tag (^{}), then the tag, then a branch.
REFS=$(git ls-remote "$IDOL_REPO" "refs/tags/$IDOL_REF^{}" "refs/tags/$IDOL_REF" "refs/heads/$IDOL_REF" 2>/dev/null)
IDOL_SHA=$(printf '%s\n' "$REFS" | awk -v r="$IDOL_REF" '
    $2=="refs/tags/" r "^{}" {p=$1} $2=="refs/tags/" r {t=$1} $2=="refs/heads/" r {h=$1}
    END {print (p != "" ? p : (t != "" ? t : h))}')
if [[ -z "$IDOL_SHA" ]]; then
    if [[ "$IDOL_REF" =~ ^[0-9a-f]{40}$ ]]; then
        IDOL_SHA="$IDOL_REF"
    else
        echo "ERROR: cannot resolve '$IDOL_REF' in $IDOL_REPO (give a tag, a branch or a full SHA)." >&2
        exit 1
    fi
fi
# A tag points at this commit when its peeled (^{}) or direct ref does.
IDOL_TAG=$(git ls-remote --tags "$IDOL_REPO" 2>/dev/null | awk -v sha="$IDOL_SHA" '$1==sha{print $2}' \
    | sed 's|refs/tags/||; s|\^{}||' | sort -u | head -1)
echo "idol:   $IDOL_SHA ${IDOL_TAG:+(tag $IDOL_TAG)}"

# ── Inputs ────────────────────────────────────────────────────────────────────
[[ -d "$IDOL_INSTANCES" ]] || { echo "ERROR: robust.idol_instances in config/hpc.yaml is not a directory." >&2; exit 1; }
echo "Checking idol-instances against the manifest ..."
python3 "$REPO/scripts/flambard_manifest.py" --check --idol-instances "$IDOL_INSTANCES" \
    | tail -1
python3 "$REPO/scripts/flambard_manifest.py" --check --idol-instances "$IDOL_INSTANCES" > /dev/null \
    || { echo "ERROR: local idol-instances differ from the manifest." >&2; exit 1; }

# ── CPLEX and Julia on the HPC ────────────────────────────────────────────────
IDOL_CPLEX_PATH=$("${SSH[@]}" "find '$CPLEX_INSTALL_BASE' -name 'libcplex*.so' -path '*/cplex/bin/*' \
    -not -path '*/opl/*' -not -name '*plugin*' 2>/dev/null | sort | tail -1")
[[ -n "$IDOL_CPLEX_PATH" ]] || { echo "ERROR: no libcplex*.so under $CPLEX_INSTALL_BASE on the HPC." >&2; exit 1; }
CPLEX_STUDIO_DIR="${IDOL_CPLEX_PATH%%/cplex/bin/*}"
"${SSH[@]}" "test -x '$JULIA'" || { echo "ERROR: Julia not found at $JULIA on the HPC." >&2; exit 1; }
echo "CPLEX:  $IDOL_CPLEX_PATH"
echo "Julia:  $JULIA"

# ── Stage code snapshot and inputs ────────────────────────────────────────────
echo "Staging code and inputs to $HPC_HOST:$FL_ROOT ..."
SNAPSHOT=$(mktemp -d)
trap 'rm -rf "$SNAPSHOT"' EXIT
(cd "$REPO" && git ls-files -co --exclude-standard -- setup.sh submit.sh analyze.sh analysis scripts \
    benchmarks/robust/flambard | while read -r f; do [[ -f "$f" ]] && echo "$f"; done) > "$SNAPSHOT.files"
rsync -a --files-from="$SNAPSHOT.files" "$REPO/" "$SNAPSHOT/src/"
rm -f "$SNAPSHOT.files"
BENCHMARK_SHA=$(git -C "$REPO" rev-parse HEAD)
[[ -z "$(git -C "$REPO" status --porcelain -- analysis scripts benchmarks/robust/flambard submit.sh)" ]] \
    || BENCHMARK_SHA="$BENCHMARK_SHA+uncommitted"
"${SSH[@]}" "mkdir -p '$FL_ROOT/inputs/idol-instances/robust/collection' '$RESULTS_ROOT/robust/flambard'"
rsync -az --delete "$SNAPSHOT/src/" "$HPC_HOST:$FL_ROOT/src/"
for collection in fltp_Flambard_et_al_2026 ndp_Flambard_et_al_2026; do
    rsync -az --delete "$IDOL_INSTANCES/robust/collection/$collection/" \
        "$HPC_HOST:$FL_ROOT/inputs/idol-instances/robust/collection/$collection/"
done

# ── Prepare on the HPC ────────────────────────────────────────────────────────
echo "Preparing on the HPC login node ..."
"${SSH[@]}" "FL_ROOT='$FL_ROOT' IDOL_SHA='$IDOL_SHA' IDOL_TAG='$IDOL_TAG' \
    CPLEX_STUDIO_DIR='$CPLEX_STUDIO_DIR' IDOL_CPLEX_PATH='$IDOL_CPLEX_PATH' JULIA='$JULIA' \
    JULIA_DEPOT='$REMOTE_ROOT/robust/flambard/julia_depot' RESULTS_ROOT='$RESULTS_ROOT' REBUILD_REFS='$REBUILD_REFS' \
    BENCHMARK_SHA='$BENCHMARK_SHA' SLURM_JSON='$SLURM_JSON' bash '$FL_ROOT/src/benchmarks/robust/flambard/hpc_prepare.sh'"

echo ""
echo "=== Ready. On the HPC: $FL_ROOT/src/submit.sh --preset flambard [--include-refs] ==="
