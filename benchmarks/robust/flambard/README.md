# Preset `flambard`: validation against Flambard, Arslan and Detienne (2026)

idol_cl is compared with the code of P. Flambard, A. N. Arslan and
B. Detienne, *A semi-infinite constraint generation algorithm for two-stage
robust optimization problems*, INFORMS Journal on Computing (2026),
<https://github.com/INFORMSJoC/2025.1491> at commit `a2fba17`.

## Cases

`manifest.csv` is frozen: every uncertainty set with integer budgets
(Γ, Δ) of the idol-instances collections `fltp_Flambard_et_al_2026` (480
cases, facility location, complete recourse) and `ndp_Flambard_et_al_2026`
(170 cases, network design, feasibility only), with the checksums of every
idol-instances file read and of the authors' data file of the same case.
idol_cl solves the idol-instances files; the authors' code solves its own data
(`RCLP_a_b_c` ↔ `data/RCLP_a_b_c.txt`, `<net>_K<K>` ↔ `data/<net>.txt --K <K>`).
Regenerating it (`scripts/flambard_manifest.py`) changes the cohort.

## Methods

| Method | Code | Algorithm |
|---|---|---|
| `idol-ccg` | idol_cl | CCG, D-MILP separation |
| `idol-sicg` | idol_cl | SICG with pooled separation, cut selection and pool expansion, D-MILP |
| `flambard-ccg` | authors | CCG, `Q_Dual` (fltp) or `P_Dual` (ndp) |
| `flambard-sicg` | authors | SICG (pool expansion and cut selection), same subproblems |

The exact commands are built by `analysis/flambard.py` (`idol_command`,
`flambard_command`) and shown on the website. fltp passes idol the dual
bounds `dual_bounds.txt` of idol-instances (c_max, the bound of `Q_Dual`);
ndp uses idol's feasibility separation as `P_Dual`: `--violation-norm linf
--elastic-rows linking` minimizes the largest violation of the capacity rows
only (the rows with first-stage variables), so the arc duals sum to at most
one; `--bound-provider dual_bounds.txt` bounds the flow-conservation duals in
[0, 1], the big-M values of `P_Dual` (valid: shortest-path distances from the
source under the arc duals). Relaxing every row instead (the default) also normalizes the
potentials, a different and much slower separation problem. The ndp models
of idol-instances omit the implied flow row of each commodity's source,
which fixes its potential to zero as in `P_Dual`.

These bounds depend on the violation norm: with `linf`, the potentials are at
most the sum of the arc duals, one; with `l1`, each arc dual is at most one
and a potential at most the number of arcs of a path. Bounding the potentials
in [-1, 1] instead of [0, 1] is valid too, but makes the separation problems
about four times slower. `--zero-one-polytope` asserts that the integer-budget sets are
totally unimodular (CMR is not needed).

The authors' code is changed only by `author_code/cplex.patch`, which adds
CPLEX as a solver (1 thread, seed, gaps, time limit), and run with the Julia
environment `author_code/Project.toml`, which it does not ship.

## Protocol

3600 s per run (each code's own measure, run killed 900 s later), one thread,
relative MIP gap 0 and absolute MIP gap 1e-4 for both codes (the authors'
defaults, for this experiment only), CPLEX seed 0 for the authors' code
(idol_cl has no seed), 10 GB per SLURM task. The authors' code gets no time
beyond the budget to re-evaluate its incumbent (`--time_limit_post 0`).
Solved means proven optimal or infeasible. Two optimal values agree within
1e-3 + 1e-6·max(|a|, |b|). Only master problem solves have the same
definition in both codes; the other counts are recorded, not compared.

## Workflow

    ./setup.sh --preset flambard <idol tag, branch or SHA> [--rebuild-refs]   # local
    <remote_root>/robust/flambard/src/submit.sh --preset flambard [--include-refs]   # HPC
    ./analyze.sh --preset flambard [--no-download]                            # local

`setup.sh` stages a snapshot of this repository and the two collections in
`<remote_root>/robust/flambard/`, prepares the authors' code once (clone,
patch, Julia environment in its own depot `robust/flambard/julia_depot`), builds idol_cl at the SHA,
solves the three smoke cases with the four methods for at most 60 s, and
writes `ready/idol_<sha12>.json`. `submit.sh` submits one SLURM array of 650
tasks per method: `idol/idol_<sha12>_<binary>/` is replaced at each
resubmission, `refs/refs_<timestamp>/` (the authors' code) is run once and
reused. `analyze.sh` keeps compact results in `results/robust/flambard/`.

Local smoke run, without SSH or SLURM:

    CPLEX_STUDIO_BINARIES=<cplex/bin/platform> benchmarks/robust/flambard/prepare_local.sh
    IDOL_CL=<idol_cl> ./submit.sh --preset flambard --local
