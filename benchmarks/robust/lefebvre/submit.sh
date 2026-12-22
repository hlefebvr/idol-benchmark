#!/usr/bin/env bash
# ./submit.sh --preset lefebvre [--include-refs] [--refs-only] [--idol <sha12>]
#             [--campaign-id <id>] [--force] [--dry-run]
# ./submit.sh --preset lefebvre --local
#
# HPC mode: run on the HPC login node from the staged snapshot,
#   <remote_root>/robust/lefebvre/src/submit.sh --preset lefebvre
# It reads ready/idol_<sha12>.json written by setup.sh (the newest one unless
# --idol is given), and submits one SLURM array per method over the tasks of
# the manifest it is run on. No compilation, download or git operation.
#
#   idol campaign   <results>/idol/idol_<sha12>_<binary sha8>/: idol-lcg
#                   (mkp and flp), idol-ald (flp). A resubmission replaces
#                   it from scratch (refused while any of its jobs is queued
#                   or running).
#   reference       <results>/refs/refs_<timestamp>/: author-bc (mkp and flp,
#                   one task per instance, all its budgets), author-ccg (flp).
#                   The reference codes are run once and reused:
#                   --include-refs refuses when a reference campaign exists,
#                   unless --force, which creates a new one and keeps the old.
#
# --local: run the smoke instances of the manifest locally (idol_cl and the
#   CCG code for 60 s per case; the authors' branch-and-cut to completion, as
#   its time limit is in its source), no SSH or SLURM, into
#   local_results/lefebvre/<timestamp>/. Needs idol_cl (or $IDOL_CL), julia,
#   the reference codes prepared by benchmarks/robust/lefebvre/prepare_local.sh
#   (or $REFS_DIR), and robust.idol_instances in config/hpc.yaml (or
#   $IDOL_INSTANCES).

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
        -h|--help) sed -n '2,28p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

# task_ids <all|smoke> <method>: the tasks of a method (case or instance ids).
task_ids() { python3 -c "
import sys
sys.path.insert(0, '$SRC')
from analysis import lefebvre as p
rows = [r for r in p.read_manifest('$MANIFEST') if '$1' != 'smoke' or r['smoke'] == 'yes']
print('\n'.join(p.task_ids('$2', rows)))"; }
py() { python3 -c "import sys; sys.path.insert(0, '$SRC'); from analysis import lefebvre as p; print($1)"; }

# ── Local smoke mode ──────────────────────────────────────────────────────────
if [[ "$MODE" == local ]]; then
    IDOL_CL="${IDOL_CL:-idol_cl}"
    JULIA="${JULIA:-julia}"
    REFS_DIR="${REFS_DIR:-$SRC/local_builds/lefebvre}"
    if [[ -z "${IDOL_INSTANCES:-}" ]]; then
        IDOL_INSTANCES=$(python3 -c "import yaml; print((yaml.safe_load(open('$SRC/config/hpc.yaml')).get('robust') or {}).get('idol_instances', ''))" 2>/dev/null || true)
        IDOL_INSTANCES="${IDOL_INSTANCES/#\~/$HOME}"
    fi
    command -v "$IDOL_CL" > /dev/null || { echo "ERROR: idol_cl not found (set IDOL_CL)." >&2; exit 1; }
    [[ -f "$REFS_DIR/.prepared" ]] || { echo "ERROR: reference codes not prepared at $REFS_DIR; run $HERE/prepare_local.sh." >&2; exit 1; }
    [[ -d "$IDOL_INSTANCES" ]] || { echo "ERROR: idol-instances not found (set IDOL_INSTANCES)." >&2; exit 1; }
    OUT="$SRC/local_results/lefebvre/$(date +%Y%m%d_%H%M%S)"
    echo "Local smoke run into $OUT"
    failed=0
    for method in $(py "' '.join(p.METHODS)"); do
        for task_id in $(task_ids smoke "$method"); do
            python3 "$RUNNER" --method "$method" --task-id "$task_id" --manifest "$MANIFEST" \
                --idol-instances "$IDOL_INSTANCES" --refs-bin "$REFS_DIR/refs/bin" \
                --ccg-code "$REFS_DIR/ccg/code" --ccg-env "$REFS_DIR/ccg/env" \
                --idol-cl "$IDOL_CL" --julia "$JULIA" --time-limit 60 \
                --out-dir "$OUT/$method" --log-dir "$OUT/logs/$method" \
                --meta '{"campaign_id": "local"}' | sed 's/^/  /' || failed=1
        done
    done
    python3 "$SRC/scripts/lefebvre_collect.py" --agreement "$OUT" || failed=1
    exit "$failed"
fi

# ── HPC mode ──────────────────────────────────────────────────────────────────
LB_ROOT="$(cd "$SRC/.." && pwd)"
if [[ -n "$IDOL_PICK" ]]; then
    READY="$LB_ROOT/ready/idol_${IDOL_PICK:0:12}.json"
else
    READY=$(ls -t "$LB_ROOT"/ready/idol_*.json 2>/dev/null | head -1 || true)
fi
[[ -n "$READY" && -f "$READY" ]] || { echo "ERROR: no ready state in $LB_ROOT/ready; run ./setup.sh --preset lefebvre <rev> first." >&2; exit 1; }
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
for binary in mkp_solve DisruptionFLP_solve; do
    [[ "$(sha256sum "$(rs refs_bin)/$binary" | awk '{print $1}')" == "$(rs refs_sha256.$binary)" ]] \
        || { echo "ERROR: $binary changed since setup; run ./setup.sh again." >&2; exit 1; }
done

IDOL_SHA=$(rs idol_sha)
RESULTS=$(rs results_root)
TIME_LIMIT=$(py p.TIME_LIMIT_S)
# walltime <method>: the run's time limits (every budget of an instance for
# author-bc), the runner's grace and 300 s for start-up.
walltime() {
    local s
    s=$(py "(max(len(v) for v in p.BUDGETS.values()) if p.TASK_UNIT['$1'] == 'instance' else 1) * p.TIME_LIMIT_S + p.WALL_GRACE_S + 300")
    printf '%02d:%02d:%02d' $((s / 3600)) $((s % 3600 / 60)) $((s % 60))
}
echo "Ready state: $READY"
echo "idol:        $IDOL_SHA $(rs idol_tag)"
echo "Cases:       $(($(wc -l < "$MANIFEST") - 1)), time limit ${TIME_LIMIT}s per case, $(rs slurm.mem_mb) MB"

case "$RESULTS" in
    */robust/lefebvre) ;;
    *) echo "ERROR: unexpected results root '$RESULTS' in the ready state." >&2; exit 1 ;;
