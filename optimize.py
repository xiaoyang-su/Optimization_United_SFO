"""Optimize United's July 2025 SFO domestic mainline departures."""
import argparse
from pathlib import Path

import gurobipy as gp
from gurobipy import GRB
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent


def load_inputs(top_routes):
    t100 = pd.read_csv(ROOT / "data/t100_domestic_2025_07.csv")
    p52 = pd.read_csv(ROOT / "data/p52_2025_q3.csv")
    sfo = t100.query("YEAR == 2025 and MONTH == 7 and ORIGIN == 'SFO' "
                    "and CLASS == 'F' and AIRCRAFT_CONFIG == 1 and DEPARTURES_PERFORMED > 0")
    united = sfo[sfo.UNIQUE_CARRIER.eq("UA")].copy()
    names = {"DEPARTURES_PERFORMED": "baseline_flights", "SEATS": "baseline_seats",
             "PASSENGERS": "baseline_pax", "FREIGHT": "baseline_freight_lb", "AIR_TIME": "air_minutes", "RAMP_TO_RAMP": "block_minutes"}
    united = united.rename(columns=names)
    demand = united.groupby("DEST").baseline_pax.sum().nlargest(top_routes)
    selected = united[united.DEST.isin(demand.index)]
    pairs = selected.groupby(["DEST", "AIRCRAFT_TYPE"], as_index=False)[list(names.values())].sum()
    for total, rate, divisor in [("baseline_seats", "seats_per_flight", 1),
                                 ("air_minutes", "air_hours_per_flight", 60),
                                 ("block_minutes", "block_hours_per_flight", 60)]:
        pairs[rate] = pairs[total] / pairs.baseline_flights / divisor
    costs = p52.query("YEAR == 2025 and QUARTER == 3 and UNIQUE_CARRIER == 'UA' "
                      "and REGION == 'D' and AIRCRAFT_CONFIG == 1").dropna(
                          subset=["TOT_AIR_OP_EXPENSES", "TOTAL_AIR_HOURS"])
    costs = costs.groupby("AIRCRAFT_TYPE")[["TOT_AIR_OP_EXPENSES", "TOTAL_AIR_HOURS"]].sum()
    costs["usd_per_air_hour"] = costs.TOT_AIR_OP_EXPENSES / costs.TOTAL_AIR_HOURS
    pairs = pairs.merge(costs[["usd_per_air_hour"]], on="AIRCRAFT_TYPE", how="left", validate="many_to_one")
    pairs["usd_per_flight"] = pairs.air_hours_per_flight * pairs.usd_per_air_hour
    columns = ["seats_per_flight", "air_hours_per_flight", "block_hours_per_flight", "usd_per_flight"]
    if not len(pairs) or not np.isfinite(pairs[columns]).all().all() or (pairs[columns] <= 0).any().any():
        raise ValueError("Missing or invalid aircraft capacity, duration, or cost.")
    market = sfo.groupby("DEST").PASSENGERS.sum().rename("all_carrier_pax")
    return pairs, demand, market


