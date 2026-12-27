from . import providers
from .optimize import straight, exchange, improve, length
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


def dataset(mode, size, extra=()):
    if mode == "straight":
        coords = points + list(extra)
        return coords,straight(coords),None
    if mode in providers.SERVICES:
        xy,gps = providers.sites(points)
        return xy[:size],providers.matrix(mode,gps,size),gps[:size]
    if not ROAD_FILE.exists():
        raise HTTPException(422, "请按 README 生成道路矩阵后再使用路网模式。")
    with np.load(ROAD_FILE) as road:
        return (road["points"][:size].tolist(),road["d"][:size,:size],
                road["gps"][:size].tolist())


Vendor = Literal["amap","baidu","tencent"]


@app.get("/api/maps")
def maps():
    try:
        vendor,_ = providers.settings()
    except HTTPException:
        return {"vendor":None}
    return dict(vendor=vendor,name=providers.SERVICES[vendor][0])


class MatrixRequest(BaseModel):
    confirm: bool = False
    vendor: Vendor
    size: int = Field(ge=1501,le=1601)


@app.post("/api/maps/prepare")
def prepare(req: MatrixRequest):
    _,gps = providers.sites(points)
    return providers.matrix(req.vendor,gps,req.size,prepare=True,inspect=not req.confirm)


class Plan(BaseModel):
    mode: Literal["straight","road"] | Vendor = "straight"
    vehicles: int = Field(50, ge=1, le=100)
    capacity: int = Field(1000, ge=1, le=5000)
    demands: list[int] = Field(default=weights, min_length=1500, max_length=1600)
    extra: list[tuple[int,int]] = Field(default_factory=list,max_length=100)


@app.post("/api/solve")
def solve(plan: Plan):
    validate(plan)
    loads = [0, *plan.demands]
    if min(plan.demands) < 1 or max(loads) > plan.capacity or sum(loads) > plan.capacity * plan.vehicles:
        raise HTTPException(422, "请检查订单重量，或增加车辆数、单车载重。")
    start = perf_counter()
    coords,d,gps = dataset(plan.mode,len(loads),plan.extra)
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
        # A different cost matrix can strand the greedy insertion heuristic.
        # Balance heavy orders first, then insert at minimum directed cost.
        seed = [[] for _ in range(count)]
        used = [0]*count
        for n in sorted(range(1,len(ids)), key=lambda i:-loads[ids[i]]):
            v = min(range(count), key=used.__getitem__)
            used[v] += loads[ids[n]]
            if used[v] > capacity:
                return []
            route = [0,*seed[v],0]
            _,index = min((distances[a][n]+distances[n][b]-distances[a][b],i)
                          for i,(a,b) in enumerate(zip(route,route[1:])))
            seed[v].insert(index,n)
        assignment = model.ReadAssignmentFromRoutes(seed,True)
        if not assignment:
            return []
        solution = model.SolveFromAssignmentWithParameters(assignment,params) or assignment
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


def validate(plan):
    expected = len(plan.demands)-1500 if plan.mode == "straight" else 0
    if len(plan.extra) != expected or any(not (0 <= x <= 900 and 0 <= y <= 540)
                                          for x,y in plan.extra):
        raise HTTPException(422,"新增订单坐标数量或范围有误。")


class Dispatch(Plan):
    paths: list[list[int]] = Field(min_length=1,max_length=100)
    locked: set[int] = Field(default_factory=set)
    weight: int | None = Field(None,ge=1,le=5000)
    point: tuple[int,int] | None = None


@app.post("/api/dispatch")
def dispatch(req: Dispatch):
    """Rebuild all costs server side. Locked IDs are one-based."""
    start = perf_counter()
    validate(req)
    paths = req.paths
    if (len(paths)>req.vehicles or min(req.demands)<1
            or not req.locked.issubset(range(1,len(paths)+1))
            or any(len(p)<3 or p[0] or p[-1] for p in paths)
            or sorted(i for p in paths for i in p[1:-1]) != list(range(1,len(req.demands)+1))):
        raise HTTPException(422,"原路线、订单或锁定车辆编号有误。")
    loads = [0,*req.demands]
    extra = list(req.extra)
    if req.weight is not None:
        if len(loads)>1600 or req.weight>req.capacity:
            raise HTTPException(422,"最多新增 100 单，单笔重量不能超过车辆载重。")
        if req.mode == "straight":
            if req.point is None or not (0<=req.point[0]<=900 and 0<=req.point[1]<=540):
                raise HTTPException(422,"请提供有效的模拟地图坐标。")
            extra.append(req.point)
        elif req.point is not None:
            raise HTTPException(422,"道路模式使用下一个预生成路网节点。")
        loads.append(req.weight)
    coords,d,gps = dataset(req.mode,len(loads),extra)
    routes = [dict(path=p.copy(),load=sum(loads[i] for i in p),meters=length(p,d))
              for p in paths]
    if any(r["load"]>req.capacity for r in routes):
        raise HTTPException(422,"原路线已超载。")
    active = [r for k,r in enumerate(routes,1) if k not in req.locked]
    if req.weight is not None:
        n = len(loads)-1
        choices = ((d[a,n]+d[n,b]-d[a,b],k,i+1)
                   for k,r in enumerate(active) if r["load"]+req.weight<=req.capacity
                   for i,(a,b) in enumerate(zip(r["path"],r["path"][1:])))
        best = min(choices,default=None)
        if len(routes)<req.vehicles and (not best or d[0,n]+d[n,0]<best[0]):
            r = dict(path=[0,n,0],load=req.weight)
            active.append(r)
            routes.append(r)
        elif best:
            _,k,i = best
            active[k]["path"].insert(i,n)
            active[k]["load"] += req.weight
        else:
            raise HTTPException(422,"未锁定车辆无足够单车余量，请先调整运力或重新分车。")
    if active:
        improve(active,loads,req.capacity,d)
    return dict(routes=routes,points=coords,extra=extra,demands=loads[1:],mode=req.mode,
                gps=gps,seconds=round(perf_counter()-start,3))
