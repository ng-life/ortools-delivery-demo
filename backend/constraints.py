import math
import numpy as np
from .optimize import length

EPS = 1e-9


def _on_segment(px, py, ax, ay, bx, by):
    cross = (px - ax) * (by - ay) - (py - ay) * (bx - ax)
    if abs(cross) > EPS * max(1.0, abs(bx - ax), abs(by - ay)):
        return False
    return (
        min(ax, bx) - EPS <= px <= max(ax, bx) + EPS
        and min(ay, by) - EPS <= py <= max(ay, by) + EPS
    )


def point_in_polygon(point, polygon):
    """Ray-casting point-in-polygon check; boundary points count as inside."""
    if not polygon or len(polygon) < 3:
        return False
    px, py = point
    inside = False
    n = len(polygon)
    for i in range(n):
        ax, ay = polygon[i]
        bx, by = polygon[(i + 1) % n]
        if _on_segment(px, py, ax, ay, bx, by):
            return True
        if (ay > py) != (by > py):
            x_intersect = ax + (py - ay) * (bx - ax) / (by - ay)
            if px <= x_intersect + EPS:
                inside = not inside
    return inside


def point_in_any_polygon(point, polygons):
    return any(point_in_polygon(point, poly) for poly in polygons)


def is_order_in_vehicle_zone(order_point, polygons):
    """If a vehicle has no polygons configured, it is unrestricted."""
    if not polygons:
        return True
    return point_in_any_polygon(order_point, polygons)


def build_zone_matrix(order_points, num_vehicles, polygons_by_vehicle):
    """Return boolean matrix shape (num_orders + 1, num_vehicles).

    Index 0 is the depot (always True).
    For vehicle v with no polygons, all orders are True.
    """
    n_orders = len(order_points)
    in_zone = np.ones((n_orders + 1, num_vehicles), dtype=bool)
    for v in range(num_vehicles):
        polys = polygons_by_vehicle.get(v)
        if not polys:
            continue
        for idx, pt in enumerate(order_points, start=1):
            in_zone[idx, v] = point_in_any_polygon(pt, polys)
    return in_zone


def _route_centroid(path, order_points):
    """Mean (x, y) of assigned order nodes (excludes depot=0 and home nodes)."""
    orders = path[1:-1]
    if not orders:
        return None
    sx = sy = 0.0
    for n in orders:
        px, py = order_points[n - 1]
        sx += px
        sy += py
    inv = 1.0 / len(orders)
    return sx * inv, sy * inv


def _segments_cross(a, b, c, d):
    """Strict segment intersection between AB and CD (shared endpoints ignored)."""
    def ccw(p1, p2, p3):
        return (p3[1] - p1[1]) * (p2[0] - p1[0]) - (p2[1] - p1[1]) * (p3[0] - p1[0])

    # Fast bounding box reject
    if (
        max(a[0], b[0]) <= min(c[0], d[0])
        or max(c[0], d[0]) <= min(a[0], b[0])
        or max(a[1], b[1]) <= min(c[1], d[1])
        or max(c[1], d[1]) <= min(a[1], b[1])
    ):
        return False
    d1 = ccw(a, b, c)
    d2 = ccw(a, b, d)
    d3 = ccw(c, d, a)
    d4 = ccw(c, d, b)
    return (d1 * d2 < 0) and (d3 * d4 < 0)


def count_route_crossings(routes, order_points):
    """Count inter-vehicle crossings between order-to-order edges."""
    segs = []
    for k, r in enumerate(routes):
        orders = r["path"][1:-1]
        for a, b in zip(orders, orders[1:]):
            pa, pb = order_points[a - 1], order_points[b - 1]
            segs.append((k, pa, pb, min(pa[0], pb[0]), max(pa[0], pb[0]), min(pa[1], pb[1]), max(pa[1], pb[1])))
    crossings = 0
    m = len(segs)
    for i in range(m):
        ki, a, b, minx_i, maxx_i, miny_i, maxy_i = segs[i]
        for j in range(i + 1, m):
            kj, c, d, minx_j, maxx_j, miny_j, maxy_j = segs[j]
            if ki == kj:
                continue
            if maxx_i <= minx_j or maxx_j <= minx_i or maxy_i <= miny_j or maxy_j <= miny_i:
                continue
            if _segments_cross(a, b, c, d):
                crossings += 1
    return crossings


