"""Risk scoring engine with colour-coded CLI output via rich."""

from __future__ import annotations

import datetime as dt

from rich.console import Console
from rich.table import Table
from rich.text import Text

from models import Batch, BatchConfig, BatchRisk, FacilityOrder, ScheduleRisk

console = Console()


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def score_batch(
    batch: Batch,
    orders: list[FacilityOrder],
    config: BatchConfig,
) -> BatchRisk:
    """Compute risk score for a single batch.

    risk_score = max(0, 1 - min_slack / safety_margin)
    """
    safety = config.safety_margin
    min_slack = float("inf")

    for idx in batch.order_indices:
        order = orders[idx]
        if order.lamsd is None:
            continue
        slack = (order.lamsd - batch.mfg_start).days
        if slack < min_slack:
            min_slack = slack

    if min_slack == float("inf"):
        min_slack = 0

    min_slack_int = int(min_slack)

    if safety > 0:
        risk = max(0.0, 1.0 - min_slack_int / safety)
    else:
        risk = 0.0 if min_slack_int >= 0 else 1.0

    return BatchRisk(
        batch_id=batch.batch_id,
        min_slack_days=min_slack_int,
        risk_score=round(risk, 3),
    )


def score_schedule(
    batches: list[Batch],
    orders: list[FacilityOrder],
    config: BatchConfig,
) -> ScheduleRisk:
    """Compute overall schedule risk (quantity-weighted average)."""
    batch_risks: list[BatchRisk] = []
    total_qty = 0
    weighted_sum = 0.0

    # Detect infeasible orders (LAMSD in the past)
    today = dt.date.today()
    infeasible: list[str] = []
    for o in orders:
        if o.lamsd is not None and o.lamsd < today:
            infeasible.append(o.facility_id)

    for batch in batches:
        br = score_batch(batch, orders, config)
        batch_risks.append(br)
        qty = batch.total_quantity
        weighted_sum += br.risk_score * qty
        total_qty += qty

    overall = weighted_sum / total_qty if total_qty > 0 else 0.0

    return ScheduleRisk(
        overall_risk=round(overall, 3),
        batch_risks=batch_risks,
        infeasible_orders=infeasible,
    )


# ---------------------------------------------------------------------------
# CLI presentation
# ---------------------------------------------------------------------------

def _risk_colour(score: float) -> str:
    if score < 0.3:
        return "green"
    if score < 0.7:
        return "yellow"
    return "red"


def _risk_label(score: float) -> str:
    if score < 0.3:
        return "LOW"
    if score < 0.7:
        return "MEDIUM"
    return "HIGH"


def print_risk_summary(
    risk: ScheduleRisk,
    batches: list[Batch],
    orders: list[FacilityOrder],
) -> None:
    """Print a colour-coded risk summary to the terminal."""
    console.print()

    # Infeasible orders warning
    if risk.infeasible_orders:
        console.print(
            "[bold red]WARNING: The following facilities have infeasible "
            "schedules (LAMSD is already in the past):[/bold red]"
        )
        for fid in risk.infeasible_orders:
            console.print(f"  - {fid}", style="red")
        console.print()

    # Overall risk
    colour = _risk_colour(risk.overall_risk)
    label = _risk_label(risk.overall_risk)
    console.print(
        f"[bold]Overall Schedule Risk:[/bold]  "
        f"[bold {colour}]{risk.overall_risk:.1%} ({label})[/bold {colour}]"
    )
    console.print()

    # Per-batch table
    table = Table(title="Batch Risk Breakdown", show_lines=True)
    table.add_column("Batch", style="bold")
    table.add_column("Factory")
    table.add_column("Qty", justify="right")
    table.add_column("Mfg Start")
    table.add_column("Mfg End")
    table.add_column("Destinations")
    table.add_column("Min Slack (d)", justify="right")
    table.add_column("Risk Score", justify="right")

    for br, batch in zip(risk.batch_risks, batches):
        rc = _risk_colour(br.risk_score)
        destinations = ", ".join(
            orders[i].facility_id for i in batch.order_indices
        )
        table.add_row(
            batch.batch_id,
            batch.factory_id,
            str(batch.total_quantity),
            batch.mfg_start.isoformat(),
            batch.mfg_end.isoformat(),
            destinations,
            str(br.min_slack_days),
            Text(f"{br.risk_score:.1%}", style=f"bold {rc}"),
        )

    console.print(table)
    console.print()
