"""Build an offline directed OSM routing matrix for the delivery demo."""
import sys
from math import cos, radians, hypot
from pathlib import Path

import numpy as np
import osmium
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components, dijkstra

ROADS = set("motorway trunk primary secondary tertiary residential unclassified living_street service".split())


class Network(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.coords = {}
        self.edges = {}

    def way(self, way):
        tags = way.tags
        kind = tags.get("highway", "")
        if kind.removesuffix("_link") not in ROADS:
            return
        access = tags.get("motorcar", tags.get("motor_vehicle", tags.get("vehicle", tags.get("access"))))
        if access in ("private", "no"):
            return
        implicit = kind == "motorway" or tags.get("junction") == "roundabout"
        direction = tags.get("oneway", "yes" if implicit else "no")
        prev = None
        for node in way.nodes:
            if not node.location.valid():
                prev = None
                continue
            lon,lat = node.lon,node.lat
            self.coords[node.ref] = lon,lat
            if prev is not None:
                x,y = self.coords[prev]
                meters = 111195*hypot((lon-x)*cos(radians(lat)),lat-y)
                if direction != "-1":
                    self.edges[prev,node.ref] = meters
                if direction not in ("yes","1","true"):
                    self.edges[node.ref,prev] = meters
            prev = node.ref


def build(source):
    net = Network()
    net.apply_file(source, locations=True)
    index = {node:i for i,node in enumerate(net.coords)}
    a,b = zip(*[(index[u],index[v]) for u,v in net.edges])
    graph = csr_matrix((list(net.edges.values()),(a,b)),shape=(len(index),)*2)
    _,labels = connected_components(graph,connection="strong")
    keep = labels == np.bincount(labels).argmax()
    graph = graph[keep][:,keep]
    gps = np.array(list(net.coords.values()))[keep]
    xy = gps-gps.mean(axis=0)
    xy *= [cos(radians(gps[:,1].mean())),-1]
    scale = min([840,480]/np.ptp(xy,axis=0))
    xy = (xy-(xy.max(axis=0)+xy.min(axis=0))/2)*scale+[450,270]
    depot = np.argmin(np.linalg.norm(xy-[450,270],axis=1))
    candidates = np.delete(np.arange(len(gps)),depot)
    ids = np.r_[depot,np.random.default_rng(1500).choice(candidates,1600,replace=False)]
    distances = np.empty((len(ids),len(ids)),dtype=np.int64)
    for i in range(0,len(ids),64):
        block = dijkstra(graph,indices=ids[i:i+64])[:,ids]
        distances[i:i+len(block)] = np.rint(block)
    np.savez(Path(__file__).with_name("roads.npz"),d=distances,
             points=xy[ids].round(2),gps=gps[ids])
    print(len(gps),"connected road nodes",distances.shape,"matrix")


if __name__ == "__main__":
    build(sys.argv[1])