def optimize(pairs, demand, coverage, min_flights, load_factor, fleet_factor, fixed, freight_target, freight_factor):
    route_rows = pairs.groupby("DEST", sort=False).indices
    fleet_rows = pairs.groupby("AIRCRAFT_TYPE", sort=False).indices
    freight_per_flight = pairs.baseline_freight_lb / pairs.baseline_flights * freight_factor

    with gp.Env(params={"OutputFlag": 0}) as env, gp.Model("united_sfo", env=env) as model:
        model.Params.TimeLimit = 25
        model.Params.MIPGap = 0.0001
        model.Params.DualReductions = 0

        # Use row positions so each variable maps back to one observed route/aircraft pair.
        flight_vars = model.addVars(len(pairs), vtype=GRB.INTEGER, name="flights")
        served = model.addVars(demand.index.tolist(), ub=demand.to_dict(),
                               vtype=GRB.INTEGER, name="served_pax")
        model.setObjective(gp.quicksum(cost * flight_vars[row]
                                       for row, cost in enumerate(pairs.usd_per_flight)), GRB.MINIMIZE)

        for dest, route_demand in demand.items():
            rows = route_rows.get(dest, [])
            history = pairs.iloc[rows]
            route_flights = gp.quicksum(flight_vars[row] for row in rows)
            if fixed:
                model.addConstr(route_flights == history.baseline_flights.sum(),
                                name=f"fixed_frequency[{dest}]")
                model.addConstr(served[dest] >= np.ceil(coverage * route_demand),
                                name=f"route_coverage[{dest}]")
            else:
                model.addConstr(route_flights >= min_flights, name=f"min_frequency[{dest}]")

            route_freight = gp.quicksum(rate * flight_vars[row]
                                        for row, rate in zip(rows, freight_per_flight.iloc[rows]))
            model.addConstr(route_freight >= freight_target * history.baseline_freight_lb.sum(),
                            name=f"route_freight[{dest}]")
            route_seats = gp.quicksum(seats * flight_vars[row]
                                      for row, seats in zip(rows, history.seats_per_flight))
            model.addConstr(served[dest] <= load_factor * route_seats,
                            name=f"route_capacity[{dest}]")

        for aircraft, rows in fleet_rows.items():
            history = pairs.iloc[rows]
            used_hours = gp.quicksum(hours * flight_vars[row]
                                     for row, hours in zip(rows, history.block_hours_per_flight))
            historical_hours = (history.block_hours_per_flight * history.baseline_flights).sum()
            model.addConstr(used_hours <= fleet_factor * historical_hours,
                            name=f"fleet_hours[{aircraft}]")

        model.addConstr(served.sum() >= np.ceil(coverage * demand.sum()), name="network_coverage")
        model.optimize()
        status = model.Status
        if status == GRB.INFEASIBLE:
            return None
        if status not in (GRB.OPTIMAL, GRB.TIME_LIMIT) or model.SolCount == 0:
            raise RuntimeError(f"Gurobi ended with status {status} and no usable schedule.")
        solution = np.array([var.X for var in flight_vars.values()])
        gap = 0.0 if status == GRB.OPTIMAL and model.ObjVal == 0 else model.MIPGap

    flights = np.rint(solution).astype(int)
    if not np.allclose(flights, solution, atol=1e-5, rtol=0):
        raise RuntimeError("Solver returned nonintegral flights.")
    plan = pairs.assign(flights=flights)
    for metric, per_flight in [("seats", "seats_per_flight"),
                               ("block_hours", "block_hours_per_flight"), ("cost_usd", "usd_per_flight")]:
        plan[metric] = plan.flights * plan[per_flight]
    plan["freight_proxy_lb"] = plan.flights * plan.baseline_freight_lb / plan.baseline_flights * freight_factor
    routes = plan.groupby("DEST")[["flights", "seats", "block_hours", "cost_usd", "freight_proxy_lb"]].sum()
    historical_freight = plan.groupby("DEST").baseline_freight_lb.sum()
    routes["baseline_freight_lb"] = historical_freight
    if (routes.freight_proxy_lb + 1e-6 < freight_target * historical_freight).any():
        raise RuntimeError("Schedule failed freight validation.")
    if fixed and not routes.flights.eq(plan.groupby("DEST").baseline_flights.sum()).all():
        raise RuntimeError("Schedule changed a fixed route frequency.")
    # Report the maximum integer passenger count the recommended schedule could carry.
    demand = demand.reindex(routes.index)
    routes["accommodated_pax"] = np.minimum(demand, np.floor(routes.seats * load_factor + 1e-8)).astype(int)
    if ((fixed and (routes.accommodated_pax < np.ceil(coverage * demand)).any()) or
        (not fixed and (routes.flights < min_flights).any()) or
        routes.accommodated_pax.sum() < np.ceil(coverage * demand.sum())):
        raise RuntimeError("Schedule failed capacity or service validation.")
    used = plan.groupby("AIRCRAFT_TYPE").block_hours.sum()
    base = (plan.baseline_flights * plan.block_hours_per_flight).groupby(plan.AIRCRAFT_TYPE).sum()
    if (used > base * fleet_factor + 1e-6).any():
        raise RuntimeError("Schedule exceeded the aircraft-hour budget.")
    return plan, routes, gap


