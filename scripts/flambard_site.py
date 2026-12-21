"""
Robust page of the website: preset "flambard", validation of idol_cl against
the code of Flambard, Arslan and Detienne (2026). Called by build_site.py.

Shown campaigns: the latest complete idol campaign (the latest ongoing one,
labeled, when none is complete) and the latest reference campaign of the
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

import plotly.graph_objects as go
import plotly.io as pio

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from analysis import flambard  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
MANIFEST = REPO / "benchmarks/robust/flambard/manifest.csv"
COLORS = {"idol-ccg": "#2F42FF", "idol-sicg": "#D62728",
          "flambard-ccg": "#7DA0FA", "flambard-sicg": "#FF9896"}
DASH = {"idol-ccg": "solid", "idol-sicg": "solid", "flambard-ccg": "dash", "flambard-sicg": "dash"}
PROBLEMS = [("all", "Both problems"), ("fltp", "Facility location (fltp)"),
            ("ndp", "Network design (ndp)")]
PROBLEM_NAMES = {"fltp": "Facility location with uncertain demands and disruptions",
                 "ndp": "Network design with arc disruptions and uncertain demands"}
LAYOUT = dict(template="plotly_white", height=420, margin=dict(l=60, r=20, t=40, b=50),
              font=dict(family="Fira Sans, system-ui, sans-serif", size=12),
              legend=dict(orientation="h", y=-0.2))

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
    """The latest complete campaign of a kind, else the latest one."""
    of_kind = [c for c in campaigns if c[0]["type"] == kind]
    of_kind.sort(key=lambda c: c[0].get("submitted_at") or "")
    complete = [c for c in of_kind if c[0].get("complete")]
    return (complete or of_kind or [None])[-1]


def div(fig):
    return pio.to_html(fig, full_html=False, include_plotlyjs=False, default_width="100%",
                       config={"displaylogo": False, "responsive": True})


def ecdf_figure(rows_by_method, n_cases, value, title, x_title, log_x=True, x_max=None):
    fig = go.Figure()
    for method, rows in rows_by_method.items():
        xs = sorted(v for v in (value(r) for r in rows if flambard.is_solved(r)) if v is not None)
        ys = [(i + 1) / n_cases for i in range(len(xs))]
        fig.add_trace(go.Scatter(
            x=xs, y=ys, mode="lines", line=dict(shape="hv", color=COLORS[method], dash=DASH[method]),
            name="%s (%d/%d)" % (flambard.METHODS[method]["label"], len(xs), n_cases),
            hovertemplate="%{x:.4g}<br>%{y:.1%} of cases<extra>" + flambard.METHODS[method]["label"] + "</extra>"))
    fig.update_layout(title=title, xaxis_title=x_title, yaxis_title="fraction of cases",
                      yaxis=dict(range=[0, 1.02], tickformat=".0%"), **LAYOUT)
    if log_x:
        fig.update_xaxes(type="log")
    if x_max:
        fig.update_xaxes(range=[math.log10(0.01), math.log10(x_max)] if log_x else [0, x_max])
    return fig


def gap_figure(rows_by_method, n_cases):
    """ECDF of the final relative gap over all cases with both bounds; solved cases have gap 0."""
    fig = go.Figure()
    for method, rows in rows_by_method.items():
        gaps = sorted(g for g in (0.0 if flambard.is_solved(r) else flambard.relative_gap(r) for r in rows)
                      if g is not None)
        fig.add_trace(go.Scatter(
            x=[max(g, 1e-7) for g in gaps], y=[(i + 1) / n_cases for i in range(len(gaps))],
            mode="lines", line=dict(shape="hv", color=COLORS[method], dash=DASH[method]),
            name="%s (%d with bounds)" % (flambard.METHODS[method]["label"], len(gaps)),
            hovertemplate="gap ≤ %{x:.2e}<br>%{y:.1%} of cases<extra>" + flambard.METHODS[method]["label"] + "</extra>"))
    fig.update_layout(title="Final relative gap", xaxis_title="(upper − lower bound) / max(|upper|, 1), solved = 0 (shown at 1e-7)",
                      yaxis_title="fraction of cases", yaxis=dict(range=[0, 1.02], tickformat=".0%"), **LAYOUT)
    fig.update_xaxes(type="log")
    return fig


def scatter_figure(rows, idol_method, author_method, cases):
    """Solve times of an idol method against its counterpart; unsolved at the time limit."""
    by_key = {(r["case_id"], r["method_id"]): r for r in rows}
    fig = go.Figure()
    limit = flambard.TIME_LIMIT_S
    for problem, symbol in (("fltp", "circle"), ("ndp", "diamond")):
        xs, ys, texts = [], [], []
        for case in cases:
            if case["problem"] != problem:
                continue
            a = by_key.get((case["case_id"], author_method))
            b = by_key.get((case["case_id"], idol_method))
            if not a or not b or a["status"] in ("missing", "pending") or b["status"] in ("missing", "pending"):
                continue
            xs.append(a["time_s"] if flambard.is_solved(a) and a["time_s"] else limit)
            ys.append(b["time_s"] if flambard.is_solved(b) and b["time_s"] else limit)
            texts.append("%s<br>authors: %s<br>idol: %s" % (case["case_id"], a["status"], b["status"]))
        fig.add_trace(go.Scatter(x=xs, y=ys, mode="markers", name=problem, text=texts,
                                 marker=dict(symbol=symbol, size=7, opacity=0.7),
                                 hovertemplate="%{text}<br>%{x:.3g} s vs %{y:.3g} s<extra></extra>"))
    fig.add_trace(go.Scatter(x=[0.01, limit], y=[0.01, limit], mode="lines", showlegend=False,
                             line=dict(color="#94A3B8", dash="dot"), hoverinfo="skip"))
    fig.update_layout(title="%s vs %s" % (flambard.METHODS[idol_method]["label"],
                                          flambard.METHODS[author_method]["label"]),
                      xaxis_title="authors' code: time (s), unsolved at %d" % limit,
                      yaxis_title="idol_cl: time (s), unsolved at %d" % limit, **LAYOUT)
    fig.update_xaxes(type="log", range=[-2, math.log10(limit) + 0.1])
    fig.update_yaxes(type="log", range=[-2, math.log10(limit) + 0.1])
    return fig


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
            "unsolved": count("feasible", "unknown"), "error": count("error"),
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
        in_problem = [r for r in rows if problem == "all" or r["problem"] == problem]
        n_cases = sum(problem == "all" or c["problem"] == problem for c in cases)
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
