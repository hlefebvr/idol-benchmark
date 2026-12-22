#!/usr/bin/env bash
# setup.sh [--preset bap|flambard|subramanyam|lefebvre] <hash-or-tag> [--rebuild-refs]
#
# Prepares the HPC for a benchmark campaign at the specified idol revision.
# Runs locally; SSH-es to HPC for all build steps.
# Successful exit means submit.sh can be run immediately.
#
# What this script does:
#   1. Resolve the exact idol SHA (from GitHub).
#   2. Verify local instance files are present and checksummed.
#   3. SSH to HPC:
#      a. Build reference tools (cplex_runner, GCG 4.0, Julia+Coluna) — once,
#         reused across idol revisions unless --rebuild-refs is passed.
#      b. Build idol at the specified SHA (libidol.a + idol_bap_runner) — always.
#      c. Stage instances (rsync once; kept unless --rebuild-refs).
#      d. Write ready_state.json.
#
# Reference campaigns (CPLEX, GCG, Coluna) run against fixed binaries and are
# not rebuilt on every idol revision; only idol B&P adapters change per revision.
#
# Usage:
#   ./setup.sh v0.10.8                   # from a git tag
#   ./setup.sh abc123def                 # from a commit SHA (prefix or full)
#   ./setup.sh v0.10.8 --rebuild-refs    # also rebuild GCG/CPLEX/Coluna tools
#
# Prerequisites (local):
#   - SSH alias 'isdm' configured in ~/.ssh/config
#   - config/hpc.yaml (copy config/hpc.example.yaml and fill in)
#   - benchmarks/milp/striplib/instances/ populated (see scripts/acquire_instances.py)
#   - Python 3.9+ with pyyaml: pip install pyyaml
#
# Prerequisites (HPC — setup.sh checks/installs):
#   - gcc/g++ (C++20), cmake >= 3.22, make, git, wget, python3
#   - CPLEX Studio pre-installed (config: cplex.install_dir)
#   - Internet access from login node (for GCG/SCIP/Julia download if first run)

set -euo pipefail
REPO="$(cd "$(dirname "$0")" && pwd)"

# ── Preset ────────────────────────────────────────────────────────────────────
# --preset bap (default): MILP / Striplib branch-and-price, below.
# --preset flambard: robust validation against Flambard et al. (2026), handled
# by benchmarks/robust/flambard/setup.sh.
# --preset subramanyam: robust validation against Subramanyam (2022), handled
# by benchmarks/robust/subramanyam/setup.sh.
# --preset lefebvre: robust validation against Lefebvre, Malaguti and Monaci
# (2024), handled by benchmarks/robust/lefebvre/setup.sh.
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
    flambard) exec "$REPO/benchmarks/robust/flambard/setup.sh" "$@" ;;
    subramanyam) exec "$REPO/benchmarks/robust/subramanyam/setup.sh" "$@" ;;
    lefebvre) exec "$REPO/benchmarks/robust/lefebvre/setup.sh" "$@" ;;
    *) echo "Unknown preset '$PRESET' (bap, flambard, subramanyam or lefebvre)." >&2; exit 2 ;;
esac

# ── Argument parsing ──────────────────────────────────────────────────────────
REBUILD_REFS=0
IDOL_REF=""

for arg in "$@"; do
    case "$arg" in
        --rebuild-refs) REBUILD_REFS=1 ;;
        -*)  echo "Unknown option: $arg" >&2; exit 2 ;;
        *)   IDOL_REF="$arg" ;;
    esac
done

if [[ -z "$IDOL_REF" ]]; then
    echo "Usage: $0 <hash-or-tag> [--rebuild-refs]" >&2
    exit 2
fi

echo "=== idol-benchmark setup ==="
echo "Idol ref:     $IDOL_REF"
echo "Rebuild refs: $REBUILD_REFS"

# ── Load config ───────────────────────────────────────────────────────────────
CONFIG="$REPO/config/hpc.yaml"
if [[ ! -f "$CONFIG" ]]; then
    echo "ERROR: $CONFIG not found." >&2
    echo "  Copy config/hpc.example.yaml to config/hpc.yaml and fill in." >&2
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
CPLEX_INSTALL_BASE=$(_cfg cplex.install_dir)
GCG_INSTALL_PREFIX=$(_cfg gcg.install_prefix)
SCIP_SRC_DIR=$(_cfg scip.src_dir)
SOPLEX_SRC_DIR=$(_cfg scip.soplex_src_dir)
SCIP_DIST_PREFIX=$(_cfg scip.dist_prefix)
JULIA_INSTALL_PREFIX=$(_cfg julia.install_prefix)
JULIA_BINARY=$(_cfg julia.binary)
SLURM_PARTITION=$(_cfg slurm.partition)
SLURM_ACCOUNT=$(_cfg slurm.account)
SLURM_QOS=$(_cfg slurm.qos)
SLURM_ARRAY_MAX_CONCURRENT=$(_cfg slurm.array_max_concurrent)
SLURM_WALLTIME_S=$(_cfg slurm.walltime_s)
SLURM_MEM_MB=$(_cfg slurm.mem_mb)
SLURM_CPUS_PER_TASK=$(_cfg slurm.cpus_per_task)
RESOURCE_TIME_LIMIT_S=$(_cfg resource_profile.time_limit_s)
RESOURCE_REL_GAP=$(_cfg resource_profile.rel_gap)
RESOURCE_MEM_MB=$SLURM_MEM_MB
RESOURCE_THREADS=$(_cfg resource_profile.threads)
RESOURCE_SEED=$(_cfg resource_profile.seed)

