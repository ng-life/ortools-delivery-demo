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


def improve(routes, loads, capacity, d):
    """One fleet-wide relocation pass followed by directed 2-opt."""
    moves = reversals = 0
    # Keep edge indices up to date after each accepted move.
    edges = [(k,a,b) for k,r in enumerate(routes)
             for a,b in zip(r["path"],r["path"][1:])]
    owner, start, end = np.array(edges).T.copy()
    free = np.array([capacity-r["load"] for r in routes])
    original = [(k,n) for k,r in enumerate(routes) for n in r["path"][1:-1]]
    for k,n in original:
        p = routes[k]["path"]
        if len(p) <= 3:
            continue
        i = p.index(n)
        a,b = p[i-1],p[i+1]
        saving = d[a,n]+d[n,b]-d[a,b]
        costs = d[start,n]+d[n,end]-d[start,end]
        costs[(owner==k) | (free[owner]<loads[n])] = np.iinfo(costs.dtype).max
        j = costs.argmin()
        if costs[j] >= saving:
            continue
        h = owner[j]
        q = routes[h]["path"]
        q.insert(q.index(int(start[j]))+1,n)
        p.pop(i)
        first = np.flatnonzero(end==n)[0]
        second = np.flatnonzero(start==n)[0]
        end[first] = b
        owner[second],end[second] = h,end[j]
        end[j] = n
        free[k] += loads[n]
        free[h] -= loads[n]
        moves += 1

    for k,r in enumerate(routes):
        p = r["path"]
        # Prefix sum accounts for reversal of internal one-way costs.
        for _ in range(8):
            x,y = np.array(p[:-1]),np.array(p[1:])
            forward = d[x,y]
            prefix = np.cumsum(d[y,x]-forward)
            i,j = np.triu_indices(len(x),2)
            if not len(i):
                break
            delta = (d[x[i],x[j]]+d[y[i],y[j]]-forward[i]-forward[j]
                     +prefix[j-1]-prefix[i])
            best = delta.argmin()
            if delta[best] >= 0:
                break
            segment = slice(i[best]+1,j[best]+1)
            p[segment] = reversed(p[segment])
            reversals += 1
        r.update(load=int(capacity-free[k]),meters=length(p,d))
    return moves,reversals