esac
mkdir -p "$RESULTS"
exec 9> "$RESULTS/.submit.lock"
flock -n 9 || { echo "ERROR: another submission is running." >&2; exit 1; }

active_jobs() { squeue --me --noheader -o '%j %i' 2>/dev/null | awk -v p="lb_$1_" 'index($1, p) == 1 {print $2}' | tr '\n' ' '; }

# Creates a campaign directory with its metadata, then one array per method.
submit_campaign() {
    local kind="$1" campaign_id="$2"; shift 2
    local dir="$RESULTS/$kind/$campaign_id" generation
    generation="$(date +%Y%m%d_%H%M%S)_$$"
    echo ""
    echo "Campaign $kind/$campaign_id: $*"
    if [[ "$DRY_RUN" == 1 ]]; then
        for method in "$@"; do echo "  [dry run] $method: $(task_ids all "$method" | wc -l) tasks, walltime $(walltime "$method")"; done
        return
    fi
    rm -rf "$dir"
    mkdir -p "$dir/slurm"
    echo "$generation" > "$dir/generation.txt"
    python3 - "$dir/campaign_meta.json" "$kind" "$campaign_id" "$generation" "$READY" "$@" <<'PYEOF'
import datetime, json, sys
path, kind, campaign_id, generation, ready, *methods = sys.argv[1:]
state = json.load(open(ready))
meta = {
    "preset": "lefebvre", "type": kind, "campaign_id": campaign_id, "generation_id": generation,
    "submitted_at": datetime.datetime.utcnow().isoformat() + "Z", "methods": methods,
    "idol_sha": state["idol_sha"] if kind == "idol" else None,
    "idol_tag": state["idol_tag"] if kind == "idol" else None,
    "author_commits": state["author_commits"], "patches_sha256": state["patches_sha256"],
    "manifest_sha256": state["manifest_sha256"], "benchmark_sha": state["benchmark_sha"],
    "versions": state["versions"], "slurm": state["slurm"],
    "machine": state["machine"],
}
if kind == "idol":
    meta["idol_cl_sha256"] = state["idol_cl_sha256"]
else:
    meta["refs_sha256"] = state["refs_sha256"]
json.dump(meta, open(path, "w"), indent=2)
PYEOF
    for method in "$@"; do
        local wrapper="$dir/slurm/$method.sh" n_tasks
        mkdir -p "$dir/logs/$method" "$dir/$method"
        task_ids all "$method" > "$dir/slurm/tasks_$method.txt"
        n_tasks=$(wc -l < "$dir/slurm/tasks_$method.txt")
        cat > "$wrapper" <<EOF
#!/bin/bash
#SBATCH --job-name=lb_${campaign_id}_${method}
#SBATCH --array=0-$((n_tasks - 1))%$(rs slurm.array_max_concurrent)
#SBATCH --output=$dir/logs/$method/%a.out
#SBATCH --time=$(walltime "$method")
#SBATCH --mem=$(rs slurm.mem_mb)M
#SBATCH --cpus-per-task=$(rs slurm.cpus_per_task)
#SBATCH --partition=$(rs slurm.partition)
#SBATCH --account=$(rs slurm.account)
#SBATCH --qos=$(rs slurm.qos)
set -euo pipefail
# A job of a replaced submission must not write into the new campaign.
[[ "\$(cat '$dir/generation.txt' 2>/dev/null)" == "$generation" ]] || { echo "stale job"; exit 0; }
TASK_ID=\$(sed -n "\$((SLURM_ARRAY_TASK_ID + 1))p" '$dir/slurm/tasks_$method.txt')
export IDOL_CPLEX_PATH='$(rs idol_cplex_path)'
export CPLEX_STUDIO_BINARIES='$(rs cplex_studio_binaries)'
export JULIA_DEPOT_PATH='$(rs julia_depot)'
python3 '$RUNNER' --method '$method' --task-id "\$TASK_ID" --manifest '$MANIFEST' \\
    --idol-instances '$(rs inputs)' --refs-bin '$(rs refs_bin)' \\
    --ccg-code '$(rs ccg_code)' --ccg-env '$(rs ccg_env)' \\
    --idol-cl '$(rs idol_cl)' --julia '$(rs julia)' --time-limit $TIME_LIMIT \\
    --out-dir '$dir/$method' --log-dir '$dir/logs/$method' \\
    --meta "{\\"campaign_id\\": \\"$campaign_id\\", \\"generation_id\\": \\"$generation\\", \\"slurm_job_id\\": \\"\$SLURM_JOB_ID\\", \\"slurm_array_task_id\\": \$SLURM_ARRAY_TASK_ID}"
EOF
        echo "  $method: SLURM job $(sbatch --parsable "$wrapper") ($n_tasks tasks)"
    done
}

