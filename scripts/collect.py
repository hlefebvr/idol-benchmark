#!/usr/bin/env python3
# ruff: noqa: UP007  (keep Optional for Python 3.9 compat)
"""
collect.py — normalize staged results and archive compact statistics.

Reads campaign result JSON files from staging/, reconciles each (instance, method)
pair against plan.csv, normalizes to the ResultRow schema, writes compact stats.csv
and coverage.json per campaign, and updates results/milp/striplib/index.json.

A campaign is "complete" when every planned row has a result file (errors and
crashes count — only genuinely missing files remain incomplete).  The
baseline/previous/latest pointers in index.json are advanced only on complete
campaigns.  Reimporting an unchanged campaign (same generation_id) is idempotent.

Staged layout (from analyze.sh rsync):
    staging/milp/striplib/
        idol/<campaign_id>/
            campaign_meta.json
            generation.txt
            <method>/<instance_id>.json
        refs/<ref_campaign_id>/
            campaign_meta.json
            generation.txt
            <method>/<instance_id>.json
        ready_state.json              (optional — provides resource/solver metadata)

Output layout (committed to git):
    results/milp/striplib/
        idol/<campaign_id>/
            stats.csv
            coverage.json
            campaign_meta.json
        refs/<ref_campaign_id>/
            stats.csv
            coverage.json
            campaign_meta.json
        index.json

Usage:
    python3 scripts/collect.py [options]

Options:
    --staging <dir>      Staging directory root (default: staging)
    --results <dir>      Results archive root (default: results)
    --plan <csv>         plan.csv (default: benchmarks/milp/striplib/plan.csv)
    --manifest <csv>     manifest.csv (default: benchmarks/milp/striplib/manifest.csv)
    --dry-run            Print what would be written without writing anything
    --campaign-id <id>   Only process this campaign ID (default: all)
"""

import argparse
import csv
import datetime
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Optional

# Allow running from repo root without install.
sys.path.insert(0, str(Path(__file__).parent.parent))

from analysis.schema import (
    ResultRow, RESULT_FIELDS, SCHEMA_VERSION,
    Status, Termination,
    TIME_LIMIT_S, MEM_LIMIT_BYTES, THREADS, SEED, REL_GAP,
    fill_derived, validate_row, write_results_csv,
)
from analysis.campaign import (
    CampaignMeta, CampaignIndex,
    load_index, save_index, update_index, update_refs,
    EMPTY_INDEX,
)

BENCHMARK = "milp/striplib"

# Instance LP files live at <repo>/benchmarks/milp/striplib/instances/<id>.lp
_INSTANCES_DIR = Path(__file__).parent.parent / "benchmarks" / "milp" / "striplib" / "instances"

# Cache to avoid re-reading the same LP file many times
_sense_cache: dict[str, int] = {}

def _lp_obj_sense(instance_id: str) -> int:
    """Read the objective sense (+1 min, -1 max) directly from the LP file.

    Uses the LP file as the single authoritative source; runners sometimes
    mis-report the sense (e.g. GCG when SCIP omits the 'Objective sense' line).
    Result is cached so each file is read at most once per collect run.
    """
    if instance_id in _sense_cache:
        return _sense_cache[instance_id]
    lp = _INSTANCES_DIR / f"{instance_id}.lp"
    sense = 1
    try:
        with lp.open() as f:
            for _ in range(40):
                line = f.readline()
                if not line:
                    break
                s = line.strip()
                if not s or s.startswith('\\') or s.startswith('*'):
                    continue
                low = s.lower()
                if low.startswith('max'):
                    sense = -1
                    break
                if low.startswith('min'):
                    sense = 1
                    break
    except OSError:
        pass
    _sense_cache[instance_id] = sense
    return sense


# ── Load helpers ──────────────────────────────────────────────────────────────

def load_plan(plan_csv: Path) -> dict[tuple[str, str], int]:
    """Return {(instance_id, method_id): row_number} for the fixed plan."""
    plan = {}
    for i, row in enumerate(csv.DictReader(plan_csv.open())):
        plan[(row["instance_id"], row["method_id"])] = i
    return plan


def load_manifest(manifest_csv: Path) -> dict[str, dict]:
    """Return {instance_id: row_dict} from manifest.csv."""
    return {r["instance_id"]: r for r in csv.DictReader(manifest_csv.open())}


def load_ready_state(staging_root: Path) -> dict:
    p = staging_root / "ready_state.json"
    if p.exists():
        return json.loads(p.read_text())
    return {}


# ── Result normalization ───────────────────────────────────────────────────────

