#!/usr/bin/env python3
"""
build_site.py — generate the static benchmark website from analysis data.

Reads  : results/milp/striplib/analysis_latest.json
         results/milp/striplib/contradiction_report.json  (optional)
         results/milp/striplib/index.json                 (optional)
         results/milp/striplib/idol/<campaign_id>/stats.csv  (optional)
         results/milp/striplib/refs/<refs_id>/stats.csv       (optional)

Writes : site/index.html
         site/assets/plotly.min.js
         site/data/analysis_latest.json  (copy, for download)
         site/data/contradiction_report.json  (copy, for download)

Usage:
    python3 scripts/build_site.py [--results <dir>] [--site <dir>] [--dry-run]
"""

import argparse
import datetime
import json
import math
import shutil
import sys
from pathlib import Path
from typing import Optional

import jinja2
import plotly.graph_objects as go
import plotly.io as pio

sys.path.insert(0, str(Path(__file__).parent.parent))
from analysis.schema import read_results_csv, Status, TIME_LIMIT_S
sys.path.insert(0, str(Path(__file__).parent))
import flambard_site  # noqa: E402
import subramanyam_site  # noqa: E402
import lefebvre_site  # noqa: E402

BENCHMARK = "milp/striplib"

# Sections of the site and their experiments; each experiment is one page.
SECTIONS = [
    {"id": "milp", "title": "MILP", "page": "milp.html", "experiments": [
        {"id": "branch-and-price", "title": "Branch-and-price", "page": "milp-branch-and-price.html",
         "summary": "Striplib with one decomposition per instance: idol against CPLEX, GCG and Coluna.jl."},
    ]},
    {"id": "robust", "title": "Robust", "page": "robust.html", "experiments": [
        {"id": "flambard", "title": "Validation against Flambard et al. (2026)", "page": "robust-flambard.html",
         "summary": "Two-stage facility location and network design: idol_cl against the authors' CCG and SICG."},
        {"id": "subramanyam", "title": "Validation against Subramanyam (2022)", "page": "robust-subramanyam.html",
         "summary": "Facility location with disruptions and staff rostering: idol_cl against the author's CCG "
                    "with KKT, dual and Lagrangian dual separation."},
        {"id": "lefebvre", "title": "Validation against Lefebvre et al. (2024)", "page": "robust-lefebvre.html",
         "summary": "Multiple knapsack and facility location with discrete uncertainty: idol_cl against the authors' "
                    "branch-and-cut and the CCG code the paper compares with."},
    ]},
    {"id": "bilevel", "title": "Bilevel", "page": "bilevel.html", "experiments": []},
]


def nav_context(section_id: str, experiment_id: Optional[str] = None) -> dict:
    """Template variables of the navigation bar and the breadcrumb."""
    section = next(s for s in SECTIONS if s["id"] == section_id)
    experiment = next((e for e in section["experiments"] if e["id"] == experiment_id), None)
    return {"sections": SECTIONS, "active": section_id, "section": section, "experiment": experiment}


def write_section_pages(env, site_dir: Path, generated_at: str, status: dict) -> None:
    """index.html lists every section; each section page lists its experiments."""
    for section in SECTIONS:
        for experiment in section["experiments"]:
            experiment["status"] = status.get(experiment["page"], "")
    tmpl = env.get_template("section.html")
    home = tmpl.render(sections=SECTIONS, active=None, experiment=None, shown=SECTIONS, title=None,
                       lead="Correctness and performance of idol as it evolves.", generated_at=generated_at)
    (site_dir / "index.html").write_text(home, encoding="utf-8")
    for section in SECTIONS:
        html = tmpl.render(**nav_context(section["id"]), shown=[section], title=section["title"],
                           lead="%d experiment(s)." % len(section["experiments"]), generated_at=generated_at)
        (site_dir / section["page"]).write_text(html, encoding="utf-8")
REPO_ROOT = Path(__file__).parent.parent

# Consistent color and display-name mapping for the five benchmark methods.
METHOD_COLORS = {
    "cplex":                "#1f77b4",
    "gcg":                  "#ff7f0e",
    "coluna":               "#2ca02c",
    "idol-bap-recommended": "#d62728",
}
METHOD_NAMES = {
    "cplex":                "CPLEX (direct)",
    "gcg":                  "GCG",
    "coluna":               "Coluna.jl",
    "idol-bap-recommended": "idol B&P",
}
DEFAULT_COLOR = "#7f7f7f"


