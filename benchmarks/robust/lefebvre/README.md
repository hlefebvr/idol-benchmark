# Preset `lefebvre`: validation against Lefebvre et al. (2024)

idol_cl is compared with the codes behind H. Lefebvre, E. Malaguti and
M. Monaci, *Adjustable robust optimization with discrete uncertainty*,
INFORMS Journal on Computing 36(1):78–96 (2024),
<https://doi.org/10.1287/ijoc.2022.0086>: the experiments of Sections 5.1.2
(facility location with full disruptions) and 5.2 (multiple knapsack). The
experiment with several weight values per item is not included.

## Cases

`manifest.csv` is frozen: 1200 cases, with the checksums of every
idol-instances file read and of the raw file the reference codes read.

- `mkp`: collection `mkp_Lefebvre_et_al_2024`, the 180 instances of the paper
  (n ∈ {10, 15}), budgets 1 to 4, 720 cases. Model
  `uncertain_rhs_authors_code`: the authors' MKP code weighs a deviating item
  w + w̄ (capacity w y + w̄ z with z ≤ y), not w̄ as the text of the paper and
  the model `uncertain_rhs` do. Setup checks that the raw files are those of
  the MKP code's repository.
- `flp`: collection `flp_Lefebvre_et_al_2024`, 160 instances, budgets 2 to 4,
  480 cases. Model `uncertain_rhs` (the formulation of the paper). The raw
  files are those of the public data repository
  `AC_AdjustableRobustOptimizationWithDiscreteUncertainty` at `807c096`.

Regenerating the manifest (`scripts/lefebvre_manifest.py`) changes the
cohort.

## Methods

| Method | Code | Problems | Compared with |
|---|---|---|---|
| `idol-lcg` | idol_cl, BBBB with the LCG node oracle (`--iis` on flp) | mkp, flp | `author-bc` |
| `idol-ald` | idol_cl, CCG with `ALD/D` separation | flp | `author-ccg` |
| `author-bc` | the authors' branch-and-cut | mkp, flp | `idol-lcg` |
| `author-ccg` | CCG, `LagrangianDual` subproblem | flp | `idol-ald` |

- `author-bc` on mkp is `adjustbale_multiple_knapsack@3ab4ef5` (`mkp_solve`,
  on `state_opt_cpp@891f0ae` and `state_machine_cpp@53186f1`). It already
  uses CPLEX.
- `author-bc` on flp is
  `AC_AdjustableRobustOptimizationWithBinaryUncertainty@5c2582f`
  (`DisruptionFLP_solve`), built on idol `67113f72`. It branches on the IIS
  of its cuts (`Nodes::BendersIIS`), hence `--iis` for idol.
- `author-ccg` is the authors' fork of RobustOptLagrangianDual.jl,
  `compare_RobustOptLagrangianDual.jl@ab06f6e`, run by
  `author_code/solve.jl`. It calls `run_ccg` with `LagrangianDual`, as its
  `run_DisruptionFLP.jl`, after a warm-up solve.
- The paper runs CCG on flp only, so the mkp tab has no CCG.
- Both B&C codes solve every budget of an instance in one run, with their
  3600 s per budget fixed in their source. Their task is an instance (180 +
  160 tasks), not a case.

The reference codes are at the commits of the paper's results. They are
changed only to use CPLEX, by `author_code/`:

- `cplex_switch.py`: one-line edits, each of which must apply exactly once.
  They are edits rather than patches so that no content of the private
  repositories is published here.
  - The FLP code uses `Solvers::Cplex` instead of Gurobi.
  - The FLP code also sets one thread on `Benders`. The solver computing an
    IIS at each node (`Nodes::BendersIIS`) takes its thread count from
    `Benders`, whose default is every core of the machine
    (`std::thread::hardware_concurrency()`). In a SLURM task with one CPU,
    those threads share it and the search stalls: locally, 1000 threads on
    10 cores did not finish a 1 s solve in 600 s.
  - MOSEK is disabled in state_opt_cpp, with no tests or examples.
  - state_opt_cpp, on which the MKP code is built, runs every CPLEX solve
    with one thread instead of two. In the first reference campaign, run
    with two threads in one-CPU SLURM tasks, the MKP code took 40 to 70
    times its local time, against 1 to 3 times for idol.
  - The CCG code depends on CPLEX instead of Gurobi. It also declares
    `Statistics`, which it loads: Julia ≥ 1.9 requires the declaration, and
    the behaviour is unchanged.
