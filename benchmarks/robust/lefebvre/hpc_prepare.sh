#!/usr/bin/env bash
# Runs on the HPC login node, called by ./setup.sh --preset lefebvre. It
# builds the reference codes once, builds idol_cl at one idol revision,
# verifies the inputs and, only if everything succeeded, writes the ready
# state that submit.sh reads. It never submits jobs; its checks are solves of
# a few seconds.
#
# Environment (set by setup.sh): LB_ROOT IDOL_SHA IDOL_TAG CPLEX_STUDIO_DIR
# IDOL_CPLEX_PATH JULIA JULIA_DEPOT RESULTS_ROOT REBUILD_REFS BENCHMARK_SHA SLURM_JSON

set -euo pipefail

SRC="$LB_ROOT/src"
HERE="$SRC/benchmarks/robust/lefebvre"
MANIFEST="$HERE/manifest.csv"
SOURCES="$LB_ROOT/sources"
IDOL_SHORT="${IDOL_SHA:0:12}"
READY_DIR="$LB_ROOT/ready"
READY="$READY_DIR/idol_$IDOL_SHORT.json"
CPLEX_BINS=$(dirname "$IDOL_CPLEX_PATH")
INPUTS="$LB_ROOT/inputs/idol-instances"
CHECKS="$LB_ROOT/checks"

mkdir -p "$READY_DIR" "$LB_ROOT/bin" "$LB_ROOT/build" "$CHECKS"
rm -f "$READY"   # a failed setup leaves this revision not ready

