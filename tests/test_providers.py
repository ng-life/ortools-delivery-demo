import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from fastapi import HTTPException
from backend import providers as p
from backend.main import maps, prepare, MatrixRequest, points, solve, Plan, dispatch, Dispatch


class Maps(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(p, "CACHE", Path(tmp.name)))
        self.enterContext(patch.dict(os.environ, MAP_PROVIDER="amap", MAP_KEY="fake-demo"))
        self.enterContext(patch.object(p.time, "sleep"))
        self.gps = [(121.1,31.2),(121.3,31.4),(121.5,31.6)]

    def test_adapters(self):
        with patch.object(p, "fetch") as fetch:
            fetch.return_value = dict(status="1",results=[
                dict(origin_id="2",distance="12"),dict(origin_id="1",distance="21")])
            result = p.block("amap","fake",self.gps[:2],self.gps[2:])
            self.assertEqual(result.tolist(),[[21],[12]])
            self.assertEqual(fetch.call_args.args[1]["origins"],
                             "121.100000,31.200000|121.300000,31.400000")
            fetch.return_value = dict(status=0,result=[dict(distance=dict(value=n)) for n in (0,2,3,0)])
            result = p.block("baidu","fake",self.gps[:2],self.gps[:2])
            self.assertEqual(result.tolist(),[[0,2],[3,0]])
            self.assertEqual(fetch.call_args.args[1]["coord_type"],"gcj02")
            self.assertIn("31.200000,121.100000",fetch.call_args.args[1]["origins"])
            fetch.return_value = dict(status=0,result=dict(rows=[dict(elements=[dict(distance=7)])]))
            self.assertEqual(p.block("tencent","fake",self.gps[:1],self.gps[1:2]).item(),7)
            self.assertEqual(fetch.call_args.args[1]["to"],"31.400000,121.300000")
            fetch.return_value["result"]["rows"][0]["elements"][0]["status"]=4
            with self.assertRaises(HTTPException):
                p.block("tencent","fake",self.gps[:1],self.gps[1:2])

    def test_error_and_secret(self):
        self.assertNotIn("fake-demo",str(maps()))
        with patch.object(p,"fetch",return_value={"status":0,"info":"fake-demo"}):
            with self.assertRaises(HTTPException) as caught:
                p.block("amap","fake-demo",self.gps[:1],self.gps[1:])
            self.assertNotIn("fake-demo",caught.exception.detail)
        with self.assertRaises(HTTPException):
            p.matrix("baidu",self.gps,3)
        os.environ["MAP_KEY"]=""
        self.assertIsNone(maps()["vendor"])

    def test_resume(self):
        def mock(v,key,origins,dests):
            return np.array([[int(100*a[0]+b[1]) for b in dests] for a in origins])
        with patch.object(p,"block",side_effect=mock) as call:
            self.assertGreater(p.matrix("amap",self.gps,3,prepare=True,seconds=0)["remaining"],0)
            with self.assertRaises(HTTPException):
                p.matrix("amap",self.gps,3)
            p.matrix("amap",self.gps,3,prepare=True)
            matrix=p.matrix("amap",self.gps,3)
            self.assertEqual(call.call_count,3)
            self.assertEqual(matrix[0,1],mock(None,None,self.gps[:1],self.gps[1:2])[0,0])
            self.assertFalse(matrix.diagonal().any())

    def test_integration(self):
        os.environ["MAP_PROVIDER"]="tencent"
        _,gps=p.sites(points)
        def mock(v,key,origins,dests):
            a,b=np.asarray(origins),np.asarray(dests)
            return np.rint(np.linalg.norm(a[:,None]-b,axis=2)*100000).astype(int)
        with patch.object(p,"block",side_effect=mock) as call:
            self.assertEqual(prepare(MatrixRequest(vendor="tencent",size=1501))["remaining"],2251500)
            call.assert_not_called()
            # Seed the 1501 x 1501 snapshot without any billed network traffic.
            path=next(p.CACHE.glob("*.npy"))
            matrix=np.load(path,mmap_mode="r+")
            matrix[:1501,:1501]=mock(None,None,gps[:1501],gps[:1501])
            matrix.flush()
            result=solve(Plan(mode="tencent"))
            call.assert_not_called()
            self.assertEqual(result["gps"],gps[:1501])
            p.matrix("tencent",gps,1502,prepare=True,seconds=60)
            self.assertLess(call.call_count,310)
            updated=dispatch(Dispatch(mode="tencent",weight=10,
                                      paths=[r["path"] for r in result["routes"]]))
            self.assertEqual(len(updated["demands"]),1501)
            for r in updated["routes"]:
                self.assertEqual(r["meters"],sum(matrix[a,b] for a,b in zip(r["path"],r["path"][1:])))
