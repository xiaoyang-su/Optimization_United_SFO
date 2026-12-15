# United Airlines SFO Domestic Aircraft Assignment

Can United lower estimated direct aircraft operating costs by switching aircraft types across its domestic routes from San Francisco? This project uses July 2025 departures to test that question. The main experiment preserves the historical number of flights on each route while meeting passenger and freight targets and respecting aircraft-hour budgets.

[Final project report (PDF)](docs/final_report.pdf)

## Project structure

| Path | Contents |
| --- | --- |
| `docs/` | Final report and dashboard guide |
| `presentation/` | Project slides and timed video script |
| `data/` | BTS source data and filtered United extracts |
| `results/` | Saved optimization results and scenario plots |
| `web/` | Dashboard interface and assets |
| `optimize.py` | Gurobi model and command-line runner |
| `web_app.py` | Local dashboard server and optimization API |

## Run the optimizer

Run these commands from the project directory in a Python environment with a working Gurobi license. The required BTS CSV files are included in `data/`. To download fresh copies, run `python download_data.py`.

```powershell
python -m pip install -r requirements.txt "gurobipy>=12,<14"
python optimize.py
python optimize.py --freight-factor 0.8 --out results/freight_downside
python optimize.py --flexible --coverage 0.70 0.80 0.90 --freight-target 0 --fleet-factor 0.8 --out results/flexible
```

### Run the dashboard

The local dashboard lets you change constraints, run Gurobi, and compare cost, service, and aircraft assignments across scenarios.

```powershell
python -m pip install -r requirements-web.txt
python -B -m uvicorn web_app:app --host 127.0.0.1 --port 8000 --ws none
```

Open [the dashboard](http://127.0.0.1:8000). For more details, see the [dashboard guide](docs/dashboard.md).

## Data and model

The T-100 Domestic Segment data provides July 2025 departures, seats, passenger trips, freight carried, airborne time, and gate-to-gate time. The model filters for United-operated scheduled passenger service from SFO with at least one performed departure. It ranks routes by historical passenger trips, selects the top 10 by default, and considers the aircraft types actually flown on each route. For each route and aircraft type, it divides totals by performed departures to estimate seats, freight, and hours per flight. [BTS T-100 Domestic Segment](https://www.transtats.bts.gov/DL_SelectFields.aspx?QO_fu146_anzr=Nv4+Pn44vr45&gnoyr_VQ=GEE)

Form 41 Schedule P-5.2 provides third-quarter 2025 operating expenses and airborne hours. For each United domestic passenger aircraft type, the model divides operating expense in thousands of dollars by airborne hours in thousands to obtain dollars per airborne hour. It joins the two sources on `AIRCRAFT_TYPE` and multiplies the cost rate by average airborne hours to estimate cost per flight. [BTS Form 41 Schedule P-5.2](https://www.transtats.bts.gov/Fields.asp?gnoyr_VQ=FMK)

`t100_domestic_2025_07.csv` and `p52_2025_q3.csv` contain the original BTS extracts. The two `ua_` CSV files contain corresponding United subsets for inspection.

Gurobi chooses integer flight counts for each eligible route and aircraft type. It minimizes the sum of flight count times estimated cost per flight. Integer passenger variables are capped by historical route demand and by the assigned seats at the default 95% utilization cap. Each aircraft type has a gate-to-gate block-hour budget based on its historical hours across the selected routes. Freight targets are set per route using historical freight carried per flight as a proxy.

| Mode | Flight counts | Passenger target |
| --- | --- | --- |
| Fixed frequency, the default | Preserve historical monthly flights on each route | At least 90% of historical passenger demand on each route by default |
| Flexible frequency, enabled with `--flexible` | Allow flight counts to change, with at least 31 monthly flights per selected route by default | Apply the chosen coverage target across the selected network |

The main experiment tests 0%, 80%, and 100% freight targets. The freight downside scenario reduces estimated freight per flight by 20% with `--freight-factor 0.8`. The flexible example reduces the block-hour budget by 20% with `--fleet-factor 0.8` and tests network passenger coverage targets of 70%, 80%, and 90% with no minimum freight requirement.

## Results

The historical schedule for the 10 routes included **2,472 departures**, **455,798 passenger trips**, and **$46.94 million** in estimated direct aircraft operating costs. The saved fixed-frequency runs all preserve the historical flight count on each route and meet the 90% route-level passenger target.

| Minimum freight per route | Network passenger coverage | Estimated cost | Savings vs. historical schedule |
| --- | ---: | ---: | ---: |
| 0% | 95.60% | $45.44M | 3.20% |
| 80% | 98.34% | $45.92M | 2.17% |
| 100% | 98.59% | $46.23M | 1.51% |

When estimated freight per flight falls by 20%, the 100% freight target becomes infeasible. The 80% target remains feasible, with estimated savings of 1.51%. [Fixed-frequency results](results/scenarios.csv), [freight downside results](results/freight_downside/scenarios.csv)

### Output files

| File | Contents |
| --- | --- |
| `baseline_routes.csv` | Historical flights, passengers, seats, load factors, and estimated costs by route |
| `model_inputs.csv` | Model coefficients by route and aircraft type |
| `aircraft_assignments.csv` | Recommended flight counts by route and aircraft type for feasible scenarios |
| `route_scenarios.csv` | Flights, passengers accommodated, expected freight, and estimated cost by route and scenario |
| `scenarios.csv` | Feasibility status for each scenario, plus network totals and MIP gap when a solution is available |
| `cost_service.png` | Chart comparing scenario costs with the historical baseline |

Gurobi has a 25-second time limit per scenario. If it reaches that limit with a feasible solution, the script validates the schedule and reports it with its MIP gap.

## Limitations

One month of observed segment traffic can include connecting passengers and reflects the seat supply at the time. Historical freight carried is a proxy for freight service. The cost estimates use quarterly average operating expenses, including depreciation. An operational schedule would also need to account for return legs, aircraft rotations, departure times, crew availability, and verified cargo capacity.

Sparse observations can drive large changes in the recommended aircraft mix. For example, at the 100% freight target, the saved solution increases aircraft type 622 on SFO–IAH from one historical flight to 225 recommended flights. Check whether that assignment could operate at scale and whether the freight and duration estimates from one historical flight would hold up.

## Presentation

- [Project slides](presentation/United%20SFO%20Project%20Presentation.pptx)
- [Timed video script](presentation/United%20SFO%20Video%20Script.docx)
