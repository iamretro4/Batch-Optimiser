# Global Batch Logistics Optimizer

A Python-based tool that takes global testing requirements and outputs a manufacturing and shipping schedule minimising **Beta Risk** (through optimal batching) while meeting hard facility deadlines.

## Quick Start

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Run with the included sample data
python main.py

# 3. View outputs
#    - schedule.csv   : full manufacturing & shipping schedule
#    - gantt.html     : interactive Gantt chart (open in browser)
#    - CLI            : colour-coded risk summary
```

## How It Works

### Backward Scheduling

For each facility order the optimizer works backwards from the test deadline:

```
test_start_date
  - safety_margin           -> latest_ship_date
  - shipping_lead_time      -> latest_mfg_done
  - manufacturing_lead_time -> LAMSD (Latest Allowable Mfg Start Date)
```

### Batch Optimisation

Orders are grouped into the fewest batches possible without missing any LAMSD.
Two methods are available:

| Method   | Description                                               |
|----------|-----------------------------------------------------------|
| `ilp`    | Integer Linear Program (PuLP/CBC) — optimal but slower    |
| `greedy` | First-fit-decreasing heuristic — fast, near-optimal       |
| `auto`   | Runs both and picks the solution with fewer batches       |

### Risk Scoring

Each batch receives a risk score between 0.0 (safe) and 1.0 (critical):

```
risk = max(0, 1 - min_slack / safety_margin)
```

The overall score is a quantity-weighted average across all batches.

## Usage

```bash
python main.py [OPTIONS]
```

| Flag                  | Default            | Description                              |
|-----------------------|--------------------|------------------------------------------|
| `-r, --requirements`  | `requirements.csv` | Facility requirements file (CSV or YAML) |
| `-c, --config`        | `config.yaml`      | Optimizer configuration                  |
| `-m, --method`        | `auto`             | `ilp`, `greedy`, or `auto`               |
| `-o, --output`        | `schedule.csv`     | Output schedule CSV                      |
| `--gantt`             | `gantt.html`       | Output Gantt chart (HTML)                |
| `--gantt-png`         | *(none)*           | Also export Gantt as PNG                 |
| `--no-gantt`          |                    | Skip Gantt chart generation              |
| `--what-if`           |                    | Run what-if analysis (safety_margin=0)   |
| `-v, --verbose`       |                    | Show LAMSD diagnostics                   |

## Generating Mock Data

```bash
python mock_data.py --num-facilities 12 --scenario tight --seed 42 -o test_reqs.csv
```

Scenarios: `normal`, `tight`, `overlapping`, `mixed`.

## Configuration (`config.yaml`)

```yaml
factories:
  - factory_id: FACTORY_SZ
    manufacturing_lead_time: 14
    max_batch_size: 100

safety_margin: 5
max_batch_window: 10
alpha: 0.7
```

- **safety_margin**: Buffer days for customs / hardware failures.
- **max_batch_window**: Maximum LAMSD spread (days) within a greedy batch.
- **alpha**: ILP objective weight (0 = maximise slack, 1 = minimise batch count).

## Output Files

### `schedule.csv`

| Date       | Action       | Batch_ID | Destination | Quantity |
|------------|-------------|----------|-------------|----------|
| 2026-04-24 | MFG_START   | B001     | FACTORY_SZ  | 18       |
| 2026-05-08 | MFG_COMPLETE| B001     | FACTORY_SZ  | 18       |
| 2026-05-08 | SHIP        | B001     | FAC_JP_TOKYO| 10       |

### `gantt.html`

Interactive Plotly chart with:
- **Blue bars**: Manufacturing windows
- **Green bars**: Shipping windows (per destination)
- **Orange bars**: Safety buffer zones
- **Red dashed lines**: Test start deadlines

## Project Structure

```
TSL/
├── main.py           # CLI entry point
├── optimizer.py      # Backward scheduling + ILP/greedy batching
├── risk.py           # Risk scoring engine + CLI display
├── visualizer.py     # Plotly Gantt chart
├── models.py         # Pydantic data models
├── io_handlers.py    # CSV/YAML I/O
├── mock_data.py      # Test data generator
├── config.yaml       # Default configuration
├── requirements.csv  # Sample facility data
└── requirements.txt  # Python dependencies
```

## Requirements

- Python 3.11+
- Dependencies: pandas, pulp, plotly, pyyaml, pydantic, rich, kaleido
