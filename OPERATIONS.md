# Operations guide — idol-benchmark

Practical reference for running and managing benchmark campaigns.
Everything in here is a maintainer action; the agent does not run HPC jobs,
push code, or publish results.

---

## Prerequisites checklist

Before the first campaign can run, verify the following once.

### Local machine

- [ ] Python 3.9+ installed
- [ ] Analysis dependencies: `python3 -m pip install -r requirements.txt`
- [ ] SSH alias `isdm` resolves to the cluster login node
  (`~/.ssh/config` with `Host isdm Hostname ... User ...`)
- [ ] `config/hpc.yaml` created from template and filled in:
  ```
  cp config/hpc.example.yaml config/hpc.yaml
  # edit: hpc.host, hpc.remote_root, hpc.results_root,
  #       slurm.partition/account/qos, cplex.install_dir
  ```

### HPC environment (verify once via SSH)

- [ ] CPLEX Studio installed at the path in `config/hpc.yaml`
  (`cplex.install_dir` — setup.sh auto-detects the `.so` path)
- [ ] GCC, CMake, Python 3.x available on login and compute nodes
  (add `modules.load` entries in `hpc.yaml` if `module load` is needed)
- [ ] Julia install target directory writable
  (setup.sh installs Julia if `julia.binary` is empty)
- [ ] `results_root` and `remote_root` directories exist or are writable
  (`ssh isdm 'mkdir -p <remote_root> <results_root>'`)
- [ ] The compute nodes can reach `remote_root` and `results_root`
  (NFS or similar; no network required during jobs themselves)

### Benchmark inputs

- [ ] `benchmarks/milp/striplib/manifest.csv` present and checksums verified
  (produced by task 02; freeze before first campaign)
- [ ] `benchmarks/milp/striplib/plan.csv` present
  (produced by task 03; all 199 × 2 = 398 idol rows + ref rows)
- [ ] Striplib LP and `.dec` files staged on HPC at the path setup.sh expects
  (task 02 documents the download/staging procedure)

---

## First campaign — step-by-step

### 1. Prepare (local → HPC, no job submission)

```bash
./setup.sh v1.0.0          # or a full 40-char SHA or any git ref
```

This resolves the exact SHA, stages inputs on HPC, checks all dependencies,
builds the idol adapters (and GCG, Coluna if needed) on the login node,
precompiles Julia, and writes `ready_state.json`.

**Expected exit**: `0` and a final line like:
```
Ready. Revision abcdef12 — run ./submit.sh on the HPC submission directory.
```

**If it exits nonzero**: read the error; a missing binary, failed compilation,
or unreachable CPLEX will be reported with the specific step.  Fix and re-run;
setup is idempotent.

### 2. Local smoke run (optional, recommended first time)

Still on your local machine:

```bash
./submit.sh --local
```

Runs five small instances from the plan in `local_results/<timestamp>/`,
using 60 s time limit and no SLURM. Output is isolated — it never writes
into `results/` or `staging/`.  Inspect the JSON files in that directory
to confirm each adapter produces a valid result row.

```bash
ls local_results/
cat local_results/<timestamp>/cplex/<instance>.json
```

### 3. Submit on HPC (from the HPC submission directory)

SSH to the cluster and change to the submission directory printed by setup.sh:

```bash
ssh isdm
cd <remote_root>
./submit.sh
```

This submits one SLURM job array per method.  It will refuse to run if any
jobs from a previous campaign for the same revision are still active — cancel
them manually first (`scancel <jobid>`) if you want a clean replacement.

Do not run `./submit.sh` again until the previous arrays finish; each
resubmission replaces the entire selected campaign from scratch (not resume).

**Confirm submission**:
```bash
squeue --me
```
You should see one array per method (5 arrays × 199 tasks each = 995 tasks).

### 4. Wait for jobs to finish

Monitor with `squeue --me`.  Typical wall time per task: ≤ 65 minutes
(3600 s solve + ~300 s buffer).  All five arrays running in parallel take
roughly the same wall time as the slowest task.

### 5. Collect, compare and build the site (local)

Once `squeue --me` shows no active jobs for this campaign:

```bash
./analyze.sh
```

This:
1. `rsync`s raw result JSONs from HPC into `staging/milp/striplib/`
2. Runs `scripts/collect.py` → produces `results/milp/striplib/idol/<campaign_id>/stats.csv`
   and updates `results/milp/striplib/index.json`
3. Runs `scripts/compare.py` → produces `contradiction_report.json`
4. Runs `scripts/analyze_perf.py` → produces `analysis_latest.json`
5. Runs `scripts/build_site.py` → produces `site/index.html` with interactive charts

**If the campaign is not yet complete** (some jobs still pending or missing),
collect.py will label it incomplete and not advance `latest_id` in the index.
Re-run `./analyze.sh` after all jobs finish.

### 6. Review locally

Open `site/index.html` in a browser:

```bash
open site/index.html          # macOS
xdg-open site/index.html      # Linux
```

Check:
- Summary table shows counts matching your expectation
- ECDF endpoints match the `n_solved/N` fraction in the summary
- No ECDF curve jumps at the time cap (would indicate a timeout counted as solved)
- Contradiction section is empty or lists only plausible issues
- Instance table loads and filters work

### 7. Commit and push

Commit the compact statistics and analysis outputs — **not** raw logs:

