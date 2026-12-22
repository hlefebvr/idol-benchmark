# idol-benchmark

Scientific monitoring repository for [hlefebvr/idol](https://github.com/hlefebvr/idol).
Compares complete optimization algorithms and detects correctness and performance
regressions as idol evolves.

**Status:** under construction — first campaign not yet run.

## Usage

```bash
# 1. Prepare a campaign for a given idol revision (run locally)
./setup.sh <idol-tag-or-commit>

# 2. Submit on HPC (run manually from the HPC submission directory)
./submit.sh

# 3. Collect results and build the website (run locally)
./analyze.sh                   # download from HPC + build site/
./analyze.sh --no-download     # rebuild from saved stats only (also used by CI)

# Local smoke run (after local prerequisites; no SSH/SLURM)
./submit.sh --local
```

Each script takes `--preset bap` (default: MILP / Striplib branch-and-price)
or one of the two-stage robust optimization presets, each a validation of
idol against the code of a paper (see `benchmarks/robust/README.md`):
`--preset flambard` (Flambard et al. 2026), `--preset subramanyam`
(Subramanyam 2022) or `--preset lefebvre` (Lefebvre et al. 2024).

Review `site/index.html` locally, then commit compact statistics and push to
`main` to trigger the GitHub Actions deployment.

## First benchmark

**Dataset:** [Striplib](https://striplib.or.rwth-aachen.de/start/) — ~200 MILP instances
with one decomposition each (manifest to be locked in task 02).

**Methods:** direct CPLEX · GCG · Coluna.jl · idol B&P bare · idol B&P recommended

**Budget:** 3600 s · 10 GB · 1 thread · seed 0 · relative gap 1 × 10⁻⁴

## Prerequisites

```bash
# Local analysis environment
python3 -m pip install -r requirements.txt

# HPC configuration (copy and edit — never commit hpc.yaml)
cp config/hpc.example.yaml config/hpc.yaml
```

Solver-specific build dependencies (CPLEX, GCG, Julia/Coluna, idol) are
compiled remotely by `setup.sh`. See `config/hpc.example.yaml` for fields.

## Repository layout

```
setup.sh               # local: resolve SHA, build on HPC, mark ready
submit.sh              # HPC: submit SLURM arrays from immutable plan
analyze.sh             # local: download stats, build static site
config/
  hpc.example.yaml     # sanitized HPC config template (hpc.yaml is gitignored)
benchmarks/
  milp/striplib/       # manifest, method registry, adapter sources
  robust/flambard/     # robust preset: validation against Flambard et al. (2026)
  robust/subramanyam/  # robust preset: validation against Subramanyam (2022)
  robust/lefebvre/     # robust preset: validation against Lefebvre et al. (2024)
  bilevel/             # reserved
scripts/               # shared Python modules and solver adapters
results/milp/striplib/ # compact versioned statistics (committed)
website/               # Jinja templates and static assets
site/                  # generated output (gitignored, built by CI)
.github/workflows/
  pages.yml            # deploy site/ to GitHub Pages on push to main
```

Raw logs, input datasets, solver binaries, local build artifacts and HPC
credentials are gitignored. See `.gitignore`.

## GitHub Pages

Enable: **Settings → Pages → Source: GitHub Actions**.
Expected URL: `https://hlefebvr.github.io/idol-benchmark/`

> Note: GitHub Pages for private repositories requires a qualifying plan.
> Published Pages content may be publicly accessible even if the repo is private.
> Do not change repository visibility without the maintainer's approval.
