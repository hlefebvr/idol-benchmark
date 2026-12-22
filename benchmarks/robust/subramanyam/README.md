# Preset `subramanyam`: validation against Subramanyam (2022)

idol_cl is compared with the code of A. Subramanyam, *A Lagrangian dual
method for two-stage robust optimization with binary uncertainties*,
Optimization and Engineering (2022),
<https://github.com/Subramanyam-Lab/RobustOptLagrangianDual.jl> at commit
`cd5bfcb`.

## Cases

`manifest.csv` is frozen: every budgeted uncertainty set of the idol-instances
collections `cflp_Subramanyam_2022` (140 cases: 35 instances, k = 1..4,
facility location with disruptions, continuous recourse) and
`srp_Subramanyam_2022` (100 cases: 20 instances, k ∈ {1, 2, 3, 6, 9}, staff
rostering, mixed-integer recourse), with the checksums of every idol-instances
file read and of the author's data of the case. idol_cl solves the
idol-instances files (CFLP: model `uncertain_technology_matrix`, the
author's formulation); the author's code builds the same instances: CFLP from
its data files (identical to the raw files of idol-instances), rostering with
its generator, `Rostering(k, scale_time, scale_demand, seed)`. Setup checks on
the HPC that this generator, under the HPC's Julia, still gives the raw files
of idol-instances. Regenerating the manifest (`scripts/subramanyam_manifest.py`)
changes the cohort.

## Methods

Every method is column-and-constraint generation (CCG); they differ by the
separation problem.

| Method | Code | Separation | Problems | Compared with |
|---|---|---|---|---|
| `author-kkt` | author | `LinearizedKKT` | cflp | `idol-kkt` |
| `author-dual` | author | `LinearizedDual` | cflp | `idol-dual` |
| `author-lagrangian` | author | `LagrangianDual` | cflp, srp | `idol-ald` |
| `idol-kkt` | idol_cl | `KKT-BigM` | cflp | `author-kkt` |
| `idol-dual` | idol_cl | `D-MILP` | cflp | `author-dual` |
| `idol-ald` | idol_cl | `ALD/D-D` (cflp), `ALD/D` (srp) | cflp, srp | `author-lagrangian` |

- KKT-BigM and D-MILP use the author's big-M values,
  `dual_bounds_Subramanyam_2022.txt` of idol-instances, so that both codes
  solve the same reformulation (idol-instances also has tighter valid bounds,
  `dual_bounds.txt`, not used here).
- ALD verifies the penalty in deferred mode, as the author's code checks its
  Lagrangian coefficient once the gap is closed; on CFLP it dualizes the
  continuous recourse directly, as the author's dual subproblem.
- On rostering, only LagrangianDual and idol ALD are compared. The author's
  LinearizedKKT and LinearizedDual reformulate the continuous part of the
  recourse in the inner master of a nested CCG; idol has no such method
  (KKT-BigM and D-MILP need a continuous recourse), so they are not run.
  Their rostering runs of the first reference campaign are left out of the
  analysis.

The exact commands are built by `analysis/subramanyam.py` (`idol_command`,
`author_command`) and shown on the website. The author's code is changed only
by `author_code/cplex.patch`, which declares CPLEX as a dependency of the
package (its `set_solver_CPLEX` loads it). It is run by `author_code/solve.jl`
in the Julia environment `author_code/Project.toml`: `run_ccg` after a
warm-up solve of the same subproblem on the smallest instance, so that
compilation is not measured.

## Protocol

3600 s per run (each code's own measure, run killed 900 s later), one
thread, relative gap 1e-4 and feasibility tolerance 1e-5 for both codes (the
author's defaults `opt_tol` and `feas_tol`). idol gives its sub-solvers a
tenth of these tolerances; the author's code solves its subproblems with
CPLEX MIP gap 0. 10 GB per SLURM task. Solved means proven optimal or
infeasible; the author's code is optimal when (ub − lb)/ub ≤ 1e-4. Two
optimal values agree within 2e-4·max(|a|, |b|, 1). A lower bound above
another method's solution value by more than 1e-3 + 1e-6·max(|a|, |b|) is a
contradiction. Only master problem solves have the same definition in both
codes.

## Workflow

    ./setup.sh --preset subramanyam <idol tag, branch or SHA> [--rebuild-refs]   # local
    <remote_root>/robust/subramanyam/src/submit.sh --preset subramanyam [--include-refs]   # HPC
    ./analyze.sh --preset subramanyam [--no-download]                            # local

- `setup.sh` stages a snapshot of this repository and the two collections in
  `<remote_root>/robust/subramanyam/`, and prepares the author's code once
  (clone, patch, driver environment in its own depot
  `robust/subramanyam/julia_depot`).
- It then checks the rostering generator and builds idol_cl at the SHA. It
  solves the two smoke cases with every method for at most 60 s and writes
  `ready/idol_<sha12>.json`.
- `submit.sh` submits one SLURM array per method over the cases it is run on.
  `idol/idol_<sha12>_<binary>/` (520 tasks) is replaced at each resubmission.
  `refs/refs_<timestamp>/` (the author's code, 720 tasks) is run once and
  reused.
- `analyze.sh` keeps compact results in `results/robust/subramanyam/`.

Local smoke run, without SSH or SLURM:

    CPLEX_STUDIO_BINARIES=<cplex/bin/platform> benchmarks/robust/subramanyam/prepare_local.sh
    IDOL_CL=<idol_cl> ./submit.sh --preset subramanyam --local
