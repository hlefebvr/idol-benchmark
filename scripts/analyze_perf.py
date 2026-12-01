#!/usr/bin/env python3
"""
analyze_perf.py — compute performance analysis data for the benchmark.

Reads normalized stats.csv files from results/, computes:
  - ECDF curves for wall time, nodes, B&P iterations, peak memory
  - Gap distribution for all instances
  - Summary tables (counts, penalized mean, shifted geometric mean)
  - Paired time scatter data for all method pairs
  - Release evolution series (solved % per idol revision)

Writes results/milp/striplib/analysis_latest.json.

Denominator invariant: N = all planned instances from plan.csv.  Solved events
only appear in ECDF curves.  Timeout/error rows are penalized at TIME_LIMIT_S
in means but are NEVER counted as solved events at the time cap.

Usage:
    python3 scripts/analyze_perf.py [--results <dir>] [--plan <csv>] [--dry-run]
"""

import argparse
import csv
import datetime
import json
import math
import sys
from collections import defaultdict
from itertools import combinations
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent.parent))

from analysis.schema import (
    ResultRow, Status, Termination, SOLVED_STATUSES,
    TIME_LIMIT_S, read_results_csv,
)
from analysis.campaign import load_index

BENCHMARK      = "milp/striplib"
GEOMEAN_SHIFT  = 1.0          # seconds; standard benchmark shift

# Methods that perform column generation and have comparable bp_iterations.
CG_METHODS = {"gcg", "coluna", "idol-bap-bare", "idol-bap-recommended"}

# cplex lp_iterations are LP simplex iterations (whole MIP solve), not CG
# master iterations — semantically incomparable to bp_iterations of CG methods.
BP_ITER_EXCLUDED = {"cplex": "Direct MIP solver: lp_iterations are LP simplex "
                               "iterations for the full solve, not B&P master "
                               "iterations (different semantics from CG methods)."}


# ── Loading ───────────────────────────────────────────────────────────────────

def load_campaign(results_base: Path, subdir: str, campaign_id: str,
                  ) -> list[ResultRow]:
    p = results_base / subdir / campaign_id / "stats.csv"
    if not p.exists():
        return []
    return read_results_csv(p)


def load_plan(plan_csv: Path) -> tuple[int, int]:
    """Return (n_instances, n_methods) from plan.csv."""
    with open(plan_csv, newline="") as f:
        rows = list(csv.DictReader(f))
    n_instances = len({r["instance_id"] for r in rows})
    n_methods   = len({r["method_id"]   for r in rows})
    return n_instances, n_methods


# ── ECDF ──────────────────────────────────────────────────────────────────────

def compute_ecdf(values: list[float], denominator: int) -> dict:
    """
    Exact step ECDF over solved events with available metric.

    values     : metric values for solved rows where metric != None (pre-filtered)
    denominator: N (total planned instances, fixed)

    Returns x/y arrays for the step function.
    y[i] = (i+1)/denominator, so y[-1] = len(values)/denominator.
    At the time-budget endpoint x=TIME_LIMIT_S, y = len(values)/denominator
    (i.e. correctly solved fraction — only solved events, never fabricated).
    """
    if not values:
        return {"x": [], "y": [], "n_events": 0}
    xs = sorted(values)
    ys = [(i + 1) / denominator for i in range(len(xs))]
    return {"x": xs, "y": ys, "n_events": len(xs)}


def ecdf_for_metric(
    rows_by_method: dict[str, list[ResultRow]],
    metric: str,
    denominator: int,
    excluded_methods: Optional[set[str]] = None,
) -> dict:
    """Build per-method ECDF curves for a given metric attribute."""
    excluded = excluded_methods or set()
    curves: dict[str, dict] = {}
    for method, rows in sorted(rows_by_method.items()):
        if method in excluded:
            continue
        # Only solved events where the metric is available.
        values = [
            getattr(r, metric)
            for r in rows
            if r.status in SOLVED_STATUSES
            and getattr(r, metric) is not None
        ]
        n_solved = sum(1 for r in rows if r.status in SOLVED_STATUSES)
        curves[method] = {
            **compute_ecdf(values, denominator),
            "n_solved":           n_solved,
            "n_metric_available": len(values),
        }
    return curves