echo "HPC:          $HPC_HOST → $REMOTE_ROOT"

# ── Resolve exact idol SHA ────────────────────────────────────────────────────
echo ""
echo "Resolving idol SHA for '$IDOL_REF' ..."
IDOL_REPO="https://github.com/hlefebvr/idol.git"

# Try as a ref (tag or branch HEAD), then refs/tags/ explicitly
IDOL_SHA=$(git ls-remote "$IDOL_REPO" "$IDOL_REF" 2>/dev/null | awk '{print $1}' | head -1)
if [[ -z "$IDOL_SHA" ]]; then
    IDOL_SHA=$(git ls-remote "$IDOL_REPO" "refs/tags/$IDOL_REF" 2>/dev/null | awk '{print $1}' | head -1)
fi
# If it looks like a full/partial SHA, accept it directly
if [[ -z "$IDOL_SHA" ]] && echo "$IDOL_REF" | grep -qE '^[0-9a-f]{7,40}$'; then
    IDOL_SHA="$IDOL_REF"
    echo "  Treating as explicit SHA: $IDOL_SHA"
else
    [[ -z "$IDOL_SHA" ]] && { echo "ERROR: cannot resolve '$IDOL_REF' in $IDOL_REPO" >&2; exit 1; }
    echo "  Resolved: $IDOL_SHA"
fi
IDOL_SHORT="${IDOL_SHA:0:12}"

IDOL_TAG=$(git ls-remote --tags "$IDOL_REPO" 2>/dev/null \
    | awk -v sha="$IDOL_SHA" '$1==sha{print $2}' \
    | sed 's|refs/tags/||' | head -1)
echo "  Tag: ${IDOL_TAG:-<none>}"

# ── Verify local instance files ───────────────────────────────────────────────
echo ""
echo "Verifying local instance files ..."
cd "$REPO"
if ! python3 scripts/acquire_instances.py --check; then
    echo "" >&2
    echo "ERROR: Instance files missing or corrupt." >&2
    echo "  Run: python3 scripts/acquire_instances.py" >&2
    echo "  Populate benchmarks/milp/striplib/instances/ and retry." >&2
    exit 1
fi

MANIFEST_DIGEST=$(sha256sum "$REPO/benchmarks/milp/striplib/manifest.csv" | awk '{print $1}')
BENCHMARK_SHA=$(git rev-parse HEAD 2>/dev/null || echo "unknown")

# ── SSH: create directory structure ──────────────────────────────────────────
echo ""
echo "Creating HPC directory structure ..."
ssh "$HPC_HOST" "mkdir -p \
    '$REMOTE_ROOT/bin' \
    '$REMOTE_ROOT/build/cplex' \
    '$REMOTE_ROOT/build/gcg' \
    '$REMOTE_ROOT/build/idol' \
    '$REMOTE_ROOT/build/idol_bap' \
    '$REMOTE_ROOT/instances/milp/striplib' \
    '$REMOTE_ROOT/manifests' \
    '$RESULTS_ROOT'"