_INF_SENTINEL = 1e20   # CPLEX uses ±1e30 / ±1e20 as "no bound" sentinels

def _normalize_status(raw: dict) -> str:
    """
    Remap known misclassifications:
    - idol B&P returns native_status=Unknown + native_reason=TimeLimit when it
      exhausts the time budget without finding a solution.  The C++ runner exits
      with code 1, which the SLURM wrapper maps to status=error.  Correct mapping
      is status=unknown (ran to limit, no primal, bound may be valid).
    """
    status = raw.get("status", Status.ERROR)
    if status == Status.ERROR:
        reason = raw.get("native_reason", "")
        if reason in ("TimeLimit", "time_limit"):
            return Status.UNKNOWN
    return status


def _normalize_termination(raw: dict) -> str:
    termination = raw.get("termination", Termination.CRASH)
    if raw.get("status") == Status.ERROR:
        reason = raw.get("native_reason", "")
        if reason in ("TimeLimit", "time_limit"):
            return Termination.TIME_LIMIT
    return termination


def _normalize_bound(val) -> Optional[float]:
    if val is None:
        return None
    if abs(val) >= _INF_SENTINEL:
        return None      # infinity sentinel — no real bound
    return val


def _bound_valid(val, claimed_valid: bool) -> bool:
    if val is None or abs(val) >= _INF_SENTINEL:
        return False
    return claimed_valid


