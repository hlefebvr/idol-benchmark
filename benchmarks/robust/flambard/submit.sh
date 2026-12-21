#!/usr/bin/env bash
# ./submit.sh --preset flambard [--include-refs] [--refs-only] [--idol <sha12>]
#             [--campaign-id <id>] [--force] [--dry-run]
# ./submit.sh --preset flambard --local
#
# HPC mode: run on the HPC login node from the staged snapshot,
#   <remote_root>/robust/flambard/src/submit.sh --preset flambard
# It reads ready/idol_<sha12>.json written by setup.sh (the newest one unless
# --idol is given), and submits one SLURM array per method over the 650 cases
# of the manifest. No compilation, download or git operation.
#
#   idol campaign   <results>/idol/idol_<sha12>_<binary sha8>/: idol-ccg, idol-sicg.
#                   A resubmission replaces it from scratch (refused while
#                   any of its jobs is queued or running).
#   reference       <results>/refs/refs_<timestamp>/: flambard-ccg, flambard-sicg.
#                   The authors' code is run once and reused: --include-refs
#                   refuses when a reference campaign exists, unless --force,
#                   which creates a new one and keeps the old.
#
# --local: run the smoke cases of the manifest locally for 60 s each, no SSH
#   or SLURM, into local_results/flambard/<timestamp>/. Needs idol_cl (or
#   $IDOL_CL), julia and the authors' code prepared by
#   benchmarks/robust/flambard/prepare_local.sh (or $FLAMBARD_CODE), and
#   robust.idol_instances in config/hpc.yaml (or $IDOL_INSTANCES).

set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$(cd "$HERE/../../.." && pwd)"
MANIFEST="$HERE/manifest.csv"
RUNNER="$HERE/run_task.py"

MODE=hpc
INCLUDE_REFS=0
REFS_ONLY=0
FORCE=0
DRY_RUN=0
IDOL_PICK=""
CAMPAIGN_OVERRIDE=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --local) MODE=local ;;
        --include-refs) INCLUDE_REFS=1 ;;
        --refs-only) INCLUDE_REFS=1; REFS_ONLY=1 ;;
        --force) FORCE=1 ;;
        --dry-run) DRY_RUN=1 ;;
        --idol) IDOL_PICK="$2"; shift ;;
        --campaign-id) CAMPAIGN_OVERRIDE="$2"; shift ;;
        -h|--help) sed -n '2,26p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