def count_centroid_outliers(routes, order_points):
    """Count orders closer to another active vehicle's centroid than their own."""
    centroids = []
    for r in routes:
        c = _route_centroid(r["path"], order_points)
        if c is not None:
            centroids.append((r["vehicle_idx"], c[0], c[1]))
    if len(centroids) <= 1:
        return 0
    c_arr = np.array([[cx, cy] for _, cx, cy in centroids], dtype=np.float64)
    c_vids = {vid: i for i, (vid, _, _) in enumerate(centroids)}
    outliers = 0
    for r in routes:
        own_idx = c_vids.get(r["vehicle_idx"])
        if own_idx is None:
            continue
        for n in r["path"][1:-1]:
            px, py = order_points[n - 1]
            dists = (c_arr[:, 0] - px) ** 2 + (c_arr[:, 1] - py) ** 2
            if int(np.argmin(dists)) != own_idx:
                outliers += 1
    return outliers


def _imbalance_cost(load_arr, target, balance_mode, balance_weight):
    """Compute soft load imbalance penalty in equivalent meters."""
    if balance_mode == "off" or balance_weight <= 0 or len(load_arr) == 0:
        return 0.0
    # Scale so balance_weight=1 is meaningful against typical meter deltas (~500-5000 m).
    if balance_mode == "active":
        active = load_arr[load_arr > 0]
        if len(active) <= 1:
            return 0.0
        mean = float(active.mean())
        return float(balance_weight * 0.5 * np.sum((active - mean) ** 2))
    return float(balance_weight * 0.5 * np.sum((load_arr - target) ** 2))


def _move_imbalance_delta(load_k, load_h, w, active_count, total_load, balance_mode, balance_weight):
    """Fast O(1) delta in squared-deviation balance cost when moving weight w from k to h.

    Assumes route k remains non-empty (load_k - w > 0) and route h is valid.
    """
    if balance_mode == "off" or balance_weight <= 0:
        return 0.0
    if balance_mode == "fixed":
        # target is constant across all moves, so sum((l - target)^2) delta simplifies cleanly
        return balance_weight * 0.5 * (
            (load_k - w) ** 2 + (load_h + w) ** 2 - load_k ** 2 - load_h ** 2
        )
    # "active": if h was already active, active_count & mean are unchanged!
    if load_h > 0:
        return balance_weight * 0.5 * (
            (load_k - w) ** 2 + (load_h + w) ** 2 - load_k ** 2 - load_h ** 2
        )
    # Moving into an empty vehicle increases active_count by 1
    if active_count <= 0:
        return 0.0
    old_mean = total_load / active_count
    new_mean = total_load / (active_count + 1)
    # Use variance identity: sum((x - mean)^2) = sum(x^2) - total^2 / count
    old_var = -(total_load ** 2) / active_count
    new_var = -(total_load ** 2) / (active_count + 1)
    sq_delta = (load_k - w) ** 2 + (load_h + w) ** 2 - load_k ** 2 - load_h ** 2
    return balance_weight * 0.5 * (sq_delta + (new_var - old_var))


def _swap_imbalance_delta(load_k, load_h, delta_w, balance_mode, balance_weight):
    """Fast O(1) delta when swapping orders so k changes by +delta_w and h by -delta_w."""
    if balance_mode == "off" or balance_weight <= 0 or delta_w == 0:
        return 0.0
    # Active count and total load don't change on a swap between two active routes
    return balance_weight * 0.5 * (
        (load_k + delta_w) ** 2 + (load_h - delta_w) ** 2 - load_k ** 2 - load_h ** 2
    )