def raw_to_row(
    raw: dict,
    instance_id: str,
    method_id: str,
    campaign_id: str,
    idol_sha: str,
    idol_tag: str,
    instance_meta: dict,
    resource: dict,
) -> ResultRow:
    """Convert a raw result JSON dict to a normalized ResultRow."""
    mem_mb = resource.get("mem_mb", MEM_LIMIT_BYTES // (1024 * 1024))
    row = ResultRow(
        schema_version=SCHEMA_VERSION,
        campaign_id=campaign_id,
        dataset_id=BENCHMARK,
        instance_id=instance_id,
        instance_sha256_lp=instance_meta.get("sha256_lp", ""),
        method_id=method_id,
        idol_revision=idol_sha or None,
        idol_tag=idol_tag or None,
        seed=resource.get("seed", SEED),
        threads=resource.get("threads", THREADS),
        time_limit_s=resource.get("time_limit_s", TIME_LIMIT_S),
        mem_limit_bytes=mem_mb * 1024 * 1024,
        rel_gap_target=resource.get("rel_gap", REL_GAP),
        native_status=raw.get("native_status", ""),
        native_exit_code=(raw.get("native_exit_code")
                          if raw.get("native_exit_code") is not None
                          else raw.get("exit_code")),
        status=_normalize_status(raw),
        termination=_normalize_termination(raw),
        # LP file is authoritative; override runner-reported sense to guard against
        # GCG/Coluna omitting the maximization flag in their output.
        objective_sense=_lp_obj_sense(instance_id),
        objective_value=raw.get("objective_value"),
        best_bound=_normalize_bound(raw.get("best_bound")),
        objective_value_valid=bool(raw.get("objective_value_valid", False)),
        best_bound_valid=_bound_valid(raw.get("best_bound"),
                                      bool(raw.get("best_bound_valid", False))),
        wall_time_s=raw.get("wall_time_s"),
        solver_time_s=raw.get("solver_time_s"),
        nodes=raw.get("nodes"),
        lp_iterations=raw.get("lp_iterations"),
        bp_iterations=raw.get("bp_iterations"),
        peak_memory_bytes=raw.get("peak_memory_bytes"),
        notes=str(raw.get("notes") or "")[:500],
    )
    return fill_derived(row)


def make_missing_row(
    instance_id: str,
    method_id: str,
    campaign_id: str,
    idol_sha: str,
    idol_tag: str,
    instance_meta: dict,
) -> ResultRow:
    return ResultRow(
        schema_version=SCHEMA_VERSION,
        campaign_id=campaign_id,
        dataset_id=BENCHMARK,
        instance_id=instance_id,
        instance_sha256_lp=instance_meta.get("sha256_lp", ""),
        method_id=method_id,
        idol_revision=idol_sha or None,
        idol_tag=idol_tag or None,
        status=Status.MISSING,
        termination=Termination.MISSING,
        notes="no result file",
    )


# ── Coverage ──────────────────────────────────────────────────────────────────

def build_coverage(rows: list[ResultRow], campaign_id: str,
                   generation_id: str, campaign_type: str) -> dict:
    """Compute reconciliation summary from normalized rows."""
    methods: dict[str, dict] = {}
    for r in rows:
        m = methods.setdefault(r.method_id, {
            "planned": 0, "found": 0, "missing": 0,
            "optimal": 0, "infeasible": 0, "feasible": 0,
            "unknown": 0, "error": 0,
        })
        m["planned"] += 1
        if r.status == Status.MISSING:
            m["missing"] += 1
        else:
            m["found"] += 1
            m[r.status] = m.get(r.status, 0) + 1

    total_planned = len(rows)
    total_missing = sum(r.status == Status.MISSING for r in rows)
    total_found   = total_planned - total_missing

    return {
        "campaign_id":    campaign_id,
        "campaign_type":  campaign_type,
        "generation_id":  generation_id,
        "total_planned":  total_planned,
        "results_found":  total_found,
        "missing":        total_missing,
        "complete":       total_missing == 0,
        "by_status": {
            s: sum(r.status == s for r in rows)
            for s in (Status.OPTIMAL, Status.INFEASIBLE, Status.FEASIBLE,
                      Status.UNKNOWN, Status.ERROR, Status.MISSING)
        },
        "by_method": methods,
    }


# ── Per-campaign collection ───────────────────────────────────────────────────

def collect_campaign(
    campaign_dir: Path,
    campaign_type: str,          # "idol" or "refs"
    plan: dict,                  # {(instance_id, method_id): row_index}
    manifest: dict,              # {instance_id: row_dict}
    results_base: Path,
    ready_state: dict,
    dry_run: bool,
) -> Optional[tuple[list[ResultRow], dict, dict]]:
    """
    Process one campaign directory.

    Returns (rows, coverage, meta_dict) or None if the directory is not a valid
    campaign (missing campaign_meta.json).
    """
    meta_path = campaign_dir / "campaign_meta.json"
    if not meta_path.exists():
        print(f"  SKIP {campaign_dir.name}: no campaign_meta.json", file=sys.stderr)
        return None

    meta = json.loads(meta_path.read_text())
    campaign_id   = meta.get("id") or meta.get("campaign_id", campaign_dir.name)
    generation_id = meta.get("generation_id", "")
    idol_sha      = meta.get("idol_sha", "") or ""
    idol_tag      = meta.get("idol_tag", "") or ""
    methods       = meta.get("methods", [])

    # Resource profile from ready_state.json if available.
    rp = ready_state.get("resource_profile", {})

    # Determine which plan rows belong to this campaign's methods.
    planned_rows: list[tuple[str, str]] = sorted(
        (iid, mid) for (iid, mid) in plan if mid in methods
    )

    rows: list[ResultRow] = []
    for instance_id, method_id in planned_rows:
        result_file = campaign_dir / method_id / f"{instance_id}.json"
        inst_meta = manifest.get(instance_id, {})

        if not result_file.exists():
            rows.append(make_missing_row(
                instance_id, method_id, campaign_id, idol_sha, idol_tag, inst_meta,
            ))
            continue

        try:
            raw = json.loads(result_file.read_text())
        except (json.JSONDecodeError, OSError) as e:
            raw = {
                "status": Status.ERROR,
                "termination": Termination.CRASH,
                "notes": f"failed to read result file: {e}",
            }

        row = raw_to_row(raw, instance_id, method_id, campaign_id,
                         idol_sha, idol_tag, inst_meta, rp)
        # Accumulate validation warnings.
        warnings = validate_row(row)
        if warnings:
            row.validation_warnings = "|".join(warnings)
        rows.append(row)

    # Sort deterministically for reproducible CSV output.
    rows.sort(key=lambda r: (r.instance_id, r.method_id))

    coverage = build_coverage(rows, campaign_id, generation_id, campaign_type)

    return rows, coverage, meta


def write_campaign(
    rows: list[ResultRow],
    coverage: dict,
    meta: dict,
    campaign_type: str,
    results_base: Path,
    dry_run: bool,
) -> Path:
    """Write stats.csv, coverage.json, campaign_meta.json to results/."""
    campaign_id = coverage["campaign_id"]
    out_dir = results_base / campaign_type / campaign_id

    stats_path    = out_dir / "stats.csv"
    coverage_path = out_dir / "coverage.json"
    meta_path     = out_dir / "campaign_meta.json"

    if dry_run:
        complete = "complete" if coverage["complete"] else "incomplete"
        print(f"  [DRY RUN] Would write {len(rows)} rows → {stats_path}  ({complete})")
        return out_dir

    out_dir.mkdir(parents=True, exist_ok=True)

    # Atomic stats.csv write
    tmp = stats_path.with_suffix(".csv.tmp")
    write_results_csv(rows, tmp)
    tmp.rename(stats_path)

    # coverage.json
    coverage_path.write_text(json.dumps(coverage, indent=2) + "\n")

    # campaign_meta.json (copy from staging, enriched with import timestamp)
    enriched_meta = dict(meta)
    enriched_meta["import_timestamp"] = datetime.datetime.utcnow().isoformat() + "Z"
    enriched_meta["complete"] = coverage["complete"]
    enriched_meta["n_planned"] = coverage["total_planned"]
    enriched_meta["n_found"]   = coverage["results_found"]
    enriched_meta["n_missing"] = coverage["missing"]
    meta_path.write_text(json.dumps(enriched_meta, indent=2) + "\n")

    return out_dir


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--staging",     default="staging")
    p.add_argument("--results",     default="results")
    p.add_argument("--plan",        default="benchmarks/milp/striplib/plan.csv")
    p.add_argument("--manifest",    default="benchmarks/milp/striplib/manifest.csv")
    p.add_argument("--dry-run",       action="store_true")
    p.add_argument("--campaign-id",   default="")
    p.add_argument("--force-complete", action="append", default=[],
                   metavar="CAMPAIGN_ID",
                   help="Mark this campaign complete even if some results are missing "
                        "(use when all SLURM jobs have finished but some were killed silently).")
    args = p.parse_args()

    staging_root  = Path(args.staging) / BENCHMARK
    results_root  = Path(args.results) / BENCHMARK
    index_path    = results_root / "index.json"

    plan_csv     = Path(args.plan)
    manifest_csv = Path(args.manifest)

    # Validate inputs.
    for f in (plan_csv, manifest_csv):
        if not f.exists():
            sys.exit(f"ERROR: {f} not found — run from repo root")

    plan     = load_plan(plan_csv)
    manifest = load_manifest(manifest_csv)
    rs       = load_ready_state(staging_root)

    # Load or create index.
    if index_path.exists():
        index = load_index(index_path)
    else:
        index = EMPTY_INDEX

    # Discover campaign directories.
    idol_base = staging_root / "idol"
    refs_base = staging_root / "refs"

    idol_dirs: list[Path] = []
    refs_dirs: list[Path] = []

    if idol_base.exists():
        idol_dirs = sorted(
            d for d in idol_base.iterdir()
            if d.is_dir() and (d / "campaign_meta.json").exists()
        )
    if refs_base.exists():
        refs_dirs = sorted(
            d for d in refs_base.iterdir()
            if d.is_dir() and (d / "campaign_meta.json").exists()
        )

    if args.campaign_id:
        idol_dirs = [d for d in idol_dirs if d.name == args.campaign_id]
        refs_dirs = [d for d in refs_dirs if d.name == args.campaign_id]

    if not idol_dirs and not refs_dirs:
        print("No campaign directories found in staging/milp/striplib/")
        if args.dry_run:
            return
        # Still save the index (might have been updated by a previous run).
        if not args.dry_run:
            save_index(index, index_path)
        return

    total_campaigns = len(idol_dirs) + len(refs_dirs)
    print(f"Found {total_campaigns} campaign(s): "
          f"{len(idol_dirs)} idol, {len(refs_dirs)} refs")

    # ── Process idol campaigns ────────────────────────────────────────────────
    for campaign_dir in idol_dirs:
        print(f"\nIdol campaign: {campaign_dir.name}")
        result = collect_campaign(
            campaign_dir, "idol", plan, manifest,
            results_root, rs, args.dry_run,
        )
        if result is None:
            continue

        rows, coverage, meta = result
        complete = coverage["complete"]
        n        = coverage["total_planned"]
        found    = coverage["results_found"]
        missing  = coverage["missing"]

        # --force-complete: treat this campaign as done even with missing results.
        # Used when all SLURM jobs have finished but some were killed silently.
        # Also: if the results directory has a campaign_meta.json with finalized=True
        # (written by a previous --force-complete), preserve that decision permanently.
        result_meta_path = results_root / "idol" / coverage["campaign_id"] / "campaign_meta.json"
        already_finalized = False
        if result_meta_path.exists():
            try:
                rm = json.loads(result_meta_path.read_text())
                # Only use the explicit finalized flag — never infer from complete,
                # which is True for genuinely-complete campaigns and would
                # incorrectly short-circuit re-evaluation of their coverage.
                already_finalized = bool(rm.get("finalized"))
            except Exception:
                pass
        if (coverage["campaign_id"] in args.force_complete or already_finalized) and not complete:
            complete = True
            reason = "previously finalized" if already_finalized else "FORCE-COMPLETE"
            print(f"  {found}/{n} results found  "
                  f"({reason}: {missing} missing jobs treated as silent failures)")
        else:
            print(f"  {found}/{n} results found  "
                  f"({'complete' if complete else f'INCOMPLETE: {missing} missing'})")
        for s in ("optimal", "infeasible", "feasible", "unknown", "error"):
            count = coverage["by_status"].get(s, 0)
            if count:
                print(f"    {s}: {count}")

        out_dir = write_campaign(rows, coverage, meta, "idol", results_root, args.dry_run)

        if not args.dry_run:
            # Build CampaignMeta for index.
            idol_sha = meta.get("idol_sha", "")
            idol_tag = meta.get("idol_tag", "") or None
            import_ts = datetime.datetime.utcnow().isoformat() + "Z"
            submitted_at = meta.get("submitted_at", "")

            cm = CampaignMeta(
                id=coverage["campaign_id"],
                idol_revision=idol_sha or None,
                idol_tag=idol_tag,
                requested_ref=meta.get("requested_ref", ""),
                benchmark_sha=meta.get("benchmark_sha", ""),
                manifest_digest=rs.get("manifest_digest", ""),
                import_timestamp=import_ts,
                run_date=submitted_at[:10] if submitted_at else "",
                submitted_at=submitted_at,
                complete=complete,
                n_planned=n,
                n_complete=found,
                n_solved=coverage["by_status"].get("optimal", 0)
                         + coverage["by_status"].get("infeasible", 0),
                solver_versions=rs.get("solver_versions", {}),
                machine_info={},
                slurm_info={},
            )
            index = update_index(index, cm)

            # Persist finalized flag so future runs never downgrade this campaign.
            # write_campaign above overwrites campaign_meta; re-stamp finalized=True
            # whenever this campaign was explicitly completed (force or prior finalize).
            if complete and (coverage["campaign_id"] in args.force_complete or already_finalized):
                try:
                    rp = results_root / "idol" / coverage["campaign_id"] / "campaign_meta.json"
                    if rp.exists():
                        rm = json.loads(rp.read_text())
                        rm["finalized"] = True
                        rm["complete"]  = True
                        rp.write_text(json.dumps(rm, indent=2))
                except Exception:
                    pass

            if complete:
                print(f"  Promoted to results/ (complete).")
                if idol_tag:
                    print(f"  Registered as release {idol_tag}.")
            else:
                print(f"  Archived as incomplete (not promoted to latest/previous).")

    # ── Process reference campaigns ───────────────────────────────────────────
    for campaign_dir in refs_dirs:
        print(f"\nRef campaign: {campaign_dir.name}")
        result = collect_campaign(
            campaign_dir, "refs", plan, manifest,
            results_root, rs, args.dry_run,
        )
        if result is None:
            continue

        rows, coverage, meta = result
        complete = coverage["complete"]
        n        = coverage["total_planned"]
        found    = coverage["results_found"]
        missing  = coverage["missing"]

        print(f"  {found}/{n} results found  "
              f"({'complete' if complete else f'INCOMPLETE: {missing} missing'})")
        for s in ("optimal", "infeasible", "feasible", "unknown", "error"):
            count = coverage["by_status"].get(s, 0)
            if count:
                print(f"    {s}: {count}")

        out_dir = write_campaign(rows, coverage, meta, "refs", results_root, args.dry_run)

        if not args.dry_run:
            ref_meta_dict = {
                "id":               coverage["campaign_id"],
                "import_timestamp": datetime.datetime.utcnow().isoformat() + "Z",
                "submitted_at":     meta.get("submitted_at", ""),
                "methods":          meta.get("methods", []),
                "complete":         complete,
                "n_planned":        n,
                "n_found":          found,
                "solver_versions":  rs.get("solver_versions", {}),
            }
            index = update_refs(index, ref_meta_dict)
            if complete:
                print(f"  Registered as latest reference campaign.")
            else:
                print(f"  Registered as ongoing reference campaign.")

    # ── Save index ────────────────────────────────────────────────────────────
    if not args.dry_run:
        save_index(index, index_path)
        print(f"\nIndex updated: {index_path}")
        if index.baseline_id:
            print(f"  baseline: {index.baseline_id}")
        if index.previous_id:
            print(f"  previous: {index.previous_id}")
        if index.latest_id:
            print(f"  latest:   {index.latest_id}")
        if index.refs_latest_id:
            print(f"  refs:     {index.refs_latest_id}")
    else:
        print("\n[DRY RUN] Index not updated.")


if __name__ == "__main__":
    main()
