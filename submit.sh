#!/usr/bin/env bash
# submit.sh [--preset bap|flambard|subramanyam|lefebvre] [options]
#
# In HPC mode (default): run this script ON THE HPC LOGIN NODE after setup.sh.
#   Reads ready_state.json, generates SLURM job arrays for each method, and
#   submits them.  No compilation, downloads or git operations.
#
# In local mode (--local): run on the developer machine to smoke-test adapters
#   against the five smoke instances without SSH or SLURM.
#
# Usage (on HPC — after ssh isdm, cd $REMOTE_ROOT/src):
#   ./submit.sh                           # idol B&P recommended + reference solvers
#   ./submit.sh --include-refs            # also submit cplex, gcg, coluna
#   ./submit.sh --dry-run                 # show what would be submitted
#   ./submit.sh --include-refs --force    # re-run refs even if results exist
#   ./submit.sh --campaign-id my_id       # override auto campaign ID for idol B&P
#
# Usage (local smoke run — developer machine):
#   ./submit.sh --local
#   ./submit.sh --local --ready-state local_builds/ready_state.json
#
# Campaign structure on HPC:
#   $RESULTS_ROOT/idol/<campaign_id>/     idol B&P results (replaced on resubmit)
#   $RESULTS_ROOT/refs/<timestamp>/       reference results (retained forever)
#
# To cancel submitted jobs after submission:
#   squeue --me                                        # find job names/IDs
#   scancel --jobname=bm_<campaign_id>_<method>        # cancel by name
#   scancel <job_id>                                   # cancel by job ID

set -euo pipefail
REPO="$(cd "$(dirname "$0")" && pwd)"

# ── Preset ────────────────────────────────────────────────────────────────────
# --preset bap (default): MILP / Striplib branch-and-price, below.
# --preset flambard: robust validation against Flambard et al. (2026), handled
# by benchmarks/robust/flambard/submit.sh.
# --preset subramanyam: robust validation against Subramanyam (2022), handled
# by benchmarks/robust/subramanyam/submit.sh.
# --preset lefebvre: robust validation against Lefebvre, Malaguti and Monaci
# (2024), handled by benchmarks/robust/lefebvre/submit.sh.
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
case "$PRESET" in
    bap) ;;
    flambard) exec "$REPO/benchmarks/robust/flambard/submit.sh" "$@" ;;
    subramanyam) exec "$REPO/benchmarks/robust/subramanyam/submit.sh" "$@" ;;
    lefebvre) exec "$REPO/benchmarks/robust/lefebvre/submit.sh" "$@" ;;
    *) echo "Unknown preset '$PRESET' (bap, flambard, subramanyam or lefebvre)." >&2; exit 2 ;;
esac

# ── Argument parsing ──────────────────────────────────────────────────────────
MODE="hpc"
CAMPAIGN_ID_OVERRIDE=""
INCLUDE_REFS=0
INCLUDE_COLUNA=0
DRY_RUN=0
FORCE=0
READY_STATE_OVERRIDE=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --local)           MODE="local" ;;
        --include-refs)    INCLUDE_REFS=1 ;;
        --include-coluna)  INCLUDE_COLUNA=1 ;;
        --dry-run)         DRY_RUN=1 ;;
        --force)           FORCE=1 ;;
        --campaign-id)     CAMPAIGN_ID_OVERRIDE="$2"; shift ;;
        --ready-state)     READY_STATE_OVERRIDE="$2"; shift ;;
        -h|--help)
            head -n 25 "$0" | grep '^#' | sed 's/^# \{0,1\}//'
            exit 0 ;;
        -*) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

# ── Discover ready_state.json ─────────────────────────────────────────────────
if [[ -n "$READY_STATE_OVERRIDE" ]]; then
    READY_STATE="$READY_STATE_OVERRIDE"
elif [[ "$MODE" == "hpc" ]]; then
    # Running on HPC: submit.sh is at $REMOTE_ROOT/src/submit.sh
    # ready_state.json is at $REMOTE_ROOT/ready_state.json
    if [[ -f "$REPO/../ready_state.json" ]]; then
        READY_STATE="$(cd "$REPO/.." && pwd)/ready_state.json"
    elif [[ -f "$REPO/ready_state.json" ]]; then
        READY_STATE="$REPO/ready_state.json"
    else
        echo "ERROR: ready_state.json not found." >&2
        echo "  Expected at $(cd "$REPO/.." && pwd)/ready_state.json" >&2
        echo "  Run ./setup.sh <hash-or-tag> first (from your local machine)." >&2
        exit 1
    fi
