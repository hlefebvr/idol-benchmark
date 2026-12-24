#!/usr/bin/env bash
# build_refs.sh <sources> <dest> <cplex_studio_dir>
#
# Builds the authors' branch-and-cut codes of the preset "lefebvre" from the
# checkouts in <sources> (one folder per repository of analysis/lefebvre.py,
# AUTHOR_REPOS, and idol-67113f72), into <dest>/bin/mkp_solve and
# <dest>/bin/DisruptionFLP_solve. Called by hpc_prepare.sh on the HPC and by
# prepare_local.sh. No download: every source is in <sources>.
#
# The sources are copied and changed only by
#   author_code/cplex_switch.py        state_opt_cpp: MOSEK disabled (CPLEX is
#                                      the only solver used), no tests or
#                                      examples, one CPLEX thread; the FLP
#                                      code uses CPLEX
#                                      instead of Gurobi. CPLEX_PATH is
#                                      appended to the parameters.cfg of
#                                      state_opt_cpp.
#   idol_67113f72_cplex.patch          a CPLEX backend for idol 67113f72, which
#                                      had only Gurobi and GLPK, and
#                                      BendersSP::pool().
# On macOS only (local builds): state_machine_cpp_macos.patch, as libc++'s
# high_resolution_clock is not system_clock, and __throw_exception_again,
# a libstdc++ macro, is defined; the FLP code is then built with $FLP_CXX
# (CPLEX's Concert libraries for macOS need libc++, idol 67113f72 needs GCC).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SOURCES="$(cd "$1" && pwd)"
DEST="$2"
CPLEX_STUDIO="$(cd "$3" && pwd)"
JOBS="$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)"

rm -rf "$DEST"
mkdir -p "$DEST/bin" "$DEST/prefix" "$DEST/src" "$DEST/build"
DEST="$(cd "$DEST" && pwd)"
PREFIX="$DEST/prefix"
for repo in state_machine_cpp state_opt_cpp adjustbale_multiple_knapsack \
            AC_AdjustableRobustOptimizationWithBinaryUncertainty idol-67113f72; do
    [[ -d "$SOURCES/$repo" ]] || { echo "ERROR: $SOURCES/$repo missing." >&2; exit 1; }
    cp -R "$SOURCES/$repo" "$DEST/src/$repo"
done
apply() { (cd "$DEST/src/$1" && patch -s -p1 < "$HERE/author_code/$2"); }
python3 "$HERE/author_code/cplex_switch.py" state_opt_cpp "$DEST/src/state_opt_cpp"
python3 "$HERE/author_code/cplex_switch.py" AC_AdjustableRobustOptimizationWithBinaryUncertainty \
    "$DEST/src/AC_AdjustableRobustOptimizationWithBinaryUncertainty"
apply idol-67113f72 idol_67113f72_cplex.patch

CXX_FLAGS="-I$PREFIX/include -DIL_STD"
CPLEX_FOR_SOC="$CPLEX_STUDIO"
FLP_CMAKE=()
if [[ "$(uname -s)" == Darwin ]]; then
    apply state_machine_cpp state_machine_cpp_macos.patch
    CXX_FLAGS="$CXX_FLAGS -D__throw_exception_again=throw"
    # The FindCPLEX of state_opt_cpp and of the MKP code look for x86-64_osx only.
    arch_dir=$(ls -d "$CPLEX_STUDIO"/cplex/lib/*_osx | head -1)
    CPLEX_FOR_SOC="$DEST/cplex_layout"
    for part in cplex concert; do
        mkdir -p "$CPLEX_FOR_SOC/$part/lib/x86-64_osx"
        ln -s "$CPLEX_STUDIO/$part/include" "$CPLEX_FOR_SOC/$part/include"
        ln -s "$CPLEX_STUDIO/$part/lib/$(basename "$arch_dir")/static_pic" "$CPLEX_FOR_SOC/$part/lib/x86-64_osx/static_pic"
    done
    FLP_CMAKE=(-DCMAKE_CXX_COMPILER="${FLP_CXX:?set FLP_CXX to a GCC C++ compiler}")
fi
printf "\nCPLEX_PATH = %s\n" "$CPLEX_FOR_SOC" >> "$DEST/src/state_opt_cpp/parameters.cfg"

build() {  # build <name> <source> <target or ""> <cmake arguments...>
    local name="$1" source="$2" target="$3"; shift 3
    echo "  $name"
    cmake -S "$source" -B "$DEST/build/$name" -DCMAKE_BUILD_TYPE=Release "$@" > "$DEST/build/$name.log" 2>&1 \
        && cmake --build "$DEST/build/$name" ${target:+--target "$target"} -j"$JOBS" >> "$DEST/build/$name.log" 2>&1 \
        || { echo "ERROR: $name failed, see $DEST/build/$name.log" >&2; exit 1; }
}
build state_machine_cpp "$DEST/src/state_machine_cpp" "" -DCMAKE_INSTALL_PREFIX="$PREFIX"
cmake --install "$DEST/build/state_machine_cpp" > /dev/null
build state_opt_cpp "$DEST/src/state_opt_cpp" "" -DCMAKE_INSTALL_PREFIX="$PREFIX" \
    -DCMAKE_PREFIX_PATH="$PREFIX" -DCMAKE_CXX_FLAGS="$CXX_FLAGS"
cmake --install "$DEST/build/state_opt_cpp" > /dev/null
build mkp_bc "$DEST/src/adjustbale_multiple_knapsack" mkp_solve -DCMAKE_PREFIX_PATH="$PREFIX" \
    -DCPLEX_INSTALL_PATH="$CPLEX_FOR_SOC" -DCMAKE_CXX_FLAGS="$CXX_FLAGS"
build flp_bc "$DEST/src/AC_AdjustableRobustOptimizationWithBinaryUncertainty" DisruptionFLP_solve \
    -DFETCHCONTENT_SOURCE_DIR_IDOL="$DEST/src/idol-67113f72" -DFETCHCONTENT_FULLY_DISCONNECTED=ON \
    -DCPLEX_DIR="$CPLEX_STUDIO/cplex" ${FLP_CMAKE[@]+"${FLP_CMAKE[@]}"}
cp "$DEST/build/mkp_bc/mkp/solve/mkp_solve" "$DEST/bin/"
cp "$DEST/build/flp_bc/DisruptionFLP/solver/DisruptionFLP_solve" "$DEST/bin/"
echo "  built $DEST/bin/mkp_solve and $DEST/bin/DisruptionFLP_solve"
