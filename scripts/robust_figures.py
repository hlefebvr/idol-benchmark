"""
Figures of the robust experiment pages (flambard_site.py, subramanyam_site.py).

Each figure takes the methods' display as {method: (label, color, dash)}.
Axes with a wide range start on a log scale and have a Log / Linear toggle;
the toggle also sets the axis range, which is given in log10 units for a
log axis.
"""

import math

import plotly.graph_objects as go
import plotly.io as pio

LAYOUT = dict(template="plotly_white", height=420, margin=dict(l=60, r=20, t=60, b=50),
              font=dict(family="Fira Sans, system-ui, sans-serif", size=12),
              legend=dict(orientation="h", y=-0.2))


def div(fig):
    return pio.to_html(fig, full_html=False, include_plotlyjs=False, default_width="100%",
                       config={"displaylogo": False, "responsive": True})


def scale_toggle(fig, axes, log_range=None, linear_range=None):
    """Log / Linear buttons for the given axes ("xaxis", "yaxis"); log first and active."""
    def args(kind, value_range):
        update = {}
        for axis in axes:
            update[axis + ".type"] = kind
            if value_range:
                update[axis + ".range"] = list(value_range)
            else:
                update[axis + ".autorange"] = True
        return [update]
    fig.update_layout(updatemenus=[dict(
        type="buttons", direction="left", showactive=True, active=0,
        buttons=[dict(label="Log", method="relayout", args=args("log", log_range)),
                 dict(label="Linear", method="relayout", args=args("linear", linear_range))],
        x=1.0, y=1.02, xanchor="right", yanchor="bottom",
        bgcolor="#f8f8f8", bordercolor="#ccc", font=dict(size=11), pad={"t": 0, "r": 0},
    )])
    for axis in axes:
        fig.layout[axis].type = "log"
        if log_range:
            fig.layout[axis].range = list(log_range)


def ecdf_figure(rows_by_method, display, n_cases, value, is_solved, title, x_title, x_max=None):
    """ECDF over the n_cases of the denominator: only solved cases are events."""
    fig = go.Figure()
    for method, rows in rows_by_method.items():
        label, color, dash = display[method]
        xs = sorted(v for v in (value(r) for r in rows if is_solved(r)) if v is not None)
        fig.add_trace(go.Scatter(
            x=xs, y=[(i + 1) / n_cases for i in range(len(xs))], mode="lines",
            line=dict(shape="hv", color=color, dash=dash),
            name="%s (%d/%d)" % (label, len(xs), n_cases),
            hovertemplate="%{x:.4g}<br>%{y:.1%} of cases<extra>" + label + "</extra>"))
    fig.update_layout(title=title, xaxis_title=x_title, yaxis_title="fraction of cases",
                      yaxis=dict(range=[0, 1.02], tickformat=".0%"), **LAYOUT)
    if x_max:
        scale_toggle(fig, ["xaxis"], (math.log10(0.01), math.log10(x_max)), (0, x_max))
    else:
        scale_toggle(fig, ["xaxis"])
    return fig


def gap_figure(rows_by_method, display, n_cases, is_solved, relative_gap):
    """ECDF of the final relative gap over all cases with both bounds; solved cases have gap 0."""
    fig = go.Figure()
    for method, rows in rows_by_method.items():
        label, color, dash = display[method]
        gaps = sorted(g for g in (0.0 if is_solved(r) else relative_gap(r) for r in rows) if g is not None)
        fig.add_trace(go.Scatter(
            x=[max(g, 1e-7) for g in gaps], y=[(i + 1) / n_cases for i in range(len(gaps))],
            mode="lines", line=dict(shape="hv", color=color, dash=dash),
            name="%s (%d with bounds)" % (label, len(gaps)),
            hovertemplate="gap ≤ %{x:.2e}<br>%{y:.1%} of cases<extra>" + label + "</extra>"))
    fig.update_layout(title="Final relative gap",
                      xaxis_title="(upper − lower bound) / max(|upper|, 1), solved = 0 (shown at 1e-7)",
                      yaxis_title="fraction of cases", yaxis=dict(range=[0, 1.02], tickformat=".0%"), **LAYOUT)
    scale_toggle(fig, ["xaxis"])
    return fig


def scatter_figure(points_by_group, title, x_title, y_title, limit):
    """Paired solve times, unsolved at the time limit. points_by_group:
    {group: (symbol, [(x, y, hover text)])}."""
    fig = go.Figure()
    for group, (symbol, points) in points_by_group.items():
        fig.add_trace(go.Scatter(x=[p[0] for p in points], y=[p[1] for p in points], mode="markers",
                                 name=group, text=[p[2] for p in points],
                                 marker=dict(symbol=symbol, size=7, opacity=0.7),
                                 hovertemplate="%{text}<br>%{x:.3g} s vs %{y:.3g} s<extra></extra>"))
    fig.add_trace(go.Scatter(x=[0.01, limit], y=[0.01, limit], mode="lines", showlegend=False,
                             line=dict(color="#94A3B8", dash="dot"), hoverinfo="skip"))
    fig.update_layout(title=title, xaxis_title=x_title, yaxis_title=y_title, **LAYOUT)
    scale_toggle(fig, ["xaxis", "yaxis"], (-2, math.log10(limit) + 0.1), (0, limit * 1.05))
    return fig
