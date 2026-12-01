#!/usr/bin/env python3
"""
compare.py — scientific comparison and inconsistency reporting.

Loads the latest complete idol B&P campaign from results/milp/striplib/index.json,
combines it with the latest reference campaign (cplex, gcg, coluna), then checks:

  1. Cross-method mathematical contradictions on the same instance:
       - Feasibility: one method proves infeasible while another has a valid
         feasible solution (they cannot both be right).
       - Disjoint bound intervals: lb from one method > ub from another,
         which is impossible if both bounds are valid for the same problem.
       - Incompatible optima: two methods both claim optimal but their valid
         bound intervals [lb, ub] do not overlap.

  2. Performance regressions vs baseline, previous, and each tagged release:
       - Instances previously solved (optimal/infeasible) that are now
         timeout/error/unknown → regressions.
       - Instances newly solved → improvements.
       - Solved count changes per method.

  3. Execution failure inventory for the latest campaign:
       counts of error, crash, parse_error, oom_kill, missing terminations.

Output:
  results/milp/striplib/contradiction_report.json  (machine-readable, committed)
  Human-readable summary to stdout.

Contradictions are reported but do NOT determine which solver is wrong; disputed
results are labelled for manual review.  Do not automatically modify idol.

Usage:
    python3 scripts/compare.py [--results <dir>] [--dry-run]
"""

import argparse
import datetime
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent.parent))

from analysis.schema import (
    ResultRow, Status, Termination, REL_GAP, SOLVED_STATUSES,
    read_results_csv,
)
from analysis.campaign import load_index

BENCHMARK = "milp/striplib"

# Tolerance for bound disjointness checks (relative, scale-aware).
BOUND_TOL_REL = 1e-6


# ── Data loading ──────────────────────────────────────────────────────────────

def load_stats(results_base: Path, subdir: str, campaign_id: str
               ) -> dict[tuple[str, str], ResultRow]:
    """Load stats.csv for a campaign; return {(instance_id, method_id): row}."""
    path = results_base / subdir / campaign_id / "stats.csv"
    if not path.exists():
        return {}
    rows = read_results_csv(path)
    return {(r.instance_id, r.method_id): r for r in rows}


def group_by_instance(rows: dict[tuple[str, str], ResultRow]
                      ) -> dict[str, list[ResultRow]]:
    """Re-group a flat {(instance, method): row} dict by instance."""
    by_inst: dict[str, list[ResultRow]] = defaultdict(list)
    for (iid, _), row in rows.items():
        by_inst[iid].append(row)
    return dict(by_inst)


# ── Cross-method contradiction detection ──────────────────────────────────────

def _disjoint_bounds(lb: float, ub: float) -> bool:
    """True if lb > ub by more than scale-relative tolerance."""
    slack = BOUND_TOL_REL * max(abs(lb), abs(ub), 1.0)
    return lb > ub + slack


REFERENCE_METHOD = "cplex"

