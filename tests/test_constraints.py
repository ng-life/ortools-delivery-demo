import unittest
from fastapi import HTTPException
from backend.constraints import point_in_polygon, point_in_any_polygon
from backend.main import solve, dispatch, Plan, Dispatch, VehicleRule, points
from backend.optimize import length, straight


class ConstraintsTest(unittest.TestCase):
    def test_point_in_polygon(self):
        square = [(10, 10), (50, 10), (50, 50), (10, 50)]
        self.assertTrue(point_in_polygon((30, 30), square))
        self.assertTrue(point_in_polygon((10, 30), square))  # boundary
        self.assertFalse(point_in_polygon((5, 30), square))
        # Concave L-shape
        l_shape = [(0, 0), (40, 0), (40, 20), (20, 20), (20, 40), (0, 40)]
        self.assertTrue(point_in_polygon((10, 30), l_shape))
        self.assertFalse(point_in_polygon((30, 30), l_shape))
        # Multiple polygons
        poly2 = [(60, 10), (90, 10), (90, 50), (60, 50)]
        self.assertTrue(point_in_any_polygon((70, 20), [square, poly2]))
        self.assertFalse(point_in_any_polygon((55, 20), [square, poly2]))

    def test_hard_multi_polygon_zone(self):
        poly_a = [(0, 0), (220, 0), (220, 260), (0, 260)]
        poly_b = [(680, 280), (900, 280), (900, 540), (680, 540)]
        rule = VehicleRule(vehicleId=1, polygons=[poly_a, poly_b])
        res = solve(Plan(
            vehicles=50,
            capacity=1000,
            zoneMode="hard",
            vehicleRules=[rule],
        ))
        order_pts = points[1:]
        v1 = next((r for r in res["routes"] if r["vehicleId"] == 1), None)
        self.assertIsNotNone(v1)
        for n in v1["path"][1:-1]:
            self.assertTrue(point_in_any_polygon(order_pts[n - 1], [poly_a, poly_b]))
        self.assertEqual(v1["outZoneCount"], 0)
        self.assertEqual(res["metrics"]["outZoneOrders"], 0)

    def test_hard_zone_uncovered_raises(self):
        tiny = [(0, 0), (10, 0), (10, 10)]
        rules = [VehicleRule(vehicleId=i, polygons=[tiny]) for i in range(1, 51)]
        with self.assertRaises(HTTPException) as ctx:
            solve(Plan(vehicles=50, capacity=1000, zoneMode="hard", vehicleRules=rules))
        self.assertEqual(ctx.exception.status_code, 422)

    def test_soft_zone_spillover(self):
        # Single polygon covering west side, vehicle 1 has limited capacity (1000 kg)
        west = [(0, 0), (400, 0), (400, 540), (0, 540)]
        rule = VehicleRule(vehicleId=1, polygons=[west])
        res = solve(Plan(
            vehicles=50,
            capacity=1000,
            zoneMode="soft",
            zonePenalty=50000,
            vehicleRules=[rule],
        ))
        v1 = next(r for r in res["routes"] if r["vehicleId"] == 1)
        self.assertEqual(v1["outZoneCount"], 0)
        self.assertGreater(v1["inZoneCount"], 0)
        # All 1500 orders must still be delivered (others spill to unrestricted vehicles)
        all_orders = sorted(n for r in res["routes"] for n in r["path"][1:-1])
        self.assertEqual(all_orders, list(range(1, 1501)))

    def test_home_endpoint_and_dispatch(self):
        home = (120, 480)
        rule = VehicleRule(vehicleId=1, endPoint=home)
        res = solve(Plan(
            vehicles=50,
            capacity=1000,
            vehicleRules=[rule],
        ))
        full_d = straight(res["points"])
        v1 = next(r for r in res["routes"] if r["vehicleId"] == 1)
        self.assertEqual(v1["endType"], "home")
        self.assertEqual(v1["endPoint"], list(home))
        self.assertNotEqual(v1["path"][-1], 0)
        self.assertEqual(tuple(res["points"][v1["path"][-1]]), home)
        self.assertEqual(v1["meters"], length(v1["path"], full_d))
        self.assertEqual(res["metrics"]["homeVehicles"], 1)

        # Other vehicles still return to depot 0
        others = [r for r in res["routes"] if r["vehicleId"] != 1]
        self.assertTrue(all(r["path"][-1] == 0 and r["endType"] == "depot" for r in others))

        # Dispatch with a new order must preserve v1 home endpoint
        paths = [r["path"] for r in sorted(res["routes"], key=lambda x: x["vehicleId"])]
        disp = dispatch(Dispatch(
            vehicles=50,
            capacity=1000,
            demands=res["demands"],
            paths=paths,
            locked=set(),
            weight=30,
            point=(300, 200),
            vehicleRules=[rule],
        ))
        v1_after = next(r for r in disp["routes"] if r["vehicleId"] == 1)
        self.assertEqual(v1_after["endType"], "home")
        self.assertEqual(tuple(disp["points"][v1_after["path"][-1]]), home)
        self.assertEqual(
            sorted(n for r in disp["routes"] for n in r["path"][1:-1]),
            list(range(1, 1502)),
        )

    def test_load_balance_fixed_vs_active(self):
        # Use 60 vehicles with plenty of capacity (1000 each, total demand ~43299 kg)
        res_fixed = solve(Plan(
            vehicles=60,
            capacity=1000,
            balanceMode="fixed",
            balanceWeight=5.0,
        ))
        self.assertEqual(res_fixed["metrics"]["activeVehicles"], 60)
        self.assertLess(res_fixed["metrics"]["loadRange"], 120)

        res_active = solve(Plan(
            vehicles=60,
            capacity=1000,
            balanceMode="active",
            balanceWeight=5.0,
        ))
        self.assertLessEqual(res_active["metrics"]["activeVehicles"], 60)
        self.assertLess(res_active["metrics"]["loadStd"], 100)
        # All 1500 orders assigned & within capacity
        for res in (res_fixed, res_active):
            all_orders = sorted(n for r in res["routes"] for n in r["path"][1:-1])
            self.assertEqual(all_orders, list(range(1, 1501)))
            self.assertTrue(all(r["load"] <= 1000 for r in res["routes"]))

    def test_compact_reduces_crossings(self):
        off = solve(Plan(vehicles=50, capacity=1000, balanceMode="fixed", balanceWeight=5.0, compactWeight=0.0))
        on = solve(Plan(vehicles=50, capacity=1000, balanceMode="fixed", balanceWeight=5.0, compactWeight=5.0))
        print("compact off:", off["metrics"]["crossings"], "outliers:", off["metrics"]["outlierOrders"], "std:", off["metrics"]["loadStd"])
        print("compact on :", on["metrics"]["crossings"], "outliers:", on["metrics"]["outlierOrders"], "std:", on["metrics"]["loadStd"])
        self.assertLessEqual(on["metrics"]["crossings"], off["metrics"]["crossings"])
        self.assertLess(on["metrics"]["outlierOrders"], off["metrics"]["outlierOrders"])

    def test_rule_validation(self):
        with self.assertRaises(HTTPException):
            solve(Plan(vehicles=5, vehicleRules=[VehicleRule(vehicleId=6, endPoint=(100, 100))]))
        with self.assertRaises(HTTPException):
            solve(Plan(vehicles=5, vehicleRules=[VehicleRule(vehicleId=1, polygons=[[(0, 0), (10, 10)]])]))
        with self.assertRaises(HTTPException):
            solve(Plan(vehicles=5, vehicleRules=[VehicleRule(vehicleId=1, endPoint=(999, 100))]))
        with self.assertRaises(HTTPException):
            solve(Plan(vehicles=5, vehicleRules=[VehicleRule(vehicleId=1), VehicleRule(vehicleId=1)]))


if __name__ == "__main__":
    unittest.main()