def _base_method(mid: str) -> str:
    """Strip @sha suffix from comparison method IDs."""
    return mid.split("@")[0] if "@" in mid else mid


def _version_label(mid: str) -> str:
    """Return '@sha' suffix or empty string."""
    return "@" + mid.split("@")[1] if "@" in mid else ""


def method_color(mid: str) -> str:
    return METHOD_COLORS.get(_base_method(mid), DEFAULT_COLOR)


def method_name(mid: str) -> str:
    base  = _base_method(mid)
    label = _version_label(mid)
    name  = METHOD_NAMES.get(base, base)
    return f"{name} {label}" if label else name


def method_dash(mid: str) -> str:
    """Comparison curves (versioned) are dashed; current is solid."""
    return "dash" if "@" in mid else "solid"


def to_div(fig: go.Figure) -> str:
    """Render a Plotly figure to an embeddable HTML div (no full page, no bundled JS)."""
    return pio.to_html(
        fig, full_html=False, include_plotlyjs=False,
        config={"displaylogo": False, "responsive": True},
    )


# ── Shared layout helpers ──────────────────────────────────────────────────────

def _scale_buttons(axis: str = "xaxis", default_log: bool = False) -> list:
    """Return a Plotly updatemenus entry for linear/log axis toggle."""
    lin = dict(args=[{f"{axis}.type": "linear"}], label="Linear", method="relayout")
    log = dict(args=[{f"{axis}.type": "log"}],    label="Log",    method="relayout")
    buttons = [log, lin] if default_log else [lin, log]
    return [dict(
        type="buttons", direction="left",
        buttons=buttons,
        x=0.0, y=1.0, xanchor="left", yanchor="bottom",
        showactive=True,
        bgcolor="#f8f8f8", bordercolor="#ccc",
        font=dict(size=11),
        pad={"t": 6, "r": 4},
    )]


def _xy_scale_buttons(default_log: bool = True) -> list:
    """Return a Plotly updatemenus entry that toggles both axes simultaneously."""
    lin = dict(
        args=[{"xaxis.type": "linear", "yaxis.type": "linear"}],
        label="Linear", method="relayout",
    )
    log = dict(
        args=[{"xaxis.type": "log", "yaxis.type": "log"}],
        label="Log", method="relayout",
    )
    buttons = [log, lin] if default_log else [lin, log]
    return [dict(
        type="buttons", direction="left",
        buttons=buttons,
        x=0.0, y=1.0, xanchor="left", yanchor="bottom",
        showactive=True,
        bgcolor="#f8f8f8", bordercolor="#ccc",
        font=dict(size=11),
        pad={"t": 6, "r": 4},
    )]


_BASE_LAYOUT = dict(
    legend=dict(
        itemclick="toggle", itemdoubleclick="toggleothers",
        bgcolor="rgba(255,255,255,0.85)", bordercolor="#ddd", borderwidth=1,
    ),
    margin=dict(t=70, b=50, l=60, r=20),
    hovermode="closest",
    plot_bgcolor="#fff",
    paper_bgcolor="#fff",
)


# ── ECDF figures ───────────────────────────────────────────────────────────────

