#!/usr/bin/env bash
# ./analyze.sh --preset subramanyam [--no-download]
#
# Downloads the raw results of the robust preset "subramanyam" from the HPC into
# staging/robust/subramanyam/ (logs and SLURM scripts excluded), collects them
# into compact data in results/robust/subramanyam/ (no private path, committed
# to Git), and builds the complete static website in site/.
# A campaign none of whose jobs is queued or running is complete: its absent
# results are "missing", not "pending".
# --no-download builds from the locally retained data only (no HPC access).
# Nothing is published or pushed.
set -euo pipefail
REPO="$(cd "$(dirname "$0")/../../.." && pwd)"
STAGING="$REPO/staging/robust/subramanyam"
RESULTS="$REPO/results/robust/subramanyam"

NO_DOWNLOAD=0
for arg in "$@"; do
    case "$arg" in
        --no-download) NO_DOWNLOAD=1 ;;
        -h|--help) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
done

COMPLETE=()
if [[ "$NO_DOWNLOAD" == 0 ]]; then
    cfg() { python3 -c "
import yaml
value = yaml.safe_load(open('$REPO/config/hpc.yaml'))
for key in '$1'.split('.'):
    value = (value or {}).get(key)
print('' if value is None else value)"; }
    HPC_HOST=$(cfg hpc.host)
    REMOTE_RESULTS="$(cfg hpc.results_root)/robust/subramanyam"
    echo "Downloading $HPC_HOST:$REMOTE_RESULTS ..."
    mkdir -p "$STAGING"
    rsync -az --exclude='logs/' --exclude='slurm/' --exclude='*.tmp.*' --exclude='.submit.lock' \
        "$HPC_HOST:$REMOTE_RESULTS/" "$STAGING/"
    ACTIVE=$(ssh "$HPC_HOST" "squeue --me --noheader -o '%j'" 2>/dev/null | grep '^sb_' || true)
    for dir in "$STAGING"/idol/*/ "$STAGING"/refs/*/; do
        [[ -d "$dir" ]] || continue
        id=$(basename "$dir")
        if printf '%s\n' "$ACTIVE" | grep -q "^sb_${id}_"; then
            echo "  $id: jobs still queued or running"
        else
            COMPLETE+=("$id")
        fi
    done
fi

if [[ -d "$STAGING" ]]; then
    echo "Collecting ..."
    python3 "$REPO/scripts/subramanyam_collect.py" --staging "$STAGING" --results "$RESULTS" \
        --complete "${COMPLETE[@]+"${COMPLETE[@]}"}"
fi

# The top-level ./analyze.sh with several presets builds the site once, after all of them.
[[ "${ANALYZE_NO_SITE:-0}" == 1 ]] && exit 0
echo "Building the website ..."
python3 "$REPO/scripts/build_site.py" --results "$REPO/results" --site "$REPO/site"
echo "site/ ready for local review; publication happens when main is pushed."