else
    # Local mode: prefer a dedicated local_builds/ready_state.json if present,
    # but fall back to the main ready_state.json written by setup.sh so that
    # --local smoke runs work on HPC without a separate local build.
    if [[ -f "$REPO/local_builds/ready_state.json" ]]; then
        READY_STATE="$REPO/local_builds/ready_state.json"
    elif [[ -f "$REPO/../ready_state.json" ]]; then
        READY_STATE="$(cd "$REPO/.." && pwd)/ready_state.json"
    elif [[ -f "$REPO/ready_state.json" ]]; then
        READY_STATE="$REPO/ready_state.json"
    else
        READY_STATE="$REPO/local_builds/ready_state.json"  # will trigger the error below
    fi
fi

if [[ ! -f "$READY_STATE" ]]; then
    echo "ERROR: ready_state.json not found at $READY_STATE" >&2
    if [[ "$MODE" == "local" ]]; then
        echo "  Build adapters locally and create local_builds/ready_state.json," >&2
        echo "  or pass --ready-state <path> to specify a different path." >&2
        echo "  See README.md for local smoke run prerequisites." >&2
    fi
    exit 1
fi

echo "=== idol-benchmark submit ==="
echo "Mode:         $MODE"
echo "Ready state:  $READY_STATE"

# ── Load ready_state.json ─────────────────────────────────────────────────────
_rs() {
    python3 -c "
import json, sys
rs = json.load(open('$READY_STATE'))
keys = '$1'.split('.')
v = rs
for k in keys:
    v = v.get(k) if isinstance(v, dict) else None
print('' if v is None else v, end='')
"
}

IDOL_SHA=$(_rs idol_sha)
IDOL_TAG=$(_rs idol_tag)
IDOL_SHORT="${IDOL_SHA:0:12}"
INSTANCES_ROOT=$(_rs instances_root)
RESULTS_ROOT=$(_rs results_root)
SRC_ROOT=$(_rs src_root)
CPLEX_STUDIO_DIR=$(_rs cplex_studio_dir)
IDOL_CPLEX_PATH=$(_rs idol_cplex_path)
CPLEX_RUNNER_BIN=$(_rs binaries.cplex_runner)
GCG_BIN=$(_rs binaries.gcg)
JULIA_BIN=$(_rs binaries.julia)
COLUNA_PROJECT=$(_rs binaries.coluna_project)
JULIA_DEPOT=$(_rs binaries.julia_depot)
IDOL_BAP_RUNNER_BIN=$(_rs binaries.idol_bap_runner)
SLURM_PARTITION=$(_rs slurm.partition)
SLURM_ACCOUNT=$(_rs slurm.account)
SLURM_QOS=$(_rs slurm.qos)
SLURM_MAX_CONCURRENT=$(_rs slurm.array_max_concurrent)
SLURM_WALLTIME_S=$(_rs slurm.walltime_s)
SLURM_MEM_MB=$(_rs slurm.mem_mb)
SLURM_CPUS=$(_rs slurm.cpus_per_task)
TIME_LIMIT=$(_rs resource_profile.time_limit_s)
REL_GAP=$(_rs resource_profile.rel_gap)
MEM_MB=$(_rs resource_profile.mem_mb)
THREADS=$(_rs resource_profile.threads)
SEED=$(_rs resource_profile.seed)

# Fall back to benchmark defaults for fields absent in older ready states
[[ -z "$SLURM_MAX_CONCURRENT" ]] && SLURM_MAX_CONCURRENT=50
[[ -z "$SLURM_WALLTIME_S" ]]     && SLURM_WALLTIME_S=4200
[[ -z "$SLURM_MEM_MB" ]]         && SLURM_MEM_MB=10240
[[ -z "$SLURM_CPUS" ]]           && SLURM_CPUS=1
[[ -z "$TIME_LIMIT" ]]           && TIME_LIMIT=3600
[[ -z "$REL_GAP" ]]              && REL_GAP=1e-4
[[ -z "$MEM_MB" ]]               && MEM_MB=10240
[[ -z "$THREADS" ]]              && THREADS=1
[[ -z "$SEED" ]]                 && SEED=0

