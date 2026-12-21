#!/usr/bin/env bash
# Runs on the HPC login node, called by ./setup.sh --preset flambard. It
# builds idol_cl at one idol revision, prepares the authors' code once,
# verifies the inputs and, only if everything succeeded, writes the ready
# state that submit.sh reads. It never submits jobs; its checks are solves of
# a few seconds.
#
# Environment (set by setup.sh): FL_ROOT IDOL_SHA IDOL_TAG CPLEX_STUDIO_DIR
# IDOL_CPLEX_PATH JULIA JULIA_DEPOT RESULTS_ROOT REBUILD_REFS BENCHMARK_SHA SLURM_JSON

set -euo pipefail

SRC="$FL_ROOT/src"
IDOL_SHORT="${IDOL_SHA:0:12}"
READY_DIR="$FL_ROOT/ready"
READY="$READY_DIR/idol_$IDOL_SHORT.json"
AUTHOR_COMMIT=$(python3 -c "import sys; sys.path.insert(0, '$SRC'); from analysis import flambard; print(flambard.AUTHOR_COMMIT)")
AUTHOR_DIR="$FL_ROOT/author_code/$AUTHOR_COMMIT"
CPLEX_BINS=$(dirname "$IDOL_CPLEX_PATH")
INPUTS="$FL_ROOT/inputs/idol-instances"
CHECKS="$FL_ROOT/checks"

mkdir -p "$READY_DIR" "$FL_ROOT/bin" "$FL_ROOT/build" "$CHECKS"
rm -f "$READY"   # a failed setup leaves this revision not ready

echo "── Authors' code @ $AUTHOR_COMMIT"
PATCH="$SRC/benchmarks/robust/flambard/author_code/cplex.patch"
PATCH_SHA=$(sha256sum "$PATCH" | awk '{print $1}')
if [[ "$REBUILD_REFS" == "1" || ! -f "$AUTHOR_DIR/.prepared" || "$(cat "$AUTHOR_DIR/.prepared")" != "$PATCH_SHA" ]]; then
    rm -rf "$AUTHOR_DIR"
    git clone --quiet https://github.com/INFORMSJoC/2025.1491.git "$AUTHOR_DIR"
    git -C "$AUTHOR_DIR" checkout --quiet --detach "$AUTHOR_COMMIT"
    git -C "$AUTHOR_DIR" apply -p1 "$PATCH"
    cp "$SRC/benchmarks/robust/flambard/author_code/Project.toml" "$AUTHOR_DIR/Project.toml"
    echo "  Resolving and precompiling the Julia environment ..."
    (cd "$AUTHOR_DIR" && JULIA_DEPOT_PATH="$JULIA_DEPOT" CPLEX_STUDIO_BINARIES="$CPLEX_BINS" \
        "$JULIA" --project=. -e 'import Pkg; Pkg.Registry.update(); Pkg.instantiate(); Pkg.build("CPLEX"); Pkg.precompile()' \
        > "$CHECKS/author_julia.log" 2>&1) || { echo "ERROR: Julia environment failed, see $CHECKS/author_julia.log" >&2; exit 1; }
    echo "$PATCH_SHA" > "$AUTHOR_DIR/.prepared"
else
    echo "  Already prepared with this patch; reused (pass --rebuild-refs to redo)."
fi

echo "── idol_cl @ $IDOL_SHORT"
IDOL_SRC="$FL_ROOT/build/idol"
IDOL_BUILD="$FL_ROOT/build/idol_cl_$IDOL_SHORT"
IDOL_CL="$FL_ROOT/bin/idol_cl_$IDOL_SHORT"
if [[ ! -x "$IDOL_CL" ]]; then
    if [[ ! -d "$IDOL_SRC/.git" ]]; then
        git clone --quiet https://github.com/hlefebvr/idol.git "$IDOL_SRC"
    fi
    git -C "$IDOL_SRC" fetch --quiet --tags origin
    git -C "$IDOL_SRC" clean -fdq
    git -C "$IDOL_SRC" checkout --quiet --detach "$IDOL_SHA"
    rm -rf "$IDOL_BUILD"
    cmake -S "$IDOL_SRC" -B "$IDOL_BUILD" -DCMAKE_BUILD_TYPE=Release -DBUILD_CLI=ON \
        -DBUILD_TESTS=OFF -DBUILD_EXAMPLES=OFF > "$CHECKS/idol_cl_$IDOL_SHORT.log" 2>&1 \
        && cmake --build "$IDOL_BUILD" --target idol_cl -j"$(nproc)" >> "$CHECKS/idol_cl_$IDOL_SHORT.log" 2>&1 \
        || { echo "ERROR: idol_cl build failed, see $CHECKS/idol_cl_$IDOL_SHORT.log" >&2; exit 1; }
    cp "$(find "$IDOL_BUILD" -name idol_cl -type f -perm -u+x | head -1)" "$IDOL_CL"