if [[ "$REFS_ONLY" == 0 ]]; then
    CAMPAIGN_ID="${CAMPAIGN_OVERRIDE:-idol_${IDOL_SHA:0:12}_$(rs idol_cl_sha256 | cut -c1-8)}"
    ACTIVE=$(active_jobs "$CAMPAIGN_ID")
    [[ -z "$ACTIVE" ]] || { echo "ERROR: campaign $CAMPAIGN_ID has active jobs: $ACTIVE (scancel them first)." >&2; exit 1; }
    [[ -d "$RESULTS/idol/$CAMPAIGN_ID" ]] && echo "Replacing campaign idol/$CAMPAIGN_ID from scratch."
    submit_campaign idol "$CAMPAIGN_ID" $(py "' '.join(p.IDOL_METHODS)")
fi

if [[ "$INCLUDE_REFS" == 1 ]]; then
    EXISTING=$(ls -d "$RESULTS"/refs/refs_* 2>/dev/null | tail -1 || true)
    if [[ -n "$EXISTING" && "$FORCE" == 0 ]]; then
        echo ""
        echo "Reference campaign $(basename "$EXISTING") exists; the reference codes are run once and reused."
        echo "Pass --force to run a new reference campaign (the existing one is kept)."
    else
        submit_campaign refs "refs_$(date +%Y%m%d_%H%M%S)" $(py "' '.join(p.AUTHOR_METHODS)")
    fi
fi

echo ""
echo "Monitor with squeue --me; afterwards run ./analyze.sh --preset lefebvre locally."