# SLURM walltime as HH:MM:SS
WALLTIME_HMS=$(python3 -c "
s = $SLURM_WALLTIME_S
print(f'{s//3600:02d}:{(s%3600)//60:02d}:{s%60:02d}')
")

PLAN_CSV="$REPO/benchmarks/milp/striplib/plan.csv"
MANIFEST_CSV="$REPO/benchmarks/milp/striplib/manifest.csv"

if [[ ! -f "$PLAN_CSV" ]]; then
    echo "ERROR: plan.csv not found at $PLAN_CSV" >&2
    echo "  Expected in source tree at $REPO/benchmarks/milp/striplib/plan.csv" >&2
    exit 1
fi

echo "idol SHA:     $IDOL_SHORT (${IDOL_TAG:-no tag})"
echo "Results root: $RESULTS_ROOT"

# ── HPC submission mode ───────────────────────────────────────────────────────
if [[ "$MODE" == "hpc" ]]; then

    IDOL_METHODS="idol-bap-recommended"
    REF_METHODS="cplex gcg coluna"

    # ── Idol B&P campaign ID ──────────────────────────────────────────────────
    # Include first 8 chars of the idol_bap_runner binary checksum so that
    # rebuilds with different compile-time options (e.g. CGL on/off) produce
    # distinct campaigns that can be compared side by side by analyze.sh.
    if [[ -n "$CAMPAIGN_ID_OVERRIDE" ]]; then
        IDOL_CAMPAIGN_ID="$CAMPAIGN_ID_OVERRIDE"
    else
        BINARY_SHORT=$(_rs binary_sha256.idol_bap_runner | cut -c1-8)
        if [[ -n "$BINARY_SHORT" ]]; then
            IDOL_CAMPAIGN_ID="bap_${IDOL_SHORT}_${BINARY_SHORT}"
        else
            IDOL_CAMPAIGN_ID="bap_${IDOL_SHORT}"
        fi
    fi
    IDOL_CAMPAIGN_DIR="$RESULTS_ROOT/idol/$IDOL_CAMPAIGN_ID"
    echo "Idol campaign: $IDOL_CAMPAIGN_DIR"

    # ── Active job guard ──────────────────────────────────────────────────────
    if [[ -d "$IDOL_CAMPAIGN_DIR" ]]; then
        ACTIVE_JOBS=$(squeue --me --noheader -o "%j %i" 2>/dev/null \
            | grep "^bm_${IDOL_CAMPAIGN_ID}_" | awk '{print $2}' | tr '\n' ' ' || true)
        if [[ -n "$ACTIVE_JOBS" ]]; then
            echo "" >&2
            echo "ERROR: Active SLURM jobs found for campaign $IDOL_CAMPAIGN_ID:" >&2
            echo "  Job IDs: $ACTIVE_JOBS" >&2
            echo "" >&2
            echo "Wait for them to finish, or cancel manually:" >&2
            echo "  scancel $ACTIVE_JOBS" >&2
            echo "" >&2
            echo "Then resubmit: ./submit.sh" >&2
            exit 1
        fi
        echo "  Replacing existing campaign (no active jobs)."
        [[ "$DRY_RUN" -eq 0 ]] && rm -rf "$IDOL_CAMPAIGN_DIR"
    fi

    # ── Generation ID (unique per submission) ─────────────────────────────────
    GENERATION_ID=$(date +%Y%m%d_%H%M%S)

    # ── submit_method: generate SLURM wrapper and submit ─────────────────────
    # Arguments: method campaign_dir generation_id campaign_id idol_sha idol_tag
    submit_method() {
        local method="$1"
        local campaign_dir="$2"
        local generation_id="$3"
        local campaign_id="$4"
        local idol_sha="$5"
        local idol_tag="$6"

        local out_dir="$campaign_dir/$method"
        local scripts_dir="$campaign_dir/slurm_scripts"
        local logs_dir="$campaign_dir/logs/$method"
        local instances_file="$scripts_dir/instances_${method}.txt"
        local wrapper="$scripts_dir/run_${method}.sh"

        # Count instances for this method (always, even in dry-run)
        local n_instances
        n_instances=$(python3 -c "
import csv
rows = list(csv.DictReader(open('$PLAN_CSV')))
print(sum(1 for r in rows if r['method_id'] == '$method'))
")
        if [[ "$n_instances" -eq 0 ]]; then
            echo "  WARNING: No instances for $method in plan.csv — skipping." >&2
            return
        fi

        # Create directories and write instances file (skipped in dry-run)
        if [[ "$DRY_RUN" -eq 0 ]]; then
            mkdir -p "$out_dir" "$scripts_dir" "$logs_dir"
            python3 -c "
import csv
rows = list(csv.DictReader(open('$PLAN_CSV')))
instances = sorted(r['instance_id'] for r in rows if r['method_id'] == '$method')
print('\n'.join(instances))
" > "$instances_file"
        fi

        # Solver command template (uses $LP_FILE, $DEC_FILE, $SOLVER_OUT at runtime)
        local solver_cmd
        case "$method" in
            cplex)
                solver_cmd="\"$CPLEX_RUNNER_BIN\" \"\$LP_FILE\" \\
        --time-limit \"\$TIME_LIMIT\" --rel-gap \"\$REL_GAP\" \\
        --threads 1 --seed \"\$SEED\" --output \"\$SOLVER_OUT\""
                ;;
            gcg)
                solver_cmd="python3 \"$SRC_ROOT/benchmarks/milp/striplib/src/gcg/gcg_runner.py\" \\
        \"\$LP_FILE\" \"\$DEC_FILE\" \\
        --gcg \"$GCG_BIN\" \\
        --time-limit \"\$TIME_LIMIT\" --rel-gap \"\$REL_GAP\" \\
        --mem-limit \"\$MEM_MB\" --seed \"\$SEED\" --output \"\$SOLVER_OUT\""
                ;;
            coluna)
                solver_cmd="JULIA_DEPOT_PATH=\"$JULIA_DEPOT\" \\