else
    echo "  Already built; reused."
fi

echo "── Checks (short solves of the smoke cases)"
python3 "$SRC/scripts/flambard_manifest.py" --check --idol-instances "$INPUTS" --author-code "$AUTHOR_DIR"
check_failed=0
SMOKE_CASES=$(python3 -c "import csv; print(' '.join(r['case_id'] for r in csv.DictReader(open('$SRC/benchmarks/robust/flambard/manifest.csv')) if r['smoke'] == 'yes'))")
rm -rf "$CHECKS/idol-ccg" "$CHECKS/idol-sicg" "$CHECKS/flambard-ccg" "$CHECKS/flambard-sicg" "$CHECKS/logs"
for method in idol-ccg idol-sicg flambard-ccg flambard-sicg; do
    for case_id in $SMOKE_CASES; do
        out="$CHECKS/$method/${case_id//\//__}.json"
        IDOL_CPLEX_PATH="$IDOL_CPLEX_PATH" JULIA_DEPOT_PATH="$JULIA_DEPOT" CPLEX_STUDIO_BINARIES="$CPLEX_BINS" \
        python3 "$SRC/benchmarks/robust/flambard/run_task.py" --method "$method" --case-id "$case_id" \
            --manifest "$SRC/benchmarks/robust/flambard/manifest.csv" --idol-instances "$INPUTS" \
            --author-code "$AUTHOR_DIR" --idol-cl "$IDOL_CL" --julia "$JULIA" \
            --out "$out" --log-dir "$CHECKS/logs/$method" --time-limit 60 | sed 's/^/  /'
        python3 -c "import json,sys; sys.exit(0 if json.load(open('$out'))['status'] == 'optimal' else 1)" \
            || { echo "  ERROR: $method on $case_id did not solve; see $CHECKS/logs/$method" >&2; check_failed=1; }
    done
done
[[ "$check_failed" == "0" ]] || exit 1

echo "── Ready state"
JULIA_VERSIONS=$(cd "$AUTHOR_DIR" && JULIA_DEPOT_PATH="$JULIA_DEPOT" "$JULIA" --project=. -e '
    import Pkg; deps = Pkg.dependencies()
    for (_, d) in deps; d.is_direct_dep && println(d.name, "=", d.version); end
    for (_, d) in deps; d.name == "MathOptInterface" && println(d.name, "=", d.version); end' 2>/dev/null | sort | paste -sd' ')
python3 - "$READY" <<PYEOF
import json, os, platform, subprocess, sys, datetime, hashlib
def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()
def out(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True).stdout.strip()
    except Exception:
        return ""
import glob
idol_json = json.load(open(sorted(glob.glob("$CHECKS/idol-ccg/*.json"))[0]))
state = {
    "preset": "flambard",
    "prepared_at": datetime.datetime.utcnow().isoformat() + "Z",
    "benchmark_sha": "$BENCHMARK_SHA",
    "idol_sha": "$IDOL_SHA",
    "idol_tag": "$IDOL_TAG",
    "idol_cl": "$IDOL_CL",
    "idol_cl_sha256": sha("$IDOL_CL"),
    "author_code": "$AUTHOR_DIR",
    "author_commit": "$AUTHOR_COMMIT",
    "author_patch_sha256": "$PATCH_SHA",
    "inputs": "$INPUTS",
    "manifest_sha256": sha("$SRC/benchmarks/robust/flambard/manifest.csv"),
    "src": "$SRC",
    "results_root": "$RESULTS_ROOT/robust/flambard",
    "julia": "$JULIA",
    "julia_depot": "$JULIA_DEPOT",
    "idol_cplex_path": "$IDOL_CPLEX_PATH",
    "cplex_studio_binaries": "$CPLEX_BINS",
    "slurm": json.loads(os.environ["SLURM_JSON"]),
    "versions": {
        "idol": idol_json.get("code_version"),
        "cplex": os.path.basename("$IDOL_CPLEX_PATH"),
        "julia": out("$JULIA --version"),
        "julia_packages": "$JULIA_VERSIONS",
        "compiler": out("g++ --version | head -1"),
        "python": platform.python_version(),
    },
    "machine": {
        "login_node": platform.node(),
        "os": out("uname -sr"),
        "cpu": out("lscpu | grep 'Model name' | sed 's/.*: *//'"),
    },
}
json.dump(state, open(sys.argv[1], "w"), indent=2)
print("  Ready: " + sys.argv[1])
PYEOF