def check_contradictions(by_instance: dict[str, list[ResultRow]]) -> list[dict]:
    """
    For each instance, compare each method against CPLEX only.

    CPLEX is the most stable and consistent solver; using it as the sole
    reference avoids noise from comparing two non-reference methods against
    each other (e.g. GCG vs Coluna).  Only instances solved within the time
    limit by both CPLEX and the method under comparison are considered.
    """
    contradictions: list[dict] = []

    for instance_id in sorted(by_instance):
        rows = by_instance[instance_id]

        # Only methods that solved the instance within the time limit qualify.
        solved = {
            r.method_id
            for r in rows
            if r.status in SOLVED_STATUSES and r.termination == Termination.NORMAL
        }

        # CPLEX must have solved this instance; otherwise no reference to compare against.
        if REFERENCE_METHOD not in solved:
            continue

        cplex_row = next((r for r in rows if r.method_id == REFERENCE_METHOD), None)
        if cplex_row is None:
            continue

        # Rows with a proven infeasibility claim (normal termination only).
        # CPLEX infeasible ↔ another method has a feasible solution, and vice versa.
        infeasible = [
            r for r in rows
            if r.status == Status.INFEASIBLE
            and r.termination == Termination.NORMAL
            and r.method_id in solved
        ]

        # Rows with a valid primal — solver-proven only, restricted to CPLEX vs others.
        with_primal = [
            r for r in rows
            if r.objective_value_valid and r.objective_value_min is not None
            and r.method_id in solved
        ]

        # Rows with a valid dual bound — solver-proven only.
        with_dual = [
            r for r in rows
            if r.best_bound_valid and r.best_bound_min is not None
            and r.method_id in solved
        ]

        # ── 1. Feasibility contradictions ─────────────────────────────────────
        # infeasible proven ↔ feasible solution exists; one side must be CPLEX.
        for ri in infeasible:
            for rp in with_primal:
                if ri.method_id == rp.method_id:
                    continue
                if REFERENCE_METHOD not in {ri.method_id, rp.method_id}:
                    continue
                contradictions.append({
                    "type":             "feasibility",
                    "instance_id":      instance_id,
                    "infeasible_method": ri.method_id,
                    "feasible_method":   rp.method_id,
                    "feasible_obj_min":  rp.objective_value_min,
                    "details": (
                        f"{ri.method_id} proves infeasible; "
                        f"{rp.method_id} has feasible solution "
                        f"with obj_min={rp.objective_value_min:.6g}"
                    ),
                })

        # ── 2. Disjoint bound intervals ───────────────────────────────────────
        # lb from method A > ub from method B; one side must be CPLEX.
        seen_bound_pairs: set[frozenset] = set()
        for rd in with_dual:
            for rp in with_primal:
                if rd.method_id == rp.method_id:
                    continue
                if REFERENCE_METHOD not in {rd.method_id, rp.method_id}:
                    continue
                pair = frozenset({rd.method_id, rp.method_id})
                if pair in seen_bound_pairs:
                    continue
                lb = rd.best_bound_min  # type: ignore[assignment]
                ub = rp.objective_value_min  # type: ignore[assignment]
                if _disjoint_bounds(lb, ub):
                    seen_bound_pairs.add(pair)
                    contradictions.append({
                        "type":        "bound_violation",
                        "instance_id": instance_id,
                        "dual_method":    rd.method_id,
                        "primal_method":  rp.method_id,
                        "dual_bound_min":   lb,
                        "primal_bound_min": ub,
                        "gap":          lb - ub,
                        "details": (
                            f"{rd.method_id} dual_min={lb:.6g} "
                            f"> {rp.method_id} primal_min={ub:.6g} "
                            f"(gap={lb - ub:.6g})"
                        ),
                    })

        # ── 3. Incompatible optima ────────────────────────────────────────────
        # Two optimal claims with disjoint [lb, ub] intervals; one must be CPLEX.
        optimal = [
            r for r in rows
            if r.status == Status.OPTIMAL
            and r.objective_value_valid and r.objective_value_min is not None
            and r.best_bound_valid     and r.best_bound_min is not None
            and r.method_id in solved
        ]
        for i, ra in enumerate(optimal):
            for rb in optimal[i + 1:]:
                if REFERENCE_METHOD not in {ra.method_id, rb.method_id}:
                    continue
                # Interval A: [lb_a, ub_a], Interval B: [lb_b, ub_b]
                lb_a, ub_a = ra.best_bound_min, ra.objective_value_min
                lb_b, ub_b = rb.best_bound_min, rb.objective_value_min
                # Disjoint if max of lbs > min of ubs
                max_lb = max(lb_a, lb_b)   # type: ignore[arg-type]
                min_ub = min(ub_a, ub_b)   # type: ignore[arg-type]
                if _disjoint_bounds(max_lb, min_ub):
                    contradictions.append({
                        "type":        "objective_mismatch",
                        "instance_id": instance_id,
                        "method_a":    ra.method_id,
                        "method_b":    rb.method_id,
                        "interval_a":  [lb_a, ub_a],
                        "interval_b":  [lb_b, ub_b],
                        "details": (
                            f"{ra.method_id} optimal in [{lb_a:.6g}, {ub_a:.6g}]; "
                            f"{rb.method_id} optimal in [{lb_b:.6g}, {ub_b:.6g}]; "
                            f"intervals disjoint"
                        ),
                    })

    # De-duplicate: keep only the first occurrence of each
    # (instance_id, type, method_a/infeasible_method/dual_method) triple.
    seen: set[tuple] = set()
    unique: list[dict] = []
    for c in contradictions:
        key = (c["instance_id"], c["type"],
               c.get("infeasible_method") or c.get("dual_method") or c.get("method_a"),
               c.get("feasible_method")   or c.get("primal_method") or c.get("method_b"))
        if key not in seen:
            seen.add(key)
            unique.append(c)
    return unique


# ── Regression / improvement detection ───────────────────────────────────────