def ecdf_fig(ecdf_data: dict, title: str, default_log: bool = True,
             x_scale: float = 1.0, x_unit: str = "",
             x_cap: Optional[float] = None,
             name_fn=None) -> go.Figure:
    """
    Build an ECDF step-function figure.

    x_scale: multiply raw x values (e.g. 1/(1024**2) to convert bytes→MiB).
    x_unit:  label suffix appended to the xlabel from ecdf_data.
    x_cap:   if given, extend each curve flat to this x value (in raw units,
             before x_scale) and set the x-axis right limit to x_cap*x_scale.
             Use TIME_LIMIT_S for the wall-time ECDF.
    name_fn: optional callable(method_id) -> str overriding the default method_name.
    """
    _name = name_fn if name_fn is not None else method_name

    curves    = ecdf_data.get("curves", {})
    denom     = ecdf_data.get("denominator", 1)
    xlabel    = ecdf_data.get("xlabel", "")
    if x_unit:
        xlabel = x_unit

    fig = go.Figure()

    for mid in sorted(curves):
        c       = curves[mid]
        xs_raw  = [v * x_scale for v in c.get("x", [])]
        ys      = c.get("y", [])
        n_sol   = c.get("n_solved", 0)
        n_met   = c.get("n_metric_available", 0)

        name  = _name(mid)
        color = method_color(mid)
        dash  = method_dash(mid)

        if not xs_raw:
            # Still draw a zero-line to the cap so the curve is visible in legend.
            x_zero = [1e-3 * x_scale, x_cap * x_scale] if x_cap else []
            y_zero = [0.0, 0.0] if x_cap else []
            fig.add_trace(go.Scatter(
                x=x_zero, y=y_zero, mode="lines", name=name,
                line=dict(color=color, width=2, dash=dash), showlegend=True,
            ))
            continue

        # Prepend a sentinel at x=1e-3 (1 ms) so the step starts from y=0.
        # On log scale this appears at the left edge; on linear it's invisible.
        x_plot = [1e-3 * x_scale] + xs_raw
        y_plot = [0.0] + ys

        # Extend flat to x_cap so the curve reaches the right boundary.
        if x_cap is not None and xs_raw[-1] < x_cap * x_scale:
            x_plot = x_plot + [x_cap * x_scale]
            y_plot = y_plot + [ys[-1]]

        hover = (
            f"<b>{name}</b><br>"
            f"{xlabel}: %{{x:.3g}}<br>"
            f"Fraction: %{{y:.4f}}<br>"
            f"Solved: {n_sol}/{denom}"
            f"{' (metric: ' + str(n_met) + ')' if n_met != n_sol else ''}"
            "<extra></extra>"
        )

        fig.add_trace(go.Scatter(
            x=x_plot, y=y_plot, mode="lines", line_shape="hv",
            name=name, line=dict(color=color, width=2, dash=dash),
            hovertemplate=hover,
        ))

    # Dotted reference line at y = 1.0
    fig.add_hline(y=1.0, line=dict(dash="dot", color="#bbb", width=1))

    axis_type = "log" if default_log else "linear"
    xaxis_cfg: dict = dict(title=xlabel, type=axis_type, gridcolor="#f0f0f0")
    if x_cap is not None:
        cap_scaled = x_cap * x_scale
        if axis_type == "log":
            import math
            xaxis_cfg["range"] = [math.log10(1e-3 * x_scale), math.log10(cap_scaled)]
        else:
            xaxis_cfg["range"] = [0, cap_scaled]

    fig.update_layout(
        **_BASE_LAYOUT,
        title=dict(text=title, font=dict(size=14)),
        xaxis=xaxis_cfg,
        yaxis=dict(
            title=f"Fraction of {denom} instances",
            range=[0, 1.08],
            gridcolor="#f0f0f0",
        ),
        updatemenus=_scale_buttons("xaxis", default_log=default_log),
    )
    return fig


# ── Gap distribution violin ────────────────────────────────────────────────────

def gap_box_fig(gap_data: dict, name_fn=None) -> go.Figure:
    _name = name_fn if name_fn is not None else method_name
    fig = go.Figure()
    data = gap_data.get("data", {})

    for mid in sorted(data):
        d     = data[mid]
        gaps  = d.get("valid_gaps", [])
        n_opt = d.get("n_optimal", 0)
        n_inf = d.get("n_infeasible", 0)
        n_no  = d.get("n_no_valid_gap", 0)
        name  = _name(mid)
        color = method_color(mid)

        if not gaps:
            continue

        fig.add_trace(go.Box(
            x=[name] * len(gaps),
            y=gaps,
            name=name,
            marker_color=color,
            line_color=color,
            fillcolor=color,
            opacity=0.65,
            boxpoints="outliers",
            hovertemplate=(
                f"<b>{name}</b><br>"
                "Gap: %{y:.4g}<br>"
                f"Optimal: {n_opt} | Infeasible: {n_inf} | No gap: {n_no}"
                "<extra></extra>"
            ),
        ))

    fig.update_layout(
        **_BASE_LAYOUT,
        title=dict(text="Final Gap Distribution", font=dict(size=14)),
        xaxis=dict(title="Method", gridcolor="#f0f0f0"),
        yaxis=dict(title="Relative gap", type="linear", gridcolor="#f0f0f0"),
        showlegend=False,
        boxgap=0.25, boxgroupgap=0.0,
        height=430,
    )
    return fig


# ── Paired scatter ────────────────────────────────────────────────────────────