# ── Summary table ─────────────────────────────────────────────────────────────

def _penalized_time(row: ResultRow, cap: float = TIME_LIMIT_S) -> Optional[float]:
    """
    Return the time to use for means:
      - solved with known wall_time_s → wall_time_s
      - solved but no wall_time_s → None (skip)
      - unsolved (timeout/error/unknown) → cap
      - missing → None (skip, excluded from means)
    """
    if row.status == Status.MISSING:
        return None
    if row.status in SOLVED_STATUSES:
        return row.wall_time_s   # None means unknown (skip)
    return cap


def _shifted_geomean(times: list[float], shift: float = GEOMEAN_SHIFT) -> Optional[float]:
    if not times:
        return None
    return math.exp(sum(math.log(t + shift) for t in times) / len(times)) - shift


def summary_for_method(rows: list[ResultRow],
                        denominator: int,
                        cap: float = TIME_LIMIT_S) -> dict:
    n_planned    = denominator
    n_found      = sum(1 for r in rows if r.status != Status.MISSING)
    n_missing    = n_planned - n_found

    n_optimal    = sum(1 for r in rows if r.status == Status.OPTIMAL)
    n_infeasible = sum(1 for r in rows if r.status == Status.INFEASIBLE)
    n_feasible   = sum(1 for r in rows if r.status == Status.FEASIBLE)
    n_unknown    = sum(1 for r in rows if r.status == Status.UNKNOWN)
    n_error      = sum(1 for r in rows if r.status == Status.ERROR)
    n_oom        = sum(1 for r in rows if r.termination == Termination.OOM_KILL)
    n_timeout    = sum(1 for r in rows
                       if r.termination == Termination.TIME_LIMIT)
    n_memlimit   = sum(1 for r in rows
                       if r.termination == Termination.MEMORY_LIMIT)
    n_solved     = n_optimal + n_infeasible

    # Penalized mean: solved → actual time, unsolved → cap, missing → excluded.
    pen_times = [pt for r in rows if (pt := _penalized_time(r, cap)) is not None]
    pen_mean  = (sum(pen_times) / len(pen_times)) if pen_times else None

    # Shifted geometric mean over same penalized set.
    sgm = _shifted_geomean(pen_times)

    return {
        "n_planned":           n_planned,
        "n_found":             n_found,
        "n_missing":           n_missing,
        "n_optimal":           n_optimal,
        "n_infeasible":        n_infeasible,
        "n_feasible":          n_feasible,
        "n_unknown":           n_unknown,
        "n_timeout":           n_timeout,
        "n_memory_limit":      n_memlimit,
        "n_oom":               n_oom,
        "n_error":             n_error,
        "n_solved":            n_solved,
        "pct_solved":          round(100.0 * n_solved / max(n_planned, 1), 2),
        "penalized_mean_s":    round(pen_mean, 3) if pen_mean is not None else None,
        "shifted_geomean_s":   round(sgm, 3)      if sgm is not None else None,
        "geomean_shift_s":     GEOMEAN_SHIFT,
        "n_in_mean":           len(pen_times),
        "mean_note":           (
            f"timeout/error/unknown → {cap:.0f}s; "
            "missing excluded; solved with unknown wall_time_s excluded"
        ),
    }


# ── Gap distribution ──────────────────────────────────────────────────────────

