#!/usr/bin/env bash
# analyze.sh [--preset bap|flambard|subramanyam|lefebvre] [--no-download] [--campaign-id <id>] [--dry-run]
# analyze.sh --preset lefebvre,subramanyam,flambard [--no-download]
#
# Default: download results from HPC, collect statistics and build the website.
# --no-download: skip the HPC rsync; build entirely from locally retained data
#   in staging/ and results/. No HPC access, no solver dependency. Used by CI.
# --campaign-id <id>: collect only this specific campaign (default: all).
# --dry-run: show what would be collected/written without modifying results/.
#
# This script never publishes or pushes. A human push to main triggers Pages.
#
# Prerequisites (default mode only):
#   - SSH alias 'isdm' configured in ~/.ssh/config
#   - config/hpc.yaml with hpc.host, hpc.remote_root, hpc.results_root
#   - Python 3.9+ with pyyaml: pip install -r requirements.txt
#
# Output:
#   staging/milp/striplib/   raw result JSONs (gitignored)
#   results/milp/striplib/   compact stats CSV + index (committed to git)
#   site/                    static website (gitignored, built by CI)

set -euo pipefail
REPO="$(cd "$(dirname "$0")" && pwd)"

# ── Preset ────────────────────────────────────────────────────────────────────
# --preset bap (default): MILP / Striplib branch-and-price, below.
# --preset flambard: robust validation against Flambard et al. (2026), handled
# by benchmarks/robust/flambard/analyze.sh.
# --preset subramanyam: robust validation against Subramanyam (2022), handled
# by benchmarks/robust/subramanyam/analyze.sh.
# --preset lefebvre: robust validation against Lefebvre, Malaguti and Monaci
# (2024), handled by benchmarks/robust/lefebvre/analyze.sh.
# Several presets, comma-separated: each is analyzed in turn with the same
# options, and the website is built once at the end.
PRESET=bap
ARGS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --preset) PRESET="${2:-}"; shift 2 ;;
        --preset=*) PRESET="${1#--preset=}"; shift ;;
        *) ARGS+=("$1"); shift ;;
    esac
done
set -- "${ARGS[@]+"${ARGS[@]}"}"
if [[ "$PRESET" == *,* ]]; then
    IFS=',' read -r -a PRESETS <<< "$PRESET"
    for preset in "${PRESETS[@]}"; do
        case "$preset" in
            flambard|subramanyam|lefebvre) ;;
            *) echo "Unknown preset '$preset' in a list (flambard, subramanyam or lefebvre)." >&2; exit 2 ;;
        esac
    done
    for preset in "${PRESETS[@]}"; do
        echo "=== Preset $preset ==="
        ANALYZE_NO_SITE=1 "$REPO/benchmarks/robust/$preset/analyze.sh" "$@"
    done
    echo "Building the website ..."
    python3 "$REPO/scripts/build_site.py" --results "$REPO/results" --site "$REPO/site"
    echo "site/ ready for local review; publication happens when main is pushed."
    exit 0
fi
case "$PRESET" in
    bap) ;;
    flambard) exec "$REPO/benchmarks/robust/flambard/analyze.sh" "$@" ;;
    subramanyam) exec "$REPO/benchmarks/robust/subramanyam/analyze.sh" "$@" ;;
    lefebvre) exec "$REPO/benchmarks/robust/lefebvre/analyze.sh" "$@" ;;
    *) echo "Unknown preset '$PRESET' (bap, flambard, subramanyam or lefebvre)." >&2; exit 2 ;;
esac

# ── Argument parsing ──────────────────────────────────────────────────────────
NO_DOWNLOAD=0
CAMPAIGN_ID=""
DRY_RUN=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --no-download)   NO_DOWNLOAD=1 ;;
        --dry-run)       DRY_RUN=1 ;;
        --campaign-id)   CAMPAIGN_ID="$2"; shift ;;
        -h|--help)
            head -n 20 "$0" | grep '^#' | sed 's/^# \{0,1\}//'
            exit 0 ;;
        -*) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

echo "=== idol-benchmark analyze ==="
echo "No-download: $NO_DOWNLOAD"
[[ -n "$CAMPAIGN_ID" ]] && echo "Campaign:    $CAMPAIGN_ID"

# ── Load config (download mode only) ─────────────────────────────────────────
if [[ "$NO_DOWNLOAD" -eq 0 ]]; then
    CONFIG="$REPO/config/hpc.yaml"
    if [[ ! -f "$CONFIG" ]]; then
        echo "ERROR: config/hpc.yaml not found." >&2
        echo "  Copy config/hpc.example.yaml to config/hpc.yaml and fill in." >&2
        echo "  Or use --no-download to build from locally retained data." >&2
        exit 1
    fi

    _cfg() {
        python3 -c "
import yaml, sys
with open('$CONFIG') as f:
    c = yaml.safe_load(f)
keys = '$1'.split('.')
v = c
for k in keys:
    v = v.get(k, '')
sys.stdout.write(str(v) if v is not None else '')
"
    }

    HPC_HOST=$(_cfg hpc.host)
    REMOTE_ROOT=$(_cfg hpc.remote_root)
    RESULTS_ROOT=$(_cfg hpc.results_root)

    echo "HPC:         $HPC_HOST"
    echo "Results src: $RESULTS_ROOT"
fi

STAGING="$REPO/staging/milp/striplib"
RESULTS="$REPO/results/milp/striplib"

