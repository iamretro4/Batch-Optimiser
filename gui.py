"""Streamlit GUI for the Global Batch Logistics Optimizer."""

from __future__ import annotations

import datetime as dt
import io
import csv
from pathlib import Path

import pandas as pd
import streamlit as st

from io_handlers import (
    batches_to_schedule,
    load_config,
    load_requirements,
)
from models import BatchConfig, Batch, FacilityOrder, FactoryConfig, ScheduleEntry
from mock_data import generate_requirements, write_requirements_csv
from optimizer import backward_schedule, optimize
from risk import score_batch, score_schedule
from visualizer import build_gantt

# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="Batch Logistics Optimizer",
    page_icon="🏭",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------------------------------------------------------------------
# Custom CSS
# ---------------------------------------------------------------------------
st.markdown("""
<style>
    .risk-low { color: #28a745; font-weight: bold; font-size: 1.8rem; }
    .risk-med { color: #ffc107; font-weight: bold; font-size: 1.8rem; }
    .risk-high { color: #dc3545; font-weight: bold; font-size: 1.8rem; }
    .metric-card {
        background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
        padding: 1.2rem;
        border-radius: 0.75rem;
        color: white;
        text-align: center;
    }
    .metric-card h3 { margin: 0; font-size: 0.9rem; opacity: 0.85; }
    .metric-card p { margin: 0.3rem 0 0 0; font-size: 1.8rem; font-weight: 700; }
</style>
""", unsafe_allow_html=True)


def _risk_class(score: float) -> str:
    if score < 0.3:
        return "risk-low"
    if score < 0.7:
        return "risk-med"
    return "risk-high"


def _risk_label(score: float) -> str:
    if score < 0.3:
        return "LOW"
    if score < 0.7:
        return "MEDIUM"
    return "HIGH"


