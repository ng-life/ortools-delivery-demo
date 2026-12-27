from .optimize import straight, exchange, improve
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from os import getenv
from itertools import repeat
from pathlib import Path
from typing import Literal
import numpy as np
from fastapi import FastAPI, HTTPException
from ortools.constraint_solver import pywrapcp, routing_enums_pb2
from pydantic import BaseModel, Field

app = FastAPI(title="配送分车")
# Simulated city grid, one unit = 20 metres
from random import Random
from time import perf_counter

workers = max(1, min(8, int(getenv("ZONE_WORKERS", "2"))))
pool = ProcessPoolExecutor(workers, mp_context=get_context("spawn"))

rng = Random(1500)
points = [(450,270)] + [(x+rng.randint(-5,5),y+rng.randint(-5,5))
                        for x in range(58,858,16) for y in range(38,518,16)]

weights = [rng.randint(20,38) for _ in range(1500)]


def partition(ids, vehicles, loads, capacity, points):
    # Split along the longer axis, targeting proportional demand.
    if vehicles <= 5:
        yield [0, *ids], vehicles
        return
    axis = max(range(2), key=lambda a:max(points[i][a] for i in ids)-min(points[i][a] for i in ids))
    ids.sort(key=lambda i:points[i][axis])
    left = vehicles // 2
    total = sum(loads[i] for i in ids)
    subtotal = 0
    for k,i in enumerate(ids,1):
        subtotal += loads[i]
        if subtotal >= total * left / vehicles:
            if subtotal > capacity * left or subtotal - loads[i]/2 > total * left / vehicles:
                if total - subtotal + loads[i] <= capacity * (vehicles-left):
                    k -= 1
            break
    yield from partition(ids[:k],left,loads,capacity,points)
    yield from partition(ids[k:],vehicles-left,loads,capacity,points)


ROAD_FILE = Path(__file__).with_name("roads.npz")


def dataset(mode, size):
    if mode == "straight":
        return points,straight(points),None
    if not ROAD_FILE.exists():
        raise HTTPException(422, "请按 README 生成道路矩阵后再使用路网模式。")
    with np.load(ROAD_FILE) as road:
        return (road["points"][:size].tolist(),road["d"][:size,:size],
                road["gps"][:size].tolist())


class Plan(BaseModel):
    mode: Literal["straight","road"] = "straight"
    vehicles: int = Field(50, ge=1, le=100)
    capacity: int = Field(1000, ge=1, le=5000)
    demands: list[int] = Field(default=weights, min_length=1500, max_length=1500)


@app.post("/api/solve")
def solve(plan: Plan):
    loads = [0, *plan.demands]
    if min(plan.demands) < 1 or max(loads) > plan.capacity or sum(loads) > plan.capacity * plan.vehicles:
        raise HTTPException(422, "请检查订单重量，或增加车辆数、单车载重。")
    start = perf_counter()
    coords,d,gps = dataset(plan.mode,len(loads))
    zones = list(partition(list(range(1,len(coords))), plan.vehicles,loads,plan.capacity,coords))
    matrices = (d[np.ix_(ids,ids)].tolist() for ids,_ in zones)
    batches = pool.map(solve_zone, *zip(*zones), repeat(loads), repeat(plan.capacity), matrices)
    routes = []
    for zone, batch in enumerate(batches):
        if not batch:
            raise HTTPException(422, f"分区 {zone+1} 未找到可行解，请增加运力。")
        routes.extend(dict(route, zone=zone+1) for route in batch)
    initial = sum(r["meters"] for r in routes)
    swaps = exchange(routes,loads,plan.capacity,d)
    exchanged = sum(r["meters"] for r in routes)
    moves,reversals = improve(routes,loads,plan.capacity,d)
    return dict(afterSwapMeters=exchanged,moves=moves,reversals=reversals,initialMeters=initial,swaps=swaps,routes=routes,points=coords,gps=gps,mode=plan.mode,demands=plan.demands,seconds=round(perf_counter()-start,3))


def solve_zone(ids,count,loads,capacity,distances):
    manager = pywrapcp.RoutingIndexManager(len(ids), count, 0)
    model = pywrapcp.RoutingModel(manager)
    node = manager.IndexToNode
    cost = model.RegisterTransitMatrix(distances)
    model.SetArcCostEvaluatorOfAllVehicles(cost)
    demand = model.RegisterUnaryTransitCallback(lambda i: loads[ids[node(i)]])
    model.AddDimensionWithVehicleCapacity(demand, 0, [capacity]*count, True, "Load")
    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PARALLEL_CHEAPEST_INSERTION
    params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    params.time_limit.FromMilliseconds(220)
    solution = model.SolveWithParameters(params)
    if not solution:
        return []
    routes = []
    for v in range(count):
        i = model.Start(v)
        path = [0]
        while not model.IsEnd(i):
            i = solution.Value(model.NextVar(i))
            path.append(node(i))
        if len(path) > 2:
            routes.append(dict(path=[ids[n] for n in path], load=sum(loads[ids[n]] for n in path),
                               meters=sum(distances[a][b] for a,b in zip(path,path[1:]))))
    return routes
