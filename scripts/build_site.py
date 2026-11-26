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
import shutil
import sys
from pathlib import Path
from typing import Optional

import jinja2
import plotly.graph_objects as go
import plotly.io as pio

sys.path.insert(0, str(Path(__file__).parent.parent))
from analysis.schema import read_results_csv, Status

BENCHMARK = "milp/striplib"
REPO_ROOT = Path(__file__).parent.parent

# Consistent color and display-name mapping for the five benchmark methods.
METHOD_COLORS = {
    "cplex":                "#1f77b4",
    "gcg":                  "#ff7f0e",
    "coluna":               "#2ca02c",
    "idol-bap-bare":        "#d62728",
    "idol-bap-recommended": "#9467bd",
}
METHOD_NAMES = {
    "cplex":                "CPLEX (direct)",
    "gcg":                  "GCG",
    "coluna":               "Coluna.jl",
    "idol-bap-bare":        "idol B&P (bare)",
    "idol-bap-recommended": "idol B&P (recommended)",
}
DEFAULT_COLOR = "#7f7f7f"


def method_color(mid: str) -> str:
    return METHOD_COLORS.get(mid, DEFAULT_COLOR)


def method_name(mid: str) -> str:
    return METHOD_NAMES.get(mid, mid)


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
             x_scale: float = 1.0, x_unit: str = "") -> go.Figure:
    """
    Build an ECDF step-function figure.

    x_scale: multiply raw x values (e.g. 1/(1024**2) to convert bytes→MiB).
    x_unit:  label suffix appended to the xlabel from ecdf_data.
    """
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

        name = method_name(mid)
        color = method_color(mid)

        if not xs_raw:
            fig.add_trace(go.Scatter(
                x=[], y=[], mode="lines", name=name,
                line=dict(color=color, width=2), showlegend=True,
            ))
            continue

        # Prepend a sentinel at x=1e-3 (1 ms) so the step starts from y=0.
        # On log scale this appears at the left edge; on linear it's invisible.
        x_plot = [1e-3 * x_scale] + xs_raw
        y_plot = [0.0] + ys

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
            name=name, line=dict(color=color, width=2),
            hovertemplate=hover,
        ))

    # Dotted reference line at y = 1.0
    fig.add_hline(y=1.0, line=dict(dash="dot", color="#bbb", width=1))

    axis_type = "log" if default_log else "linear"
    fig.update_layout(
        **_BASE_LAYOUT,
        title=dict(text=title, font=dict(size=14)),
        xaxis=dict(title=xlabel, type=axis_type, gridcolor="#f0f0f0"),
        yaxis=dict(
            title=f"Fraction of {denom} instances",
            range=[0, 1.08],
            gridcolor="#f0f0f0",
        ),
        updatemenus=_scale_buttons("xaxis", default_log=default_log),
    )
    return fig


# ── Gap distribution violin ────────────────────────────────────────────────────