def scatter_fig(sc: dict) -> go.Figure:
    ma   = sc["method_a"]
    mb   = sc["method_b"]
    cap  = sc.get("cap", 3600)
    pts  = sc.get("points", [])

    # Split by solved status
    both   = [p for p in pts if p["x_solved"] and p["y_solved"]]
    a_only = [p for p in pts if p["x_solved"] and not p["y_solved"]]
    b_only = [p for p in pts if not p["x_solved"] and p["y_solved"]]
    nsolv  = [p for p in pts if not p["x_solved"] and not p["y_solved"]]

    na, nb = sc.get("_name_a") or method_name(ma), sc.get("_name_b") or method_name(mb)
    fig = go.Figure()

    # Colored background regions: green where x-method (na) is faster (y > x),
    # red where y-method (nb) is faster (x > y).
    eps = max(0.1, min([p["x"] for p in pts] + [p["y"] for p in pts] + [1]) * 0.5)
    fig.add_shape(type="path",
        path=f"M {eps},{eps} L {cap},{eps} L {cap},{cap} Z",
        fillcolor="rgba(220,255,220,0.35)", line_width=0, layer="below")
    fig.add_shape(type="path",
        path=f"M {eps},{eps} L {eps},{cap} L {cap},{cap} Z",
        fillcolor="rgba(255,220,220,0.35)", line_width=0, layer="below")

    def _trace(subset, label, color, symbol, opacity=0.80):
        if not subset:
            return
        fig.add_trace(go.Scatter(
            x=[p["x"] for p in subset],
            y=[p["y"] for p in subset],
            mode="markers",
            name=label,
            marker=dict(size=10, color=color, symbol=symbol, opacity=opacity,
                        line=dict(width=1, color="white")),
            customdata=[[p["instance_id"], p["x_status"], p["y_status"]]
                        for p in subset],
            hovertemplate=(
                "<b>%{customdata[0]}</b><br>"
                f"{na}: %{{x:.3g}}s (%{{customdata[1]}})<br>"
                f"{nb}: %{{y:.3g}}s (%{{customdata[2]}})"
                "<extra></extra>"
            ),
        ))

    _trace(both,   "Both solved",        "#2ca02c", "circle")
    _trace(a_only, f"Only {na} solved",  "#1f77b4", "triangle-up")
    _trace(b_only, f"Only {nb} solved",  "#ff7f0e", "triangle-down")
    _trace(nsolv,  "Neither solved",     "#aaa",    "x", opacity=0.4)

    # Diagonal reference line (y = x)
    fig.add_trace(go.Scatter(
        x=[eps, cap], y=[eps, cap],
        mode="lines", line=dict(color="#888", dash="dash", width=1),
        showlegend=False, hoverinfo="none",
    ))

    fig.update_layout(
        **_BASE_LAYOUT,
        title=dict(text=f"Paired Wall Time — {na} vs {nb}", font=dict(size=14)),
        xaxis=dict(title=f"{na} (s)", type="log", gridcolor="#f0f0f0",
                   range=[math.log10(eps), math.log10(cap * 1.05)]),
        yaxis=dict(title=f"{nb} (s)", type="log", gridcolor="#f0f0f0",
                   range=[math.log10(eps), math.log10(cap * 1.05)]),
        updatemenus=_xy_scale_buttons(default_log=True),
        height=480,
    )
    return fig


# ── Release evolution ─────────────────────────────────────────────────────────

def evolution_fig(evolution: list) -> go.Figure:
    fig = go.Figure()
    if not evolution:
        return fig

    idol_methods: set[str] = set()
    for ev in evolution:
        idol_methods.update(ev.get("methods", {}).keys())

    for mid in sorted(idol_methods):
        xs, ys, texts = [], [], []
        for ev in evolution:
            tag = ev.get("idol_tag")
            sha = ev.get("idol_sha", "")[:8]
            label = tag if tag else sha
            m = ev.get("methods", {}).get(mid, {})
            xs.append(label)
            ys.append(m.get("pct_solved", 0))
            texts.append(f"{label} ({ev.get('campaign_id', '')})")

        fig.add_trace(go.Scatter(
            x=xs, y=ys, mode="lines+markers",
            name=method_name(mid),
            line=dict(color=method_color(mid), width=2),
            marker=dict(size=8),
            customdata=texts,
            hovertemplate=(
                "<b>%{customdata}</b><br>%{y:.1f}% solved"
                "<extra></extra>"
            ),
        ))

    # Collect x labels in chronological order (matches the sorted evolution list).
    all_labels = []
    for ev in evolution:
        tag = ev.get("idol_tag")
        label = tag if tag else ev.get("idol_sha", "")[:8]
        if label not in all_labels:
            all_labels.append(label)

    fig.update_layout(
        **_BASE_LAYOUT,
        title=dict(text="Release Evolution — Solved Fraction", font=dict(size=14)),
        xaxis=dict(
            title="Revision (tag or SHA)", gridcolor="#f0f0f0",
            categoryorder="array", categoryarray=all_labels,
        ),
        yaxis=dict(title="% solved", range=[0, 105], gridcolor="#f0f0f0"),
        height=380,
    )
    return fig