CPLEX_STUDIO_DIR=\"$CPLEX_STUDIO_DIR\" \\
python3 \"$SRC_ROOT/benchmarks/milp/striplib/src/coluna/coluna_runner.py\" \\
        \"\$LP_FILE\" \"\$DEC_FILE\" \\
        --julia \"$JULIA_BIN\" --project \"$COLUNA_PROJECT\" \\
        --time-limit \"\$TIME_LIMIT\" --rel-gap \"\$REL_GAP\" \\
        --mem-limit \"\$MEM_MB\" --seed \"\$SEED\" --output \"\$SOLVER_OUT\""
                ;;
            idol-bap-recommended)
                solver_cmd="IDOL_CPLEX_PATH=\"$IDOL_CPLEX_PATH\" \\
\"$IDOL_BAP_RUNNER_BIN\" \"\$LP_FILE\" \"\$DEC_FILE\" \\
        --config recommended \\
        --time-limit \"\$TIME_LIMIT\" --rel-gap \"\$REL_GAP\" \\
        --threads 1 --output \"\$SOLVER_OUT\""
                ;;
            *) echo "ERROR: Unknown method: $method" >&2; return 1 ;;
        esac

        # Job name (SLURM limit is generous; keep under 100 chars)
        local job_name="bm_${campaign_id}_${method}"
        job_name="${job_name:0:100}"

        # Write SLURM wrapper
        # Note: $-variables in the wrapper that must NOT be expanded at write time
        # are written as literal text here (no backslash escaping needed in bash
        # single-quoted strings, but we use double-quotes with the heredoc so we
        # escape with backslash where needed).
        if [[ "$DRY_RUN" -eq 0 ]]; then
            cat > "$wrapper" << WRAPPER_EOF
#!/bin/bash
#SBATCH --job-name=${job_name}
#SBATCH --array=0-$((n_instances - 1))%${SLURM_MAX_CONCURRENT}
#SBATCH --output=${logs_dir}/%a.out
#SBATCH --error=${logs_dir}/%a.err
#SBATCH --time=${WALLTIME_HMS}
#SBATCH --mem=${SLURM_MEM_MB}M
#SBATCH --cpus-per-task=${SLURM_CPUS}
#SBATCH --partition=${SLURM_PARTITION}
#SBATCH --account=${SLURM_ACCOUNT}
#SBATCH --qos=${SLURM_QOS}

set -euo pipefail

# ── Generation guard ─────────────────────────────────────────────────────────
# Prevents stale jobs (from a cancelled submission) from writing into a
# replacement campaign.
GENERATION="${generation_id}"
CAMPAIGN_DIR="${campaign_dir}"
current_gen=\$(cat "\$CAMPAIGN_DIR/generation.txt" 2>/dev/null || echo "")
if [[ "\$current_gen" != "\$GENERATION" ]]; then
    echo "STALE JOB (expected gen \$GENERATION, found \$current_gen). Exiting." >&2
    exit 0
fi

# ── Instance for this array slot ─────────────────────────────────────────────
INSTANCES_FILE="${instances_file}"
INSTANCE_ID=\$(sed -n "\$((SLURM_ARRAY_TASK_ID + 1))p" "\$INSTANCES_FILE")
if [[ -z "\$INSTANCE_ID" ]]; then
    echo "ERROR: No instance for SLURM_ARRAY_TASK_ID=\$SLURM_ARRAY_TASK_ID" >&2
    exit 1
fi

LP_FILE="${INSTANCES_ROOT}/milp/striplib/\${INSTANCE_ID}.lp"
DEC_FILE="${INSTANCES_ROOT}/milp/striplib/\${INSTANCE_ID}.dec"
OUT_DIR="${out_dir}"
OUT_FILE="\$OUT_DIR/\${INSTANCE_ID}.json"
SOLVER_OUT="\$OUT_DIR/\${INSTANCE_ID}.solver.tmp.\$\$"

# Protocol settings (from ready_state.json at setup time)
TIME_LIMIT=${TIME_LIMIT}
REL_GAP=${REL_GAP}
MEM_MB=${MEM_MB}
SEED=${SEED}