def plot_scenarios(summary, baseline_cost, output, flexible):
    solved = summary.loc[summary.status.eq("solved")]
    fig, ax = plt.subplots(figsize=(7, 4))
    if flexible:
        for freight, group in solved.groupby("freight_target"):
            ax.plot(100 * group.target, group.cost_usd / 1e6, "o-", label=f"{freight:.0%} freight target")
        ax.set_xlabel("Minimum network passenger coverage (%)")
    else:
        for target, group in solved.groupby("target"):
            ax.plot(100 * group.freight_target, group.cost_usd / 1e6, "o-", label=f"{target:.0%} passenger target")
        ax.set_xlabel("Minimum historical freight proxy per route (%)")
    ax.axhline(baseline_cost / 1e6, linestyle="--", label="Observed schedule")
    ax.set_ylabel("Estimated direct aircraft cost (USD millions)")
    ax.legend()
    ax.grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(output / "cost_service.png", dpi=160)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--top-routes", type=int, default=10)
    parser.add_argument("--min-flights", type=int, default=31)
    parser.add_argument("--load-factor", type=float, default=0.95)
    parser.add_argument("--fleet-factor", type=float, default=1.0)
    parser.add_argument("--coverage", type=float, nargs="+", default=[0.90])
    parser.add_argument("--freight-target", type=float, nargs="+", default=[0.0, 0.8, 1.0])
    parser.add_argument("--freight-factor", type=float, default=1.0)
    parser.add_argument("--flexible", action="store_true", help="Allow frequency changes at the same routes.")
    parser.add_argument("--out", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    if (args.top_routes < 1 or args.min_flights < 0 or args.fleet_factor <= 0
        or not 0 < args.load_factor <= 1 or any(not 0 < x <= 1 for x in args.coverage)
        or args.freight_factor <= 0 or any(not 0 <= x <= 1 for x in args.freight_target)):
        parser.error("Check routes, flights, load factor, fleet factor and coverage.")
    pairs, demand, market = load_inputs(args.top_routes)
    args.out.mkdir(parents=True, exist_ok=True)
    pairs.to_csv(args.out / "model_inputs.csv", index=False)
    baseline = pairs.assign(baseline_cost_usd=pairs.baseline_flights * pairs.usd_per_flight)
    baseline = baseline.groupby("DEST")[["baseline_cost_usd", "baseline_flights", "baseline_pax", "baseline_seats"]].sum()
    baseline = baseline.join(market)
    baseline["load_factor"] = baseline.baseline_pax / baseline.baseline_seats
    baseline.to_csv(args.out / "baseline_routes.csv")
    baseline_cost = baseline.baseline_cost_usd.sum()
    summary, schedules, route_summaries = [], [], []
    scenarios = [(p, f) for p in sorted(set(args.coverage)) for f in sorted(set(args.freight_target))]
    for coverage, freight in scenarios:
        result = optimize(pairs, demand, coverage, args.min_flights, args.load_factor, args.fleet_factor,
                          not args.flexible, freight, args.freight_factor)
        if result is None:
            summary.append(dict(target=coverage, freight_target=freight, status="infeasible"))
            continue
        plan, routes, gap = result
        routes = routes.join(baseline)
        routes["delta_flights"] = routes.flights - routes.baseline_flights
        cost = routes.cost_usd.sum()
        summary.append(dict(target=coverage, freight_target=freight, status="solved", flights=int(routes.flights.sum()),
                            accommodated_pax=int(routes.accommodated_pax.sum()),
                            achieved_coverage=routes.accommodated_pax.sum() / demand.sum(),
                            cost_usd=cost, baseline_cost_usd=baseline_cost,
                            cost_reduction_pct=(1 - cost / baseline_cost) * 100, mip_gap=gap))
        schedules.append(plan.assign(target=coverage, freight_target=freight))
        route_summaries.append(routes.reset_index().assign(target=coverage, freight_target=freight))
    summary = pd.DataFrame(summary)
    summary.to_csv(args.out / "scenarios.csv", index=False)
    if schedules:
        pd.concat(schedules, ignore_index=True).to_csv(args.out / "aircraft_assignments.csv", index=False)
        pd.concat(route_summaries, ignore_index=True).to_csv(args.out / "route_scenarios.csv", index=False)
        plot_scenarios(summary, baseline_cost, args.out, args.flexible)
    print(summary.to_string(index=False))


if __name__ == "__main__":
    main()



