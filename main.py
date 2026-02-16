#!/usr/bin/env python3
"""Global Batch Logistics Optimizer — CLI entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rich.console import Console

from io_handlers import (
    batches_to_schedule,
    load_config,
    load_requirements,
    write_schedule,
)
from models import BatchConfig
from optimizer import backward_schedule, optimize
from risk import print_risk_summary, score_schedule
from visualizer import build_gantt, save_gantt

console = Console()


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="batch-optimizer",
        description=(
            "Global Batch Logistics Optimizer — minimise beta risk through "
            "optimal manufacturing batching while meeting hard facility deadlines."
        ),
    )
    parser.add_argument(
        "-r", "--requirements",
        type=str,
        default="requirements.csv",
        help="Path to facility requirements CSV/YAML (default: requirements.csv)",
    )
    parser.add_argument(
        "-c", "--config",
        type=str,
        default="config.yaml",
        help="Path to optimizer config YAML (default: config.yaml)",
    )
    parser.add_argument(
        "-m", "--method",
        choices=["ilp", "greedy", "auto"],
        default="auto",
        help="Optimisation method (default: auto — picks the best result)",
    )
    parser.add_argument(
        "-o", "--output",
        type=str,
        default="schedule.csv",
        help="Output schedule CSV path (default: schedule.csv)",
    )
    parser.add_argument(
        "--gantt",
        type=str,
        default="gantt.html",
        help="Output Gantt chart HTML path (default: gantt.html)",
    )
    parser.add_argument(
        "--gantt-png",
        type=str,
        default=None,
        help="Optional: also export Gantt chart as PNG",
    )
    parser.add_argument(
        "--no-gantt",
        action="store_true",
        help="Skip Gantt chart generation",
    )
    parser.add_argument(
        "--what-if",
        action="store_true",
        help="Run a what-if analysis with safety_margin=0",
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Print detailed diagnostic output",
    )

    args = parser.parse_args()

    # ------------------------------------------------------------------
    # 1. Load data
    # ------------------------------------------------------------------
    req_path = Path(args.requirements)
    cfg_path = Path(args.config)

    if not req_path.exists():
        console.print(f"[red]Requirements file not found:[/red] {req_path}")
        sys.exit(1)
    if not cfg_path.exists():
        console.print(f"[red]Config file not found:[/red] {cfg_path}")
        sys.exit(1)

    orders = load_requirements(req_path)
    config = load_config(cfg_path)

    console.print(
        f"[bold]Loaded {len(orders)} facility orders, "
        f"{len(config.factories)} factory/ies[/bold]"
    )

    # ------------------------------------------------------------------
    # 2. Backward scheduling
    # ------------------------------------------------------------------
    orders = backward_schedule(orders, config)

    if args.verbose:
        console.print("\n[dim]Backward-scheduled LAMSD values:[/dim]")
        for o in orders:
            console.print(
                f"  {o.facility_id}: test={o.test_start_date}  "
                f"LAMSD={o.lamsd}  ship_lt={o.shipping_lead_time}d"
            )

    # ------------------------------------------------------------------
    # 3. Validate feasibility
    # ------------------------------------------------------------------
    import datetime as dt

    today = dt.date.today()
    infeasible = [o for o in orders if o.lamsd is not None and o.lamsd < today]
    if infeasible:
        console.print(
            f"\n[bold yellow]Warning:[/bold yellow] {len(infeasible)} order(s) "
            f"have LAMSD in the past — they may not be achievable."
        )
        for o in infeasible:
            console.print(
                f"  [yellow]{o.facility_id}[/yellow]: LAMSD={o.lamsd} "
                f"(test={o.test_start_date})"
            )

    # ------------------------------------------------------------------
    # 4. Optimise
    # ------------------------------------------------------------------
    console.print(f"\n[bold]Running optimiser (method={args.method})...[/bold]")
    batches = optimize(orders, config, method=args.method)
    console.print(
        f"[green]Optimisation complete:[/green] {len(batches)} batch(es) created."
    )

    # ------------------------------------------------------------------
    # 5. Risk scoring
    # ------------------------------------------------------------------
    risk = score_schedule(batches, orders, config)
    print_risk_summary(risk, batches, orders)

    # ------------------------------------------------------------------
    # 6. What-if analysis
    # ------------------------------------------------------------------
    if args.what_if:
        console.print("[bold]--- What-If Analysis (safety_margin=0) ---[/bold]")
        zero_config = config.model_copy(update={"safety_margin": 0})
        orders_zero = backward_schedule(
            [o.model_copy() for o in orders], zero_config
        )
        batches_zero = optimize(orders_zero, zero_config, method=args.method)
        risk_zero = score_schedule(batches_zero, orders_zero, zero_config)
        print_risk_summary(risk_zero, batches_zero, orders_zero)
        delta = risk_zero.overall_risk - risk.overall_risk
        console.print(
            f"Risk increase without safety margin: "
            f"[bold red]+{delta:.1%}[/bold red]\n"
        )

    # ------------------------------------------------------------------
    # 7. Write schedule CSV
    # ------------------------------------------------------------------
    entries = batches_to_schedule(batches, orders)
    write_schedule(entries, args.output)
    console.print(f"[green]Schedule written to[/green] {args.output}")

    # ------------------------------------------------------------------
    # 8. Gantt chart
    # ------------------------------------------------------------------
    if not args.no_gantt:
        fig = build_gantt(batches, orders, config)
        save_gantt(fig, html_path=args.gantt, png_path=args.gantt_png)
        console.print(f"[green]Gantt chart saved to[/green] {args.gantt}")

    console.print("\n[bold green]Done.[/bold green]")


if __name__ == "__main__":
    main()