# ── Download from HPC ─────────────────────────────────────────────────────────
FORCE_COMPLETE_IDS=()   # always defined; populated only in download mode

if [[ "$NO_DOWNLOAD" -eq 0 ]]; then
    echo ""
    echo "Downloading results from HPC ..."
    mkdir -p "$STAGING"

    # rsync result JSON files; skip SLURM scripts, logs and solver tmp files.
    # No --delete: preserve any local results not on HPC (e.g. from earlier campaigns).
    rsync -az \
        --exclude='slurm_scripts/' \
        --exclude='logs/' \
        --exclude='generation.txt' \
        --exclude='*.solver.tmp.*' \
        --exclude='*.py.tmp.*' \
        "$HPC_HOST:$RESULTS_ROOT/" \
        "$STAGING/"

    # Also fetch ready_state.json for metadata (resource profile, solver versions).
    rsync -az "$HPC_HOST:$REMOTE_ROOT/ready_state.json" \
        "$STAGING/ready_state.json" 2>/dev/null \
        || echo "  Note: ready_state.json not found on HPC (metadata will be sparse)."

    echo "  Download complete."

    # ── Auto-finalize campaigns whose SLURM jobs have all finished ────────────
    # When jobs are killed silently (OOM, walltime) they leave no result file.
    # collect.py would keep such a campaign as "incomplete" forever.
    # Solution: if no SLURM jobs are running for a campaign, treat it as done.
    echo ""
    echo "Checking for completed campaigns with no running jobs ..."
    ACTIVE_CAMPAIGN_PREFIXES=$(ssh "$HPC_HOST" \
        "squeue --me --noheader -o '%j' 2>/dev/null | grep '^bm_' | sed 's/^bm_//' | sed 's/_idol-bap.*//' | sed 's/_cplex.*//' | sed 's/_gcg.*//' | sed 's/_coluna.*//' | sort -u" 2>/dev/null || true)

    FORCE_COMPLETE_IDS=()   # reset before populating
    for campaign_dir in "$STAGING"/idol/*/; do
        [[ -d "$campaign_dir" ]] || continue
        cid=$(basename "$campaign_dir")
        # Skip if this campaign has SLURM jobs still running
        if echo "$ACTIVE_CAMPAIGN_PREFIXES" | grep -qF "$cid"; then
            echo "  $cid: jobs still running — keeping as ongoing"
            continue
        fi
        # Check if already marked complete in results
        result_meta="$RESULTS/idol/$cid/campaign_meta.json"
        if [[ -f "$result_meta" ]]; then
            is_complete=$(python3 -c "import json,sys; d=json.load(open('$result_meta')); print('1' if d.get('complete') else '0')" 2>/dev/null)
            [[ "$is_complete" == "1" ]] && continue
        fi
        echo "  $cid: no running jobs — will finalize as complete"
        FORCE_COMPLETE_IDS+=("$cid")
    done
fi

# ── Collect and archive statistics ───────────────────────────────────────────
echo ""
echo "Collecting statistics ..."

COLLECT_ARGS=(
    "--staging" "$REPO/staging"
    "--results" "$REPO/results"
    "--plan"    "$REPO/benchmarks/milp/striplib/plan.csv"
    "--manifest" "$REPO/benchmarks/milp/striplib/manifest.csv"
)
[[ -n "$CAMPAIGN_ID" ]] && COLLECT_ARGS+=("--campaign-id" "$CAMPAIGN_ID")
for cid in "${FORCE_COMPLETE_IDS[@]+"${FORCE_COMPLETE_IDS[@]}"}"; do
    COLLECT_ARGS+=("--force-complete" "$cid")
done
[[ "$DRY_RUN" -eq 1 ]] && COLLECT_ARGS+=("--dry-run")

python3 "$REPO/scripts/collect.py" "${COLLECT_ARGS[@]}"

# ── Scientific comparison and inconsistency report ────────────────────────────
echo ""
echo "Running comparison ..."

COMPARE_ARGS=("--results" "$REPO/results")
[[ "$DRY_RUN" -eq 1 ]] && COMPARE_ARGS+=("--dry-run")

python3 "$REPO/scripts/compare.py" "${COMPARE_ARGS[@]}"

# ── Performance analysis (ECDF, gap, scatter, evolution) ─────────────────────
echo ""
echo "Computing performance analysis ..."

PERF_ARGS=(
    "--results"  "$REPO/results"
    "--staging"  "$REPO/staging"
    "--plan"     "$REPO/benchmarks/milp/striplib/plan.csv"
)
[[ "$DRY_RUN" -eq 1 ]] && PERF_ARGS+=("--dry-run")

python3 "$REPO/scripts/analyze_perf.py" "${PERF_ARGS[@]}"

# ── Build static website ──────────────────────────────────────────────────────
echo ""
echo "Building static website ..."

SITE_ARGS=(
    "--results" "$REPO/results"
    "--site"    "$REPO/site"
)
[[ "$DRY_RUN" -eq 1 ]] && SITE_ARGS+=("--dry-run")

python3 "$REPO/scripts/build_site.py" "${SITE_ARGS[@]}"

if [[ "$DRY_RUN" -eq 0 && -f "$REPO/site/index.html" ]]; then
    echo "  site/index.html ready for local review or push-to-deploy."
fi

echo ""
echo "=== analyze.sh complete ==="