# ── Run solver ────────────────────────────────────────────────────────────────
T0=\$(date +%s%3N)
set +e
${solver_cmd}
EXIT_CODE=\$?
set -e
T1=\$(date +%s%3N)
WALL_S=\$(python3 -c "print((\$T1 - \$T0) / 1000.0)")

# ── Enrich output with campaign metadata ─────────────────────────────────────
python3 - "\$INSTANCE_ID" "\${SLURM_JOB_ID:-}" "\${SLURM_ARRAY_TASK_ID:-}" \
    "\$EXIT_CODE" "\$WALL_S" "\$SOLVER_OUT" "\$OUT_FILE" << 'PYEOF'
import json, os, sys

instance_id, job_id, task_id, exit_code_str, wall_s_str, solver_out, out_file = sys.argv[1:]
exit_code = int(exit_code_str)
wall_s    = float(wall_s_str)

meta = {
    "schema_version":      1,
    "campaign_id":         "${campaign_id}",
    "generation_id":       "${generation_id}",
    "idol_sha":            "${idol_sha}",
    "idol_tag":            "${idol_tag}",
    "instance_id":         instance_id,
    "method_id":           "${method}",
    "slurm_job_id":        job_id,
    "slurm_array_task_id": int(task_id) if task_id else None,
    "exit_code":           exit_code,
    "wall_time_s":         wall_s,
}

try:
    with open(solver_out) as f:
        result = json.load(f)
    meta.update(result)
    os.unlink(solver_out)
except FileNotFoundError:
    meta["status"]      = "error"
    meta["termination"] = "crash"
    meta["notes"]       = "solver produced no output"
except json.JSONDecodeError as e:
    try:
        raw = open(solver_out).read(2000)
    except Exception:
        raw = ""
    meta["status"]      = "error"
    meta["termination"] = "crash"
    meta["notes"]       = f"output parse error: {e}"
    meta["raw_stdout"]  = raw
    try:
        os.unlink(solver_out)
    except Exception:
        pass

# Atomic write (rename is atomic on the same filesystem)
out_tmp = out_file + ".py.tmp." + str(os.getpid())
with open(out_tmp, "w") as f:
    json.dump(meta, f, indent=2)
    f.write("\n")
os.rename(out_tmp, out_file)
PYEOF

