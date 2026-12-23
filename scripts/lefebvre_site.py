"""
Robust page of the website: preset "lefebvre", validation of idol_cl against
the codes of Lefebvre, Malaguti and Monaci (2024). Called by build_site.py.

Shown campaigns: the latest idol campaign (labeled while ongoing: its pending
cases are not solved) and the latest reference campaign. Each problem has its
own tab: every curve of a tab uses the frozen cases of that problem as
denominator, and only the methods run on it. Unsolved, failed, missing and
pending cases never reach a curve.
"""

import csv
import json
import math
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from analysis import lefebvre as protocol  # noqa: E402
from robust_figures import div  # noqa: E402
import robust_figures  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
HERE = REPO / "benchmarks/robust/lefebvre"
MANIFEST = HERE / "manifest.csv"
COLORS = {"idol-lcg": "#2F42FF", "idol-ald": "#D62728", "author-bc": "#7DA0FA", "author-ccg": "#FF9896"}
DASH = {m: "solid" if d["kind"] == "idol" else "dash" for m, d in protocol.METHODS.items()}
# The order of the tabs and lists of the page: FLP first.
SHOWN_PROBLEMS = ("flp", "mkp")
PROBLEM_TITLES = {"flp": "Facility location (flp)", "mkp": "Multiple knapsack (mkp)"}
PROBLEM_NAMES = {"flp": "Facility location with full facility disruptions, binary recourse (Section 5.1.2)",
                 "mkp": "Multiple knapsack with uncertain item weights, binary recourse (Section 5.2 of the paper)"}
NUMERIC = ["objective", "bound", "time_s", "wall_time_s", "nodes", "cuts", "master_solves"]
DOWNLOADS = ["manifest.csv", "author_code/cplex_switch.py", "author_code/idol_67113f72_cplex.patch",
             "author_code/state_machine_cpp_macos.patch", "author_code/solve.jl", "author_code/Project.toml",
             "build_refs.sh"]


def display():
    return {m: (d["label"], COLORS[m], DASH[m]) for m, d in protocol.METHODS.items()}


def read_campaign(directory):
    meta = json.loads((directory / "campaign_meta.json").read_text())
    rows = []
    with open(directory / "results.csv", newline="") as f:
        for row in csv.DictReader(f):
            for key in NUMERIC:
                row[key] = protocol.finite_or_none(row.get(key)) if row.get(key) not in ("", None) else None
            rows.append(row)
    return meta, rows


def pick(campaigns, kind):
    """The latest campaign of a kind, complete or not (the page labels an ongoing one)."""
    of_kind = sorted((c for c in campaigns if c[0]["type"] == kind), key=lambda c: c[0].get("submitted_at") or "")
    return (of_kind or [None])[-1]


def shifted_geomean(times, shift=1.0):
    if not times:
        return None
    return math.exp(sum(math.log(t + shift) for t in times) / len(times)) - shift


def summary(rows_by_method, n_cases):
    table = []
    for method, rows in rows_by_method.items():
        count = lambda *s: sum(r["status"] in s for r in rows)
        times = [r["time_s"] if protocol.is_solved(r) and r["time_s"] is not None else protocol.TIME_LIMIT_S
                 for r in rows if r["status"] not in ("missing", "pending")]
        table.append({
            "method": method, "label": protocol.METHODS[method]["label"], "color": COLORS[method],
            "solved": sum(protocol.is_solved(r) for r in rows), "n": n_cases,
            "at_limit": sum(r["status"] in ("feasible", "unknown") and r["termination"] == "time_limit" for r in rows),
            "stopped": sum(r["status"] in ("feasible", "unknown") and r["termination"] != "time_limit" for r in rows),
            "error": count("error"),
            "missing": count("missing"), "pending": count("pending"), "sgm": shifted_geomean(times),
        })
    return table