- `idol_67113f72_cplex.patch`: a CPLEX backend for idol `67113f72`, which had
  Gurobi and GLPK only, and the accessor `BendersSP::pool()` that the FLP
  code reads.

`state_machine_cpp_macos.patch` and a `__throw_exception_again` definition
apply to local macOS builds only (libc++; no effect with libstdc++). Most
repositories are private: `fetch_sources.sh` clones them on the local machine
and setup stages the sources on the HPC, which never fetches them.
`build_refs.sh` builds both B&C codes, on the HPC and locally.

The exact commands are built by `analysis/lefebvre.py` (`idol_command`,
`author_command`) and shown on the website.

## Protocol

- **Time limit.** 3600 s per case, each code's own measure. The runner kills
  a run 900 s after its limits.
- **Resources.** One thread, 10 GB per SLURM task.
- **Tolerances.**
  - idol_cl: relative gap 1e-4 and feasibility tolerance 1e-5.
  - Authors' B&C codes: they stop at their default relative gap of 1e-4.
  - CCG: `opt_tol` 1e-4 and `feas_tol` 1e-5, its defaults. It is optimal
    when its gap, |ub − lb| / |ub + 0.001|, is at most 1e-4.
- **Solved** means proven optimal or infeasible.
- **Agreement.** Two optimal values agree within 2e-4·max(|a|, |b|, 1). A
  lower bound above another method's solution value by more than
  1e-3 + 1e-6·max(|a|, |b|) is a contradiction.
- **Bounds.** The FLP B&C reports no bound: its bound is the objective minus
  its absolute gap.
- **Comparable metrics.** Nodes (BBBB and the B&C codes) and master solves
  (the two CCG codes).

## Workflow

    ./setup.sh --preset lefebvre <idol tag, branch or SHA> [--rebuild-refs]   # local
    <remote_root>/robust/lefebvre/src/submit.sh --preset lefebvre [--include-refs]   # HPC
    ./analyze.sh --preset lefebvre [--no-download]                            # local

- `setup.sh` clones the reference codes on the local machine at their pinned
  commits. It stages them, a snapshot of this repository and the two
  collections with their raw files in `<remote_root>/robust/lefebvre/`.
- On the HPC, it builds the reference codes once (`refs/<sha12>/`, keyed by
  the commits, patches, driver and build script) and the Julia environment of
  the CCG code in its own depot `robust/lefebvre/julia_depot`. It then builds
  idol_cl at the SHA.
- It solves the smoke instances (`mkp/instance_mkp_N10_K2_H100_A25__0`,
  `flp/instance_F10_C20__MU200__0`) with every method and checks their
  agreement. idol_cl and CCG get 60 s per case; the B&C codes solve these
  instances in a few seconds. It then writes `ready/idol_<sha12>.json`.
- `submit.sh` submits one SLURM array per method.
  - `idol/idol_<sha12>_<binary>/` (1680 tasks) is replaced at each
    resubmission.
  - `refs/refs_<timestamp>/` (340 B&C tasks of up to 4 h 20 min, 480 CCG
    tasks) is run once and reused.
- `analyze.sh` keeps compact results in `results/robust/lefebvre/`.

Local smoke run, without SSH or SLURM. On macOS, the FLP code needs GCC
(`FLP_CXX`) and the MKP code Apple clang (CPLEX's Concert is built with
libc++).

    CPLEX_STUDIO_DIR=<CPLEX Studio> FLP_CXX=<g++> benchmarks/robust/lefebvre/prepare_local.sh
    IDOL_CL=<idol_cl> CPLEX_STUDIO_BINARIES=<cplex/bin/platform> ./submit.sh --preset lefebvre --local
