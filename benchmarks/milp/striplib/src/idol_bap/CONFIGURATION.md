# idol B&P Adapter — Configuration Reference

## Bare configuration (`--config bare`)

Frozen settings.  Never changed without documentation and a new `config_digest`.

| Setting | Value | Source |
|---------|-------|--------|
| Branching rule | `MostInfeasible` | idol::MostInfeasible |
| Node selection | `BestBound` | idol::BestBound |
| Stabilization | none | — |
| Master LP solver | `Cplex::ContinuousRelaxation` | idol::Cplex |
| Pricing MIP solver | `Cplex` | idol::Cplex |
| Master/pricing threads | 1 | `with_thread_limit(1)` |
| Time limit | 3600 s (--time-limit) | `with_time_limit(T)` |
| Relative MIP gap | 1e-4 (--rel-gap) | `with_tol_mip_relative_gap(ε)` |
| Absolute MIP gap | 0.0 | `with_tol_mip_absolute_gap(0)` |
| Logs | suppressed | `with_logs(false)` |
| Seed | **unsupported** | idol API does not expose a seed parameter; CPLEX uses its internal default |
| Presolve | default (not set) | CPLEX default |

## Recommended configuration (`--config recommended`)

Same as bare, plus:

| Setting | Value | Note |
|---------|-------|------|
| Stabilization | `DantzigWolfe::Wentges(0.4)` | Via `Presets::BranchAndPrice` |

This is a **temporary benchmark-side preset** using `idol::Presets::BranchAndPrice`
(codex branch).  Once an official idol preset is available and stable, switch to it
for compatible revisions and record the effective configuration per revision.

## File reading

Uses `idol::Cplex::read_from_file` (CPLEX C API loaded dynamically via `dlopen`)
plus `idol::DantzigWolfe::read_decomposition`.  This avoids a Gurobi/GLPK/HiGHS
dependency — only CPLEX is needed at runtime.

CPLEX is located at runtime via (in priority order):
1. `IDOL_CPLEX_PATH` environment variable (path to `libcplex<ver>.so`)
2. `CPLEX_STUDIO_DIR2211`, `CPLEX_STUDIO_DIR`, `CPLEX_HOME` environment variables
3. Hardcoded fallback paths (developer machines only)

`setup.sh` sets `IDOL_CPLEX_PATH` on HPC.

## Metrics not available

| Field | Reason |
|-------|--------|
| `lp_iterations` | Not exposed via idol's public API |
| `bp_iterations` | Not accumulated via public API (DW logger gets per-node counts but no total) |
| `seed` | Not settable; recorded as unsupported |

## Build

Requires a pre-built `libidol.a` from the idol codex branch with CPLEX enabled:

```bash
cmake -S $IDOL_SRC_DIR -B $IDOL_BUILD_DIR \
    -DUSE_CPLEX=ON -DCPLEX_DIR=$CPLEX_DIR -DCMAKE_BUILD_TYPE=Release
cmake --build $IDOL_BUILD_DIR --target idol
```

Then build the adapter:

```bash
cmake -S .../src/idol_bap -B /tmp/idol_bap_build \
    -DIDOL_SRC_DIR=$IDOL_SRC_DIR -DIDOL_BUILD_DIR=$IDOL_BUILD_DIR
cmake --build /tmp/idol_bap_build
```