# ── Load data ─────────────────────────────────────────────────────────────────

def _load_json(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def _load_instance_rows(benchmark_dir: Path, campaign_id: str,
                        refs_id: Optional[str]) -> list:
    rows = []
    if campaign_id:
        p = benchmark_dir / "idol" / campaign_id / "stats.csv"
        if p.exists():
            rows.extend(read_results_csv(p))
    if refs_id:
        p = benchmark_dir / "refs" / refs_id / "stats.csv"
        if p.exists():
            rows.extend(read_results_csv(p))
    return rows


# ── Main builder ──────────────────────────────────────────────────────────────

def build_site(results_dir: Path, site_dir: Path, dry_run: bool = False) -> None:
    benchmark_dir    = results_dir / BENCHMARK
    analysis_path    = benchmark_dir / "analysis_latest.json"
    contradiction_p  = benchmark_dir / "contradiction_report.json"

    analysis    = _load_json(analysis_path)
    report      = _load_json(contradiction_p)
    has_data    = bool(analysis)

    campaign_id = analysis.get("campaign_id", "")
    refs_id     = analysis.get("refs_campaign_id")

    # ── CPLEX version — set before figure building so labels are consistent ──────
    _sv = analysis.get("solver_versions", {})
    _raw_cplex = str(_sv.get("cplex", "") or "")
    if len(_raw_cplex) == 4 and _raw_cplex.isdigit():
        cplex_version = f"CPLEX {_raw_cplex[:2]}.{_raw_cplex[2]}.{_raw_cplex[3]}"
    elif _raw_cplex:
        cplex_version = f"CPLEX {_raw_cplex}"
    else:
        cplex_version = "CPLEX"
    # Update the module-level dict so every downstream method_name() call uses the version.
    METHOD_NAMES["cplex"] = f"{cplex_version} (direct)"

    # ── Build figures ─────────────────────────────────────────────────────────
    divs: dict[str, str] = {}
    scatter_pairs: list[dict] = []

    if has_data:
        import copy

        # ── Name functions ────────────────────────────────────────────────────
        # idol methods are labelled with their role and commit SHA throughout
        # all charts so the reader knows exactly which revision they are looking at.
        _current_sha = (analysis.get("idol_sha") or "")[:8]

        _IDOL_BASE = "idol-bap-recommended"

        def main_method_name(mid: str) -> str:
            """Main ECDF: idol gets 'idol B&P — current (sha)', refs unchanged."""
            if _base_method(mid) == _IDOL_BASE:
                return f"idol B&P — current ({_current_sha})"
            return method_name(mid)

        # Collect all comparison SHAs to distinguish ongoing from complete ones.
        _ongoing_shas = set(
            (c.get("idol_revision") or "")[:8]
            for c in analysis.get("ongoing_campaigns", [])
        )

        def version_method_name(mid: str) -> str:
            """Version ECDF labels.

            current (no @): primary ongoing campaign.
            @sha variants: other campaigns — 'ongoing' if still running, else 'previous'.
            """
            if "@" in mid:
                sha = mid.split("@", 1)[1]
                qualifier = "bb-refacto" if sha in _ongoing_shas else "previous"
                return f"idol B&P — {qualifier} ({sha})"
            return f"idol B&P — current ({_current_sha})"

        # ── Main ECDFs ────────────────────────────────────────────────────────
        _MEM_CAP_GB = 10.0

        def _mem_to_gb(data: dict) -> dict:
            d = copy.deepcopy(data)
            for c in d.get("curves", {}).values():
                c["x"] = [min(v / (1024 ** 3), _MEM_CAP_GB) for v in c.get("x", [])]
            return d

        divs["ecdf_time"] = to_div(ecdf_fig(
            analysis.get("ecdf_time", {}),
            "ECDF — Wall Time", default_log=True,
            x_cap=TIME_LIMIT_S, name_fn=main_method_name,
        ))
        divs["ecdf_nodes"] = to_div(ecdf_fig(
            analysis.get("ecdf_nodes", {}),
            "ECDF — B&B Nodes", default_log=True, name_fn=main_method_name,
        ))
        divs["ecdf_memory"] = to_div(ecdf_fig(
            _mem_to_gb(analysis.get("ecdf_memory", {})),
            "ECDF — Peak Memory", default_log=True, x_unit="Peak memory (GB)",
            name_fn=main_method_name, x_cap=_MEM_CAP_GB,
        ))

        divs["gap"] = to_div(gap_box_fig(analysis.get("gap_distribution", {}),
                                         name_fn=main_method_name))
        divs["evolution"] = to_div(evolution_fig(analysis.get("release_evolution", [])))

        # ── Version-comparison ECDFs ──────────────────────────────────────────
        divs["version_ecdf_time"] = to_div(ecdf_fig(
            analysis.get("version_ecdf_time", {}),
            "idol version comparison — Wall Time", default_log=True,
            x_cap=TIME_LIMIT_S, name_fn=version_method_name,
        ))
        divs["version_ecdf_nodes"] = to_div(ecdf_fig(
            analysis.get("version_ecdf_nodes", {}),
            "idol version comparison — B&B Nodes", default_log=True,
            name_fn=version_method_name,
        ))
        divs["version_ecdf_memory"] = to_div(ecdf_fig(
            _mem_to_gb(analysis.get("version_ecdf_memory", {})),
            "idol version comparison — Peak Memory", default_log=True,
            x_unit="Peak memory (GB)", name_fn=version_method_name,
            x_cap=_MEM_CAP_GB,
        ))

        # ── Scatter: sort so GCG vs idol-current comes first ─────────────────
        _idol_base = "idol-bap-recommended"
        raw_scatters = analysis.get("paired_scatter_time", [])

        def _scatter_priority(sc: dict) -> int:
            ma, mb = sc.get("method_a", ""), sc.get("method_b", "")
            if ("gcg" in (ma, mb) and
                    any(_idol_base in x for x in (ma, mb))):
                return 0
            return 1

        raw_scatters = sorted(raw_scatters, key=_scatter_priority)

        for sc in raw_scatters:
            ma, mb = sc["method_a"], sc["method_b"]
            pair_id = f"{ma}__vs__{mb}"
            na = main_method_name(ma)
            nb = main_method_name(mb)
            sc_labeled = dict(sc, _name_a=na, _name_b=nb)
            scatter_pairs.append({
                "id":          pair_id,
                "label":       f"{na} vs {nb}",
                "div":         to_div(scatter_fig(sc_labeled)),
                "n_both":      sc.get("n_both_found", 0),
                "n_solved":    sc.get("n_both_solved", 0),
                "n_a_only":    sc.get("n_a_only", 0),
                "n_b_only":    sc.get("n_b_only", 0),
            })

    # ── Summary table rows ────────────────────────────────────────────────────
    summary_rows = []
    if has_data:
        for mid, s in sorted(analysis.get("summary_table", {}).items()):
            pm = s.get("penalized_mean_s")
            sgm = s.get("shifted_geomean_s")
            summary_rows.append({
                "method_id":      mid,
                "method":         main_method_name(mid),
                "color":          method_color(mid),
                "n_planned":      s["n_planned"],
                "n_found":        s["n_found"],
                "n_missing":      s["n_missing"],
                "n_optimal":      s["n_optimal"],
                "n_infeasible":   s["n_infeasible"],
                "n_feasible":     s["n_feasible"],
                "n_unknown":      s["n_unknown"],
                "n_timeout":      s["n_timeout"],
                "n_memlimit":     s["n_memory_limit"],
                "n_oom":          s.get("n_oom", 0),
                "n_error":        s["n_error"],
                "n_solved":       s["n_solved"],
                "pct_solved":     s["pct_solved"],
                "penalized_mean": f"{pm:.1f}" if pm is not None else "—",
                "shifted_geomean": f"{sgm:.1f}" if sgm is not None else "—",
            })

    # ── Contradiction list ────────────────────────────────────────────────────
    contradictions = report.get("contradictions", [])
    perf_changes   = report.get("performance_changes", [])
    failures       = report.get("failures", {})

    # ── Instance table (JSON embedded in page) ────────────────────────────────
    instance_rows_raw = _load_instance_rows(benchmark_dir, campaign_id, refs_id)
    inst_data = []
    statuses_seen: set[str] = set()
    methods_seen: set[str] = set()

    # Compute best LB and best UB per instance across all methods.
    # For minimisation: best LB = highest valid lower bound (tightest);
    #                   best UB = lowest valid objective value (best incumbent).
    # For maximisation sense is flipped; we store values in native objective sense
    # and let the template show them as-is — the sense is consistent within an instance.
    from collections import defaultdict
    instance_sense: dict[str, int] = {}   # 1=min, -1=max
    lb_by_instance: dict[str, list] = defaultdict(list)
    ub_by_instance: dict[str, list] = defaultdict(list)

    for r in instance_rows_raw:
        if r.objective_sense:
            instance_sense[r.instance_id] = r.objective_sense
        sense = r.objective_sense or 1
        if r.best_bound is not None and r.best_bound_valid:
            lb_by_instance[r.instance_id].append((sense, r.best_bound))
        if r.objective_value is not None and r.objective_value_valid:
            ub_by_instance[r.instance_id].append((sense, r.objective_value))

    def _best_lb(iid: str) -> Optional[float]:
        vals = lb_by_instance.get(iid, [])
        if not vals:
            return None
        sense = instance_sense.get(iid, 1)
        bounds = [v for _, v in vals]
        # Tightest lower bound: for min, highest lb; for max, lowest lb.
        return max(bounds) if sense == 1 else min(bounds)

    def _best_ub(iid: str) -> Optional[float]:
        vals = ub_by_instance.get(iid, [])
        if not vals:
            return None
        sense = instance_sense.get(iid, 1)
        objs = [v for _, v in vals]
        # Best incumbent: for min, lowest obj; for max, highest obj.
        return min(objs) if sense == 1 else max(objs)

    for r in instance_rows_raw:
        statuses_seen.add(r.status)
        methods_seen.add(r.method_id)
        t  = round(r.wall_time_s, 3) if r.wall_time_s is not None else None
        g  = round(r.relative_gap, 6) if r.relative_gap is not None else None
        lb = _best_lb(r.instance_id)
        ub = _best_ub(r.instance_id)
        inst_data.append({
            "instance_id": r.instance_id,
            "method_id":   r.method_id,
            "method":      main_method_name(r.method_id),
            "status":      r.status,
            "termination": r.termination,
            "wall_time_s": t,
            "nodes":       r.nodes,
            "gap":         g,
            "best_lb":     round(lb, 6) if lb is not None else None,
            "best_ub":     round(ub, 6) if ub is not None else None,
            "notes":       (r.notes or "")[:100],
        })

    # Escape </script> within JSON string to avoid XSS.
    inst_json = json.dumps(inst_data).replace("</", "<\\/")
    unique_statuses = sorted(statuses_seen)
    unique_methods  = sorted(methods_seen)

    # ── Render template ───────────────────────────────────────────────────────
    template_dir = REPO_ROOT / "website" / "templates"
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(template_dir)),
        autoescape=True,
    )
    tmpl = env.get_template("page.html")

    generated_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    campaign_date = analysis.get("campaign_date", "")

    # Build per-solver contradiction tabs (all vs CPLEX only)
    _ref_method = "cplex"
    _solver_tabs: list[dict] = []
    for tab_mid in ["idol-bap-recommended", "gcg", "coluna"]:
        tab_contradictions = [
            c for c in report.get("contradictions", [])
            if _ref_method in {c.get("method_a", ""), c.get("method_b", "")}
            and tab_mid in {c.get("method_a", ""), c.get("method_b", "")}
        ]
        _solver_tabs.append({
            "method_id": tab_mid,
            "label": METHOD_NAMES.get(tab_mid, tab_mid),
            "n": len(tab_contradictions),
            "contradictions": tab_contradictions,
        })

    ongoing   = analysis.get("ongoing", False)
    n_found   = analysis.get("n_found", 0)
    n_planned = analysis.get("n_planned", analysis.get("denominator", 0))
    n_methods = analysis.get("n_methods", 1)

    # Compute extra vars for the new overview dashboard
    n_errors = sum(r["n_error"] for r in summary_rows
                   if "idol-bap" in r["method_id"]) if summary_rows else 0
    idol_summary = [r for r in summary_rows if "idol-bap" in r["method_id"]]
    max_solved = max((r["n_solved"] for r in summary_rows), default=1) or 1

    # Resource profile from analysis JSON
    resource = analysis.get("resource_profile", {})
    solver_versions = analysis.get("solver_versions", {})


    shared_ctx = dict(
        **nav_context("milp", "branch-and-price"),
        has_data         = has_data,
        generated_at     = generated_at,
        campaign_date    = campaign_date,
        campaign_id      = campaign_id,
        idol_sha         = analysis.get("idol_sha", ""),
        idol_tag         = analysis.get("idol_tag"),
        denominator      = analysis.get("denominator", 0),
        methods          = analysis.get("methods", []),
        refs_campaign_id = refs_id,
        summary_rows     = summary_rows,
        idol_summary     = idol_summary,
        all_rows         = summary_rows,
        max_solved       = max_solved,
        n_errors         = n_errors,
        idol_n_contradictions = sum(1 for c in report.get("contradictions", [])
            if "idol-bap" in c.get("method_a","") or "idol-bap" in c.get("method_b","")),
        divs             = divs,
        scatter_pairs    = scatter_pairs,
        contradictions   = contradictions,
        perf_changes     = perf_changes,
        failures         = failures,
        n_contradictions = len(contradictions),
        solver_tabs      = _solver_tabs,
        inst_json        = inst_json,
        unique_statuses  = unique_statuses,
        unique_methods   = unique_methods,
        method_name      = main_method_name if has_data else method_name,
        ongoing               = ongoing,
        n_found               = n_found,
        n_planned             = n_planned,
        n_methods             = n_methods,
        has_version_comparison = analysis.get("has_version_comparison", False),
        resource         = resource,
        solver_versions  = solver_versions,
        config_labels    = analysis.get("config_labels", {}),
        cplex_version    = cplex_version,
    )

    html = tmpl.render(**shared_ctx)

    if dry_run:
        print(f"[DRY RUN] Would write {site_dir}/milp-branch-and-price.html")
        return

    # ── Write output ──────────────────────────────────────────────────────────
    site_dir.mkdir(parents=True, exist_ok=True)
    assets_dir = site_dir / "assets"
    assets_dir.mkdir(exist_ok=True)
    data_dir = site_dir / "data"
    data_dir.mkdir(exist_ok=True)

    (site_dir / "milp-branch-and-price.html").write_text(html, encoding="utf-8")

    # ── Other experiments and the section pages ───────────────────────────────
    status = {
        "milp-branch-and-price.html": ("idol %s%s, %s" % (analysis.get("idol_sha", "")[:12],
                                       " (%s)" % analysis["idol_tag"] if analysis.get("idol_tag") else "",
                                       campaign_date) if has_data else "No results yet."),
        "robust-flambard.html": flambard_site.render(env, results_dir, site_dir, generated_at,
                                                     nav_context("robust", "flambard")),
        "robust-subramanyam.html": subramanyam_site.render(env, results_dir, site_dir, generated_at,
                                                           nav_context("robust", "subramanyam")),
        "robust-lefebvre.html": lefebvre_site.render(env, results_dir, site_dir, generated_at,
                                                     nav_context("robust", "lefebvre")),
    }
    write_section_pages(env, site_dir, generated_at, status)

    # Bundle Plotly JS from the installed package, with CDN fallback stub.
    try:
        import plotly as _plotly
        plotly_js = Path(_plotly.__file__).parent / "package_data" / "plotly.min.js"
        if plotly_js.exists():
            shutil.copy(plotly_js, assets_dir / "plotly.min.js")
        else:
            _write_cdn_stub(assets_dir / "plotly.min.js")
    except Exception:
        _write_cdn_stub(assets_dir / "plotly.min.js")

    if analysis_path.exists():
        shutil.copy(analysis_path, data_dir / "analysis_latest.json")
    if contradiction_p.exists():
        shutil.copy(contradiction_p, data_dir / "contradiction_report.json")

    n_inst = len(inst_data)
    print(f"Site written to {site_dir}/index.html")
    if has_data:
        print(f"  Campaign: {campaign_id}  |  N={analysis.get('denominator', 0)}  "
              f"|  {n_inst} instance rows")
    else:
        print("  Empty landing page (no analysis data found).")


def _write_cdn_stub(path: Path) -> None:
    """Write a stub that loads Plotly from CDN, for environments without bundled JS."""
    path.write_text(
        "// plotly.min.js was not found in the installed plotly package.\n"
        "// Replace this file with the official plotly.min.js or\n"
        "// edit the <script> tag in index.html to use a CDN URL.\n",
        encoding="utf-8",
    )


# ── Entry point ───────────────────────────────────────────────────────────────

def main() -> None:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--results", default="results",
                   help="Directory containing results/ tree (default: results)")
    p.add_argument("--site",    default="site",
                   help="Output directory for the static site (default: site)")
    p.add_argument("--dry-run", action="store_true",
                   help="Print what would be written without writing anything")
    args = p.parse_args()

    build_site(
        results_dir=Path(args.results),
        site_dir=Path(args.site),
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