def gap_distribution(rows_by_method: dict[str, list[ResultRow]]) -> dict:
    """
    Collect valid relative gaps for all instances per method.

    Optimal instances have gap ≈ 0 (within declared tolerance); they are counted
    separately rather than listed, to avoid cluttering the distribution.
    For unsolved rows with both valid bounds: include the relative_gap.
    Infeasible and missing/error are counted separately.
    """
    data: dict[str, dict] = {}
    for method, rows in sorted(rows_by_method.items()):
        valid_gaps: list[float] = []
        n_optimal    = 0
        n_infeasible = 0
        n_no_gap     = 0

        for r in rows:
            if r.status == Status.MISSING:
                n_no_gap += 1
            elif r.status == Status.INFEASIBLE:
                n_infeasible += 1
            elif r.status == Status.OPTIMAL:
                n_optimal += 1
                # Include the achieved gap (should be ≤ REL_GAP, but record it).
                if r.relative_gap is not None:
                    valid_gaps.append(min(r.relative_gap, 1.0))
            else:
                # feasible / unknown / error: include gap if both bounds valid.
                if r.relative_gap is not None:
                    valid_gaps.append(min(r.relative_gap, 1.0))
                else:
                    n_no_gap += 1

        data[method] = {
            "valid_gaps":        sorted(valid_gaps),
            "n_optimal":         n_optimal,
            "n_infeasible":      n_infeasible,
            "n_with_valid_gap":  len(valid_gaps),
            "n_no_valid_gap":    n_no_gap,
        }
    return data


# ── Paired scatter ────────────────────────────────────────────────────────────

def paired_scatter_time(
    rows_by_method: dict[str, list[ResultRow]],
    method_a: str,
    method_b: str,
    cap: float = TIME_LIMIT_S,
) -> dict:
    """
    Paired time comparison for every instance present in both methods.

    Points where a method is missing are excluded from the scatter (counted
    separately).  Timeout/error/unknown → plotted at cap.
    """
    rows_a = {r.instance_id: r for r in rows_by_method.get(method_a, [])
              if r.status != Status.MISSING}
    rows_b = {r.instance_id: r for r in rows_by_method.get(method_b, [])
              if r.status != Status.MISSING}

    all_ids = sorted(set(rows_a) | set(rows_b))
    points: list[dict] = []
    n_a_only = 0
    n_b_only = 0
    n_both_missing = 0

    for iid in all_ids:
        ra = rows_a.get(iid)
        rb = rows_b.get(iid)
        if ra is None:
            n_a_only += 1
            continue
        if rb is None:
            n_b_only += 1
            continue

        x_solved = ra.status in SOLVED_STATUSES
        y_solved = rb.status in SOLVED_STATUSES
        x_time   = ra.wall_time_s if x_solved and ra.wall_time_s is not None else cap
        y_time   = rb.wall_time_s if y_solved and rb.wall_time_s is not None else cap

        points.append({
            "instance_id": iid,
            "x":           x_time,
            "y":           y_time,
            "x_solved":    x_solved,
            "y_solved":    y_solved,
            "x_capped":    not x_solved,
            "y_capped":    not y_solved,
            "x_status":    ra.status,
            "y_status":    rb.status,
        })

    return {
        "method_a":        method_a,
        "method_b":        method_b,
        "unit":            "seconds",
        "cap":             cap,
        "points":          points,
        "n_both_found":    len(points),
        "n_a_only":        n_a_only,
        "n_b_only":        n_b_only,
        "n_both_missing":  n_both_missing,
        "n_both_solved":   sum(1 for p in points if p["x_solved"] and p["y_solved"]),
    }


# ── Release evolution ─────────────────────────────────────────────────────────

