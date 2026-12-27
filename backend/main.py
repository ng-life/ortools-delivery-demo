from . import providers
from .optimize import straight, exchange, improve, length
from .constraints import (
    build_zone_matrix,
    build_initial_constrained,
    improve_constrained,
    summarize_metrics,
)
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


class VehicleRule(BaseModel):
    vehicleId: int = Field(ge=1, le=100)
    polygons: list[list[tuple[float, float]]] = Field(default_factory=list, max_length=20)
    endPoint: tuple[float, float] | None = None


class Plan(BaseModel):
    mode: Literal["straight","road"] | Vendor = "straight"
    vehicles: int = Field(50, ge=1, le=100)
    capacity: int = Field(1000, ge=1, le=5000)
    demands: list[int] = Field(default=weights, min_length=1500, max_length=1600)
    extra: list[tuple[int,int]] = Field(default_factory=list,max_length=100)
    balanceMode: Literal["off", "active", "fixed"] = "off"
    balanceWeight: float = Field(0.0, ge=0.0, le=100.0)
    compactWeight: float = Field(0.0, ge=0.0, le=50.0)
    zoneMode: Literal["hard", "soft"] = "soft"
    zonePenalty: int = Field(50000, ge=0, le=1000000)
    vehicleRules: list[VehicleRule] = Field(default_factory=list, max_length=100)


def parse_rules(plan: Plan):
    """Validate and normalize vehicle rules into 0-based maps."""
    polygons_by_v = {}
    endpoints_by_v = {}
    seen = set()
    for rule in plan.vehicleRules:
        if rule.vehicleId > plan.vehicles:
            raise HTTPException(422, f"车辆编号 {rule.vehicleId} 超出可用车辆数 {plan.vehicles}。")
        if rule.vehicleId in seen:
            raise HTTPException(422, f"车辆编号 {rule.vehicleId} 存在重复规则。")
        seen.add(rule.vehicleId)
        v = rule.vehicleId - 1
        polys = [poly for poly in rule.polygons if poly]
        for poly in polys:
            if len(poly) < 3:
                raise HTTPException(422, f"车辆 {rule.vehicleId} 的多边形至少需要 3 个顶点。")
            if plan.mode == "straight" and any(not (0 <= px <= 900 and 0 <= py <= 540) for px, py in poly):
                raise HTTPException(422, f"车辆 {rule.vehicleId} 的多边形坐标超出地图范围 (0–900, 0–540)。")
        if polys:
            polygons_by_v[v] = polys
        if rule.endPoint is not None:
            if plan.mode != "straight":
                raise HTTPException(422, "自定义回家终点当前仅支持模拟直线模式。")
            ex, ey = rule.endPoint
            if not (0 <= ex <= 900 and 0 <= ey <= 540):
                raise HTTPException(422, f"车辆 {rule.vehicleId} 的回家终点超出地图范围 (0–900, 0–540)。")
            endpoints_by_v[v] = (ex, ey)
    if polygons_by_v and plan.mode != "straight":
        raise HTTPException(422, "自定义多边形范围当前仅支持模拟直线模式。")
    return polygons_by_v, endpoints_by_v


def attach_home_nodes(coords, d, num_vehicles, endpoints_by_v):
    """Append home endpoint nodes to coords and distance matrix (straight mode)."""
    end_nodes = [0] * num_vehicles
    if not endpoints_by_v:
        return coords, d, end_nodes
    full_coords = list(coords)
    for v in sorted(endpoints_by_v):
        end_nodes[v] = len(full_coords)
        full_coords.append(endpoints_by_v[v])
    return full_coords, straight(full_coords), end_nodes


def _has_active_constraints(plan: Plan, polygons_by_v, endpoints_by_v):
    return bool(
        polygons_by_v
        or endpoints_by_v
        or (plan.balanceMode != "off" and plan.balanceWeight > 0)
        or plan.balanceMode == "fixed"
        or plan.compactWeight > 0
    )


