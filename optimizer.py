"""Core optimisation engine: backward scheduling + batch grouping (ILP & greedy)."""

from __future__ import annotations

import datetime as dt
import math
from typing import Literal

import pulp

from models import Batch, BatchConfig, FacilityOrder


# ---------------------------------------------------------------------------
# 1. Backward Scheduling
# ---------------------------------------------------------------------------

def backward_schedule(
    orders: list[FacilityOrder],
    config: BatchConfig,
) -> list[FacilityOrder]:
    """Compute Latest Allowable Manufacturing Start Date (LAMSD) per order.

    Mutates orders in-place *and* returns them for convenience.
    """
    mfg_lead = config.default_factory.manufacturing_lead_time
    margin = config.safety_margin

    for order in orders:
        order.latest_ship_date = order.test_start_date - dt.timedelta(days=margin)
        order.latest_mfg_done = order.latest_ship_date - dt.timedelta(
            days=order.shipping_lead_time
        )
        order.lamsd = order.latest_mfg_done - dt.timedelta(days=mfg_lead)

    return orders


# ---------------------------------------------------------------------------
# 2. ILP Batch Optimiser (PuLP)
# ---------------------------------------------------------------------------

def optimize_ilp(
    orders: list[FacilityOrder],
    config: BatchConfig,
) -> list[Batch]:
    """Integer Linear Programming formulation for optimal batching.

    Minimises  alpha * num_batches  +  (1 - alpha) * total_risk_penalty
    subject to capacity and deadline constraints.
    """
    n = len(orders)
    if n == 0:
        return []

    factory = config.default_factory
    max_bs = factory.max_batch_size
    mfg_lead = factory.manufacturing_lead_time

    # Upper bound on number of possible batches = number of orders
    J = n
    # Reference date for linearising dates
    ref_date = min(o.lamsd for o in orders if o.lamsd is not None)  # type: ignore[arg-type]

    def days_from_ref(d: dt.date) -> int:
        return (d - ref_date).days

    lamsd_days = [days_from_ref(o.lamsd) for o in orders]  # type: ignore[arg-type]
    quantities = [o.quantity_needed for o in orders]

    # Big-M: span of all LAMSDs + generous buffer
    M = max(lamsd_days) - min(lamsd_days) + 1000

    prob = pulp.LpProblem("BatchOptimizer", pulp.LpMinimize)

    # Decision variables
    x = pulp.LpVariable.dicts(
        "x", ((i, j) for i in range(n) for j in range(J)), cat="Binary"
    )
    y = pulp.LpVariable.dicts("y", range(J), cat="Binary")
    # mfg_start for batch j (days from ref)
    s = pulp.LpVariable.dicts(
        "s", range(J), lowBound=0, cat="Continuous"
    )
    # risk penalty (slack deficit) for batch j
    r = pulp.LpVariable.dicts(
        "r", range(J), lowBound=0, cat="Continuous"
    )

    # Objective
    alpha = config.alpha
    prob += (
        alpha * pulp.lpSum(y[j] for j in range(J))
        + (1 - alpha) * pulp.lpSum(r[j] for j in range(J))
    )

    for i in range(n):
        # Each order assigned to exactly one batch
        prob += pulp.lpSum(x[i, j] for j in range(J)) == 1

    for j in range(J):
        # Capacity constraint
        prob += (
            pulp.lpSum(quantities[i] * x[i, j] for i in range(n)) <= max_bs * y[j]
        )

        # Linking: can only assign to activated batch
        for i in range(n):
            prob += x[i, j] <= y[j]

        # Batch start must be <= LAMSD of every assigned order
        for i in range(n):
            prob += s[j] <= lamsd_days[i] + M * (1 - x[i, j])

        # Risk penalty: r[j] >= (s[j] - min_lamsd_in_batch) is hard to express
        # directly. We approximate: r[j] >= s[j] - lamsd[i] + M*(1-x[i,j])
        # won't work because we want the *gap* to be small. Instead we linearise
        # risk as:  r[j] >= 1 - (lamsd[i] - s[j]) / safety_margin  per assigned order
        # Re-arranged: r[j] * safety_margin >= safety_margin - lamsd[i] + s[j] - M*(1-x[i,j])
        if config.safety_margin > 0:
            sm = config.safety_margin
            for i in range(n):
                prob += (
                    r[j] * sm
                    >= sm - lamsd_days[i] + s[j] - M * (1 - x[i, j])
                )

    # Symmetry-breaking: activate batches in order
    for j in range(1, J):
        prob += y[j] <= y[j - 1]

    # Solve
    prob.solve(pulp.PULP_CBC_CMD(msg=0, timeLimit=60))

    if prob.status != pulp.constants.LpStatusOptimal:
        # Fall back to greedy if ILP doesn't find optimal
        return optimize_greedy(orders, config)

    # Extract solution
    batches: list[Batch] = []
    for j in range(J):
        if pulp.value(y[j]) is None or pulp.value(y[j]) < 0.5:
            continue
        assigned = [i for i in range(n) if pulp.value(x[i, j]) > 0.5]  # type: ignore[operator]
        if not assigned:
            continue

        start_days = int(round(pulp.value(s[j])))  # type: ignore[arg-type]
        mfg_start = ref_date + dt.timedelta(days=start_days)
        mfg_end = mfg_start + dt.timedelta(days=mfg_lead)

        total_qty = sum(orders[i].quantity_needed for i in assigned)

        # Partial-batch shipping: each facility ships as late as possible
        ship_dates: dict[str, dt.date] = {}
        arrive_dates: dict[str, dt.date] = {}
        for i in assigned:
            o = orders[i]
            # Ship so that it arrives by (test_start_date - safety_margin)
            latest_ship = o.latest_ship_date  # type: ignore[assignment]
            # But can't ship before mfg is done
            ship_d = max(mfg_end, latest_ship) if latest_ship else mfg_end  # type: ignore[type-var]
            ship_dates[o.facility_id] = ship_d
            arrive_dates[o.facility_id] = ship_d + dt.timedelta(
                days=o.shipping_lead_time
            )

        batches.append(
            Batch(
                batch_id=f"B{len(batches) + 1:03d}",
                factory_id=factory.factory_id,
                order_indices=assigned,
                total_quantity=total_qty,
                mfg_start=mfg_start,
                mfg_end=mfg_end,
                ship_dates=ship_dates,
                arrive_dates=arrive_dates,
            )
        )

    return batches


