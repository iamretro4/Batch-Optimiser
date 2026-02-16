"""I/O handlers: load requirements & config, write schedule output."""

from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

from models import (
    Action,
    Batch,
    BatchConfig,
    FacilityOrder,
    FactoryConfig,
    ScheduleEntry,
)


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def load_requirements(path: str | Path) -> list[FacilityOrder]:
    """Load facility orders from a CSV or YAML file.

    CSV columns: facility_id, quantity_needed, test_start_date,
                 shipping_lead_time[, priority]
    """
    path = Path(path)
    if path.suffix in (".yaml", ".yml"):
        return _load_requirements_yaml(path)
    return _load_requirements_csv(path)


def _load_requirements_csv(path: Path) -> list[FacilityOrder]:
    df = pd.read_csv(path)
    orders: list[FacilityOrder] = []
    for _, row in df.iterrows():
        data: dict[str, Any] = {
            "facility_id": str(row["facility_id"]),
            "quantity_needed": int(row["quantity_needed"]),
            "test_start_date": str(row["test_start_date"]),
            "shipping_lead_time": int(row["shipping_lead_time"]),
        }
        if "priority" in row and pd.notna(row["priority"]):
            data["priority"] = int(row["priority"])
        orders.append(FacilityOrder(**data))
    return orders


def _load_requirements_yaml(path: Path) -> list[FacilityOrder]:
    with open(path) as f:
        data = yaml.safe_load(f)
    return [FacilityOrder(**item) for item in data["facilities"]]


def load_config(path: str | Path) -> BatchConfig:
    """Load optimiser configuration from a YAML file."""
    path = Path(path)
    with open(path) as f:
        raw = yaml.safe_load(f)

    # Support shorthand single-factory config
    if "factories" not in raw:
        factory = FactoryConfig(
            factory_id=raw.get("factory_id", "FACTORY_1"),
            manufacturing_lead_time=raw["manufacturing_lead_time"],
            max_batch_size=raw["max_batch_size"],
        )
        return BatchConfig(
            factories=[factory],
            safety_margin=raw.get("safety_margin", 3),
            max_batch_window=raw.get("max_batch_window", 7),
            alpha=raw.get("alpha", 0.7),
        )

    factories = [FactoryConfig(**fc) for fc in raw["factories"]]
    return BatchConfig(
        factories=factories,
        safety_margin=raw.get("safety_margin", 3),
        max_batch_window=raw.get("max_batch_window", 7),
        alpha=raw.get("alpha", 0.7),
    )


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def batches_to_schedule(
    batches: list[Batch],
    orders: list[FacilityOrder],
) -> list[ScheduleEntry]:
    """Expand batches into a flat list of schedule entries."""
    entries: list[ScheduleEntry] = []
    for batch in batches:
        # Manufacturing start
        entries.append(
            ScheduleEntry(
                date=batch.mfg_start,
                action=Action.MFG_START,
                batch_id=batch.batch_id,
                destination=batch.factory_id,
                quantity=batch.total_quantity,
            )
        )
        # Manufacturing complete
        entries.append(
            ScheduleEntry(
                date=batch.mfg_end,
                action=Action.MFG_COMPLETE,
                batch_id=batch.batch_id,
                destination=batch.factory_id,
                quantity=batch.total_quantity,
            )
        )
        # Per-facility ship + arrive
        for idx in batch.order_indices:
            order = orders[idx]
            fid = order.facility_id
            ship_date = batch.ship_dates.get(fid, batch.mfg_end)
            arrive_date = batch.arrive_dates.get(
                fid,
                ship_date + dt.timedelta(days=order.shipping_lead_time),
            )
            entries.append(
                ScheduleEntry(
                    date=ship_date,
                    action=Action.SHIP,
                    batch_id=batch.batch_id,
                    destination=fid,
                    quantity=order.quantity_needed,
                )
            )
            entries.append(
                ScheduleEntry(
                    date=arrive_date,
                    action=Action.ARRIVE,
                    batch_id=batch.batch_id,
                    destination=fid,
                    quantity=order.quantity_needed,
                )
            )
    # Sort chronologically, then by action ordering
    action_order = {
        Action.MFG_START: 0,
        Action.MFG_COMPLETE: 1,
        Action.SHIP: 2,
        Action.ARRIVE: 3,
    }
    entries.sort(key=lambda e: (e.date, action_order[e.action], e.batch_id))
    return entries


def write_schedule(
    entries: list[ScheduleEntry],
    path: str | Path,
) -> None:
    """Write schedule entries to a CSV file."""
    path = Path(path)
    with open(path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Date", "Action", "Batch_ID", "Destination", "Quantity"])
        for e in entries:
            writer.writerow([
                e.date.isoformat(),
                e.action.value,
                e.batch_id,
                e.destination,
                e.quantity,
            ])
