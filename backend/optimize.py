import numpy as np


def straight(points):
    x, y = np.asarray(points, dtype=float).T
    return np.rint(np.hypot(x[:, None]-x, y[:, None]-y)*20).astype(np.int64)


def length(path, d):
    return int(d[path[:-1], path[1:]].sum())


def exchange(routes, loads, capacity, d):
    """Try nearby customers on opposite sides of a partition."""
    nearby = np.argsort(d, axis=1)[:, :17]
    position = {n:(k,i) for k,r in enumerate(routes)
                for i,n in enumerate(r["path"]) if n}
    swaps = 0
    for a in list(position):
        for b in nearby[a].tolist():
            if not b or b <= a:
                continue
            k,i = position[a]
            h,j = position[b]
            u,v = routes[k],routes[h]
            if u["zone"] == v["zone"]:
                continue
            delta = loads[b]-loads[a]
            if max(u["load"]+delta, v["load"]-delta) > capacity:
                continue
            p,q = u["path"],v["path"]
            p[i],q[j] = b,a
            x,y = length(p,d),length(q,d)
            if x+y < u["meters"]+v["meters"]:
                u.update(load=u["load"]+delta,meters=x)
                v.update(load=v["load"]-delta,meters=y)
                position[a],position[b] = position[b],position[a]
                swaps += 1
                break
            p[i],q[j] = a,b
    return swaps