# ---------------------------------------------------------------------------
# 3. Greedy Heuristic
# ---------------------------------------------------------------------------

def optimize_greedy(
    orders: list[FacilityOrder],
    config: BatchConfig,
) -> list[Batch]:
    """Greedy first-fit-decreasing batching sorted by LAMSD."""
    if not orders:
        return []

    factory = config.default_factory
    max_bs = factory.max_batch_size
    mfg_lead = factory.manufacturing_lead_time
    window = config.max_batch_window

    # Sort indices by LAMSD ascending (tightest first)
    indexed = sorted(
        range(len(orders)),
        key=lambda i: orders[i].lamsd or dt.date.max,
    )

    batches: list[Batch] = []
    current_indices: list[int] = []
    current_qty = 0
    current_min_lamsd: dt.date | None = None
    current_max_lamsd: dt.date | None = None

    def _flush() -> None:
        nonlocal current_indices, current_qty, current_min_lamsd, current_max_lamsd
        if not current_indices:
            return
        assert current_min_lamsd is not None
        mfg_start = current_min_lamsd
        mfg_end = mfg_start + dt.timedelta(days=mfg_lead)

        ship_dates: dict[str, dt.date] = {}
        arrive_dates: dict[str, dt.date] = {}
        for i in current_indices:
            o = orders[i]
            ship_d = max(mfg_end, o.latest_ship_date) if o.latest_ship_date else mfg_end  # type: ignore[type-var]
            ship_dates[o.facility_id] = ship_d
            arrive_dates[o.facility_id] = ship_d + dt.timedelta(
                days=o.shipping_lead_time
            )

        batches.append(
            Batch(
                batch_id=f"B{len(batches) + 1:03d}",
                factory_id=factory.factory_id,
                order_indices=list(current_indices),
                total_quantity=current_qty,
                mfg_start=mfg_start,
                mfg_end=mfg_end,
                ship_dates=ship_dates,
                arrive_dates=arrive_dates,
            )
        )
        current_indices = []
        current_qty = 0
        current_min_lamsd = None
        current_max_lamsd = None

    for idx in indexed:
        order = orders[idx]
        lamsd = order.lamsd
        assert lamsd is not None
        qty = order.quantity_needed

        # Check if adding this order would bust the batch
        would_exceed_capacity = (current_qty + qty) > max_bs
        would_exceed_window = (
            current_min_lamsd is not None
            and abs((lamsd - current_min_lamsd).days) > window
        )

        if current_indices and (would_exceed_capacity or would_exceed_window):
            _flush()

        current_indices.append(idx)
        current_qty += qty
        if current_min_lamsd is None or lamsd < current_min_lamsd:
            current_min_lamsd = lamsd
        if current_max_lamsd is None or lamsd > current_max_lamsd:
            current_max_lamsd = lamsd

    _flush()
    return batches


# ---------------------------------------------------------------------------
# 4. Dispatcher
# ---------------------------------------------------------------------------

def _count_batches(batches: list[Batch]) -> int:
    return len(batches)


def optimize(
    orders: list[FacilityOrder],
    config: BatchConfig,
    method: Literal["ilp", "greedy", "auto"] = "auto",
) -> list[Batch]:
    """Run the selected optimisation method.

    'auto' runs both ILP and greedy, returning whichever uses fewer batches
    (ties broken by total slack).
    """
    if method == "ilp":
        return optimize_ilp(orders, config)
    if method == "greedy":
        return optimize_greedy(orders, config)

    # Auto: run both, pick better
    greedy_result = optimize_greedy(orders, config)
    try:
        ilp_result = optimize_ilp(orders, config)
    except Exception:
        return greedy_result

    if _count_batches(ilp_result) <= _count_batches(greedy_result):
        return ilp_result
    return greedy_result