def build_initial_constrained(
    num_orders,
    num_vehicles,
    end_nodes,
    loads,
    capacity,
    d,
    in_zone,
    zone_mode,
    zone_penalty,
    balance_mode,
    balance_weight,
    order_points=None,
    compact_weight=0.0,
    depot_point=(450.0, 270.0),
):
    """Construct an initial feasible assignment respecting hard/soft polygons,
    vehicle end nodes, load balancing mode, and spatial non-overlapping territories.

    Returns list of routes (dicts with vehicle_idx, path, load, meters), or None if infeasible.
    """
    routes = [
        {"vehicle_idx": v, "path": [0, int(end_nodes[v])], "load": 0}
        for v in range(num_vehicles)
    ]

    # Maintain incremental sums for O(1) centroid lookup
    sum_x = [0.0] * num_vehicles
    sum_y = [0.0] * num_vehicles
    cnt = [0] * num_vehicles
    use_compact = bool(compact_weight > 0 and order_points is not None)

    order_ids = list(range(1, num_orders + 1))
    total_load = sum(loads[1:])
    target = total_load / max(1, num_vehicles)

    # Seed routes so initial territories start spatially separated when compact_weight > 0
    # or when every vehicle must be active ("fixed").
    assigned = set()
    need_seed = (balance_mode == "fixed" or use_compact) and num_orders >= num_vehicles
    if need_seed:
        if order_points is not None:
            # Sort orders by polar angle around depot for clean pie-slice seeding
            dx0, dy0 = depot_point
            sorted_by_angle = sorted(
                order_ids,
                key=lambda n: math.atan2(order_points[n - 1][1] - dy0, order_points[n - 1][0] - dx0),
            )
            step = max(1, len(sorted_by_angle) / num_vehicles)
            preferred_seeds = [sorted_by_angle[min(len(sorted_by_angle) - 1, int(i * step + step / 2))] for i in range(num_vehicles)]
        else:
            preferred_seeds = []

        # Process most zone-constrained vehicles first
        for v in sorted(range(num_vehicles), key=lambda vv: int(in_zone[1:, vv].sum())):
            best_n = None
            best_score = None
            if preferred_seeds:
                seed_cand = preferred_seeds[v]
                if seed_cand not in assigned and loads[seed_cand] <= capacity:
                    if zone_mode != "hard" or in_zone[seed_cand, v]:
                        if in_zone[seed_cand, v]:
                            best_n = seed_cand
            if best_n is None:
                for n in order_ids:
                    if n in assigned or loads[n] > capacity:
                        continue
                    is_in = bool(in_zone[n, v])
                    if zone_mode == "hard" and not is_in:
                        continue
                    pen = 0.0 if is_in else float(zone_penalty)
                    end_v = int(end_nodes[v])
                    dist_cost = float(d[0, n] + d[n, end_v] - d[0, end_v])
                    score = pen + dist_cost
                    if best_score is None or score < best_score:
                        best_score = score
                        best_n = n
            if best_n is not None:
                routes[v]["path"].insert(1, best_n)
                routes[v]["load"] += loads[best_n]
                if order_points is not None:
                    px, py = order_points[best_n - 1]
                    sum_x[v] += px
                    sum_y[v] += py
                    cnt[v] += 1
                assigned.add(best_n)

    # Sort remaining orders: most constrained first, then heaviest first.
    order_ids.sort(key=lambda n: (int(in_zone[n].sum()), -loads[n]))

    for n in order_ids:
        if n in assigned:
            continue
        w = loads[n]
        px, py = order_points[n - 1] if use_compact else (0.0, 0.0)
        best = None
        for v in range(num_vehicles):
            r = routes[v]
            if r["load"] + w > capacity:
                continue
            is_in = bool(in_zone[n, v])
            if zone_mode == "hard" and not is_in:
                continue
            zone_pen = 0.0 if is_in else float(zone_penalty)
            p = r["path"]
            best_ins = None
            for i in range(len(p) - 1):
                a, b = p[i], p[i + 1]
                cost_d = float(d[a, n] + d[n, b] - d[a, b])
                if best_ins is None or cost_d < best_ins[0]:
                    best_ins = (cost_d, i + 1)
            ins_dist, ins_idx = best_ins

            bal_pen = 0.0
            if balance_mode == "fixed" and balance_weight > 0:
                bal_pen = balance_weight * 0.5 * ((r["load"] + w - target) ** 2 - (r["load"] - target) ** 2)
            elif balance_mode == "active" and balance_weight > 0:
                if r["load"] > 0:
                    bal_pen = balance_weight * 0.5 * ((r["load"] + w) ** 2 - r["load"] ** 2)

            compact_pen = 0.0
            if use_compact and cnt[v] > 0:
                cx = sum_x[v] / cnt[v]
                cy = sum_y[v] / cnt[v]
                # Convert map units to meters (* 20)
                compact_pen = compact_weight * math.hypot(px - cx, py - cy) * 20.0

            score = zone_pen + ins_dist + bal_pen + compact_pen
            if best is None or score < best[0]:
                best = (score, v, ins_idx)

        if best is None:
            return None
        _, v, idx = best
        routes[v]["path"].insert(idx, n)
        routes[v]["load"] += w
        if use_compact:
            sum_x[v] += px
            sum_y[v] += py
            cnt[v] += 1

    for r in routes:
        r["meters"] = length(r["path"], d)
    return routes


