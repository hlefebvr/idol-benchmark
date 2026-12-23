"""
Robust page of the website: preset "flambard", validation of idol_cl against
the code of Flambard, Arslan and Detienne (2026). Called by build_site.py.

Shown campaigns: the latest idol campaign (labeled while ongoing: its pending
cases are not solved) and the latest reference campaign of the
authors' code. Every curve uses the 650 frozen cases of the manifest, or
those of one problem, as denominator: unsolved, failed, missing and pending
cases never reach the curve.
"""

import csv
import json
import math
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from analysis import flambard  # noqa: E402
from robust_figures import div  # noqa: E402
import robust_figures  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
MANIFEST = REPO / "benchmarks/robust/flambard/manifest.csv"
COLORS = {"idol-ccg": "#2F42FF", "idol-sicg": "#D62728",
          "flambard-ccg": "#7DA0FA", "flambard-sicg": "#FF9896"}
DASH = {"idol-ccg": "solid", "idol-sicg": "solid", "flambard-ccg": "dash", "flambard-sicg": "dash"}
PROBLEMS = [("fltp", "Facility location (fltp)"),
            ("ndp", "Network design (ndp)")]
PROBLEM_NAMES = {"fltp": "Facility location with uncertain demands and disruptions",
                 "ndp": "Network design with arc disruptions and uncertain demands"}

NUMERIC = ["objective", "bound", "time_s", "wall_time_s", "master_solves", "scenarios_added",
           "exact_separations", "cuts", "recourse_solves", "master_time_s", "separation_time_s"]


def read_campaign(directory):
    meta = json.loads((directory / "campaign_meta.json").read_text())
    rows = []
    with open(directory / "results.csv", newline="") as f:
        for row in csv.DictReader(f):
            for key in NUMERIC:
                row[key] = flambard.finite_or_none(row.get(key)) if row.get(key) not in ("", None) else None
            row["numerical_warning"] = row.get("numerical_warning") == "True"
            rows.append(row)
    return meta, rows


def pick(campaigns, kind):
    """The latest campaign of a kind, complete or not (the page labels an ongoing one)."""
    of_kind = [c for c in campaigns if c[0]["type"] == kind]
    of_kind.sort(key=lambda c: c[0].get("submitted_at") or "")
    return (of_kind or [None])[-1]


def display():
    return {m: (flambard.METHODS[m]["label"], COLORS[m], DASH[m]) for m in flambard.METHODS}


def ecdf_figure(rows_by_method, n_cases, value, title, x_title, x_max=None):
    return robust_figures.ecdf_figure(rows_by_method, display(), n_cases, value, flambard.is_solved,
                                      title, x_title, x_max)


def gap_figure(rows_by_method, n_cases):
    return robust_figures.gap_figure(rows_by_method, display(), n_cases, flambard.is_solved,
                                     flambard.relative_gap)


def scatter_figure(rows, idol_method, author_method, cases):
    """Solve times of an idol method against its counterpart; unsolved at the time limit."""
    by_key = {(r["case_id"], r["method_id"]): r for r in rows}
    limit = flambard.TIME_LIMIT_S
    groups = {}
    for problem, symbol in (("fltp", "circle"), ("ndp", "diamond")):
        points = []
        for case in cases:
            if case["problem"] != problem:
                continue
            a = by_key.get((case["case_id"], author_method))
            b = by_key.get((case["case_id"], idol_method))
            if not a or not b or a["status"] in ("missing", "pending") or b["status"] in ("missing", "pending"):
                continue
            points.append((a["time_s"] if flambard.is_solved(a) and a["time_s"] else limit,
                           b["time_s"] if flambard.is_solved(b) and b["time_s"] else limit,
                           "%s<br>authors: %s<br>idol: %s" % (case["case_id"], a["status"], b["status"])))
        groups[problem] = (symbol, points)
    return robust_figures.scatter_figure(
        groups, "%s vs %s" % (flambard.METHODS[idol_method]["label"], flambard.METHODS[author_method]["label"]),
        "authors' code: time (s), unsolved at %d" % limit, "idol_cl: time (s), unsolved at %d" % limit, limit)