```bash
git add results/milp/striplib/
git commit -m "campaign: idol <tag/sha>, N=199, <n_solved>/<N*2> solved"
git push origin main
```

The GitHub Actions workflow (`pages.yml`) runs automatically and deploys
`site/index.html` to `https://hlefebvr.github.io/idol-benchmark/`.

---

## Reruns — replace a campaign

If you need to rerun the same revision (e.g., after fixing an adapter):

1. Confirm no active jobs: `squeue --me` (cancel with `scancel <jobid>` if needed)
2. SSH and re-run submit.sh; it creates a new generation ID and replaces all
   result files for that campaign:
   ```bash
   ssh isdm
   cd <remote_root>
   ./submit.sh
   ```
3. After jobs finish, re-run `./analyze.sh` locally.  The new campaign
   replaces the old one in `index.json`; baseline/previous/latest are
   recomputed from the new import timestamps.

**Note:** setup.sh does NOT need to be re-run for a resubmission of the same
revision.  Only run setup.sh again if the idol revision or adapter code changed.

---

## New idol revision — additional campaign

Each new revision is an independent campaign alongside the old ones:

```bash
./setup.sh v1.1.0           # or new SHA
# (wait for setup to complete)
ssh isdm
cd <remote_root>
./submit.sh                 # submits the new campaign, never touches v1.0.0 results
```

After collecting:
- `latest_id` advances to the new campaign
- `previous_id` becomes the prior `latest_id`
- `baseline_id` stays permanently at the first complete campaign
- The site shows the evolution chart updated with the new data point

---

## Reference campaigns (CPLEX, GCG, Coluna)

External reference methods are run **once** and reused across all idol revisions.
They are stored under `results/milp/striplib/refs/<timestamp>/` and never
overwritten during an idol resubmission.

**When to rerun references:**
- Solver version changed intentionally (e.g., CPLEX upgraded on HPC)
- Decomposition convention changed (requires verifying semantic equivalence)
- Never: just because idol changed

**To trigger a fresh reference run**, pass `--refs` to submit.sh (see `./submit.sh --help`).
This creates a new ref campaign with a new timestamp.  The old ref data is
retained; `refs_latest_id` advances to the new one.  Results from the old and
new ref campaigns are **not mixed** in the same comparison.

---

## Release tagging and retention

When an idol version is tagged as a release:

```bash
./setup.sh v1.2.0           # use the exact release tag, not a SHA
./submit.sh                 # on HPC
./analyze.sh                # collect after jobs finish
```

Because setup.sh resolved `v1.2.0` to its full SHA and stored `idol_tag: v1.2.0`
in the campaign metadata, `collect.py` will register it in `index.json` under
`releases: {v1.2.0: <campaign_id>}`.

Release campaigns are **permanent** — they are never pruned, never replaced
by rolling-window logic, and are always shown in the release-history section of
the website.

Commit the results and tag the benchmark repo to match:
```bash
git add results/milp/striplib/
git commit -m "release campaign: idol v1.2.0"
git tag benchmark-v1.2.0
git push origin main --tags
```

---

## Rebuild the site without downloading

At any time, rebuild from locally retained statistics with no HPC access:

```bash
./analyze.sh --no-download
open site/index.html
```

This is also how GitHub Actions builds the site on push to main.

---

## Campaign status at a glance

```bash
python3 -c "
import json
idx = json.load(open('results/milp/striplib/index.json'))
print('baseline :', idx.get('baseline_id'))
print('previous :', idx.get('previous_id'))
print('latest   :', idx.get('latest_id'))
print('refs     :', idx.get('refs_latest_id'))
print('releases :', list(idx.get('releases', {}).keys()))
print('campaigns:', len(idx.get('campaigns', [])))
"
```

---

## What to report as a reproducible idol defect

If `contradiction_report.json` lists a `feasibility` or `objective_mismatch`
inconsistency involving idol:

1. Note the **exact instance ID** (`instance_id` field)
2. Note the **idol revision** (`campaign_id` → `idol_sha`)
3. Find the raw result JSON in `staging/milp/striplib/idol/<campaign_id>/<instance_id>/<method>.json`
4. The file contains the full solver command line and exit code
5. File a bug at `hlefebvr/idol` with: instance LP/dec files, the exact command,
   the stdout/stderr from the JSON, and the conflicting result from another method
6. Do **not** patch idol or external solvers here; record as unsolved and report

---

## Unmet prerequisites at task-16 handoff

The pipeline infrastructure (tasks 01–15) is complete. The following items
require human action before the first real campaign can run:

| Item | Status | Action needed |
|------|--------|---------------|
| `config/hpc.yaml` | template only | fill in partition, account, QoS, paths |
| Striplib LP/dec files on HPC | task 02 | download and stage per manifest |
| `manifest.csv` and `plan.csv` | task 02–03 | lock instance cohort, generate plan |
| CPLEX adapter build | task 05 | verify cplex_runner.cpp compiles on HPC |
| GCG adapter + GCG build | task 06 | verify GCG builds with CPLEX LP solver |
| Coluna.jl adapter | task 07 | verify Julia env and precompile |
| idol B&P adapters (bare/recommended) | task 08 | agree bare config, verify codex branch API |
| idol codex branch available on HPC | — | setup.sh will clone/fetch it |

None of the above require changes to the pipeline scripts; they are build and
configuration steps that setup.sh orchestrates once the HPC details are known.