def improve_constrained(
    routes,
    loads,
    capacity,
    d,
    in_zone,
    zone_mode,
    zone_penalty,
    balance_mode,
    balance_weight,
    locked_indices=None,
    max_rounds=2,
    order_points=None,
    compact_weight=0.0,
):
    """Constrained fleet-wide relocation, pairwise swap, and directed 2-opt.

    Preserves each route's start node (0) and configured end node (depot or home).
    Respects hard/soft polygon constraints, load balancing modes, and territory compactness.
    """
    locked_indices = locked_indices or set()
    active_routes = [r for r in routes if r["vehicle_idx"] not in locked_indices]
    if not active_routes:
        return 0, 0, 0

    use_compact = bool(compact_weight > 0 and order_points is not None)
    if use_compact:
        pts_arr = np.asarray(order_points, dtype=np.float64)
        sum_x = np.zeros(len(active_routes), dtype=np.float64)
        sum_y = np.zeros(len(active_routes), dtype=np.float64)
        cnt = np.zeros(len(active_routes), dtype=np.int64)
        for k, r in enumerate(active_routes):
            for n in r["path"][1:-1]:
                sum_x[k] += pts_arr[n - 1, 0]
                sum_y[k] += pts_arr[n - 1, 1]
                cnt[k] += 1

    total_load = sum(r["load"] for r in active_routes)
    moves = swaps = reversals = 0

    for _ in range(max_rounds):
        round_changes = 0
        # 1. Relocation pass
        edges = [
            (k, a, b)
            for k, r in enumerate(active_routes)
            for a, b in zip(r["path"], r["path"][1:])
        ]
        if not edges:
            break
        owner, start, end = np.array(edges, dtype=np.int64).T.copy()
        edge_vehicle = np.array([active_routes[k]["vehicle_idx"] for k in owner], dtype=np.int64)
        route_loads = np.array([r["load"] for r in active_routes], dtype=np.int64)
        free = capacity - route_loads
        active_count = int(np.sum(route_loads > 0))

        original = [
            (k, n) for k, r in enumerate(active_routes) for n in r["path"][1:-1]
        ]
        for k, n in original:
            p = active_routes[k]["path"]
            if len(p) <= 3:
                continue
            w = loads[n]
            vk = active_routes[k]["vehicle_idx"]
            i = p.index(n)
            a, b = p[i - 1], p[i + 1]
            saving_d = float(d[a, n] + d[n, b] - d[a, b])
            saving_pen = 0.0 if in_zone[n, vk] else float(zone_penalty)

            # Evaluate candidate edges
            dist_costs = (d[start, n] + d[n, end] - d[start, end]).astype(np.float64)
            allowed = in_zone[n, edge_vehicle]
            invalid = (owner == k) | (free[owner] < w)
            if zone_mode == "hard":
                invalid |= ~allowed

            if np.all(invalid):
                continue

            pen_costs = np.where(allowed, 0.0, float(zone_penalty))
            obj_delta = (dist_costs - saving_d) + (pen_costs - saving_pen)

            # Add load balance delta per candidate edge
            if balance_mode != "off" and balance_weight > 0:
                lk = int(route_loads[k])
                lh = route_loads[owner]
                if balance_mode == "fixed":
                    bal = balance_weight * 0.5 * (
                        (lk - w) ** 2 + (lh + w) ** 2 - lk ** 2 - lh ** 2
                    )
                else:
                    bal_existing = balance_weight * 0.5 * (
                        (lk - w) ** 2 + (lh + w) ** 2 - lk ** 2 - lh ** 2
                    )
                    if active_count > 0:
                        var_shift = -(total_load ** 2) / (active_count + 1) + (total_load ** 2) / active_count
                    else:
                        var_shift = 0.0
                    bal = np.where(lh > 0, bal_existing, bal_existing + balance_weight * 0.5 * var_shift)
                obj_delta = obj_delta + bal

            # Add territory compactness delta per candidate edge (centroid distance in meters)
            if use_compact:
                px, py = pts_arr[n - 1]
                cx_k = sum_x[k] / cnt[k]
                cy_k = sum_y[k] / cnt[k]
                d_own = math.hypot(px - cx_k, py - cy_k) * 20.0
                safe_cnt = np.maximum(cnt, 1)
                cx_all = sum_x / safe_cnt
                cy_all = sum_y / safe_cnt
                d_all = np.where(cnt > 0, np.hypot(px - cx_all, py - cy_all) * 20.0, 0.0)
                obj_delta = obj_delta + compact_weight * (d_all[owner] - d_own)

            obj_delta[invalid] = np.inf
            j = int(np.argmin(obj_delta))
            if not np.isfinite(obj_delta[j]) or obj_delta[j] >= -1e-6:
                continue

            h = int(owner[j])
            q = active_routes[h]["path"]
            was_empty = route_loads[h] == 0
            q.insert(q.index(int(start[j])) + 1, n)
            p.pop(i)

            # Update edge arrays
            first = int(np.flatnonzero(end == n)[0])
            second = int(np.flatnonzero(start == n)[0])
            end[first] = b
            owner[second] = h
            edge_vehicle[second] = active_routes[h]["vehicle_idx"]
            end[second] = end[j]
            end[j] = n

            route_loads[k] -= w
            route_loads[h] += w
            free[k] += w
            free[h] -= w
            if use_compact:
                px, py = pts_arr[n - 1]
                sum_x[k] -= px
                sum_y[k] -= py
                cnt[k] -= 1
                sum_x[h] += px
                sum_y[h] += py
                cnt[h] += 1
            if was_empty:
                active_count += 1
            moves += 1
            round_changes += 1

        for k, r in enumerate(active_routes):
            r["load"] = int(route_loads[k])

        # 2. Pairwise swap pass (great for balancing load & untangling overlapping zones)
        nearby = np.argsort(d, axis=1)[:, :17]
        position = {
            n: (k, i)
            for k, r in enumerate(active_routes)
            for i, n in enumerate(r["path"])
            if 0 < i < len(r["path"]) - 1
        }
        for a in list(position):
            if a not in position:
                continue
            k, i = position[a]
            u = active_routes[k]
            vk = u["vehicle_idx"]
            for b in nearby[a].tolist():
                if b not in position or b <= a:
                    continue
                h, j = position[b]
                if h == k:
                    continue
                v = active_routes[h]
                vh = v["vehicle_idx"]
                if zone_mode == "hard" and (not in_zone[b, vk] or not in_zone[a, vh]):
                    continue
                dw = loads[b] - loads[a]
                if u["load"] + dw > capacity or v["load"] - dw > capacity:
                    continue

                p, q = u["path"], v["path"]
                old_dist = (
                    d[p[i - 1], a] + d[a, p[i + 1]]
                    + d[q[j - 1], b] + d[b, q[j + 1]]
                )
                new_dist = (
                    d[p[i - 1], b] + d[b, p[i + 1]]
                    + d[q[j - 1], a] + d[a, q[j + 1]]
                )
                old_pen = (0.0 if in_zone[a, vk] else zone_penalty) + (0.0 if in_zone[b, vh] else zone_penalty)
                new_pen = (0.0 if in_zone[b, vk] else zone_penalty) + (0.0 if in_zone[a, vh] else zone_penalty)
                bal_delta = _swap_imbalance_delta(u["load"], v["load"], dw, balance_mode, balance_weight)

                compact_delta = 0.0
                if use_compact and cnt[k] > 0 and cnt[h] > 0:
                    ax, ay = pts_arr[a - 1]
                    bx, by = pts_arr[b - 1]
                    cxk, cyk = sum_x[k] / cnt[k], sum_y[k] / cnt[k]
                    cxh, cyh = sum_x[h] / cnt[h], sum_y[h] / cnt[h]
                    old_cd = (math.hypot(ax - cxk, ay - cyk) + math.hypot(bx - cxh, by - cyh)) * 20.0
                    new_cd = (math.hypot(bx - cxk, by - cyk) + math.hypot(ax - cxh, ay - cyh)) * 20.0
                    compact_delta = compact_weight * (new_cd - old_cd)

                if (new_dist - old_dist) + (new_pen - old_pen) + bal_delta + compact_delta < -1e-6:
                    p[i], q[j] = b, a
                    u["load"] += dw
                    v["load"] -= dw
                    if use_compact:
                        ax, ay = pts_arr[a - 1]
                        bx, by = pts_arr[b - 1]
                        sum_x[k] += bx - ax
                        sum_y[k] += by - ay
                        sum_x[h] += ax - bx
                        sum_y[h] += ay - by
                    position[a], position[b] = position[b], position[a]
                    swaps += 1
                    round_changes += 1
                    break

        if round_changes == 0:
            break

    # 3. Directed 2-opt on each active route (keeps start=0 and end=end_node fixed)
    for r in active_routes:
        p = r["path"]
        for _ in range(8):
            if len(p) <= 3:
                break
            x, y = np.array(p[:-1]), np.array(p[1:])
            forward = d[x, y]
            prefix = np.cumsum(d[y, x] - forward)
            i, j = np.triu_indices(len(x), 2)
            if not len(i):
                break
            delta = (
                d[x[i], x[j]] + d[y[i], y[j]] - forward[i] - forward[j]
                + prefix[j - 1] - prefix[i]
            )
            best = int(np.argmin(delta))
            if delta[best] >= 0:
                break
            seg = slice(int(i[best]) + 1, int(j[best]) + 1)
            p[seg] = reversed(p[seg])
            reversals += 1
        r["meters"] = length(p, d)

    return moves, swaps, reversals