WRAPPER_EOF
            chmod +x "$wrapper"
        fi

        if [[ "$DRY_RUN" -eq 1 ]]; then
            echo "  [DRY RUN] sbatch $wrapper"
            echo "             $n_instances tasks  campaign=$campaign_id  method=$method"
        else
            local job_id
            job_id=$(sbatch --parsable "$wrapper")
            echo "  Submitted $method: SLURM job $job_id  ($n_instances tasks)"
        fi
    }

    # ── submit_one_idol_campaign: submit jobs for a single ready_state ──────────
    # Arguments: path to ready_state JSON file (local path, already loaded via
    # the _rs helper, but we re-read it here to support multi-campaign loops).
    submit_one_idol_campaign() {
        local rs_file="$1"
        local c_sha   c_tag   c_short   c_bap_bin   c_bap_sha256
        local c_campaign_id  c_campaign_dir  c_gen_id

        c_sha=$(python3 -c "import json; print(json.load(open('$rs_file')).get('idol_sha',''))")
        c_tag=$(python3 -c "import json; print(json.load(open('$rs_file')).get('idol_tag','') or '')")
        c_short="${c_sha:0:12}"
        c_bap_bin=$(python3 -c "import json; print(json.load(open('$rs_file'))['binaries']['idol_bap_runner'])")
        c_bap_sha256=$(sha256sum "$c_bap_bin" 2>/dev/null | awk '{print $1}' || echo "")

        c_campaign_id="bap_${c_short}_${c_bap_sha256:0:8}"
        [[ -n "$CAMPAIGN_ID_OVERRIDE" ]] && c_campaign_id="$CAMPAIGN_ID_OVERRIDE"
        c_campaign_dir="$RESULTS_ROOT/idol/$c_campaign_id"
        c_gen_id="$(date +%Y%m%d_%H%M%S)"

        echo ""
        echo "Idol campaign: $c_campaign_id  (SHA $c_short)"

        # Guard: refuse to overwrite an active campaign
        if [[ "$FORCE" -eq 0 ]] && [[ -d "$c_campaign_dir" ]]; then
            # Check for running SLURM jobs
            local active
            active=$(squeue --me --noheader -o '%j' 2>/dev/null \
                | grep "^bm_${c_campaign_id}_" | head -1 || true)
            if [[ -n "$active" ]]; then
                echo "  ERROR: Campaign $c_campaign_id has active SLURM jobs." >&2
                echo "  Cancel them first or pass --force to replace." >&2
                return 1
            fi
            echo "  WARNING: Replacing existing campaign $c_campaign_id (no active jobs)."
        fi

        if [[ "$DRY_RUN" -eq 0 ]]; then
            rm -rf "$c_campaign_dir"
            mkdir -p "$c_campaign_dir/slurm_scripts"
            echo "$c_gen_id" > "$c_campaign_dir/generation.txt"
            python3 -c "
import json, datetime
meta = {
    'campaign_id':   '$c_campaign_id',
    'generation_id': '$c_gen_id',
    'idol_sha':      '$c_sha',
    'idol_tag':      '$c_tag',
    'submitted_at':  datetime.datetime.utcnow().isoformat() + 'Z',
    'methods':       ['idol-bap-recommended'],
    'type':          'idol',
}
with open('$c_campaign_dir/campaign_meta.json', 'w') as f:
    json.dump(meta, f, indent=2)
    f.write('\n')
"
        fi

        for method in $IDOL_METHODS; do
            # Temporarily override the runner binary for this campaign's SHA
            IDOL_BAP_RUNNER_BIN="$c_bap_bin"
            submit_method "$method" "$c_campaign_dir" "$c_gen_id" \
                "$c_campaign_id" "$c_sha" "$c_tag"
        done
    }

    # ── Discover and submit all registered campaigns ─────────────────────────
    # ready_campaigns/ holds one JSON per prepared SHA (written by setup.sh).
    # Fall back to the single ready_state.json when the directory is absent.
    READY_CAMPAIGNS_DIR="$(dirname "$READY_STATE")/ready_campaigns"
    if [[ -d "$READY_CAMPAIGNS_DIR" ]] && \
       [[ -n "$(ls "$READY_CAMPAIGNS_DIR"/*.json 2>/dev/null)" ]]; then
        mapfile -t CAMPAIGN_RS_FILES < <(ls "$READY_CAMPAIGNS_DIR"/*.json | sort)
        echo ""
        echo "Multi-campaign mode: ${#CAMPAIGN_RS_FILES[@]} campaign(s) queued:"
        for f in "${CAMPAIGN_RS_FILES[@]}"; do
            sha=$(python3 -c "import json; print(json.load(open('$f')).get('idol_sha','')[:12])")
            echo "  $sha  ($f)"
        done
    else
        CAMPAIGN_RS_FILES=("$READY_STATE")
    fi

    echo ""
    echo "Submitting idol B&P campaigns ..."
    for rs_file in "${CAMPAIGN_RS_FILES[@]}"; do
        submit_one_idol_campaign "$rs_file"
    done

    # ── Reference methods (--include-refs) ────────────────────────────────────
    if [[ "$INCLUDE_REFS" -eq 1 ]]; then
        echo ""
        REF_BASE="$RESULTS_ROOT/refs"
        EXISTING_REF=$(find "$REF_BASE" -maxdepth 2 -name "campaign_meta.json" 2>/dev/null \
            | head -1 || true)

        if [[ -n "$EXISTING_REF" && "$FORCE" -eq 0 ]]; then
            echo "WARNING: Reference campaign already exists under $REF_BASE" >&2
            echo "  Reference results are run once and reused (AGENTS.md protocol)." >&2
            echo "  Pass --force to create a new reference campaign (old ones preserved)." >&2
            echo "  Skipping reference methods." >&2
        else
            if [[ -n "$EXISTING_REF" ]]; then
                echo "  --force: creating new reference campaign (old campaigns preserved)."
            fi

            REF_CAMPAIGN_ID="refs_$(date +%Y%m%d_%H%M%S)"
            REF_CAMPAIGN_DIR="$REF_BASE/$REF_CAMPAIGN_ID"
            REF_GENERATION_ID="$(date +%Y%m%d_%H%M%S)"
            echo "Reference campaign: $REF_CAMPAIGN_DIR"

            if [[ "$DRY_RUN" -eq 0 ]]; then
                mkdir -p "$REF_CAMPAIGN_DIR/slurm_scripts"
                echo "$REF_GENERATION_ID" > "$REF_CAMPAIGN_DIR/generation.txt"
                python3 -c "
import json, datetime
meta = {
    'campaign_id':   '$REF_CAMPAIGN_ID',
    'generation_id': '$REF_GENERATION_ID',
    'submitted_at':  datetime.datetime.utcnow().isoformat() + 'Z',
    'methods':       ['cplex', 'gcg', 'coluna'],
    'type':          'refs',
}
with open('$REF_CAMPAIGN_DIR/campaign_meta.json', 'w') as f:
    json.dump(meta, f, indent=2)
    f.write('\n')
"
            fi

            echo "Submitting reference methods ..."
            for method in $REF_METHODS; do
                submit_method "$method" "$REF_CAMPAIGN_DIR" "$REF_GENERATION_ID" \
                    "$REF_CAMPAIGN_ID" "" ""
            done
        fi
    fi

    # ── Coluna-only re-run (--include-coluna) ────────────────────────────────
    if [[ "$INCLUDE_COLUNA" -eq 1 ]]; then
        echo ""
        # Coluna is stored as a separate sub-campaign inside refs/ so it can be
        # replaced independently without touching CPLEX/GCG results.
        COLUNA_BASE="$RESULTS_ROOT/refs"
        COLUNA_CAMPAIGN_ID="refs_coluna_$(date +%Y%m%d_%H%M%S)"
        COLUNA_CAMPAIGN_DIR="$COLUNA_BASE/$COLUNA_CAMPAIGN_ID"
        COLUNA_GEN_ID="$(date +%Y%m%d_%H%M%S)"
        echo "Coluna campaign: $COLUNA_CAMPAIGN_DIR"

        if [[ "$DRY_RUN" -eq 0 ]]; then
            mkdir -p "$COLUNA_CAMPAIGN_DIR/slurm_scripts"
            echo "$COLUNA_GEN_ID" > "$COLUNA_CAMPAIGN_DIR/generation.txt"
            python3 -c "
import json, datetime
meta = {
    'campaign_id':   '$COLUNA_CAMPAIGN_ID',
    'generation_id': '$COLUNA_GEN_ID',
    'submitted_at':  datetime.datetime.utcnow().isoformat() + 'Z',
    'methods':       ['coluna'],
    'type':          'refs',
}
with open('$COLUNA_CAMPAIGN_DIR/campaign_meta.json', 'w') as f:
    json.dump(meta, f, indent=2)
    f.write('\n')
"
        fi

        echo "Submitting Coluna (warm-up pre-solve enabled in adapter) ..."
        submit_method "coluna" "$COLUNA_CAMPAIGN_DIR" "$COLUNA_GEN_ID" \
            "$COLUNA_CAMPAIGN_ID" "" ""
    fi

    # ── Completion summary ────────────────────────────────────────────────────
    echo ""
    if [[ "$DRY_RUN" -eq 1 ]]; then
        echo "=== Dry run complete (nothing submitted) ==="
        echo ""
        echo "To cancel all jobs after submission:"
        echo "  scancel --jobname=bm_${IDOL_CAMPAIGN_ID}_idol-bap-recommended"
    else
        echo "=== Submission complete ==="
        echo ""
        echo "Monitor with:"
        echo "  squeue --me"
        echo ""
        echo "Cancel all idol B&P jobs for this campaign:"
        echo "  scancel --jobname=bm_${IDOL_CAMPAIGN_ID}_idol-bap-recommended"
        echo ""
        echo "After jobs complete, run from your local machine:"
        echo "  ./analyze.sh"
    fi

# ── Local smoke mode ──────────────────────────────────────────────────────────
else

    # Collect smoke instances from manifest (column smoke == yes, up to 5)
    if [[ ! -f "$MANIFEST_CSV" ]]; then
        echo "ERROR: manifest.csv not found at $MANIFEST_CSV" >&2
        exit 1
    fi
    SMOKE_INSTANCES=$(python3 -c "
import csv
rows = list(csv.DictReader(open('$MANIFEST_CSV')))
smoke = [r['instance_id'] for r in rows if r.get('smoke','').strip().lower() in ('yes','true','1')]
for iid in smoke[:5]:
    print(iid)
")

    if [[ -z "$SMOKE_INSTANCES" ]]; then
        echo "ERROR: No smoke instances found in manifest.csv (smoke column)." >&2
        exit 1
    fi

    echo "Smoke instances:"
    echo "$SMOKE_INSTANCES" | sed 's/^/  /'
    echo ""

    LOCAL_RESULTS="$REPO/local_results/$(date +%Y%m%d_%H%M%S)"
    echo "Output: $LOCAL_RESULTS"
    echo ""
    mkdir -p "$LOCAL_RESULTS"

    # Time limit for smoke runs: 60s (don't wait 3600s)
    SMOKE_TIME_LIMIT=60

    run_local_method() {
        local method="$1"
        local instance_id="$2"
        local lp="$INSTANCES_ROOT/milp/striplib/${instance_id}.lp"
        local dec="$INSTANCES_ROOT/milp/striplib/${instance_id}.dec"
        local out_dir="$LOCAL_RESULTS/$method"
        local out_file="$out_dir/${instance_id}.json"

        if [[ ! -f "$lp" ]]; then
            printf "  %-30s  SKIP (LP not found: %s)\n" "$method / $instance_id" "$lp"
            return
        fi
        mkdir -p "$out_dir"

        local ok=0
        case "$method" in
            cplex)
                if [[ -z "$CPLEX_RUNNER_BIN" || ! -x "$CPLEX_RUNNER_BIN" ]]; then
                    printf "  %-30s  SKIP (cplex_runner not found)\n" "$method / $instance_id"
                    return
                fi
                "$CPLEX_RUNNER_BIN" "$lp" \
                    --time-limit $SMOKE_TIME_LIMIT --rel-gap "$REL_GAP" \
                    --threads 1 --seed "$SEED" --output "$out_file" \
                    2>/dev/null || ok=$?
                ;;
            gcg)
                if [[ -z "$GCG_BIN" || ! -x "$GCG_BIN" ]]; then
                    printf "  %-30s  SKIP (gcg not found)\n" "$method / $instance_id"
                    return
                fi
                if [[ ! -f "$dec" ]]; then
                    printf "  %-30s  SKIP (no .dec)\n" "$method / $instance_id"
                    return
                fi
                python3 "$REPO/benchmarks/milp/striplib/src/gcg/gcg_runner.py" \
                    "$lp" "$dec" --gcg "$GCG_BIN" \
                    --time-limit $SMOKE_TIME_LIMIT --rel-gap "$REL_GAP" \
                    --mem-limit "$MEM_MB" --seed "$SEED" --output "$out_file" \
                    2>/dev/null || ok=$?
                ;;
            coluna)
                if [[ -z "$JULIA_BIN" || ! -x "$JULIA_BIN" ]]; then
                    printf "  %-30s  SKIP (julia not found)\n" "$method / $instance_id"
                    return
                fi
                if [[ ! -f "$dec" ]]; then
                    printf "  %-30s  SKIP (no .dec)\n" "$method / $instance_id"
                    return
                fi
                JULIA_DEPOT_PATH="$JULIA_DEPOT" CPLEX_STUDIO_DIR="$CPLEX_STUDIO_DIR" \
                python3 "$REPO/benchmarks/milp/striplib/src/coluna/coluna_runner.py" \
                    "$lp" "$dec" --julia "$JULIA_BIN" --project "$COLUNA_PROJECT" \
                    --time-limit $SMOKE_TIME_LIMIT --rel-gap "$REL_GAP" \
                    --mem-limit "$MEM_MB" --seed "$SEED" --output "$out_file" \
                    2>/dev/null || ok=$?
                ;;
            idol-bap-recommended)
                if [[ -z "$IDOL_BAP_RUNNER_BIN" || ! -x "$IDOL_BAP_RUNNER_BIN" ]]; then
                    printf "  %-30s  SKIP (idol_bap_runner not found)\n" "$method / $instance_id"
                    return
                fi
                if [[ ! -f "$dec" ]]; then
                    printf "  %-30s  SKIP (no .dec)\n" "$method / $instance_id"
                    return
                fi
                IDOL_CPLEX_PATH="$IDOL_CPLEX_PATH" \
                "$IDOL_BAP_RUNNER_BIN" "$lp" "$dec" --config recommended \
                    --time-limit $SMOKE_TIME_LIMIT --rel-gap "$REL_GAP" --threads 1 \
                    --output "$out_file" 2>/dev/null || ok=$?
                ;;
        esac

        if [[ -f "$out_file" ]]; then
            local status
            status=$(python3 -c "
import json
try:
    r = json.load(open('$out_file'))
    print(r.get('status','-') + '/' + r.get('termination','-'))
except Exception:
    print('parse_error')
" 2>/dev/null || echo "?")
            printf "  %-30s  %s\n" "$method / $instance_id" "$status"
        else
            printf "  %-30s  FAIL (exit %s, no output)\n" "$method / $instance_id" "$ok"
        fi
    }

    ALL_METHODS="cplex gcg coluna idol-bap-recommended"
    while IFS= read -r instance_id; do
        [[ -z "$instance_id" ]] && continue
        for method in $ALL_METHODS; do
            run_local_method "$method" "$instance_id"
        done
    done <<< "$SMOKE_INSTANCES"

    echo ""
    echo "=== Local smoke run complete ==="
    echo "  Results: $LOCAL_RESULTS"
    echo ""
    echo "Quick inspection:"
    echo "  find $LOCAL_RESULTS -name '*.json' | sort | while read f; do"
    echo "    python3 -c \"import json,sys; r=json.load(open(sys.argv[1])); print(sys.argv[1].split('/')[-3]+'/'+sys.argv[1].split('/')[-1], r.get('status','-'), r.get('wall_time_s','-'))\" \"\$f\""
    echo "  done"
fi