def release_evolution(
    results_base: Path,
    index,
    denominator: int,
) -> list[dict]:
    """
    Solved fraction per idol method per complete campaign, ordered by import time.
    Only idol B&P methods (bare / recommended) are tracked — reference methods
    are run once and not associated with idol revisions.
    """
    IDOL_METHODS = {"idol-bap-bare", "idol-bap-recommended"}
    series: list[dict] = []

    complete_campaigns = sorted(
        [c for c in index.campaigns if c.get("complete")],
        key=lambda c: (c.get("run_date") or "", c.get("import_timestamp") or ""),
    )

    for cm in complete_campaigns:
        cid = cm["id"]
        rows = load_campaign(results_base, "idol", cid)
        if not rows:
            continue

        by_method: dict[str, dict] = {}
        for mid in IDOL_METHODS:
            method_rows = [r for r in rows if r.method_id == mid]
            n_solved = sum(1 for r in method_rows if r.status in SOLVED_STATUSES)
            by_method[mid] = {
                "n_solved":  n_solved,
                "pct_solved": round(100.0 * n_solved / max(denominator, 1), 2),
            }

        series.append({
            "campaign_id":        cid,
            "idol_sha":           cm.get("idol_revision", ""),
            "idol_tag":           cm.get("idol_tag"),
            "import_timestamp":   cm.get("import_timestamp", ""),
            "methods":            by_method,
        })
    return series


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--results",  default="results")
    p.add_argument("--plan",     default="benchmarks/milp/striplib/plan.csv")
    p.add_argument("--dry-run",  action="store_true")
    args = p.parse_args()

    results_base = Path(args.results) / BENCHMARK
    index_path   = results_base / "index.json"

    if not index_path.exists():
        print("No index.json — run collect.py first.", file=sys.stderr)
        sys.exit(0)

    index = load_index(index_path)

    # Campaign selection:
    # - If a newer incomplete campaign exists (ongoing_id != latest_id), show it
    #   as the primary view (ongoing banner) and demote the last complete campaign
    #   to comparison so both appear side by side in the version ECDF.
    # - If only a complete campaign exists, use it normally.
    # - If no complete campaign exists yet, preview the ongoing one alone.
    ongoing = False
    _ongoing_id = getattr(index, "ongoing_id", None)
    # Only treat ongoing_id as "running" when it differs from latest_id AND is
    # actually incomplete — a complete campaign must never trigger the ongoing banner.
    _ongoing_meta = next((c for c in index.campaigns
                          if c["id"] == _ongoing_id), {})
    _ongoing_is_incomplete = not _ongoing_meta.get("complete", True)
    if _ongoing_id and _ongoing_id != index.latest_id and _ongoing_is_incomplete:
        # Newer campaign is running: show it as primary, compare against last complete.
        latest_id = _ongoing_id
        ongoing = True
        print(f"Ongoing campaign detected: {latest_id} (previous complete: {index.latest_id})")
    elif index.latest_id:
        latest_id = index.latest_id
    elif _ongoing_id:
        latest_id = _ongoing_id
        ongoing = True
        print("No complete campaign yet — producing preview from ongoing campaign.")
    else:
        print("No complete campaign in index yet — nothing to analyse.")
        return

    denominator, n_methods_plan = load_plan(Path(args.plan))
    refs_id     = index.refs_latest_id

    # Load latest idol rows.
    idol_rows = load_campaign(results_base, "idol", latest_id)
    if not idol_rows:
        print(f"stats.csv not found for {latest_id}", file=sys.stderr)
        sys.exit(1)

    # Load comparison idol campaigns (baseline, previous, releases) if they differ
    # from latest.  Rows are tagged with a @short_sha suffix on method_id so they
    # appear as distinct curves without special-casing in the ECDF/summary code.
    latest_meta = next((c for c in index.campaigns if c["id"] == latest_id), {})
    latest_sha  = (latest_meta.get("idol_revision") or "")[:8]

    def _short_label(campaign_id: str) -> str:
        """Human-readable label for a comparison campaign curve.

        Uses release tag when available.  When multiple campaigns share the
        same idol SHA (e.g. CGL-on vs CGL-off), appends the campaign ID suffix
        (the binary hash portion) so curves are distinguishable.
        """
        m = next((c for c in index.campaigns if c["id"] == campaign_id), {})
        tag = m.get("idol_tag")
        if tag:
            return tag
        sha = (m.get("idol_revision") or "")[:8]
        # If another campaign shares the same SHA, disambiguate via campaign ID.
        same_sha = [c for c in index.campaigns
                    if (c.get("idol_revision") or "")[:8] == sha and c["id"] != campaign_id]
        if same_sha and "_" in campaign_id:
            # Use the binary-hash suffix added by submit.sh (last segment after _SHA_)
            parts = campaign_id.split("_")
            suffix = parts[-1] if len(parts) > 2 else campaign_id[:8]
            return f"{sha}+{suffix}"
        return sha or campaign_id[:8]

    def _load_comparison(cid: str) -> list[ResultRow]:
        if not cid or cid == latest_id:
            return []
        rows = load_campaign(results_base, "idol", cid)
        label = _short_label(cid)
        for r in rows:
            r.method_id = f"{r.method_id}@{label}"
        return rows

    # Version ECDF shows exactly one comparison campaign: the immediately preceding
    # complete run (previous_id when available, else baseline_id). Baseline is a
    # permanent anchor used only in the release evolution chart — including it here
    # would add a third version when previous != baseline, giving 6 curves instead of 4.
    # Releases (tagged versions) are also excluded from the version ECDF; they appear
    # in the release evolution chart instead.
    comparison_ids: list[str] = []
    if ongoing and index.latest_id and index.latest_id != latest_id:
        # Ongoing campaign shown as primary: last complete is the one comparison.
        comparison_ids.append(index.latest_id)
    else:
        # Complete campaign shown as primary: compare against the previous run only.
        prev = index.previous_id
        if not prev:
            prev = index.baseline_id   # fall back to baseline if no previous yet
        if prev and prev != latest_id:
            comparison_ids.append(prev)

    comparison_rows: list[ResultRow] = []
    for cid in comparison_ids:
        rows = _load_comparison(cid)
        if rows:
            label = _short_label(cid)
            print(f"  + comparison campaign {cid} (@{label}): {len(rows)} rows")
            comparison_rows.extend(rows)

    # Load reference rows (may be absent).
    ref_rows: list[ResultRow] = []
    if refs_id:
        ref_rows = load_campaign(results_base, "refs", refs_id)

    # Main dataset: latest idol methods + reference methods (no version overlays).
    # This is what appears on the primary ECDF (5 methods max).
    main_rows = idol_rows + ref_rows
    rows_by_method: dict[str, list[ResultRow]] = defaultdict(list)
    for r in main_rows:
        rows_by_method[r.method_id].append(r)
    methods = sorted(rows_by_method)

    # Version-comparison dataset: idol methods (latest, baseline, previous, releases).
    # Only idol rows — references are excluded so the plot isolates idol-vs-idol.
    version_rows_by_method: dict[str, list[ResultRow]] = defaultdict(list)
    for r in idol_rows + comparison_rows:
        version_rows_by_method[r.method_id].append(r)
    has_version_comparison = bool(comparison_rows)

    print(f"Campaign: {latest_id}  "
          f"({sum(len(v) for v in rows_by_method.values())} rows, "
          f"{len(methods)} methods, N={denominator})")
    for mid, rs in sorted(rows_by_method.items()):
        n_s = sum(1 for r in rs if r.status in SOLVED_STATUSES)
        print(f"  {mid}: {n_s}/{denominator} solved")
    if has_version_comparison:
        print(f"  (version comparison: {len(version_rows_by_method)} idol curves "
              f"across {len(comparison_ids) + 1} campaigns)")

    # ── Summary table ─────────────────────────────────────────────────────────
    summary: dict[str, dict] = {
        mid: summary_for_method(rows, denominator)
        for mid, rows in rows_by_method.items()
    }

    # ── Common subset: instances where every method ran without crash ─────────
    # Included when: status not 'error' AND termination in {normal, time_limit}
    # for ALL methods that have a result for that instance.
    # Missing methods count as disqualifying (instance excluded).
    # Computed over the MAIN dataset (idol latest + refs) only — the version
    # overlay is a separate plot and shouldn't shrink the main common subset.
    all_methods_set = set(methods)
    rows_by_instance: dict[str, dict[str, ResultRow]] = defaultdict(dict)
    for r in main_rows:
        rows_by_instance[r.instance_id][r.method_id] = r

    _clean = {Termination.NORMAL, Termination.TIME_LIMIT}
    common_instances: set[str] = set()
    for iid, by_method in rows_by_instance.items():
        if all_methods_set <= set(by_method.keys()):   # all methods have a result
            if all(r.status != Status.ERROR and r.termination in _clean
                   for r in by_method.values()):
                common_instances.add(iid)
    common_denom = len(common_instances)
    print(f"  Common subset (no crash, all methods): {common_denom}/{denominator} instances")

    def ecdf_common(metric: str, excluded_methods: Optional[set] = None) -> dict:
        excl = excluded_methods or set()
        curves: dict[str, dict] = {}
        for mid, rows in sorted(rows_by_method.items()):
            if mid in excl:
                continue
            values = [
                getattr(r, metric)
                for r in rows
                if r.instance_id in common_instances
                and r.status in SOLVED_STATUSES
                and getattr(r, metric) is not None
            ]
            n_solved = sum(1 for r in rows
                          if r.instance_id in common_instances
                          and r.status in SOLVED_STATUSES)
            curves[mid] = {
                **compute_ecdf(values, common_denom),
                "n_solved":           n_solved,
                "n_metric_available": len(values),
            }
        return curves

    # ── ECDF curves ───────────────────────────────────────────────────────────
    ecdf_time = {
        "unit":        "seconds",
        "xlabel":      "Wall time (s)",
        "denominator": denominator,
        "note":        "solved events only; denominator = all planned instances",
        "curves":      ecdf_for_metric(rows_by_method, "wall_time_s", denominator),
    }

    ecdf_nodes = {
        "unit":        "nodes",
        "xlabel":      "B&B nodes explored",
        "denominator": denominator,
        "note":        "solved events with available node count",
        "curves":      ecdf_for_metric(rows_by_method, "nodes", denominator),
    }

    # B&P iterations: CG methods only.
    ecdf_bp = {
        "unit":             "iterations",
        "xlabel":           "B&P master iterations",
        "denominator":      denominator,
        "note":             ("Column-generation methods only. "
                             "GCG=pricing rounds; idol/Coluna=master LP iterations."),
        "excluded_methods": sorted(BP_ITER_EXCLUDED),
        "excluded_reason":  BP_ITER_EXCLUDED,
        "curves":           ecdf_for_metric(
                                rows_by_method, "bp_iterations", denominator,
                                excluded_methods=set(BP_ITER_EXCLUDED)),
    }

    ecdf_memory = {
        "unit":        "bytes",
        "xlabel":      "Peak memory (bytes)",
        "denominator": denominator,
        "note":        "solved events with available peak_memory_bytes",
        "curves":      ecdf_for_metric(rows_by_method, "peak_memory_bytes", denominator),
    }

    # ── Common-subset ECDF curves ─────────────────────────────────────────────
    common_ecdf_time = {
        "unit": "seconds", "xlabel": "Wall time (s)",
        "denominator": common_denom,
        "note": (f"Common subset: {common_denom} instances where every method "
                 "ran without crash (status≠error, termination∈{{normal,time_limit}})"),
        "curves": ecdf_common("wall_time_s"),
    }
    common_ecdf_nodes = {
        "unit": "nodes", "xlabel": "B&B nodes explored",
        "denominator": common_denom,
        "note": f"Common subset, N={common_denom}",
        "curves": ecdf_common("nodes"),
    }
    common_ecdf_memory = {
        "unit": "bytes", "xlabel": "Peak memory (bytes)",
        "denominator": common_denom,
        "note": f"Common subset, N={common_denom}",
        "curves": ecdf_common("peak_memory_bytes"),
    }

    # ── Version-comparison ECDF: idol methods across campaigns ────────────────
    # Latest idol methods (solid curves) overlaid with comparison campaigns
    # (previous / baseline / releases, tagged with @sha suffix on method_id).
    # Isolates idol-vs-idol regression analysis from the reference comparison.
    # Version-comparison ECDFs are always computed from idol methods only.
    # With a single campaign: solid latest curves only.
    # With comparison campaigns: solid latest + dashed @sha overlays.
    version_ecdf_time = {
        "unit": "seconds", "xlabel": "Wall time (s)",
        "denominator": denominator,
        "note": ("idol version comparison; latest (solid) vs "
                 "baseline/previous/releases (tagged @sha). "
                 "Reference solvers excluded."),
        "curves": ecdf_for_metric(version_rows_by_method, "wall_time_s", denominator),
    }
    version_ecdf_nodes = {
        "unit": "nodes", "xlabel": "B&B nodes explored",
        "denominator": denominator,
        "note": "idol version comparison",
        "curves": ecdf_for_metric(version_rows_by_method, "nodes", denominator),
    }
    version_ecdf_bp = {
        "unit": "iterations", "xlabel": "B&P master iterations",
        "denominator": denominator,
        "note": "idol version comparison; idol/Coluna=master LP iterations",
        "curves": ecdf_for_metric(version_rows_by_method, "bp_iterations", denominator),
    }
    version_ecdf_memory = {
        "unit": "bytes", "xlabel": "Peak memory (bytes)",
        "denominator": denominator,
        "note": "idol version comparison",
        "curves": ecdf_for_metric(version_rows_by_method, "peak_memory_bytes", denominator),
    }

    # ── Gap distribution ──────────────────────────────────────────────────────
    gap_dist = {
        "denominator": denominator,
        "note":        ("valid relative gaps for all runs; "
                        "optimal counted separately; infeasible and missing separate"),
        "data":        gap_distribution(rows_by_method),
    }

    # ── Paired scatter (time) for all method pairs ────────────────────────────
    paired = [
        paired_scatter_time(rows_by_method, a, b)
        for a, b in combinations(methods, 2)
    ]

    # ── Release evolution ─────────────────────────────────────────────────────
    evolution = release_evolution(results_base, index, denominator)

    # ── Assemble output ───────────────────────────────────────────────────────
    # latest_meta already set above when loading comparison campaigns
    n_found   = latest_meta.get("n_complete", sum(len(v) for v in rows_by_method.values()))
    n_methods = n_methods_plan  # all methods from plan, not just those with results yet
    output = {
        "schema_version":    1,
        "generated_at":      datetime.datetime.utcnow().isoformat() + "Z",
        "campaign_id":       latest_id,
        "idol_sha":          latest_meta.get("idol_revision", ""),
        "idol_tag":          latest_meta.get("idol_tag"),
        "refs_campaign_id":  refs_id,
        "ongoing":           ongoing,
        "n_found":           n_found,
        "n_planned":         denominator * n_methods,
        "n_methods":         n_methods,
        "denominator":       denominator,
        "methods":           methods,
        "summary_table":     summary,
        "ecdf_time":         ecdf_time,
        "ecdf_nodes":        ecdf_nodes,
        "ecdf_bp_iterations": ecdf_bp,
        "ecdf_memory":       ecdf_memory,
        "common_subset_denominator": common_denom,
        "common_ecdf_time":  common_ecdf_time,
        "common_ecdf_nodes": common_ecdf_nodes,
        "common_ecdf_memory": common_ecdf_memory,
        "has_version_comparison": True,  # section always shown; dashed overlays appear when comparison_rows non-empty
        "version_ecdf_time":  version_ecdf_time,
        "version_ecdf_nodes": version_ecdf_nodes,
        "version_ecdf_bp_iterations": version_ecdf_bp,
        "version_ecdf_memory": version_ecdf_memory,
        "gap_distribution":  gap_dist,
        "paired_scatter_time": paired,
        "release_evolution": evolution,
    }

    # ── Print key numbers ─────────────────────────────────────────────────────
    print()
    print("── Summary ──────────────────────────────────────────────────────")
    for mid, s in sorted(summary.items()):
        gm = s.get("shifted_geomean_s")
        gm_str = f"sgm={gm:.1f}s" if gm is not None else "sgm=n/a"
        print(f"  {mid:<30s}  {s['n_solved']:>3}/{denominator}  "
              f"({s['pct_solved']:.1f}%)  {gm_str}")
    print()
    for ec_name, ec in [("time", ecdf_time), ("nodes", ecdf_nodes),
                         ("bp_iter", ecdf_bp), ("memory", ecdf_memory)]:
        covers = {m: c["n_metric_available"]
                  for m, c in ec["curves"].items()}
        print(f"  {ec_name} ECDF: "
              + "  ".join(f"{m}={n}" for m, n in sorted(covers.items())))

    # ── Write output ──────────────────────────────────────────────────────────
    out_path = results_base / "analysis_latest.json"
    if args.dry_run:
        print(f"\n[DRY RUN] Would write {out_path}")
    else:
        tmp = out_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(output, indent=2) + "\n")
        tmp.rename(out_path)
        print(f"\nWrote {out_path}")


if __name__ == "__main__":
    main()