def summarize_metrics(routes, capacity, order_points, polygons_by_vehicle, end_points_by_vehicle):
    """Attach per-route zone/end metadata and compute overall balance & spillover stats."""
    loads = []
    out_zone_total = 0
    home_count = 0
    for r in routes:
        v = r["vehicle_idx"]
        polys = polygons_by_vehicle.get(v) or []
        out_cnt = 0
        if polys:
            for n in r["path"][1:-1]:
                if not point_in_any_polygon(order_points[n - 1], polys):
                    out_cnt += 1
        in_cnt = (len(r["path"]) - 2) - out_cnt
        ep = end_points_by_vehicle.get(v)
        r["vehicleId"] = v + 1
        r["endType"] = "home" if ep is not None else "depot"
        r["endPoint"] = list(ep) if ep is not None else None
        r["inZoneCount"] = in_cnt
        r["outZoneCount"] = out_cnt
        r["hasZone"] = bool(polys)
        out_zone_total += out_cnt
        if ep is not None:
            home_count += 1
        loads.append(r["load"])

    if loads:
        arr = np.array(loads, dtype=float)
        load_std = round(float(np.std(arr)), 1)
        load_range = int(arr.max() - arr.min())
        min_load = int(arr.min())
        max_load = int(arr.max())
    else:
        load_std = 0.0
        load_range = min_load = max_load = 0

    return {
        "activeVehicles": len(routes),
        "loadStd": load_std,
        "loadRange": load_range,
        "minLoad": min_load,
        "maxLoad": max_load,
        "outZoneOrders": out_zone_total,
        "homeVehicles": home_count,
        "crossings": count_route_crossings(routes, order_points),
        "outlierOrders": count_centroid_outliers(routes, order_points),
    }