def _schedule_to_csv_bytes(entries: list[ScheduleEntry]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Date", "Action", "Batch_ID", "Destination", "Quantity"])
    for e in entries:
        writer.writerow([
            e.date.isoformat(), e.action.value,
            e.batch_id, e.destination, e.quantity,
        ])
    return buf.getvalue().encode("utf-8")


# ---------------------------------------------------------------------------
# Sidebar — Configuration
# ---------------------------------------------------------------------------
st.sidebar.title("⚙️ Configuration")

st.sidebar.subheader("Factory Settings")
factory_id = st.sidebar.text_input("Factory ID", value="FACTORY_SZ")
mfg_lead = st.sidebar.slider(
    "Manufacturing Lead Time (days)", 1, 60, 14,
    help="Days to manufacture a single batch",
)
max_batch = st.sidebar.slider(
    "Max Batch Size (units)", 10, 500, 100,
    help="Maximum units per manufacturing run",
)

st.sidebar.subheader("Global Parameters")
safety_margin = st.sidebar.slider(
    "Safety Margin (days)", 0, 30, 5,
    help="Buffer days for customs / hardware failures",
)
max_batch_window = st.sidebar.slider(
    "Max Batch Window (days)", 1, 30, 10,
    help="Maximum LAMSD spread within a greedy batch",
)
alpha = st.sidebar.slider(
    "Alpha (batch vs. slack weight)", 0.0, 1.0, 0.7, 0.05,
    help="0 = maximise slack, 1 = minimise batch count",
)
method = st.sidebar.selectbox(
    "Optimisation Method",
    ["auto", "ilp", "greedy"],
    help="'auto' runs both and picks the best result",
)

st.sidebar.divider()
what_if = st.sidebar.checkbox(
    "Run What-If (safety_margin=0)",
    help="Compare risk with and without the safety buffer",
)

# Build config from sidebar
config = BatchConfig(
    factories=[
        FactoryConfig(
            factory_id=factory_id,
            manufacturing_lead_time=mfg_lead,
            max_batch_size=max_batch,
        )
    ],
    safety_margin=safety_margin,
    max_batch_window=max_batch_window,
    alpha=alpha,
)

# ---------------------------------------------------------------------------
# Main area — Header
# ---------------------------------------------------------------------------
st.title("🏭 Global Batch Logistics Optimizer")
st.markdown(
    "Upload facility requirements or generate mock data, then run the "
    "optimizer to produce a manufacturing & shipping schedule."
)

# ---------------------------------------------------------------------------
# Data input tabs
# ---------------------------------------------------------------------------
tab_upload, tab_generate, tab_default = st.tabs([
    "📁 Upload CSV", "🎲 Generate Mock Data", "📋 Use Default Data",
])

orders: list[FacilityOrder] | None = None
input_df: pd.DataFrame | None = None

with tab_upload:
    uploaded = st.file_uploader(
        "Upload a requirements CSV",
        type=["csv"],
        help="Columns: facility_id, quantity_needed, test_start_date, shipping_lead_time [, priority]",
    )
    if uploaded is not None:
        input_df = pd.read_csv(uploaded)
        st.dataframe(input_df, use_container_width=True)

with tab_generate:
    col1, col2, col3 = st.columns(3)
    with col1:
        gen_n = st.number_input("Number of facilities", 2, 50, 10)
    with col2:
        gen_scenario = st.selectbox("Scenario", ["normal", "tight", "overlapping", "mixed"])
    with col3:
        gen_seed = st.number_input("Random seed", 0, 99999, 42)

    gen_base = st.date_input(
        "Base test date",
        value=dt.date.today() + dt.timedelta(days=90),
    )

    if st.button("Generate Data", type="secondary"):
        records = generate_requirements(
            num_facilities=int(gen_n),
            scenario=gen_scenario,
            seed=int(gen_seed),
            base_date=gen_base,
        )
        input_df = pd.DataFrame(records)
        st.session_state["generated_df"] = input_df

    if "generated_df" in st.session_state:
        input_df = st.session_state["generated_df"]
        st.dataframe(input_df, use_container_width=True)

with tab_default:
    default_path = Path("requirements.csv")
    if default_path.exists():
        input_df_default = pd.read_csv(default_path)
        st.dataframe(input_df_default, use_container_width=True)
        if st.button("Use this data", type="secondary"):
            input_df = input_df_default
            st.session_state["use_default"] = True
    else:
        st.warning("No `requirements.csv` found in the working directory.")

if "use_default" in st.session_state and input_df is None:
    input_df = pd.read_csv("requirements.csv")

# ---------------------------------------------------------------------------
# Parse orders from dataframe
# ---------------------------------------------------------------------------
if input_df is not None:
    try:
        order_list: list[FacilityOrder] = []
        for _, row in input_df.iterrows():
            data = {
                "facility_id": str(row["facility_id"]),
                "quantity_needed": int(row["quantity_needed"]),
                "test_start_date": str(row["test_start_date"]),
                "shipping_lead_time": int(row["shipping_lead_time"]),
            }
            if "priority" in row and pd.notna(row.get("priority")):
                data["priority"] = int(row["priority"])
            order_list.append(FacilityOrder(**data))
        orders = order_list
    except Exception as exc:
        st.error(f"Failed to parse orders: {exc}")
        orders = None

# ---------------------------------------------------------------------------
# Run optimiser
# ---------------------------------------------------------------------------
st.divider()

if orders is not None:
    if st.button("🚀 Run Optimizer", type="primary", use_container_width=True):
        with st.spinner("Running backward scheduling & batch optimization..."):
            # Backward schedule
            orders = backward_schedule(orders, config)

            # Check feasibility
            today = dt.date.today()
            infeasible = [o for o in orders if o.lamsd and o.lamsd < today]
            if infeasible:
                st.warning(
                    f"⚠️ {len(infeasible)} order(s) have LAMSD in the past "
                    f"and may not be achievable."
                )

            # Optimise
            batches = optimize(orders, config, method=method)
            risk = score_schedule(batches, orders, config)
            entries = batches_to_schedule(batches, orders)

            # Store in session state
            st.session_state["results"] = {
                "batches": batches,
                "orders": orders,
                "risk": risk,
                "entries": entries,
                "config": config,
            }

            # What-if
            if what_if:
                zero_cfg = config.model_copy(update={"safety_margin": 0})
                orders_zero = backward_schedule(
                    [o.model_copy() for o in orders], zero_cfg
                )
                batches_zero = optimize(orders_zero, zero_cfg, method=method)
                risk_zero = score_schedule(batches_zero, orders_zero, zero_cfg)
                st.session_state["whatif"] = {
                    "risk": risk_zero,
                    "batches": batches_zero,
                }

# ---------------------------------------------------------------------------
# Display results
# ---------------------------------------------------------------------------
if "results" in st.session_state:
    res = st.session_state["results"]
    batches: list[Batch] = res["batches"]
    orders: list[FacilityOrder] = res["orders"]
    risk = res["risk"]
    entries: list[ScheduleEntry] = res["entries"]
    cfg: BatchConfig = res["config"]

    st.divider()
    st.header("Results")

    # ---- Metrics row ----
    m1, m2, m3, m4 = st.columns(4)
    with m1:
        st.markdown(
            f'<div class="metric-card"><h3>Total Batches</h3>'
            f'<p>{len(batches)}</p></div>',
            unsafe_allow_html=True,
        )
    with m2:
        total_qty = sum(b.total_quantity for b in batches)
        st.markdown(
            f'<div class="metric-card"><h3>Total Units</h3>'
            f'<p>{total_qty}</p></div>',
            unsafe_allow_html=True,
        )
    with m3:
        rc = _risk_class(risk.overall_risk)
        rl = _risk_label(risk.overall_risk)
        st.markdown(
            f'<div class="metric-card"><h3>Overall Risk</h3>'
            f'<p class="{rc}">{risk.overall_risk:.1%} {rl}</p></div>',
            unsafe_allow_html=True,
        )
    with m4:
        facilities_served = set()
        for b in batches:
            for idx in b.order_indices:
                facilities_served.add(orders[idx].facility_id)
        st.markdown(
            f'<div class="metric-card"><h3>Facilities Served</h3>'
            f'<p>{len(facilities_served)}</p></div>',
            unsafe_allow_html=True,
        )

    st.markdown("")

    # ---- What-if comparison ----
    if "whatif" in st.session_state:
        wf = st.session_state["whatif"]
        delta = wf["risk"].overall_risk - risk.overall_risk
        st.subheader("What-If Analysis (safety_margin = 0)")
        wc1, wc2, wc3 = st.columns(3)
        with wc1:
            st.metric("Current Risk", f"{risk.overall_risk:.1%}")
        with wc2:
            st.metric("Without Buffer", f"{wf['risk'].overall_risk:.1%}")
        with wc3:
            st.metric("Risk Delta", f"{delta:+.1%}")
        st.divider()

    # ---- Gantt Chart ----
    st.subheader("📊 Schedule Gantt Chart")
    fig = build_gantt(batches, orders, cfg)
    fig.update_layout(height=max(400, 100 * len(batches) + 150))
    st.plotly_chart(fig, use_container_width=True)

    # ---- Batch details ----
    st.subheader("📦 Batch Details")

    batch_data = []
    for br, batch in zip(risk.batch_risks, batches):
        destinations = ", ".join(
            orders[i].facility_id for i in batch.order_indices
        )
        batch_data.append({
            "Batch": batch.batch_id,
            "Factory": batch.factory_id,
            "Qty": batch.total_quantity,
            "Mfg Start": batch.mfg_start.isoformat(),
            "Mfg End": batch.mfg_end.isoformat(),
            "Destinations": destinations,
            "Min Slack (d)": br.min_slack_days,
            "Risk": f"{br.risk_score:.1%}",
        })
    batch_df = pd.DataFrame(batch_data)
    st.dataframe(batch_df, use_container_width=True, hide_index=True)

    # ---- Full Schedule ----
    st.subheader("📅 Full Schedule")

    sched_data = []
    for e in entries:
        sched_data.append({
            "Date": e.date.isoformat(),
            "Action": e.action.value,
            "Batch ID": e.batch_id,
            "Destination": e.destination,
            "Quantity": e.quantity,
        })
    sched_df = pd.DataFrame(sched_data)
    st.dataframe(sched_df, use_container_width=True, hide_index=True)

    # ---- LAMSD Breakdown ----
    with st.expander("🔍 Backward Scheduling Details (LAMSD)"):
        lamsd_data = []
        for o in orders:
            lamsd_data.append({
                "Facility": o.facility_id,
                "Qty": o.quantity_needed,
                "Priority": o.priority,
                "Test Date": o.test_start_date.isoformat(),
                "Ship LT (d)": o.shipping_lead_time,
                "Latest Ship": o.latest_ship_date.isoformat() if o.latest_ship_date else "-",
                "Latest Mfg Done": o.latest_mfg_done.isoformat() if o.latest_mfg_done else "-",
                "LAMSD": o.lamsd.isoformat() if o.lamsd else "-",
            })
        st.dataframe(pd.DataFrame(lamsd_data), use_container_width=True, hide_index=True)

    # ---- Downloads ----
    st.subheader("📥 Downloads")
    dl1, dl2 = st.columns(2)
    with dl1:
        csv_bytes = _schedule_to_csv_bytes(entries)
        st.download_button(
            "⬇️ Download schedule.csv",
            data=csv_bytes,
            file_name="schedule.csv",
            mime="text/csv",
            use_container_width=True,
        )
    with dl2:
        gantt_html = fig.to_html(include_plotlyjs="cdn")
        st.download_button(
            "⬇️ Download Gantt Chart (HTML)",
            data=gantt_html.encode("utf-8"),
            file_name="gantt.html",
            mime="text/html",
            use_container_width=True,
        )

else:
    st.info(
        "👆 Load facility requirements using one of the tabs above, "
        "then click **Run Optimizer**."
    )