def compare_campaigns(
    new_rows: dict[tuple[str, str], ResultRow],
    old_rows: dict[tuple[str, str], ResultRow],
    label: str,
) -> dict:
    """
    Compare new campaign vs old campaign.

    Returns a dict with regressions, improvements, and per-method solved counts.
    Only idol B&P method rows from new_rows are compared (references are stable).
    """
    regressions: list[dict] = []
    improvements: list[dict] = []

    all_keys = sorted(set(new_rows) | set(old_rows))
    for key in all_keys:
        instance_id, method_id = key
        new = new_rows.get(key)
        old = old_rows.get(key)
        if old is None or new is None:
            continue

        old_solved = old.status in SOLVED_STATUSES
        new_solved = new.status in SOLVED_STATUSES

        entry = {
            "instance_id":  instance_id,
            "method_id":    method_id,
            "old_status":   old.status,
            "new_status":   new.status,
            "old_time_s":   old.wall_time_s,
            "new_time_s":   new.wall_time_s,
        }

        if old_solved and not new_solved:
            regressions.append(entry)
        elif not old_solved and new_solved:
            improvements.append(entry)

    # Solved counts per method in both campaigns (using rows present in both).
    shared_keys = set(new_rows) & set(old_rows)
    methods = sorted({mid for (_, mid) in shared_keys})
    per_method: dict[str, dict] = {}
    for mid in methods:
        keys_m = [(iid, m) for (iid, m) in shared_keys if m == mid]
        old_s = sum(old_rows[k].status in SOLVED_STATUSES for k in keys_m)
        new_s = sum(new_rows[k].status in SOLVED_STATUSES for k in keys_m)
        per_method[mid] = {"old_solved": old_s, "new_solved": new_s,
                           "delta": new_s - old_s, "n_shared": len(keys_m)}

    return {
        "comparison":    label,
        "regressions":   regressions,
        "improvements":  improvements,
        "n_regressions": len(regressions),
        "n_improvements": len(improvements),
        "per_method":    per_method,
    }


# ── Execution failure inventory ───────────────────────────────────────────────

