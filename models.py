"""Pydantic data models for the Global Batch Logistics Optimizer."""

from __future__ import annotations

import datetime as dt
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class Action(str, Enum):
    """Schedule action types."""
    MFG_START = "MFG_START"
    MFG_COMPLETE = "MFG_COMPLETE"
    SHIP = "SHIP"
    ARRIVE = "ARRIVE"


# ---------------------------------------------------------------------------
# Input models
# ---------------------------------------------------------------------------

class FacilityOrder(BaseModel):
    """A single facility's hardware requirement."""

    facility_id: str = Field(..., description="Unique facility identifier")
    quantity_needed: int = Field(..., gt=0, description="Units required")
    test_start_date: dt.date = Field(..., description="Hard deadline: testing begins")
    shipping_lead_time: int = Field(
        ..., gt=0, description="Days from factory to this facility"
    )
    priority: int = Field(
        default=3, ge=1, le=5, description="1 (low) – 5 (critical)"
    )

    # Computed during backward scheduling
    latest_ship_date: Optional[dt.date] = Field(
        default=None, description="Last allowable ship date"
    )
    latest_mfg_done: Optional[dt.date] = Field(
        default=None, description="Last allowable manufacturing completion"
    )
    lamsd: Optional[dt.date] = Field(
        default=None,
        description="Latest Allowable Manufacturing Start Date",
    )

    @field_validator("test_start_date", mode="before")
    @classmethod
    def parse_date(cls, v: str | dt.date) -> dt.date:
        if isinstance(v, str):
            return dt.date.fromisoformat(v)
        return v


class FactoryConfig(BaseModel):
    """Configuration for a single factory."""

    factory_id: str = Field(default="FACTORY_1")
    manufacturing_lead_time: int = Field(
        ..., gt=0, description="Days to manufacture a batch"
    )
    max_batch_size: int = Field(
        ..., gt=0, description="Maximum units per batch"
    )


class BatchConfig(BaseModel):
    """Global optimiser configuration."""

    factories: list[FactoryConfig] = Field(
        ..., min_length=1, description="Available factories"
    )
    safety_margin: int = Field(
        default=3, ge=0, description="Buffer days for customs / failures"
    )
    max_batch_window: int = Field(
        default=7,
        ge=0,
        description="Max LAMSD spread (days) within a single batch (greedy)",
    )
    alpha: float = Field(
        default=0.7,
        ge=0.0,
        le=1.0,
        description="Weight: batch-count minimisation vs. slack maximisation",
    )

    # Convenience property for single-factory setups
    @property
    def default_factory(self) -> FactoryConfig:
        return self.factories[0]


# ---------------------------------------------------------------------------
# Output models
# ---------------------------------------------------------------------------

class Batch(BaseModel):
    """A manufacturing batch grouping one or more facility orders."""

    batch_id: str
    factory_id: str
    order_indices: list[int] = Field(
        ..., description="Indices into the orders list"
    )
    total_quantity: int = 0
    mfg_start: dt.date
    mfg_end: dt.date
    # facility_id -> ship_date
    ship_dates: dict[str, dt.date] = Field(default_factory=dict)
    # facility_id -> arrive_date
    arrive_dates: dict[str, dt.date] = Field(default_factory=dict)


class ScheduleEntry(BaseModel):
    """One row of the output schedule."""

    date: dt.date
    action: Action
    batch_id: str
    destination: str
    quantity: int


class BatchRisk(BaseModel):
    """Risk assessment for a single batch."""

    batch_id: str
    min_slack_days: int
    risk_score: float = Field(ge=0.0, le=1.0)


class ScheduleRisk(BaseModel):
    """Overall schedule risk assessment."""

    overall_risk: float = Field(ge=0.0, le=1.0)
    batch_risks: list[BatchRisk]
    infeasible_orders: list[str] = Field(
        default_factory=list,
        description="Facility IDs whose LAMSD is in the past",
    )