def shifted_geomean(times, shift=1.0):
    if not times:
        return None
    return math.exp(sum(math.log(t + shift) for t in times) / len(times)) - shift


def summary(rows_by_method, n_cases):
    table = []
    for method, rows in rows_by_method.items():
        solved = [r for r in rows if flambard.is_solved(r)]
        count = lambda *s: sum(r["status"] in s for r in rows)
        times = [r["time_s"] if flambard.is_solved(r) and r["time_s"] is not None
                 else flambard.TIME_LIMIT_S for r in rows if r["status"] not in ("missing", "pending")]
        table.append({
            "method": method, "label": flambard.METHODS[method]["label"], "color": COLORS[method],
            "solved": len(solved), "n": n_cases,
            "at_limit": sum(r["status"] in ("feasible", "unknown") and r["termination"] == "time_limit" for r in rows),
            "stopped": sum(r["status"] in ("feasible", "unknown") and r["termination"] != "time_limit" for r in rows),
            "error": count("error"),
            "missing": count("missing"), "pending": count("pending"),
            "warnings": sum(r["numerical_warning"] for r in solved),
            "sgm": shifted_geomean(times),
        })
    return table


def render(env, results_root, site_dir, generated_at, nav):
    """Write site_dir/robust-flambard.html and its downloadable data; return a one-line status."""
    root = Path(results_root) / "robust" / "flambard"
    cases = flambard.read_manifest(MANIFEST)
    campaigns = [read_campaign(p.parent) for p in sorted(root.glob("*/*/campaign_meta.json"))]
    idol_campaign, refs_campaign = pick(campaigns, "idol"), pick(campaigns, "refs")
    shown = [c for c in (idol_campaign, refs_campaign) if c]
    rows = [r for _, campaign_rows in shown for r in campaign_rows]
    methods = [m for m in flambard.METHODS if any(r["method_id"] == m for r in rows)]

    tabs = []
    for problem, title in PROBLEMS:
        in_problem = [r for r in rows if r["problem"] == problem]
        n_cases = sum(c["problem"] == problem for c in cases)
        by_method = {m: [r for r in in_problem if r["method_id"] == m] for m in methods}
        if not methods:
            break
        tabs.append({
            "id": problem, "title": title, "n_cases": n_cases,
            "summary": summary(by_method, n_cases),
            "time": div(ecdf_figure(by_method, n_cases, lambda r: r["time_s"], "Solve time (solved cases)",
                                    "time (s), as measured by each code", x_max=flambard.TIME_LIMIT_S * 1.2)),
            "iterations": div(ecdf_figure(by_method, n_cases, lambda r: r["master_solves"],
                                          "Master problem solves (solved cases)", "master solves")),
            "gap": div(gap_figure(by_method, n_cases)),
            "coverage": {m: sum(r["master_solves"] is not None for r in by_method[m] if flambard.is_solved(r))
                         for m in methods},
        })
    scatters = [div(scatter_figure(rows, m, flambard.METHODS[m]["pair"], cases))
                for m in flambard.IDOL_METHODS
                if m in methods and flambard.METHODS[m]["pair"] in methods]

    by_case = {}
    for r in rows:
        by_case.setdefault(r["case_id"], {})[r["method_id"]] = r
    contradictions = []
    for case_id in sorted(by_case, key=flambard.natural_key):
        present = {m: r for m, r in by_case[case_id].items() if r["status"] not in ("missing", "pending")}
        for kind, a, b, text in flambard.contradictions(present):
            contradictions.append({"case_id": case_id, "kind": kind, "a": a, "b": b, "text": text})
    failures = [r for r in rows if r["status"] == "error"]
    warnings = [r for r in rows if r["numerical_warning"]]

    table = []
    for case in cases:
        entry = {"case": case["case_id"], "problem": case["problem"], "gamma": int(case["gamma"]),
                 "delta": int(case["delta"])}
        for m in methods:
            r = by_case.get(case["case_id"], {}).get(m)
            entry[m] = None if r is None else {
                "s": r["status"], "t": r["time_s"], "o": r["objective"], "b": r["bound"],
                "it": r["master_solves"], "n": r.get("native_status") or ""}
        table.append(entry)

    methods_info = []
    for m in flambard.METHODS:
        methods_info.append({
            "id": m, "label": flambard.METHODS[m]["label"], "kind": flambard.METHODS[m]["kind"],
            "color": COLORS[m],
            "commands": [(p, flambard.command_template(m, p)) for p in ("fltp", "ndp")],
        })

    downloads = []
    data_dir = Path(site_dir) / "data" / "robust" / "flambard"
    data_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(MANIFEST, data_dir / "manifest.csv")
    downloads.append(("manifest.csv", "data/robust/flambard/manifest.csv"))
    shutil.copy(REPO / "benchmarks/robust/flambard/author_code/cplex.patch", data_dir / "cplex.patch")
    downloads.append(("cplex.patch (change to the authors' code)", "data/robust/flambard/cplex.patch"))
    for meta, _ in campaigns:
        source = root / meta["type"] / meta["campaign_id"]
        target = data_dir / meta["type"] / meta["campaign_id"]
        target.mkdir(parents=True, exist_ok=True)
        for name in ("results.csv", "campaign_meta.json"):
            shutil.copy(source / name, target / name)
        downloads.append(("%s/%s/results.csv" % (meta["type"], meta["campaign_id"]),
                          "data/robust/flambard/%s/%s/results.csv" % (meta["type"], meta["campaign_id"])))

    html = env.get_template("robust_flambard.html").render(
        **nav, generated_at=generated_at,
        has_data=bool(rows), idol_meta=idol_campaign[0] if idol_campaign else None,
        refs_meta=refs_campaign[0] if refs_campaign else None,
        campaigns=[m for m, _ in sorted(campaigns, key=lambda c: c[0].get("submitted_at") or "")],
        n_cases=len(cases), n_fltp=sum(c["problem"] == "fltp" for c in cases),
        n_ndp=sum(c["problem"] == "ndp" for c in cases),
        tabs=tabs, scatters=scatters, contradictions=contradictions, failures=failures,
        warnings=warnings, methods=methods_info, method_ids=methods,
        method_labels={m: flambard.METHODS[m]["label"] for m in flambard.METHODS},
        table_json=json.dumps(table).replace("</", "<\\/"),
        metric_definitions=flambard.METRIC_DEFINITIONS, downloads=downloads,
        protocol={"time_limit": flambard.TIME_LIMIT_S, "threads": flambard.THREADS,
                  "seed": flambard.SEED, "rel_gap": flambard.MIP_REL_GAP,
                  "abs_gap": flambard.MIP_ABS_GAP, "agree_abs": flambard.AGREE_ABS,
                  "agree_rel": flambard.AGREE_REL, "grace": flambard.WALL_GRACE_S,
                  "author_commit": flambard.AUTHOR_COMMIT, "author_repo": flambard.AUTHOR_REPO},
        problem_names=PROBLEM_NAMES,
    )
    (Path(site_dir) / "robust-flambard.html").write_text(html, encoding="utf-8")
    print("  robust-flambard.html: %d campaign(s), %d result rows, %d contradiction(s)"
          % (len(campaigns), len(rows), len(contradictions)))
    if not idol_campaign:
        return "No results yet."
    meta = idol_campaign[0]
    return "idol %s, %s" % ((meta.get("idol_sha") or "")[:12], (meta.get("submitted_at") or "")[:10])