echo "── Reference codes"
# The prepared codes depend on the pinned commits, the patches, the driver,
# its environment and the build script.
PREPARED_SHA=$(cat "$SOURCES/COMMITS" "$HERE"/author_code/* "$HERE/build_refs.sh" | sha256sum | awk '{print $1}')
PATCHES_SHA=$(cat "$HERE"/author_code/cplex_switch.py "$HERE"/author_code/*.patch | sha256sum | awk '{print $1}')
REFS_ROOT="$LB_ROOT/refs/${PREPARED_SHA:0:12}"
if [[ "$REBUILD_REFS" == "1" || ! -f "$REFS_ROOT/.prepared" ]]; then
    rm -rf "$REFS_ROOT"
    echo "  Building the branch-and-cut codes ..."
    "$HERE/build_refs.sh" "$SOURCES" "$REFS_ROOT/refs" "$CPLEX_STUDIO_DIR" | sed 's/^/  /'
    mkdir -p "$REFS_ROOT/ccg/env"
    cp -R "$SOURCES/compare_RobustOptLagrangianDual.jl" "$REFS_ROOT/ccg/code"
    python3 "$HERE/author_code/cplex_switch.py" compare_RobustOptLagrangianDual.jl "$REFS_ROOT/ccg/code"
    cp "$HERE/author_code/Project.toml" "$HERE/author_code/solve.jl" "$REFS_ROOT/ccg/env/"
    echo "  Resolving and precompiling the Julia environment of the CCG code ..."
    JULIA_DEPOT_PATH="$JULIA_DEPOT" CPLEX_STUDIO_BINARIES="$CPLEX_BINS" "$JULIA" --project="$REFS_ROOT/ccg/env" -e "
        import Pkg; Pkg.Registry.update(); Pkg.develop(path=\"$REFS_ROOT/ccg/code\"); Pkg.instantiate();
        Pkg.build(\"CPLEX\"); Pkg.precompile(); using RobustOptLagrangianDual" > "$CHECKS/ccg_julia.log" 2>&1 \
        || { echo "ERROR: Julia environment failed, see $CHECKS/ccg_julia.log" >&2; exit 1; }
    echo "$PREPARED_SHA" > "$REFS_ROOT/.prepared"
else
    echo "  Already built with these commits, patches and driver; reused (pass --rebuild-refs to redo)."
fi
REFS_BIN="$REFS_ROOT/refs/bin"

echo "── idol_cl @ $IDOL_SHORT"
IDOL_SRC="$LB_ROOT/build/idol"
IDOL_BUILD="$LB_ROOT/build/idol_cl_$IDOL_SHORT"
IDOL_CL="$LB_ROOT/bin/idol_cl_$IDOL_SHORT"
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

echo "── Checks (short solves of the smoke instances)"
python3 "$SRC/scripts/lefebvre_manifest.py" --check --idol-instances "$INPUTS" --sources "$SOURCES"
check_failed=0
METHODS=$(python3 -c "import sys; sys.path.insert(0, '$SRC'); from analysis import lefebvre as p; print(' '.join(p.METHODS))")
rm -rf "$CHECKS/run"
for method in $METHODS; do
    for task_id in $(python3 -c "
import sys
sys.path.insert(0, '$SRC')
from analysis import lefebvre as p
rows = [r for r in p.read_manifest('$MANIFEST') if r['smoke'] == 'yes']
print(' '.join(p.task_ids('$method', rows)))"); do
        IDOL_CPLEX_PATH="$IDOL_CPLEX_PATH" JULIA_DEPOT_PATH="$JULIA_DEPOT" CPLEX_STUDIO_BINARIES="$CPLEX_BINS" \
        python3 "$HERE/run_task.py" --method "$method" --task-id "$task_id" --manifest "$MANIFEST" \
            --idol-instances "$INPUTS" --refs-bin "$REFS_BIN" \
            --ccg-code "$REFS_ROOT/ccg/code" --ccg-env "$REFS_ROOT/ccg/env" \
            --idol-cl "$IDOL_CL" --julia "$JULIA" \
            --out-dir "$CHECKS/run/$method" --log-dir "$CHECKS/run/logs/$method" --time-limit 60 | sed 's/^/  /'
    done
done
python3 "$SRC/scripts/lefebvre_collect.py" --agreement "$CHECKS/run" | sed 's/^/  /' || check_failed=1
[[ "$check_failed" == "0" ]] || { echo "ERROR: smoke checks failed; see $CHECKS/run/logs" >&2; exit 1; }

echo "── Ready state"
JULIA_VERSIONS=$(JULIA_DEPOT_PATH="$JULIA_DEPOT" "$JULIA" --project="$REFS_ROOT/ccg/env" -e '
    import Pkg; deps = Pkg.dependencies()
    for (_, d) in deps; d.is_direct_dep && println(d.name, "=", d.version); end
    for (_, d) in deps; d.name == "MathOptInterface" && println(d.name, "=", d.version); end' 2>/dev/null | sort | paste -sd' ')
python3 - "$READY" <<PYEOF
import glob, hashlib, json, os, platform, subprocess, sys, datetime
def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()
def out(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True).stdout.strip()
    except Exception:
        return ""
idol_json = json.load(open(sorted(glob.glob("$CHECKS/run/idol-lcg/*.json"))[0]))
commits = dict(line.split() for line in open("$SOURCES/COMMITS"))
state = {
    "preset": "lefebvre",
    "prepared_at": datetime.datetime.utcnow().isoformat() + "Z",
    "benchmark_sha": "$BENCHMARK_SHA",
    "idol_sha": "$IDOL_SHA",
    "idol_tag": "$IDOL_TAG",
    "idol_cl": "$IDOL_CL",
    "idol_cl_sha256": sha("$IDOL_CL"),
    "refs_bin": "$REFS_BIN",
    "refs_sha256": {name: sha("$REFS_BIN/" + name) for name in ("mkp_solve", "DisruptionFLP_solve")},
    "ccg_code": "$REFS_ROOT/ccg/code",
    "ccg_env": "$REFS_ROOT/ccg/env",
    "author_commits": commits,
    "patches_sha256": "$PATCHES_SHA",
    "inputs": "$INPUTS",
    "manifest_sha256": sha("$MANIFEST"),
    "src": "$SRC",
    "results_root": "$RESULTS_ROOT/robust/lefebvre",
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
        "compiler": out("c++ --version | head -1"),
        "cmake": out("cmake --version | head -1"),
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