case_ids() { python3 -c "
import csv, sys
rows = csv.DictReader(open('$MANIFEST'))
print('\n'.join(r['case_id'] for r in rows if '$1' != 'smoke' or r['smoke'] == 'yes'))"; }

# ── Local smoke mode ──────────────────────────────────────────────────────────
if [[ "$MODE" == local ]]; then
    IDOL_CL="${IDOL_CL:-idol_cl}"
    JULIA="${JULIA:-julia}"
    COMMIT=$(python3 -c "import sys; sys.path.insert(0, '$SRC'); from analysis import flambard; print(flambard.AUTHOR_COMMIT)")
    FLAMBARD_CODE="${FLAMBARD_CODE:-$SRC/local_builds/flambard/$COMMIT}"
    if [[ -z "${IDOL_INSTANCES:-}" ]]; then
        IDOL_INSTANCES=$(python3 -c "import yaml; print((yaml.safe_load(open('$SRC/config/hpc.yaml')).get('robust') or {}).get('idol_instances', ''))" 2>/dev/null || true)
        IDOL_INSTANCES="${IDOL_INSTANCES/#\~/$HOME}"
    fi
    command -v "$IDOL_CL" > /dev/null || { echo "ERROR: idol_cl not found (set IDOL_CL)." >&2; exit 1; }
    [[ -f "$FLAMBARD_CODE/.prepared" ]] || { echo "ERROR: authors' code not prepared at $FLAMBARD_CODE; run $HERE/prepare_local.sh." >&2; exit 1; }
    [[ -d "$IDOL_INSTANCES" ]] || { echo "ERROR: idol-instances not found (set IDOL_INSTANCES)." >&2; exit 1; }
    OUT="$SRC/local_results/flambard/$(date +%Y%m%d_%H%M%S)"
    echo "Local smoke run into $OUT"
    failed=0
    for method in idol-ccg idol-sicg flambard-ccg flambard-sicg; do
        for case_id in $(case_ids smoke); do
            python3 "$RUNNER" --method "$method" --case-id "$case_id" --manifest "$MANIFEST" \
                --idol-instances "$IDOL_INSTANCES" --author-code "$FLAMBARD_CODE" \
                --idol-cl "$IDOL_CL" --julia "$JULIA" --time-limit 60 \
                --out "$OUT/$method/${case_id//\//__}.json" --log-dir "$OUT/logs/$method" \
                --meta '{"campaign_id": "local"}' | sed 's/^/  /' || failed=1
        done
    done
    python3 "$SRC/scripts/flambard_collect.py" --agreement "$OUT" || failed=1
    exit "$failed"
fi

# ── HPC mode ──────────────────────────────────────────────────────────────────
FL_ROOT="$(cd "$SRC/.." && pwd)"
if [[ -n "$IDOL_PICK" ]]; then
    READY="$FL_ROOT/ready/idol_${IDOL_PICK:0:12}.json"
else
    READY=$(ls -t "$FL_ROOT"/ready/idol_*.json 2>/dev/null | head -1 || true)
fi
[[ -n "$READY" && -f "$READY" ]] || { echo "ERROR: no ready state in $FL_ROOT/ready; run ./setup.sh --preset flambard <rev> first." >&2; exit 1; }
rs() { python3 -c "
import json
value = json.load(open('$READY'))
for key in '$1'.split('.'):
    value = value.get(key) if isinstance(value, dict) else None
print('' if value is None else value)"; }

[[ "$(sha256sum "$MANIFEST" | awk '{print $1}')" == "$(rs manifest_sha256)" ]] \
    || { echo "ERROR: manifest changed since setup; run ./setup.sh again." >&2; exit 1; }
[[ "$(sha256sum "$(rs idol_cl)" | awk '{print $1}')" == "$(rs idol_cl_sha256)" ]] \
    || { echo "ERROR: idol_cl binary changed since setup; run ./setup.sh again." >&2; exit 1; }

IDOL_SHA=$(rs idol_sha)
RESULTS=$(rs results_root)
TIME_LIMIT=$(python3 -c "import sys; sys.path.insert(0, '$SRC'); from analysis import flambard as f; print(f.TIME_LIMIT_S)")
WALLTIME_S=$(python3 -c "import sys; sys.path.insert(0, '$SRC'); from analysis import flambard as f; print(f.TIME_LIMIT_S + f.WALL_GRACE_S + 300)")
WALLTIME=$(printf '%02d:%02d:%02d' $((WALLTIME_S / 3600)) $((WALLTIME_S % 3600 / 60)) $((WALLTIME_S % 60)))
N_CASES=$(case_ids all | wc -l)
echo "Ready state: $READY"
echo "idol:        $IDOL_SHA $(rs idol_tag)"
echo "Cases:       $N_CASES, time limit ${TIME_LIMIT}s, walltime $WALLTIME, $(rs slurm.mem_mb) MB"

case "$RESULTS" in
    */robust/flambard) ;;
    *) echo "ERROR: unexpected results root '$RESULTS' in the ready state." >&2; exit 1 ;;
esac
mkdir -p "$RESULTS"
exec 9> "$RESULTS/.submit.lock"
flock -n 9 || { echo "ERROR: another submission is running." >&2; exit 1; }

active_jobs() { squeue --me --noheader -o '%j %i' 2>/dev/null | awk -v p="fl_$1_" 'index($1, p) == 1 {print $2}' | tr '\n' ' '; }

