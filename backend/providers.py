"""Server-only driving distance adapters. Coordinates are GCJ-02 (lon, lat)."""
import json
import os
import time
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPRedirectHandler

import numpy as np
from dotenv import load_dotenv
from fastapi import HTTPException
from filelock import FileLock, Timeout

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
CACHE = ROOT / ".matrix-cache"
# name, endpoint, source limit, destination limit
SERVICES = {
    "amap": ("高德", "https://restapi.amap.com/v3/distance", 100, 1),
    "baidu": ("百度", "https://api.map.baidu.com/routematrix/v2/driving", 5, 10),
    "tencent": ("腾讯", "https://apis.map.qq.com/ws/distance/v1/matrix", 10, 10),
}


def settings():
    vendor = os.getenv("MAP_PROVIDER", "").strip().lower()
    key = os.getenv("MAP_KEY", "").strip()
    if vendor not in SERVICES or not key:
        raise HTTPException(422, "请在后端配置 MAP_PROVIDER 和 MAP_KEY 并重启。")
    return vendor, key


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url, params):
    # Never expose provider error payloads, request URLs or credentials.
    try:
        with build_opener(NoRedirect).open(url+"?"+urlencode(params), timeout=12) as response:
            return json.load(response)
    except (OSError, ValueError, ConnectionError):
        raise HTTPException(502, "地图服务连接或响应异常，请稍后续算。") from None


def block(vendor, key, origins, destinations):
    def encode(group):
        return "|".join(f"{x:.6f},{y:.6f}" if vendor == "amap" else f"{y:.6f},{x:.6f}"
                        for x,y in group)

    src, dst = encode(origins), encode(destinations)
    if vendor == "amap":
        params = dict(key=key, origins=src, destination=dst, type=1)
    elif vendor == "baidu":
        params = dict(ak=key, origins=src, destinations=dst, coord_type="gcj02", output="json")
    else:
        params = {"key":key, "from":src, "to":dst, "mode":"driving"}
    name, url, _, _ = SERVICES[vendor]
    data = fetch(url, params)
    m,n = len(origins),len(destinations)
    try:
        if str(data["status"]) != ("1" if vendor=="amap" else "0"):
            raise HTTPException(502, f"{name}服务拒绝请求，请检查密钥、接口权限、IP 白名单和配额。")
        if vendor == "amap":
            rows = sorted(data["results"],key=lambda e:int(e["origin_id"]))
            if [int(e["origin_id"]) for e in rows] != list(range(1,m+1)):
                raise ValueError
            if any(str(e.get("code",0))!="0" or int(e.get("dest_id",1))!=1 for e in rows):
                raise ValueError
            values = [e["distance"] for e in rows]
        elif vendor == "baidu":
            values = [e["distance"]["value"] for e in data["result"]]
        else:
            rows = data["result"]["rows"]
            if len(rows)!=m or any(len(r["elements"])!=n for r in rows):
                raise ValueError
            values = [e["distance"] for r in rows for e in r["elements"]
                      if str(e.get("status",0))=="0"]
        arr = np.asarray(values,dtype=float).reshape(m,n)
        if not np.isfinite(arr).all() or np.any((arr<0)|(arr>100_000_000)):
            raise ValueError
        return np.rint(arr).astype(np.int64)
    except (TypeError,ValueError,KeyError,OverflowError):
        raise HTTPException(502, f"{name}返回不完整或不可达的距离，已停止，未用直线距离替代。") from None


def sites(points):
    # Independent domestic demo, never send Monaco or SVG pixels as GPS.
    xy = list(points)+[(80+(i*137)%730,50+(i*83)%430) for i in range(100)]
    gps = [(round(121.45+(x-450)*0.00012,6),round(31.23+(270-y)*0.0001,6))
           for x,y in xy]
    return xy,gps


def batches(matrix, height, width):
    # Reuse previously calculated pairs even when a new stop splits a tile.
    for i in range(0,len(matrix),height):
        strip = matrix[i:i+height]
        cols = np.flatnonzero((strip<0).any(axis=0))
        for j in range(0,len(cols),width):
            targets = cols[j:j+width]
            sources = i+np.flatnonzero((strip[:,targets]<0).any(axis=1))
            yield sources,targets


def matrix(vendor, gps, size, *, prepare=False, inspect=False, seconds=2):
    provider,key = settings()
    if provider != vendor:
        raise HTTPException(422, "所选厂商与后端配置不一致。")
    _,_,height,width = SERVICES[vendor]
    token = sha256(json.dumps(gps).encode()).hexdigest()[:20]
    CACHE.mkdir(exist_ok=True)
    path = CACHE / f"{vendor}-{token}.npy"
    try:
        with FileLock(str(path)+".lock", timeout=0):
            if not path.exists():
                blank = np.full((len(gps),len(gps)), -1, dtype=np.int64)
                np.fill_diagonal(blank,0)
                tmp = path.with_suffix(".tmp.npy")
                np.save(tmp,blank)
                tmp.replace(path)
            disk = np.load(path,mmap_mode="r+")
            view = disk[:size,:size]
            if inspect:
                return dict(remaining=int((view<0).sum()),total=size*(size-1))
            if not prepare:
                if (view<0).any():
                    raise HTTPException(409,"请先在页面确认并准备厂商矩阵。")
                return view.copy()
            start = time.monotonic()
            try:
                delay = 1/max(0.1,min(50,float(os.getenv("MAP_QPS","1"))))
            except ValueError:
                raise HTTPException(422,"请检查 MAP_QPS 数值。") from None
            for src,dst in batches(view,height,width):
                part = block(vendor,key,[gps[i] for i in src],[gps[j] for j in dst])
                ix = np.ix_(src,dst)
                view[ix] = np.where(view[ix]<0,part,view[ix])
                disk.flush()
                time.sleep(delay)
                if time.monotonic()-start >= seconds:
                    break
            missing = int((view<0).sum())
            return dict(remaining=missing,total=size*(size-1))
    except Timeout:
        raise HTTPException(409,"其他任务正在构建矩阵，请稍后续算。") from None


if __name__ == "__main__":
    # Explicit one-pair check. No network access on startup.
    try:
        provider,secret = settings()
        result = block(provider,secret,[(121.45,31.23)],[(121.46,31.24)])
        print(SERVICES[provider][0],int(result[0,0]),"米")
    except HTTPException as exc:
        raise SystemExit(exc.detail) from None
