import unittest
from fastapi import HTTPException
from backend.main import solve, Plan


class Delivery(unittest.TestCase):
    def test_fleet(self):
        result = solve(Plan())
        routes = result["routes"]
        print(result["seconds"], "s", sum(r["meters"] for r in routes), "m")
        self.assertLessEqual(sum(r["meters"] for r in routes), result["initialMeters"])
        print("swaps",result["swaps"])
        self.assertLessEqual(sum(r["meters"] for r in routes),result["afterSwapMeters"])
        print(result["initialMeters"],result["afterSwapMeters"],result["moves"],result["reversals"])
        self.assertEqual(len(routes), 50)
        self.assertEqual(len({r["zone"] for r in routes}), 16)
        stops = []
        for route in routes:
            path = route["path"]
            self.assertEqual((path[0], path[-1]), (0,0))
            stops.extend(path[1:-1])
            self.assertEqual(route["load"], sum(result["demands"][i-1] for i in path[1:-1]))
            self.assertLessEqual(route["load"], 1000)
        self.assertEqual(sorted(stops), list(range(1,1501)))

    def test_overload(self):
        with self.assertRaises(HTTPException):
            solve(Plan(vehicles=2))

    def test_exchange(self):
        from backend.optimize import straight, exchange, length
        d = straight([(0,0),(1,0),(-1,0),(-2,0),(2,0)])
        rows = [dict(zone=z, path=p, meters=length(p,d),load=2)
                for z,p in enumerate([[0,1,2,0],[0,3,4,0]])]
        self.assertEqual(exchange(rows,[0,1,1,1,1],2,d),1)
        self.assertEqual(sum(r["meters"] for r in rows),160)

    def test_global(self):
        from backend.optimize import straight, improve
        d = straight([(0,0),(2,0),(-2,0),(-3,0)])
        rows = [dict(path=[0,1,2,0],load=2),dict(path=[0,3,0],load=1)]
        self.assertEqual(improve(rows,[0,1,1,1],2,d)[0],1)
        self.assertEqual(sum(r["meters"] for r in rows),200)

    @unittest.skipUnless(__import__('pathlib').Path('backend/roads.npz').exists(), "OSM matrix not built")
    def test_road(self):
        from backend.main import dataset
        from backend.optimize import length
        _,d,gps = dataset("road",1501)
        self.assertTrue((d != d.T).any())
        result = solve(Plan(mode="road"))
        self.assertEqual(result["gps"],gps)
        self.assertEqual(sorted(n for r in result["routes"] for n in r["path"] if n),list(range(1,1501)))
        for r in result["routes"]:
            self.assertEqual(r["meters"],length(r["path"],d))
            self.assertLessEqual(r["load"],1000)
        print("OSM",len(result["routes"]),sum(r["meters"] for r in result["routes"]))

    def test_dispatch(self):
        from backend.main import Dispatch, dispatch, ROAD_FILE
        paths = [[0,*range(i,i+30),0] for i in range(1,1501,30)]
        payload = dict(paths=paths,locked={1},demands=[30]*1500,weight=55,point=(130,270))
        for mode in (["straight","road"] if ROAD_FILE.exists() else ["straight"]):
            state = dict(payload,mode=mode,point=None if mode=="road" else payload["point"])
            for weight in [55,42,None]:
                state.update(weight=weight)
                result = dispatch(Dispatch(**state))
                current = [r["path"] for r in result["routes"]]
                self.assertEqual(paths[0],current[0])
                self.assertEqual(sorted(i for p in current for i in p[1:-1]),
                                 list(range(1,len(result["demands"])+1)))
                for route in result["routes"]:
                    self.assertEqual(route["load"],sum(result["demands"][i-1] for i in route["path"] if i))
                    self.assertLessEqual(route["load"],1000)
                state.update(paths=current,demands=result["demands"],extra=result["extra"])
            self.assertEqual(len(result["demands"]),1502)
        with self.assertRaises(HTTPException):
            dispatch(Dispatch(**dict(payload,locked=set(range(1,51)))))
        with self.assertRaises(HTTPException):
            dispatch(Dispatch(**dict(payload,paths=paths[:-1])))