# ── SSH: detect CPLEX Studio on HPC ──────────────────────────────────────────
echo "Detecting CPLEX Studio on HPC ..."
CPLEX_STUDIO_DIR=$(ssh "$HPC_HOST" "
    lib=\$(find '$CPLEX_INSTALL_BASE' -name 'libcplex*.so' \
              -path '*/cplex/bin/*' -not -path '*/opl/*' 2>/dev/null | head -1)
    if [[ -z \"\$lib\" ]]; then echo ''; exit 0; fi
    echo \"\$lib\" | sed 's|/cplex/bin/.*||'
")
if [[ -z "$CPLEX_STUDIO_DIR" ]]; then
    echo "ERROR: CPLEX not found under $CPLEX_INSTALL_BASE on HPC." >&2
    echo "  Verify cplex.install_dir in config/hpc.yaml." >&2
    exit 1
fi
CPLEX_VERSION=$(ssh "$HPC_HOST" "
    find '$CPLEX_STUDIO_DIR' -name 'libcplex*.so' -path '*/bin/*' 2>/dev/null | head -1 \
    | grep -oP 'libcplex\K[0-9]+' || echo unknown
")
IDOL_CPLEX_PATH=$(ssh "$HPC_HOST" "
    find '$CPLEX_STUDIO_DIR/cplex/bin' -name 'libcplex*.so' \
        -not -name '*plugin*' 2>/dev/null | head -1
")
echo "  CPLEX Studio: $CPLEX_STUDIO_DIR (libcplex$CPLEX_VERSION)"
echo "  IDOL_CPLEX_PATH: $IDOL_CPLEX_PATH"

# ── Rsync benchmark source tree to HPC ───────────────────────────────────────
echo ""
echo "Rsyncing benchmark source to HPC ..."
rsync -az --delete \
    --exclude='.git' \
    --exclude='benchmarks/milp/striplib/instances/' \
    --exclude='*.pyc' --exclude='__pycache__' \
    --exclude='.venv' --exclude='*.egg-info' \
    --exclude='results/' \
    --exclude='site/' \
    --exclude='*.so' --exclude='*.a' --exclude='*.o' \
    "$REPO/" "$HPC_HOST:$REMOTE_ROOT/src/"
echo "  Source staged."

# ── SSH: build reference tools (once per cluster, reused across revisions) ───
echo ""
if [[ $REBUILD_REFS -eq 1 ]]; then
    echo "Building ALL reference tools (--rebuild-refs) ..."
else
    echo "Checking reference tools (build only if missing) ..."
fi

ssh -o ServerAliveInterval=60 -o ServerAliveCountMax=120 "$HPC_HOST" bash -s <<- ENDHPC
	set -euo pipefail
	REMOTE_ROOT='$REMOTE_ROOT'
	CPLEX_STUDIO_DIR='$CPLEX_STUDIO_DIR'
	GCG_INSTALL_PREFIX='$GCG_INSTALL_PREFIX'
	JULIA_INSTALL_PREFIX='$JULIA_INSTALL_PREFIX'
	JULIA_BINARY='$JULIA_BINARY'
	REBUILD='$REBUILD_REFS'
	SRC="\$REMOTE_ROOT/src"

	# ── cplex_runner ──────────────────────────────────────────────────────────
	if [[ "\$REBUILD" == "1" ]] || [[ ! -x "\$REMOTE_ROOT/bin/cplex_runner" ]]; then
	    echo "  Building cplex_runner ..."
	    BUILD="\$REMOTE_ROOT/build/cplex"
	    cmake -S "\$SRC/benchmarks/milp/striplib/src/cplex" -B "\$BUILD" \
	          -DCPLEX_DIR="\$CPLEX_STUDIO_DIR" -DCMAKE_BUILD_TYPE=Release \
	          > "\$BUILD/cmake.log" 2>&1
	    cmake --build "\$BUILD" >> "\$BUILD/cmake.log" 2>&1
	    cp "\$BUILD/cplex_runner" "\$REMOTE_ROOT/bin/cplex_runner"
	    echo "  cplex_runner OK."
	else
	    echo "  cplex_runner already present — skipping."
	fi

	# ── SoPlex 7.0 (LP solver for SCIP) ─────────────────────────────────────
	SOPLEX_SRC='$SOPLEX_SRC_DIR'
	SOPLEX_BUILD="\$REMOTE_ROOT/build/soplex"
	SCIP_DIST='$SCIP_DIST_PREFIX'
	SOPLEX_CMAKE="\$SCIP_DIST/lib64/cmake/soplex"
	if [[ "\$REBUILD" == "1" ]] || [[ ! -f "\$SOPLEX_CMAKE/soplex-config.cmake" ]]; then
	    echo "  Building SoPlex 7.0 ..."
	    if [[ ! -f "\$SOPLEX_SRC/CMakeLists.txt" ]]; then
	        echo "    Cloning SoPlex ..."
	        git clone --depth 1 --branch release-700 \
	            https://github.com/scipopt/soplex.git "\$SOPLEX_SRC"
	    fi
	    mkdir -p "\$SOPLEX_BUILD"
	    cmake -S "\$SOPLEX_SRC" -B "\$SOPLEX_BUILD" \
	          -DCMAKE_BUILD_TYPE=Release \
	          -DCMAKE_INSTALL_PREFIX="\$SCIP_DIST" \
	          > "\$SOPLEX_BUILD/cmake.log" 2>&1
	    cmake --build "\$SOPLEX_BUILD" -j\$(nproc) >> "\$SOPLEX_BUILD/cmake.log" 2>&1
	    cmake --install "\$SOPLEX_BUILD" >> "\$SOPLEX_BUILD/cmake.log" 2>&1
	    echo "  SoPlex OK."
	else
	    echo "  SoPlex already built — skipping."
	fi

	# ── SCIP 9.0 (with CPLEX as LP solver) ───────────────────────────────────
	SCIP_SRC='$SCIP_SRC_DIR'
	SCIP_BUILD="\$REMOTE_ROOT/build/scip"
	SCIP_CMAKE="\$SCIP_DIST/lib64/cmake/scip"
	CPLEX_DIR_SCIP="\$CPLEX_STUDIO_DIR/cplex"
	if [[ "\$REBUILD" == "1" ]] || [[ ! -f "\$SCIP_CMAKE/scip-config.cmake" ]]; then
	    echo "  Building SCIP 9.0 with CPLEX ..."
	    if [[ ! -f "\$SCIP_SRC/CMakeLists.txt" ]]; then
	        echo "    Cloning SCIP ..."
	        git clone --depth 1 --branch v900 \
	            https://github.com/scipopt/scip.git "\$SCIP_SRC"
	    fi
	    mkdir -p "\$SCIP_BUILD"
	    cmake -S "\$SCIP_SRC" -B "\$SCIP_BUILD" \
	          -DCMAKE_BUILD_TYPE=Release \
	          -DCMAKE_INSTALL_PREFIX="\$SCIP_DIST" \
	          -DCMAKE_PREFIX_PATH="\$SCIP_DIST;\$SCIP_DIST/lib64" \
	          -DLPS=cpx \
	          -DCPLEX_DIR="\$CPLEX_DIR_SCIP" \
	          -DSOPLEX_DIR="\$SOPLEX_CMAKE" \
	          -DZIMPL=OFF -DIPOPT=OFF -DPAPILO=OFF \
	          -DREADLINE=OFF -DGMP=OFF -DSHARED=ON \
	          > "\$SCIP_BUILD/cmake.log" 2>&1
	    cmake --build "\$SCIP_BUILD" -j\$(nproc) >> "\$SCIP_BUILD/cmake.log" 2>&1
	    cmake --install "\$SCIP_BUILD" >> "\$SCIP_BUILD/cmake.log" 2>&1
	    echo "  SCIP OK: \$("\$SCIP_DIST/bin/scip" --version 2>/dev/null | head -1)"
	else
	    echo "  SCIP already built — skipping."
	    echo "  SCIP: \$("\$SCIP_DIST/bin/scip" --version 2>/dev/null | head -1)"
	fi

	# ── GCG 3.6.2 (latest version compatible with upstream SCIP) ─────────────
	# Note: GCG 4.0 uses private RWTH SCIP-fork APIs absent from upstream SCIP
	# releases; GCG 3.6.2 is the latest version that builds without patches.
	GCG_BIN="\$GCG_INSTALL_PREFIX/bin/gcg"
	if [[ "\$REBUILD" == "1" ]] || [[ ! -x "\$GCG_BIN" ]]; then
	    echo "  Building GCG 3.6.2 (10–20 min; logs at $REMOTE_ROOT/build/gcg/build362/cmake.log) ..."
	    GCG_SRC="\$REMOTE_ROOT/build/gcg/src362"
	    GCG_BUILD="\$REMOTE_ROOT/build/gcg/build362"
	    mkdir -p "\$GCG_BUILD"
	    if [[ ! -f "\$GCG_SRC/CMakeLists.txt" ]]; then
	        echo "    Downloading GCG 3.6.2 ..."
	        wget -q -O "\$REMOTE_ROOT/build/gcg/gcg-3.6.2.tar.gz" \
	            "https://github.com/scipopt/gcg/archive/refs/tags/v362.tar.gz"
	        tar -xzf "\$REMOTE_ROOT/build/gcg/gcg-3.6.2.tar.gz" \
	            -C "\$REMOTE_ROOT/build/gcg/"
	        gcg_dir=\$(find "\$REMOTE_ROOT/build/gcg" -maxdepth 2 -name 'CMakeLists.txt' \
	                       ! -path "\$GCG_BUILD/*" ! -path "\$REMOTE_ROOT/build/gcg/src/CMakeLists.txt" \
	                       2>/dev/null | grep -v "^\$GCG_SRC" | head -1 | xargs -r dirname)
	        if [[ -n "\$gcg_dir" && "\$gcg_dir" != "\$GCG_SRC" ]]; then
	            rm -rf "\$GCG_SRC"
	            mv "\$gcg_dir" "\$GCG_SRC"
	        fi
	    fi
	    cmake -S "\$GCG_SRC" -B "\$GCG_BUILD" \
	          -DCMAKE_BUILD_TYPE=Release \
	          -DCMAKE_INSTALL_PREFIX="\$GCG_INSTALL_PREFIX" \
	          -DCMAKE_PREFIX_PATH="\$SCIP_DIST;\$SCIP_DIST/lib64" \
	          -DSCIP_DIR="\$SCIP_CMAKE" \
	          -DSOPLEX_DIR="\$SOPLEX_CMAKE" \
	          -DLPS=cpx \
	          -DCPLEX_DIR="\$CPLEX_DIR_SCIP" \
	          -DGCG_TESTS=OFF -DGCG_EXAMPLES=OFF -DGCG_DOCUMENTATION=OFF \
	          -DHMETIS=OFF -DSYM=none \
	          > "\$GCG_BUILD/cmake.log" 2>&1
	    cmake --build "\$GCG_BUILD" -j\$(nproc) --target gcg \
	          >> "\$GCG_BUILD/cmake.log" 2>&1
	    cmake --install "\$GCG_BUILD" >> "\$GCG_BUILD/cmake.log" 2>&1
	    echo "  GCG OK: \$(echo quit | \$GCG_BIN 2>&1 | head -1)"
	else
	    echo "  GCG already present — skipping."
	    echo "  GCG: \$(echo quit | \$GCG_BIN 2>&1 | head -1)"
	fi

	# ── Julia ─────────────────────────────────────────────────────────────────
	JULIA="\$JULIA_BINARY"
	[[ -z "\$JULIA" ]] && JULIA="\$JULIA_INSTALL_PREFIX/bin/julia"

	if [[ "\$REBUILD" == "1" ]] || [[ ! -x "\$JULIA" ]]; then
	    echo "  Installing Julia 1.10.5 ..."
	    mkdir -p "\$JULIA_INSTALL_PREFIX"
	    JULIA_TAR="julia-1.10.5-linux-x86_64.tar.gz"
	    wget -q -O "/tmp/\$JULIA_TAR" \
	        "https://julialang-s3.julialang.org/bin/linux/x64/1.10/\$JULIA_TAR"
	    tar -xzf "/tmp/\$JULIA_TAR" -C "/tmp/"
	    rsync -a "/tmp/julia-1.10.5/" "\$JULIA_INSTALL_PREFIX/"
	    rm -rf "/tmp/julia-1.10.5" "/tmp/\$JULIA_TAR"
	    echo "  Julia OK: \$("\$JULIA" --version)"
	else
	    echo "  Julia already present: \$("\$JULIA" --version)"
	fi

	# ── Coluna.jl ─────────────────────────────────────────────────────────────
	COLUNA_PROJECT="\$REMOTE_ROOT/src/benchmarks/milp/striplib/src/coluna"
	JULIA_DEPOT="\$REMOTE_ROOT/julia_depot"
	mkdir -p "\$JULIA_DEPOT"
	# CPLEX.jl needs CPLEX_STUDIO_BINARIES (the cplex/bin directory),
	# not CPLEX_STUDIO_DIR (the Studio root).
	CPLEX_BINS="\$CPLEX_STUDIO_DIR/cplex/bin/x86-64_linux"
	# Check if Coluna is already importable — skip reinstall if so.
	# (Manifest.toml is not committed; checking importability is more reliable.)
	_coluna_ok=\$(JULIA_DEPOT_PATH="\$JULIA_DEPOT" "\$JULIA" --project="\$COLUNA_PROJECT" \
	    -e 'using Coluna; print(pkgversion(Coluna))' 2>/dev/null || true)
	if [[ "\$REBUILD" == "1" ]] || [[ -z "\$_coluna_ok" ]]; then
	    echo "  Installing Coluna.jl (may take a few minutes) ..."
	    JULIA_DEPOT_PATH="\$JULIA_DEPOT" CPLEX_STUDIO_BINARIES="\$CPLEX_BINS" \
	    "\$JULIA" --project="\$COLUNA_PROJECT" -e "
	        import Pkg; Pkg.instantiate(); Pkg.build(\"CPLEX\")
	        using Coluna, BlockDecomposition, CPLEX, JuMP
	        println(\"  Coluna \", pkgversion(Coluna), \" OK\")
	    " 2>&1 | grep -v '^\s*\$' | tail -10
	else
	    echo "  Coluna \$_coluna_ok OK (already installed — skipping)"
	fi
	ENDHPC

# ── SSH: build idol at specified SHA ─────────────────────────────────────────
echo ""
echo "Building idol @ $IDOL_SHORT ..."

ssh -o ServerAliveInterval=60 -o ServerAliveCountMax=120 "$HPC_HOST" bash -s <<- ENDHPC
	set -euo pipefail
	REMOTE_ROOT='$REMOTE_ROOT'
	CPLEX_STUDIO_DIR='$CPLEX_STUDIO_DIR'
	IDOL_SHA='$IDOL_SHA'
	IDOL_SHORT='$IDOL_SHORT'

	IDOL_SRC="\$REMOTE_ROOT/build/idol/src"
	IDOL_BUILD="\$REMOTE_ROOT/build/idol/build_\$IDOL_SHORT"
	IDOL_BAP_BUILD="\$REMOTE_ROOT/build/idol_bap/build_\$IDOL_SHORT"
	IDOL_BAP_BIN="\$REMOTE_ROOT/bin/idol_bap_runner_\$IDOL_SHORT"

	# COIN-OR prefix: used for CGL (cut generation library).
	# Adjust COIN_OR_DIR if the installation is elsewhere.
	COIN_OR_DIR="\$HOME/Research/solvers/coin-or/dist"
	if [[ ! -f "\$COIN_OR_DIR/include/coin/CglKnapsackCover.hpp" ]]; then
	    echo "ERROR: CGL headers not found at \$COIN_OR_DIR/include/coin/CglKnapsackCover.hpp" >&2
	    echo "  CGL (COIN-OR Cut Generation Library) is required for the recommended idol B&P preset." >&2
	    echo "  Build COIN-OR with Cgl and set COIN_OR_DIR accordingly." >&2
	    exit 1
	fi

	# Clone or fetch idol (codex branch)
	if [[ ! -d "\$IDOL_SRC/.git" ]]; then
	    echo "  Cloning idol ..."
	    git clone --branch codex --quiet "https://github.com/hlefebvr/idol.git" "\$IDOL_SRC"
	else
	    git -C "\$IDOL_SRC" fetch --quiet origin
	fi
	# Remove untracked files that the new commit would provide, so checkout
	# does not abort with "would be overwritten by checkout".
	git -C "\$IDOL_SRC" clean -fd --quiet
	git -C "\$IDOL_SRC" checkout --quiet --detach "\$IDOL_SHA"
	echo "  Checked out \$IDOL_SHORT."

	# Build libidol.a — rebuild when SHA changes or CGL flag changes.
	IDOL_CACHED_CGL=""
	IDOL_CACHED_SHA=""
	[[ -f "\$IDOL_BUILD/CMakeCache.txt" ]] && \
	    IDOL_CACHED_CGL=\$(grep '^USE_CGL:BOOL=' "\$IDOL_BUILD/CMakeCache.txt" | cut -d= -f2)
	[[ -f "\$IDOL_BUILD/.built_sha" ]] && IDOL_CACHED_SHA=\$(cat "\$IDOL_BUILD/.built_sha")
	IDOL_WANT_CGL=\$([[ -n "\$COIN_OR_DIR" ]] && echo ON || echo OFF)
	if [[ ! -f "\$IDOL_BUILD/lib/libidol.a" ]] \
	    || [[ "\$IDOL_CACHED_CGL" != "\$IDOL_WANT_CGL" ]] \
	    || [[ "\$IDOL_CACHED_SHA" != "\$IDOL_SHA" ]]; then
	    [[ "\$IDOL_CACHED_CGL" != "\$IDOL_WANT_CGL" ]] && echo "  CGL flag changed — rebuilding libidol.a ..."
	    [[ "\$IDOL_CACHED_SHA" != "\$IDOL_SHA" ]] && echo "  idol SHA changed — rebuilding libidol.a ..."
	    echo "  Building libidol.a (USE_CGL=\$IDOL_WANT_CGL) ..."
	    rm -rf "\$IDOL_BUILD"
	    mkdir -p "\$IDOL_BUILD"
	    cmake -S "\$IDOL_SRC" -B "\$IDOL_BUILD" \
	          -DUSE_CPLEX=ON -DCPLEX_DIR="\$CPLEX_STUDIO_DIR" \
	          -DUSE_CGL=\$IDOL_WANT_CGL \
	          \$([[ -n "\$COIN_OR_DIR" ]] && echo "-DCOIN_OR_DIR=\$COIN_OR_DIR") \
	          -DCMAKE_BUILD_TYPE=Release \
	          -DBUILD_EXAMPLES=OFF -DBUILD_TESTS=OFF \
	          > "\$IDOL_BUILD/cmake.log" 2>&1
	    # Write a build script then run it detached — avoids complex quoting in heredoc.
	    _script="\$IDOL_BUILD/.build.sh"
	    _done="\$IDOL_BUILD/.build_done"
	    _fail="\$IDOL_BUILD/.build_failed"
	    rm -f "\$_done" "\$_fail" "\$_script"
	    cat > "\$_script" << 'BUILDSCRIPT'
#!/bin/bash
BUILD="__IDOL_BUILD__"
cmake --build "\$BUILD" --target idol -j\$(nproc) >> "\$BUILD/cmake.log" 2>&1 \
  && touch "\$BUILD/.build_done" \
  || touch "\$BUILD/.build_failed"
BUILDSCRIPT
	    sed -i "s|__IDOL_BUILD__|\$IDOL_BUILD|g" "\$_script"
	    chmod +x "\$_script"
	    nohup "\$_script" > /dev/null 2>&1 &
	    echo "  cmake --build started (pid \$!, log: \$IDOL_BUILD/cmake.log)"
	    echo "  Polling every 30 s ..."
	    while [[ ! -f "\$_done" && ! -f "\$_fail" ]]; do
	        sleep 30
	        echo "    ... still building ..."
	    done
	    if [[ -f "\$_fail" ]]; then
	        echo "ERROR: libidol.a build failed — see \$IDOL_BUILD/cmake.log" >&2
	        exit 1
	    fi
	    echo "\$IDOL_SHA" > "\$IDOL_BUILD/.built_sha"
	    echo "  libidol.a OK (CGL=\$IDOL_WANT_CGL)."
	else
	    echo "  libidol.a already built for \$IDOL_SHORT with CGL=\$IDOL_WANT_CGL — skipping."
	fi

	# Build idol_bap_runner — rebuild if binary is missing.
	if [[ ! -x "\$IDOL_BAP_BIN" ]]; then
	    echo "  Building idol_bap_runner ..."
	    rm -rf "\$IDOL_BAP_BUILD"
	    mkdir -p "\$IDOL_BAP_BUILD"
	    cmake -S "\$REMOTE_ROOT/src/benchmarks/milp/striplib/src/idol_bap" \
	          -B "\$IDOL_BAP_BUILD" \
	          -DIDOL_SRC_DIR="\$IDOL_SRC" \
	          -DIDOL_BUILD_DIR="\$IDOL_BUILD" \
	          \$([[ -n "\$COIN_OR_DIR" ]] && echo "-DCOIN_OR_DIR=\$COIN_OR_DIR") \
	          -DCMAKE_BUILD_TYPE=Release \
	          > "\$IDOL_BAP_BUILD/cmake.log" 2>&1
	    _rdone="\$IDOL_BAP_BUILD/.build_done"
	    _rfail="\$IDOL_BAP_BUILD/.build_failed"
	    _rscript="\$IDOL_BAP_BUILD/.build.sh"
	    rm -f "\$_rdone" "\$_rfail" "\$_rscript"
	    cat > "\$_rscript" << 'RUNNERSCRIPT'
#!/bin/bash
BUILD="__RUNNER_BUILD__"
BIN="__RUNNER_BIN__"
cmake --build "\$BUILD" >> "\$BUILD/cmake.log" 2>&1 \
  && cp "\$BUILD/idol_bap_runner" "\$BIN" \
  && touch "\$BUILD/.build_done" \
  || touch "\$BUILD/.build_failed"
RUNNERSCRIPT
	    sed -i "s|__RUNNER_BUILD__|\$IDOL_BAP_BUILD|g; s|__RUNNER_BIN__|\$IDOL_BAP_BIN|g" "\$_rscript"
	    chmod +x "\$_rscript"
	    nohup "\$_rscript" > /dev/null 2>&1 &
	    echo "  cmake --build started (pid \$!, log: \$IDOL_BAP_BUILD/cmake.log)"
	    echo "  Polling every 30 s ..."
	    while [[ ! -f "\$_rdone" && ! -f "\$_rfail" ]]; do
	        sleep 30
	        echo "    ... still building ..."
	    done
	    if [[ -f "\$_rfail" ]]; then
	        echo "ERROR: idol_bap_runner build failed — see \$IDOL_BAP_BUILD/cmake.log" >&2
	        exit 1
	    fi
	    echo "  idol_bap_runner OK: \$IDOL_BAP_BIN"
	else
	    echo "  idol_bap_runner already built for \$IDOL_SHORT — skipping."
	fi
	ENDHPC

# ── Rsync instances to HPC ────────────────────────────────────────────────────
echo ""
echo "Staging instances to HPC ..."
rsync -az \
    "$REPO/benchmarks/milp/striplib/instances/" \
    "$HPC_HOST:$REMOTE_ROOT/instances/milp/striplib/"
echo "  Instances staged."

# ── Collect solver version strings ───────────────────────────────────────────
echo ""
echo "Recording solver versions ..."
SOLVER_VERSIONS=$(ssh -o ServerAliveInterval=60 -o ServerAliveCountMax=120 "$HPC_HOST" bash -s <<- ENDHPC
	set -euo pipefail
	REMOTE_ROOT='$REMOTE_ROOT'
	GCG_INSTALL_PREFIX='$GCG_INSTALL_PREFIX'
	JULIA_INSTALL_PREFIX='$JULIA_INSTALL_PREFIX'
	JULIA_BINARY='$JULIA_BINARY'

	GCG_BIN="\$GCG_INSTALL_PREFIX/bin/gcg"
	GCG_VER=\$(echo quit | "\$GCG_BIN" 2>&1 | head -1 | tr -d '\r' || echo unknown)

	JULIA="\$JULIA_BINARY"; [[ -z "\$JULIA" ]] && JULIA="\$JULIA_INSTALL_PREFIX/bin/julia"
	JULIA_VER=\$("\$JULIA" --version 2>/dev/null | tr -d '\r' || echo unknown)

	COLUNA_PROJECT="\$REMOTE_ROOT/src/benchmarks/milp/striplib/src/coluna"
	JULIA_DEPOT="\$REMOTE_ROOT/julia_depot"
	CPLEX_BINS='$CPLEX_STUDIO_DIR/cplex/bin/x86-64_linux'
	COLUNA_VER=\$(JULIA_DEPOT_PATH="\$JULIA_DEPOT" CPLEX_STUDIO_BINARIES="\$CPLEX_BINS" "\$JULIA" \
	    --project="\$COLUNA_PROJECT" \
	    -e 'using Coluna; print(pkgversion(Coluna))' 2>/dev/null || echo unknown)

	printf "cplex=%s\ngcg=%s\njulia=%s\ncoluna=%s\n" \
	    '$CPLEX_VERSION' "\$GCG_VER" "\$JULIA_VER" "\$COLUNA_VER"
	ENDHPC
)
echo "  $(echo "$SOLVER_VERSIONS" | tr '\n' ' ')"

# ── Collect binary checksums ──────────────────────────────────────────────────
IDOL_BAP_SHA256=$(ssh "$HPC_HOST" \
    "sha256sum '$REMOTE_ROOT/bin/idol_bap_runner_$IDOL_SHORT' 2>/dev/null | awk '{print \$1}'" || echo "")
CPLEX_RUNNER_SHA256=$(ssh "$HPC_HOST" \
    "sha256sum '$REMOTE_ROOT/bin/cplex_runner' 2>/dev/null | awk '{print \$1}'" || echo "")
GCG_SHA256=$(ssh "$HPC_HOST" \
    "sha256sum '$GCG_INSTALL_PREFIX/bin/gcg' 2>/dev/null | awk '{print \$1}'" || echo "")

# ── SSH: write ready_state.json ───────────────────────────────────────────────
echo ""
echo "Writing ready_state.json ..."

TIMESTAMP=$(date -u +"%Y-%m-%dT%H:%M:%SZ")
_v() { echo "$SOLVER_VERSIONS" | grep "^$1=" | cut -d= -f2- | head -1; }

JULIA_PATH="${JULIA_BINARY:-$JULIA_INSTALL_PREFIX/bin/julia}"

python3 - <<- PYEOF | ssh "$HPC_HOST" "cat > '$REMOTE_ROOT/ready_state.json'"
	import json, sys
	d = {
	    "schema_version": 1,
	    "idol_sha":         "$IDOL_SHA",
	    "idol_tag":         "${IDOL_TAG:-}",
	    "benchmark_sha":    "$BENCHMARK_SHA",
	    "created_at":       "$TIMESTAMP",
	    "manifest_digest":  "$MANIFEST_DIGEST",
	    "cplex_studio_dir": "$CPLEX_STUDIO_DIR",
	    "idol_cplex_path":  "$IDOL_CPLEX_PATH",
	    "src_root":         "$REMOTE_ROOT/src",
	    "binaries": {
	        "cplex_runner":    "$REMOTE_ROOT/bin/cplex_runner",
	        "gcg":             "$GCG_INSTALL_PREFIX/bin/gcg",
	        "julia":           "$JULIA_PATH",
	        "coluna_project":  "$REMOTE_ROOT/src/benchmarks/milp/striplib/src/coluna",
	        "julia_depot":     "$REMOTE_ROOT/julia_depot",
	        "idol_bap_runner": "$REMOTE_ROOT/bin/idol_bap_runner_$IDOL_SHORT",
	    },
	    "binary_sha256": {
	        "cplex_runner":    "$CPLEX_RUNNER_SHA256",
	        "gcg":             "$GCG_SHA256",
	        "idol_bap_runner": "$IDOL_BAP_SHA256",
	    },
	    "solver_versions": {
	        "cplex":    "$(_v cplex)",
	        "gcg":      "$(_v gcg)",
	        "julia":    "$(_v julia)",
	        "coluna":   "$(_v coluna)",
	        "idol_sha": "$IDOL_SHA",
	    },
	    "instances_root": "$REMOTE_ROOT/instances",
	    "results_root":   "$RESULTS_ROOT",
	    "resource_profile": {
	        "time_limit_s":  $RESOURCE_TIME_LIMIT_S,
	        "rel_gap":       $RESOURCE_REL_GAP,
	        "mem_mb":        $RESOURCE_MEM_MB,
	        "threads":       $RESOURCE_THREADS,
	        "seed":          $RESOURCE_SEED,
	    },
	    "slurm": {
	        "partition":           "$SLURM_PARTITION",
	        "account":             "$SLURM_ACCOUNT",
	        "qos":                 "$SLURM_QOS",
	        "array_max_concurrent": $SLURM_ARRAY_MAX_CONCURRENT,
	        "walltime_s":          $SLURM_WALLTIME_S,
	        "mem_mb":              $SLURM_MEM_MB,
	        "cpus_per_task":       $SLURM_CPUS_PER_TASK,
	    },
	}
	json.dump(d, sys.stdout, indent=2)
	print()
	PYEOF

# Verify JSON is valid on HPC
ssh "$HPC_HOST" \
    "python3 -c \"import json; json.load(open('$REMOTE_ROOT/ready_state.json')); print('  ready_state.json valid.')\"" \
    || { echo "ERROR: ready_state.json is invalid JSON" >&2; exit 1; }

# Copy into ready_campaigns/ so that multiple ./setup.sh runs accumulate
# and a single ./submit.sh can submit them all in one go.
ssh "$HPC_HOST" \
    "mkdir -p '$REMOTE_ROOT/ready_campaigns' && \
     cp '$REMOTE_ROOT/ready_state.json' '$REMOTE_ROOT/ready_campaigns/${IDOL_SHORT}.json' && \
     echo '  Registered in ready_campaigns/${IDOL_SHORT}.json'"

# ── Done ──────────────────────────────────────────────────────────────────────
echo ""
echo "=== Setup complete ==="
echo "  idol SHA:  $IDOL_SHA"
echo "  idol tag:  ${IDOL_TAG:-<none>}"
echo "  ready:     $HPC_HOST:$REMOTE_ROOT/ready_state.json"
echo ""
echo "Registered campaigns:"
ssh "$HPC_HOST" "ls '$REMOTE_ROOT/ready_campaigns/' 2>/dev/null | sed 's/^/  /'"
echo ""
echo "Next: ./submit.sh   (submits all registered campaigns)"
