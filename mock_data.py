"""Synthetic data generator for testing the Batch Logistics Optimizer."""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import random
import sys
from pathlib import Path

# Realistic facility locations with typical shipping lead times from a
# central factory (e.g. Shenzhen, China)
FACILITY_POOL = [
    ("FAC_US_WEST", 18),    # Los Angeles
    ("FAC_US_EAST", 25),    # New York
    ("FAC_EU_WEST", 22),    # Rotterdam
    ("FAC_EU_EAST", 28),    # Warsaw
    ("FAC_JP_TOKYO", 7),    # Tokyo
    ("FAC_KR_SEOUL", 5),    # Seoul
    ("FAC_AU_SYD", 14),     # Sydney
    ("FAC_IN_MUM", 12),     # Mumbai
    ("FAC_BR_SAO", 35),     # Sao Paulo
    ("FAC_ZA_JHB", 30),     # Johannesburg
    ("FAC_SG_SIN", 4),      # Singapore
    ("FAC_UK_LON", 24),     # London
]


def generate_requirements(
    num_facilities: int = 8,
    scenario: str = "normal",
    seed: int | None = None,
    base_date: dt.date | None = None,
) -> list[dict]:
    """Generate a list of facility requirement dicts.

    Scenarios
    ---------
    normal      : Spread-out deadlines, moderate quantities.
    tight       : All deadlines clustered within a narrow window.
    overlapping : Half the facilities share the exact same deadline.
    mixed       : Combination of tight and relaxed deadlines.
    """
    if seed is not None:
        random.seed(seed)

    if base_date is None:
        base_date = dt.date.today() + dt.timedelta(days=90)

    # Pick random facilities (with replacement if num > pool)
    facilities = []
    for i in range(num_facilities):
        fac_id, ship_lt = random.choice(FACILITY_POOL)
        # Append index to avoid duplicate IDs
        facilities.append((f"{fac_id}_{i + 1:02d}", ship_lt))

    records: list[dict] = []

    for fac_id, ship_lt in facilities:
        qty = random.randint(5, 50)
        priority = random.randint(1, 5)

        if scenario == "tight":
            offset = random.randint(0, 5)
        elif scenario == "overlapping":
            offset = 0 if random.random() < 0.5 else random.randint(15, 40)
        elif scenario == "mixed":
            offset = random.choice([0, 0, 3, 7, 20, 35, 60])
        else:  # normal
            offset = random.randint(10, 60)

        test_date = base_date + dt.timedelta(days=offset)

        # Slightly jitter shipping lead time (±2 days)
        ship_lt = max(1, ship_lt + random.randint(-2, 2))

        records.append(
            {
                "facility_id": fac_id,
                "quantity_needed": qty,
                "test_start_date": test_date.isoformat(),
                "shipping_lead_time": ship_lt,
                "priority": priority,
            }
        )

    return records


def write_requirements_csv(records: list[dict], path: str | Path) -> None:
    """Write generated requirements to a CSV file."""
    path = Path(path)
    fieldnames = [
        "facility_id",
        "quantity_needed",
        "test_start_date",
        "shipping_lead_time",
        "priority",
    ]
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate mock facility requirements for the optimizer."
    )
    parser.add_argument(
        "-n", "--num-facilities", type=int, default=8,
        help="Number of facilities to generate (default: 8)",
    )
    parser.add_argument(
        "-s", "--scenario",
        choices=["normal", "tight", "overlapping", "mixed"],
        default="normal",
        help="Scenario type (default: normal)",
    )
    parser.add_argument(
        "--seed", type=int, default=None,
        help="Random seed for reproducibility",
    )
    parser.add_argument(
        "-o", "--output", type=str, default="requirements.csv",
        help="Output CSV path (default: requirements.csv)",
    )
    parser.add_argument(
        "--base-date", type=str, default=None,
        help="Base test date (ISO format, default: today + 90 days)",
    )

    args = parser.parse_args()
    base = dt.date.fromisoformat(args.base_date) if args.base_date else None

    records = generate_requirements(
        num_facilities=args.num_facilities,
        scenario=args.scenario,
        seed=args.seed,
        base_date=base,
    )
    write_requirements_csv(records, args.output)
    print(f"Generated {len(records)} facility requirements -> {args.output}")
    print(f"Scenario: {args.scenario}, Seed: {args.seed}")


if __name__ == "__main__":
    main()