# Creates a campaign directory with its metadata, then one array per method.
submit_campaign() {
    local kind="$1" campaign_id="$2"; shift 2
    local dir="$RESULTS/$kind/$campaign_id" generation
    generation="$(date +%Y%m%d_%H%M%S)_$$"
    echo ""
    echo "Campaign $kind/$campaign_id: $*"
    if [[ "$DRY_RUN" == 1 ]]; then
        for method in "$@"; do echo "  [dry run] $method: $N_CASES tasks"; done
        return
    fi
    rm -rf "$dir"
    mkdir -p "$dir/slurm"
    echo "$generation" > "$dir/generation.txt"
    case_ids all > "$dir/slurm/cases.txt"
    python3 - "$dir/campaign_meta.json" "$kind" "$campaign_id" "$generation" "$READY" "$@" <<'PYEOF'
import datetime, json, sys
path, kind, campaign_id, generation, ready, *methods = sys.argv[1:]
state = json.load(open(ready))
meta = {
    "preset": "flambard", "type": kind, "campaign_id": campaign_id, "generation_id": generation,
    "submitted_at": datetime.datetime.utcnow().isoformat() + "Z", "methods": methods,
    "idol_sha": state["idol_sha"] if kind == "idol" else None,
    "idol_tag": state["idol_tag"] if kind == "idol" else None,
    "author_commit": state["author_commit"], "author_patch_sha256": state["author_patch_sha256"],
    "manifest_sha256": state["manifest_sha256"], "benchmark_sha": state["benchmark_sha"],
    "versions": state["versions"], "slurm": state["slurm"],
    "machine": state["machine"],
}
if kind == "idol":
    meta["idol_cl_sha256"] = state["idol_cl_sha256"]
json.dump(meta, open(path, "w"), indent=2)
PYEOF
    for method in "$@"; do
        local wrapper="$dir/slurm/$method.sh"
        mkdir -p "$dir/logs/$method" "$dir/$method"
        cat > "$wrapper" <<EOF
#!/bin/bash
#SBATCH --job-name=fl_${campaign_id}_${method}
#SBATCH --array=0-$((N_CASES - 1))%$(rs slurm.array_max_concurrent)
#SBATCH --output=$dir/logs/$method/%a.out
#SBATCH --time=$WALLTIME
#SBATCH --mem=$(rs slurm.mem_mb)M
#SBATCH --cpus-per-task=$(rs slurm.cpus_per_task)
#SBATCH --partition=$(rs slurm.partition)
#SBATCH --account=$(rs slurm.account)
#SBATCH --qos=$(rs slurm.qos)
set -euo pipefail
# A job of a replaced submission must not write into the new campaign.
[[ "\$(cat '$dir/generation.txt' 2>/dev/null)" == "$generation" ]] || { echo "stale job"; exit 0; }
CASE_ID=\$(sed -n "\$((SLURM_ARRAY_TASK_ID + 1))p" '$dir/slurm/cases.txt')
export IDOL_CPLEX_PATH='$(rs idol_cplex_path)'
export CPLEX_STUDIO_BINARIES='$(rs cplex_studio_binaries)'
export JULIA_DEPOT_PATH='$(rs julia_depot)'
python3 '$RUNNER' --method '$method' --case-id "\$CASE_ID" --manifest '$MANIFEST' \\
    --idol-instances '$(rs inputs)' --author-code '$(rs author_code)' \\
    --idol-cl '$(rs idol_cl)' --julia '$(rs julia)' --time-limit $TIME_LIMIT \\
    --out "$dir/$method/\${CASE_ID//\//__}.json" --log-dir '$dir/logs/$method' \\
    --meta "{\\"campaign_id\\": \\"$campaign_id\\", \\"generation_id\\": \\"$generation\\", \\"slurm_job_id\\": \\"\$SLURM_JOB_ID\\", \\"slurm_array_task_id\\": \$SLURM_ARRAY_TASK_ID}"
EOF
        echo "  $method: SLURM job $(sbatch --parsable "$wrapper") ($N_CASES tasks)"
    done
}

if [[ "$REFS_ONLY" == 0 ]]; then
    CAMPAIGN_ID="${CAMPAIGN_OVERRIDE:-idol_${IDOL_SHA:0:12}_$(rs idol_cl_sha256 | cut -c1-8)}"
    ACTIVE=$(active_jobs "$CAMPAIGN_ID")
    [[ -z "$ACTIVE" ]] || { echo "ERROR: campaign $CAMPAIGN_ID has active jobs: $ACTIVE (scancel them first)." >&2; exit 1; }
    [[ -d "$RESULTS/idol/$CAMPAIGN_ID" ]] && echo "Replacing campaign idol/$CAMPAIGN_ID from scratch."
    submit_campaign idol "$CAMPAIGN_ID" idol-ccg idol-sicg
fi

if [[ "$INCLUDE_REFS" == 1 ]]; then
    EXISTING=$(ls -d "$RESULTS"/refs/refs_* 2>/dev/null | tail -1 || true)
    if [[ -n "$EXISTING" && "$FORCE" == 0 ]]; then
        echo ""
        echo "Reference campaign $(basename "$EXISTING") exists; the authors' code is run once and reused."
        echo "Pass --force to run a new reference campaign (the existing one is kept)."
    else
        submit_campaign refs "refs_$(date +%Y%m%d_%H%M%S)" flambard-ccg flambard-sicg
    fi
fi

echo ""
echo "Monitor with squeue --me; afterwards run ./analyze.sh --preset flambard locally."