def failure_inventory(rows: dict[tuple[str, str], ResultRow]) -> dict:
    """Count termination reasons and error types in a campaign."""
    by_term: dict[str, int] = defaultdict(int)
    by_method_error: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    for (_, mid), r in rows.items():
        by_term[r.termination] += 1
        if r.termination in (Termination.CRASH, Termination.PARSE_ERROR,
                              Termination.OOM_KILL, Termination.MISSING):
            by_method_error[mid][r.termination] += 1

    return {
        "by_termination": dict(by_term),
        "errors_by_method": {m: dict(d) for m, d in by_method_error.items()},
    }


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--results",  default="results")
    p.add_argument("--dry-run",  action="store_true")
    args = p.parse_args()

    results_base = Path(args.results) / BENCHMARK
    index_path   = results_base / "index.json"

    if not index_path.exists():
        print("No index.json found — run collect.py first.", file=sys.stderr)
        sys.exit(0)

    index = load_index(index_path)

    if not index.latest_id:
        print("No complete campaign in index yet — nothing to compare.")
        return

    # ── Load latest campaign rows ─────────────────────────────────────────────
    latest_id  = index.latest_id
    latest_meta = next(
        (c for c in index.campaigns if c["id"] == latest_id), {}
    )
    latest_rows = load_stats(results_base, "idol", latest_id)
    if not latest_rows:
        print(f"stats.csv not found for latest campaign {latest_id}", file=sys.stderr)
        sys.exit(1)

    print(f"Latest campaign: {latest_id}  "
          f"({latest_meta.get('idol_tag') or latest_meta.get('idol_revision','')[:12]})")
    print(f"  {len(latest_rows)} rows loaded")

    # ── Load reference rows and merge for cross-method checks ─────────────────
    combined_rows = dict(latest_rows)
    refs_id = index.refs_latest_id
    refs_rows: dict[tuple[str, str], ResultRow] = {}
    if refs_id:
        refs_rows = load_stats(results_base, "refs", refs_id)
        combined_rows.update(refs_rows)
        print(f"Reference campaign: {refs_id}  ({len(refs_rows)} rows)")
    else:
        print("No reference campaign available — cross-method checks limited to idol B&P.")

    # ── Cross-method contradiction detection ──────────────────────────────────
    by_instance = group_by_instance(combined_rows)
    contradictions = check_contradictions(by_instance)

    contradiction_counts: dict[str, int] = defaultdict(int)
    for c in contradictions:
        contradiction_counts[c["type"]] += 1

    # ── Regression detection ──────────────────────────────────────────────────
    performance_changes: list[dict] = []
    comparisons_against: list[dict] = []

    def _add_comparison(role: str, cid: Optional[str], ctype: str = "idol") -> None:
        if not cid or cid == latest_id:
            return
        old_rows = load_stats(results_base, ctype, cid)
        if not old_rows:
            return
        old_meta = next((c for c in index.campaigns if c["id"] == cid), {})
        label = f"vs_{role}_{cid[:12]}"
        result = compare_campaigns(latest_rows, old_rows, label)
        performance_changes.append(result)
        comparisons_against.append({
            "role": role, "campaign_id": cid,
            "idol_sha": old_meta.get("idol_revision", ""),
            "idol_tag": old_meta.get("idol_tag"),
        })

    _add_comparison("baseline", index.baseline_id)
    _add_comparison("previous", index.previous_id)
    for tag, cid in sorted(index.releases.items()):
        if cid not in (index.baseline_id, index.previous_id, latest_id):
            _add_comparison(f"release:{tag}", cid)

    # ── Execution failure inventory ───────────────────────────────────────────
    failures = failure_inventory(latest_rows)

    # ── Build report ──────────────────────────────────────────────────────────
    total_planned = len(latest_rows)
    n_solved = sum(r.status in SOLVED_STATUSES for r in latest_rows.values())
    n_missing = sum(r.status == Status.MISSING for r in latest_rows.values())

    report = {
        "schema_version": 1,
        "generated_at":   datetime.datetime.utcnow().isoformat() + "Z",
        "latest_campaign_id": latest_id,
        "latest_idol_sha":    latest_meta.get("idol_revision", ""),
        "latest_idol_tag":    latest_meta.get("idol_tag"),
        "refs_campaign_id":   refs_id,
        "comparisons_against": comparisons_against,
        "contradictions":      contradictions,
        "performance_changes": performance_changes,
        "failures":            failures,
        "summary": {
            "total_planned":        total_planned,
            "solved":               n_solved,
            "missing":              n_missing,
            "n_contradictions":     len(contradictions),
            "contradiction_types":  dict(contradiction_counts),
            "n_comparison_campaigns": len(comparisons_against),
            "performance": {
                pc["comparison"]: {
                    "regressions":  pc["n_regressions"],
                    "improvements": pc["n_improvements"],
                }
                for pc in performance_changes
            },
        },
    }

    # ── Print human-readable summary ──────────────────────────────────────────
    print()
    print("── Summary ──────────────────────────────────────────────────────")
    print(f"  Planned rows:    {total_planned}")
    print(f"  Solved:          {n_solved}  ({100*n_solved/max(total_planned,1):.1f}%)")
    print(f"  Missing results: {n_missing}")
    print()

    if contradictions:
        print(f"  CONTRADICTIONS: {len(contradictions)}")
        for t, cnt in sorted(contradiction_counts.items()):
            print(f"    {t}: {cnt}")
        print()
        print("  First 10 contradictions:")
        for c in contradictions[:10]:
            print(f"    [{c['type']}] {c['instance_id']}: {c['details']}")
        if len(contradictions) > 10:
            print(f"    ... and {len(contradictions)-10} more (see report JSON)")
    else:
        print("  No contradictions found across available methods.")

    print()
    for pc in performance_changes:
        label = pc["comparison"]
        nr = pc["n_regressions"]
        ni = pc["n_improvements"]
        print(f"  {label}:  {nr} regressions, {ni} improvements")
        for mid, m in sorted(pc["per_method"].items()):
            d = m["delta"]
            if d != 0:
                sign = "+" if d > 0 else ""
                print(f"    {mid}: {m['old_solved']} → {m['new_solved']} "
                      f"({sign}{d})")
        if pc.get("regressions"):
            print(f"    Regressed instances (up to 5):")
            for r in pc["regressions"][:5]:
                print(f"      {r['method_id']}/{r['instance_id']}: "
                      f"{r['old_status']} → {r['new_status']}")

    if failures["by_termination"]:
        print()
        print("  Termination breakdown (latest campaign):")
        for term, cnt in sorted(failures["by_termination"].items(),
                                 key=lambda x: -x[1]):
            print(f"    {term}: {cnt}")

    print()

    # ── Write report ──────────────────────────────────────────────────────────
    out_path = results_base / "contradiction_report.json"
    if args.dry_run:
        print(f"[DRY RUN] Would write report to {out_path}")
    else:
        tmp = out_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(report, indent=2) + "\n")
        tmp.rename(out_path)
        print(f"Report written to {out_path}")


if __name__ == "__main__":
    main()