@app.post("/api/solve")
def solve(plan: Plan):
    validate(plan)
    loads = [0, *plan.demands]
    if min(plan.demands) < 1 or max(loads) > plan.capacity or sum(loads) > plan.capacity * plan.vehicles:
        raise HTTPException(422, "请检查订单重量，或增加车辆数、单车载重。")
    polygons_by_v, endpoints_by_v = parse_rules(plan)
    start = perf_counter()
    coords,d,gps = dataset(plan.mode,len(loads),plan.extra)
    order_points = coords[1:]

    if _has_active_constraints(plan, polygons_by_v, endpoints_by_v):
        full_coords, full_d, end_nodes = attach_home_nodes(coords, d, plan.vehicles, endpoints_by_v)
        in_zone = build_zone_matrix(order_points, plan.vehicles, polygons_by_v)
        if plan.zoneMode == "hard":
            uncovered = [i for i in range(1, len(loads)) if not in_zone[i].any()]
            if uncovered:
                raise HTTPException(
                    422,
                    f"有 {len(uncovered)} 个订单不在任何可用车辆的限定范围内，请调整多边形或切换为软限定。"
                )
        bal_weight = plan.balanceWeight
        if plan.balanceMode != "off" and bal_weight <= 0:
            bal_weight = 1.0
        routes = build_initial_constrained(
            len(plan.demands), plan.vehicles, end_nodes, loads, plan.capacity,
            full_d, in_zone, plan.zoneMode, plan.zonePenalty,
            plan.balanceMode, bal_weight,
            order_points=order_points, compact_weight=plan.compactWeight,
            depot_point=coords[0],
        )
        if routes is None:
            raise HTTPException(422, "在当前区域限定和载重约束下未找到可行解，请增加运力或切换为软限定。")
        initial = sum(r["meters"] for r in routes)
        moves, swaps, reversals = improve_constrained(
            routes, loads, plan.capacity, full_d, in_zone,
            plan.zoneMode, plan.zonePenalty, plan.balanceMode, bal_weight,
            order_points=order_points, compact_weight=plan.compactWeight,
        )
        routes = [dict(r, zone=1) for r in routes if len(r["path"]) > 2]
        metrics = summarize_metrics(routes, plan.capacity, order_points, polygons_by_v, endpoints_by_v)
        exchanged = sum(r["meters"] for r in routes)
        return dict(
            afterSwapMeters=exchanged, moves=moves, reversals=reversals,
            initialMeters=initial, swaps=swaps, routes=routes, points=full_coords,
            gps=gps, mode=plan.mode, demands=plan.demands, metrics=metrics,
            balanceMode=plan.balanceMode, balanceWeight=bal_weight if plan.balanceMode != "off" else 0.0,
            compactWeight=plan.compactWeight,
            zoneMode=plan.zoneMode, zonePenalty=plan.zonePenalty,
            vehicleRules=[r.model_dump() for r in plan.vehicleRules],
            seconds=round(perf_counter()-start,3),
        )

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
    for idx, r in enumerate(routes):
        r["vehicle_idx"] = idx
    metrics = summarize_metrics(routes, plan.capacity, order_points, {}, {})
    return dict(
        afterSwapMeters=exchanged,moves=moves,reversals=reversals,initialMeters=initial,
        swaps=swaps,routes=routes,points=coords,gps=gps,mode=plan.mode,demands=plan.demands,
        metrics=metrics,balanceMode=plan.balanceMode,balanceWeight=plan.balanceWeight,
        zoneMode=plan.zoneMode,zonePenalty=plan.zonePenalty,vehicleRules=[],
        seconds=round(perf_counter()-start,3),
    )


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
    polygons_by_v, endpoints_by_v = parse_rules(req)
    paths = req.paths
    if (len(paths)>req.vehicles or min(req.demands)<1
            or not req.locked.issubset(range(1,len(paths)+1))
            or any(len(p)<3 or p[0] for p in paths)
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
    order_points = coords[1:]
    has_rules = _has_active_constraints(req, polygons_by_v, endpoints_by_v)

    if has_rules:
        full_coords, full_d, end_nodes = attach_home_nodes(coords, d, req.vehicles, endpoints_by_v)
        # Validate endpoints match current node layout; allow previous end indices if they shifted by +1 from inserted order
        num_orders_prev = len(req.demands)
        shift = 1 if req.weight is not None else 0
        norm_paths = []
        for idx, p in enumerate(paths):
            end_v = end_nodes[idx]
            fixed_end = p[-1]
            if fixed_end != 0 and shift:
                fixed_end = fixed_end + shift
            if fixed_end != end_v:
                raise HTTPException(422, f"车辆 {idx+1} 的终点节点与规则不一致。")
            norm_paths.append([*p[:-1], end_v])
        routes = [
            dict(vehicle_idx=k, path=p.copy(), load=sum(loads[i] for i in p[1:-1]), meters=length(p, full_d))
            for k, p in enumerate(norm_paths)
        ]
        if any(r["load"]>req.capacity for r in routes):
            raise HTTPException(422,"原路线已超载。")
        in_zone = build_zone_matrix(order_points, req.vehicles, polygons_by_v)
        locked_indices = {k - 1 for k in req.locked}
        active = [r for r in routes if r["vehicle_idx"] not in locked_indices]
        if req.weight is not None:
            n = len(loads) - 1
            best = None
            for r in active:
                if r["load"] + req.weight > req.capacity:
                    continue
                v = r["vehicle_idx"]
                is_in = bool(in_zone[n, v])
                if req.zoneMode == "hard" and not is_in:
                    continue
                pen = 0.0 if is_in else float(req.zonePenalty)
                p = r["path"]
                for i, (a, b) in enumerate(zip(p, p[1:])):
                    score = pen + float(full_d[a, n] + full_d[n, b] - full_d[a, b])
                    if best is None or score < best[0]:
                        best = (score, r, i + 1)
            new_v_cost = None
            if len(routes) < req.vehicles:
                nv = len(routes)
                if req.zoneMode != "hard" or in_zone[n, nv]:
                    pen = 0.0 if in_zone[n, nv] else float(req.zonePenalty)
                    new_v_cost = (pen + float(full_d[0, n] + full_d[n, end_nodes[nv]]), nv)
            if new_v_cost and (not best or new_v_cost[0] < best[0]):
                _, nv = new_v_cost
                r = dict(vehicle_idx=nv, path=[0, n, end_nodes[nv]], load=req.weight)
                active.append(r)
                routes.append(r)
            elif best:
                _, target_r, ins_i = best
                target_r["path"].insert(ins_i, n)
                target_r["load"] += req.weight
            else:
                raise HTTPException(422,"未锁定车辆在当前区域/载重约束下无法承接新订单。")
        bal_weight = req.balanceWeight if req.balanceMode != "off" else 0.0
        if req.balanceMode != "off" and bal_weight <= 0:
            bal_weight = 1.0
        if active:
            improve_constrained(
                routes, loads, req.capacity, full_d, in_zone,
                req.zoneMode, req.zonePenalty, req.balanceMode, bal_weight,
                locked_indices=locked_indices,
                order_points=order_points, compact_weight=req.compactWeight,
            )
        metrics = summarize_metrics(routes, req.capacity, order_points, polygons_by_v, endpoints_by_v)
        return dict(
            routes=routes, points=full_coords, extra=extra, demands=loads[1:], mode=req.mode,
            gps=gps, metrics=metrics, balanceMode=req.balanceMode, balanceWeight=bal_weight,
            compactWeight=req.compactWeight,
            zoneMode=req.zoneMode, zonePenalty=req.zonePenalty,
            vehicleRules=[r.model_dump() for r in req.vehicleRules],
            seconds=round(perf_counter()-start,3),
        )

    if any(p[-1] for p in paths):
        raise HTTPException(422,"原路线、订单或锁定车辆编号有误。")
    routes = [dict(vehicle_idx=k, path=p.copy(),load=sum(loads[i] for i in p),meters=length(p,d))
              for k, p in enumerate(paths)]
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
            r = dict(vehicle_idx=len(routes), path=[0,n,0],load=req.weight)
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
    metrics = summarize_metrics(routes, req.capacity, order_points, {}, {})
    return dict(
        routes=routes,points=coords,extra=extra,demands=loads[1:],mode=req.mode,
        gps=gps,metrics=metrics,balanceMode=req.balanceMode,balanceWeight=req.balanceWeight,
        zoneMode=req.zoneMode,zonePenalty=req.zonePenalty,vehicleRules=[],
        seconds=round(perf_counter()-start,3),
    )
