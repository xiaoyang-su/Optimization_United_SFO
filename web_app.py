"""Serve the local aircraft assignment dashboard and its optimization API."""

import logging
import math
import sys
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from gurobipy import GRB, GurobiError
from pydantic import BaseModel, ConfigDict, Field

from optimize import load_inputs, optimize


WEB_ROOT = Path(__file__).resolve().with_name("web")
LOGGER = logging.getLogger(__name__)
SOLVER_LOCK = Lock()
app = FastAPI(title="United SFO Aircraft Assignment", docs_url=None, redoc_url=None)
app.mount("/assets", StaticFiles(directory=WEB_ROOT), name="assets")


class ScenarioInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    mode: Literal["fixed", "flexible"] = "fixed"
    top_routes: Annotated[int, Field(ge=1)] = 10
    min_flights: Annotated[int, Field(ge=0)] = 31
    coverage: Annotated[float, Field(gt=0, le=1)] = 0.90
    load_factor: Annotated[float, Field(gt=0, le=1)] = 0.95
    freight_target: Annotated[float, Field(ge=0, le=1)] = 0.80
    fleet_factor: Annotated[float, Field(gt=0)] = 1.0
    freight_factor: Annotated[float, Field(gt=0)] = 1.0


def api_error(status, code, message, **details):
    return HTTPException(status, detail={"code": code, "message": message, **details})


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError):
    fields = [{"field": error["loc"][-1], "message": error["msg"]} for error in exc.errors()]
    return JSONResponse(
        status_code=422,
        content={"detail": {"code": "invalid_input", "message": "Check the scenario settings.", "fields": fields}},
    )


@lru_cache(maxsize=1)
def available_inputs():
    # Load all routes once and use the existing historical demand ranking for each selection.
    try:
        pairs, demand, _ = load_inputs(sys.maxsize)
    except (OSError, KeyError, ValueError) as exc:
        LOGGER.exception("Could not load the historical optimizer data")
        raise api_error(503, "data_unavailable", "Historical data is unavailable. Check the project data files.") from exc
    return pairs, demand


def historical_schedule(pairs, demand):
    routes = pairs.assign(cost_usd=pairs.baseline_flights * pairs.usd_per_flight).groupby("DEST")[
        ["baseline_flights", "baseline_pax", "baseline_freight_lb", "cost_usd"]
    ].sum().reindex(demand.index)
    records = [
        {"destination": dest, "flights": int(row.baseline_flights), "passengers": int(row.baseline_pax),
         "freight_lb": float(row.baseline_freight_lb), "cost_usd": float(row.cost_usd)}
        for dest, row in routes.iterrows()
    ]
    totals = {"route_count": len(demand), "flights": int(routes.baseline_flights.sum()),
              "passengers": int(routes.baseline_pax.sum()), "cost_usd": float(routes.cost_usd.sum())}
    return totals, records


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(WEB_ROOT / "index.html")


@app.get("/api/config")
def configuration():
    pairs, demand = available_inputs()
    defaults = ScenarioInput(top_routes=min(10, len(demand)))
    selection = demand.head(defaults.top_routes)
    totals, routes = historical_schedule(pairs[pairs.DEST.isin(selection.index)], selection)
    return {"defaults": defaults.model_dump(), "max_routes": len(demand), "baseline": totals, "routes": routes}


@app.post("/api/optimize")
def run_scenario(scenario: ScenarioInput):
    pairs, demand = available_inputs()
    if scenario.top_routes > len(demand):
        raise api_error(422, "invalid_input", "Check the scenario settings.",
                        fields=[{"field": "top_routes", "message": f"Select no more than {len(demand)} routes."}])

    demand = demand.head(scenario.top_routes)
    pairs = pairs[pairs.DEST.isin(demand.index)]
    baseline, historical_routes = historical_schedule(pairs, demand)
    response = {"parameters": scenario.model_dump(), "baseline": baseline}

    if not SOLVER_LOCK.acquire(blocking=False):
        raise api_error(409, "solver_busy", "An optimization is already running. Try again when it finishes.")
    try:
        result = optimize(pairs, demand, scenario.coverage, scenario.min_flights, scenario.load_factor,
                          scenario.fleet_factor, scenario.mode == "fixed", scenario.freight_target,
                          scenario.freight_factor)
    except GurobiError as exc:
        if exc.errno in (GRB.Error.NO_LICENSE, GRB.Error.SIZE_LIMIT_EXCEEDED):
            LOGGER.warning("Gurobi license error %s", exc.errno)
            raise api_error(503, "license_unavailable",
                            "The Gurobi license is unavailable or does not cover this model. "
                            "Start the server with a licensed Windows account.") from exc
        LOGGER.exception("Gurobi failed to solve the scenario")
        raise api_error(500, "solver_error", "Gurobi could not run this scenario. Check the server log.") from exc
    except RuntimeError as exc:
        LOGGER.warning("Optimization returned no usable schedule: %s", exc)
        raise api_error(503, "no_usable_solution", "The solver returned no usable schedule. Try another scenario.") from exc
    finally:
        SOLVER_LOCK.release()

    if result is None:
        return {**response, "status": "infeasible", "summary": None, "routes": []}

    plan, routes, gap = result
    cost = float(routes.cost_usd.sum())
    passengers = int(routes.accommodated_pax.sum())
    summary = {
        "cost_usd": cost,
        "cost_reduction": 1 - cost / baseline["cost_usd"],
        "flights": int(routes.flights.sum()),
        "passengers": passengers,
        "coverage": passengers / baseline["passengers"],
        "mip_gap": float(gap) if math.isfinite(gap) else None,
    }

    assignments = {
        dest: [
            {"aircraft_type": int(row.AIRCRAFT_TYPE), "baseline_flights": int(row.baseline_flights),
             "flights": int(row.flights), "block_hours": float(row.block_hours), "cost_usd": float(row.cost_usd)}
            for row in group.itertuples(index=False)
        ]
        for dest, group in plan.groupby("DEST", sort=False)
    }
    details = []
    for history in historical_routes:
        dest = history["destination"]
        row = routes.loc[dest]
        details.append({
            "destination": dest,
            "baseline": history,
            "recommended": {"flights": int(row.flights), "passengers": int(row.accommodated_pax),
                            "freight_lb": float(row.freight_proxy_lb), "cost_usd": float(row.cost_usd)},
            "assignments": assignments[dest],
        })
    return {**response, "status": "solved", "summary": summary, "routes": details}
