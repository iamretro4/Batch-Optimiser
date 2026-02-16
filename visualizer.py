"""Gantt chart visualisation using Plotly."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import plotly.graph_objects as go

from models import Batch, BatchConfig, FacilityOrder


def build_gantt(
    batches: list[Batch],
    orders: list[FacilityOrder],
    config: BatchConfig,
) -> go.Figure:
    """Build an interactive Gantt chart of the manufacturing & shipping schedule.

    Rows   = Batches (labelled by Batch ID)
    Colours:
      - Blue   : Manufacturing window
      - Green   : Shipping window (per destination)
      - Orange  : Safety buffer zone
    Vertical red dashed lines = test_start_date deadlines
    """
    fig = go.Figure()

    batch_labels = [b.batch_id for b in batches]
    # Reverse so first batch is at top
    y_map = {bid: idx for idx, bid in enumerate(reversed(batch_labels))}

    # Collect all deadlines for vertical lines
    deadlines: dict[str, dt.date] = {}
    for o in orders:
        deadlines[o.facility_id] = o.test_start_date

    bar_height = 0.35

    for batch in batches:
        y = y_map[batch.batch_id]

        # --- Manufacturing bar (blue) ---
        fig.add_trace(
            go.Bar(
                x=[_day_span(batch.mfg_start, batch.mfg_end)],
                y=[y],
                base=[_to_ts(batch.mfg_start)],
                orientation="h",
                marker_color="royalblue",
                name="Manufacturing",
                legendgroup="mfg",
                showlegend=(batch == batches[0]),
                width=bar_height * 2,
                hovertemplate=(
                    f"<b>{batch.batch_id}</b> MFG<br>"
                    f"Start: {batch.mfg_start}<br>"
                    f"End: {batch.mfg_end}<br>"
                    f"Qty: {batch.total_quantity}<extra></extra>"
                ),
            )
        )

        # --- Shipping bars (green, per destination) ---
        for i, idx in enumerate(batch.order_indices):
            order = orders[idx]
            fid = order.facility_id
            ship_d = batch.ship_dates.get(fid, batch.mfg_end)
            arrive_d = batch.arrive_dates.get(
                fid,
                ship_d + dt.timedelta(days=order.shipping_lead_time),
            )
            # Offset vertically so multiple shipments don't overlap
            y_offset = y + (i - len(batch.order_indices) / 2) * 0.08

            fig.add_trace(
                go.Bar(
                    x=[_day_span(ship_d, arrive_d)],
                    y=[y_offset],
                    base=[_to_ts(ship_d)],
                    orientation="h",
                    marker_color="mediumseagreen",
                    name="Shipping",
                    legendgroup="ship",
                    showlegend=(batch == batches[0] and i == 0),
                    width=bar_height * 0.6,
                    hovertemplate=(
                        f"<b>{batch.batch_id}</b> -> {fid}<br>"
                        f"Ship: {ship_d}<br>"
                        f"Arrive: {arrive_d}<br>"
                        f"Qty: {order.quantity_needed}<extra></extra>"
                    ),
                )
            )

            # --- Safety buffer (orange, from arrive to test_start_date) ---
            if arrive_d < order.test_start_date:
                fig.add_trace(
                    go.Bar(
                        x=[_day_span(arrive_d, order.test_start_date)],
                        y=[y_offset],
                        base=[_to_ts(arrive_d)],
                        orientation="h",
                        marker_color="orange",
                        opacity=0.5,
                        name="Buffer",
                        legendgroup="buffer",
                        showlegend=(batch == batches[0] and i == 0),
                        width=bar_height * 0.4,
                        hovertemplate=(
                            f"<b>{batch.batch_id}</b> buffer for {fid}<br>"
                            f"Arrive: {arrive_d}<br>"
                            f"Deadline: {order.test_start_date}<br>"
                            f"Buffer: {(order.test_start_date - arrive_d).days}d"
                            f"<extra></extra>"
                        ),
                    )
                )

    # --- Deadline vertical lines ---
    unique_deadlines = sorted(set(deadlines.values()))
    y_max = len(batch_labels)
    for dl in unique_deadlines:
        dl_ts = _to_ts(dl)
        # Use add_shape + add_annotation for Plotly 6.x compatibility
        fig.add_shape(
            type="line",
            x0=dl_ts, x1=dl_ts,
            y0=-0.5, y1=y_max - 0.5,
            line=dict(color="red", width=1.5, dash="dash"),
            xref="x", yref="y",
        )
        fig.add_annotation(
            x=dl_ts,
            y=y_max - 0.5,
            text=f"Deadline {dl.isoformat()}",
            showarrow=False,
            font=dict(size=9, color="red"),
            yshift=12,
        )

    # Layout
    fig.update_layout(
        title="Global Batch Logistics Schedule",
        xaxis_title="Date",
        yaxis=dict(
            tickvals=list(range(len(batch_labels))),
            ticktext=list(reversed(batch_labels)),
            title="Batch",
        ),
        barmode="overlay",
        height=max(350, 80 * len(batches) + 150),
        xaxis_type="date",
        legend=dict(
            orientation="h",
            yanchor="bottom",
            y=1.02,
            xanchor="right",
            x=1,
        ),
        template="plotly_white",
    )

    return fig


def save_gantt(
    fig: go.Figure,
    html_path: str | Path | None = "gantt.html",
    png_path: str | Path | None = None,
) -> None:
    """Save the Gantt figure to HTML and optionally PNG."""
    if html_path:
        fig.write_html(str(html_path), include_plotlyjs="cdn")
    if png_path:
        try:
            fig.write_image(str(png_path), width=1400, height=600, scale=2)
        except Exception as exc:
            from rich.console import Console
            Console().print(
                f"[yellow]Could not export PNG (kaleido may not be installed): {exc}[/yellow]"
            )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _to_ts(d: dt.date) -> str:
    """Convert a date to an ISO timestamp string for Plotly."""
    return dt.datetime.combine(d, dt.time()).isoformat()


def _day_span(start: dt.date, end: dt.date) -> float:
    """Milliseconds between two dates (for bar width in Plotly)."""
    delta = end - start
    return delta.days * 86_400_000  # ms per day