def scatter(rows, idol_method, author_method, cases):
    by_key = {(r["case_id"], r["method_id"]): r for r in rows}
    limit = protocol.TIME_LIMIT_S
    groups = {}
    for problem, symbol in (("flp", "diamond"), ("mkp", "circle")):
        points = []
        for case in cases:
            if case["problem"] != problem:
                continue
            a, b = by_key.get((case["case_id"], author_method)), by_key.get((case["case_id"], idol_method))
            if not a or not b or a["status"] in ("missing", "pending") or b["status"] in ("missing", "pending"):
                continue
            points.append((a["time_s"] if protocol.is_solved(a) and a["time_s"] else limit,
                           b["time_s"] if protocol.is_solved(b) and b["time_s"] else limit,
                           "%s<br>reference: %s<br>idol: %s" % (case["case_id"], a["status"], b["status"])))
        if points:
            groups[problem] = (symbol, points)
    return robust_figures.scatter_figure(
        groups, "%s vs %s" % (protocol.METHODS[idol_method]["label"], protocol.METHODS[author_method]["label"]),
        "reference code: time (s), unsolved at %d" % limit, "idol_cl: time (s), unsolved at %d" % limit, limit)


def render(env, results_root, site_dir, generated_at, nav):
    """Write site_dir/robust-lefebvre.html and its downloadable data; return a one-line status."""
    root = Path(results_root) / "robust" / "lefebvre"
    cases = protocol.read_manifest(MANIFEST)
    campaigns = [read_campaign(p.parent) for p in sorted(root.glob("*/*/campaign_meta.json"))]
    idol_campaign, refs_campaign = pick(campaigns, "idol"), pick(campaigns, "refs")
    rows = [r for c in (idol_campaign, refs_campaign) if c for r in c[1]]
    methods = [m for m in protocol.METHODS if any(r["method_id"] == m for r in rows)]
    shown = display()

    tabs = []
    for problem in SHOWN_PROBLEMS:
        in_problem = [m for m in methods if problem in protocol.METHODS[m]["problems"]]
        if not in_problem:
            continue
        n_cases = sum(c["problem"] == problem for c in cases)
        by_method = {m: [r for r in rows if r["method_id"] == m and r["problem"] == problem] for m in in_problem}
        bc_methods = {m: by_method[m] for m in in_problem if m in ("idol-lcg", "author-bc")}
        tabs.append({
            "id": problem, "title": PROBLEM_TITLES[problem], "n_cases": n_cases,
            "summary": summary(by_method, n_cases), "not_compared": protocol.NOT_COMPARED.get(problem),
            "time": div(robust_figures.ecdf_figure(
                by_method, shown, n_cases, lambda r: r["time_s"], protocol.is_solved, "Solve time (solved cases)",
                "time (s), as measured by each code", x_max=protocol.TIME_LIMIT_S * 1.2)),
            "nodes": div(robust_figures.ecdf_figure(
                bc_methods, shown, n_cases, lambda r: r["nodes"], protocol.is_solved,
                "Branch-and-bound nodes (solved cases)", "nodes")) if bc_methods else None,
            "gap": div(robust_figures.gap_figure(by_method, shown, n_cases, protocol.is_solved,
                                                 protocol.relative_gap)),
            "coverage": {m: sum(r["nodes"] is not None for r in bc_methods[m] if protocol.is_solved(r))
                         for m in bc_methods},
        })
    scatters = [div(scatter(rows, m, protocol.METHODS[m]["pair"], cases))
                for m in protocol.IDOL_METHODS if m in methods and protocol.METHODS[m]["pair"] in methods]

    by_case = {}
    for r in rows:
        by_case.setdefault(r["case_id"], {})[r["method_id"]] = r
    contradictions = []
    for case_id in sorted(by_case, key=protocol.natural_key):
        present = {m: r for m, r in by_case[case_id].items() if r["status"] not in ("missing", "pending")}
        for kind, a, b, text in protocol.contradictions(present):
            contradictions.append({"case_id": case_id, "kind": kind, "a": a, "b": b, "text": text})
    failures = [r for r in rows if r["status"] == "error"]

    table = []
    for case in cases:
        entry = {"case": case["case_id"], "problem": case["problem"], "budget": int(case["budget"])}
        for m in methods:
            r = by_case.get(case["case_id"], {}).get(m)
            if not protocol.applies(m, case):
                entry[m] = {"s": "na"}
            elif r is not None:
                entry[m] = {"s": r["status"], "t": r["time_s"], "o": r["objective"], "b": r["bound"],
                            "it": r["nodes"] if r["nodes"] is not None else r["master_solves"],
                            "n": r.get("native_status") or ""}
        table.append(entry)

    methods_info = [{
        "id": m, "label": d["label"], "kind": d["kind"], "color": COLORS[m],
        "pair": protocol.METHODS[d["pair"]]["label"] if d["pair"] else None,
        "commands": [(p, protocol.command_template(m, p)) for p in d["problems"]],
    } for m, d in protocol.METHODS.items()]

    downloads = []
    data_dir = Path(site_dir) / "data" / "robust" / "lefebvre"
    data_dir.mkdir(parents=True, exist_ok=True)
    for name in DOWNLOADS:
        shutil.copy(HERE / name, data_dir / Path(name).name)
        downloads.append((Path(name).name, "data/robust/lefebvre/" + Path(name).name))
    for meta, _ in campaigns:
        source = root / meta["type"] / meta["campaign_id"]
        target = data_dir / meta["type"] / meta["campaign_id"]
        target.mkdir(parents=True, exist_ok=True)
        for name in ("results.csv", "campaign_meta.json"):
            shutil.copy(source / name, target / name)
        downloads.append(("%s/%s/results.csv" % (meta["type"], meta["campaign_id"]),
                          "data/robust/lefebvre/%s/%s/results.csv" % (meta["type"], meta["campaign_id"])))

    html = env.get_template("robust_lefebvre.html").render(
        **nav, generated_at=generated_at, has_data=bool(rows),
        idol_meta=idol_campaign[0] if idol_campaign else None,
        refs_meta=refs_campaign[0] if refs_campaign else None,
        campaigns=[m for m, _ in sorted(campaigns, key=lambda c: c[0].get("submitted_at") or "")],
        n_cases=len(cases), n_by_problem={p: sum(c["problem"] == p for c in cases) for p in SHOWN_PROBLEMS},
        tabs=tabs, scatters=scatters, contradictions=contradictions, failures=failures,
        methods=methods_info, method_ids=methods,
        method_labels={m: d["label"] for m, d in protocol.METHODS.items()},
        table_json=json.dumps(table).replace("</", "<\\/"),
        metric_definitions=protocol.METRIC_DEFINITIONS, downloads=downloads,
        commits={name: commit[:7] for name, commit in protocol.AUTHOR_REPOS.items()},
        idol_2023=protocol.IDOL_2023[1][:8],
        protocol={"time_limit": protocol.TIME_LIMIT_S, "threads": protocol.THREADS, "rel_gap": protocol.REL_GAP,
                  "feasibility": protocol.FEASIBILITY_TOL, "agree_rel": protocol.OBJECTIVE_AGREE_REL,
                  "bound_abs": protocol.BOUND_AGREE_ABS, "bound_rel": protocol.BOUND_AGREE_REL,
                  "grace": protocol.WALL_GRACE_S},
        problem_names=PROBLEM_NAMES, problem_titles=PROBLEM_TITLES,
    )
    (Path(site_dir) / "robust-lefebvre.html").write_text(html, encoding="utf-8")
    print("  robust-lefebvre.html: %d campaign(s), %d result rows, %d contradiction(s)"
          % (len(campaigns), len(rows), len(contradictions)))
    if not idol_campaign:
        return "No results yet."
    meta = idol_campaign[0]
    return "idol %s, %s" % ((meta.get("idol_sha") or "")[:12], (meta.get("submitted_at") or "")[:10])