def gap_violin_fig(gap_data: dict) -> go.Figure:
    fig = go.Figure()
    data = gap_data.get("data", {})

    for mid in sorted(data):
        d     = data[mid]
        gaps  = d.get("valid_gaps", [])
        n_opt = d.get("n_optimal", 0)
        n_inf = d.get("n_infeasible", 0)
        n_no  = d.get("n_no_valid_gap", 0)
        name  = method_name(mid)
        color = method_color(mid)

        if not gaps:
            continue

        fig.add_trace(go.Violin(
            x=[name] * len(gaps),
            y=gaps,
            name=name,
            line_color=color,
            fillcolor=color,
            opacity=0.55,
            box_visible=True,
            meanline_visible=True,
            points="all" if len(gaps) <= 60 else "outliers",
            hovertemplate=(
                f"<b>{name}</b><br>"
                "Gap: %{y:.6g}<br>"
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
        updatemenus=_scale_buttons("yaxis", default_log=False),
        violingap=0.25, violingroupgap=0.0,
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

    na, nb = method_name(ma), method_name(mb)
    fig = go.Figure()

    def _trace(subset, label, color, symbol, opacity=0.65):
        if not subset:
            return
        fig.add_trace(go.Scatter(
            x=[p["x"] for p in subset],
            y=[p["y"] for p in subset],
            mode="markers",
            name=label,
            marker=dict(size=6, color=color, symbol=symbol, opacity=opacity),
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
    eps = 0.5
    fig.add_trace(go.Scatter(
        x=[eps, cap], y=[eps, cap],
        mode="lines", line=dict(color="#ddd", dash="dash", width=1),
        showlegend=False, hoverinfo="none",
    ))

    fig.update_layout(
        **_BASE_LAYOUT,
        title=dict(text=f"Paired Wall Time — {na} vs {nb}", font=dict(size=14)),
        xaxis=dict(title=f"{na} (s)", type="log", gridcolor="#f0f0f0"),
        yaxis=dict(title=f"{nb} (s)", type="log", gridcolor="#f0f0f0"),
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

    fig.update_layout(
        **_BASE_LAYOUT,
        title=dict(text="Release Evolution — Solved Fraction", font=dict(size=14)),
        xaxis=dict(title="Revision (tag or SHA)", gridcolor="#f0f0f0"),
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

    # ── Build figures ─────────────────────────────────────────────────────────
    divs: dict[str, str] = {}
    scatter_pairs: list[dict] = []

    if has_data:
        divs["ecdf_time"] = to_div(ecdf_fig(
            analysis.get("ecdf_time", {}),
            "ECDF — Wall Time", default_log=True,
        ))
        divs["ecdf_nodes"] = to_div(ecdf_fig(
            analysis.get("ecdf_nodes", {}),
            "ECDF — B&B Nodes", default_log=True,
        ))
        divs["ecdf_bp"] = to_div(ecdf_fig(
            analysis.get("ecdf_bp_iterations", {}),
            "ECDF — B&P Master Iterations", default_log=True,
        ))
        # Memory: convert bytes → MiB for display
        mem_data = analysis.get("ecdf_memory", {})
        import copy
        mem_copy = copy.deepcopy(mem_data)
        for c in mem_copy.get("curves", {}).values():
            c["x"] = [v / (1024 ** 2) for v in c.get("x", [])]
        divs["ecdf_memory"] = to_div(ecdf_fig(
            mem_copy,
            "ECDF — Peak Memory", default_log=False, x_unit="Peak memory (MiB)",
        ))

        divs["gap"] = to_div(gap_violin_fig(analysis.get("gap_distribution", {})))
        divs["evolution"] = to_div(evolution_fig(analysis.get("release_evolution", [])))

        for sc in analysis.get("paired_scatter_time", []):
            ma, mb = sc["method_a"], sc["method_b"]
            pair_id = f"{ma}__vs__{mb}"
            scatter_pairs.append({
                "id":          pair_id,
                "label":       f"{method_name(ma)} vs {method_name(mb)}",
                "div":         to_div(scatter_fig(sc)),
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
                "method":         method_name(mid),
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

    for r in instance_rows_raw:
        statuses_seen.add(r.status)
        methods_seen.add(r.method_id)
        t  = round(r.wall_time_s, 3) if r.wall_time_s is not None else None
        g  = round(r.relative_gap, 6) if r.relative_gap is not None else None
        inst_data.append({
            "instance_id": r.instance_id,
            "method_id":   r.method_id,
            "method":      method_name(r.method_id),
            "status":      r.status,
            "termination": r.termination,
            "wall_time_s": t,
            "nodes":       r.nodes,
            "gap":         g,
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
    ecdf_bp_excluded = analysis.get("ecdf_bp_iterations", {}).get("excluded_reason", {})

    html = tmpl.render(
        has_data         = has_data,
        generated_at     = generated_at,
        campaign_id      = campaign_id,
        idol_sha         = analysis.get("idol_sha", ""),
        idol_tag         = analysis.get("idol_tag"),
        denominator      = analysis.get("denominator", 0),
        methods          = analysis.get("methods", []),
        refs_campaign_id = refs_id,
        summary_rows     = summary_rows,
        divs             = divs,
        scatter_pairs    = scatter_pairs,
        ecdf_bp_excluded = ecdf_bp_excluded,
        contradictions   = contradictions,
        perf_changes     = perf_changes,
        failures         = failures,
        n_contradictions = len(contradictions),
        inst_json        = inst_json,
        unique_statuses  = unique_statuses,
        unique_methods   = unique_methods,
        method_name      = method_name,
    )

    if dry_run:
        print(f"[DRY RUN] Would write {site_dir}/index.html")
        return

    # ── Write output ──────────────────────────────────────────────────────────
    site_dir.mkdir(parents=True, exist_ok=True)
    assets_dir = site_dir / "assets"
    assets_dir.mkdir(exist_ok=True)
    data_dir = site_dir / "data"
    data_dir.mkdir(exist_ok=True)

    (site_dir / "index.html").write_text(html, encoding="utf-8")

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
