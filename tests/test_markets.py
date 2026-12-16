import tempfile
import unittest
from unittest.mock import patch

from catalog import server as app


class StoreIsolation(unittest.TestCase):
    def test_switch_during_scan(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app, "DB", folder+"/test.db"), patch.object(app,"scan_states",{}):
            app.init()
            client = app.app.test_client()
            client.post("/api/branch",json={"id":"klass"})
            scanning=app.scan_state(None,"klass")
            scanning["running"]=True
            self.assertEqual(client.post("/api/branch",json={"id":"atb"}).status_code,200)
            self.assertFalse(client.get("/api/state").json["progress"]["running"])
            client.post("/api/branch",json={"id":"klass"})
            self.assertTrue(client.get("/api/state").json["progress"]["running"])
            client.post("/api/update/stop",json={})
            self.assertTrue(scanning["cancel"])

    def test_menu_and_history(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app, "DB", folder+"/test.db"):
            app.init()
            client = app.app.test_client()
            plans = {}
            for store in ("atb", "klass"):
                client.post("/api/branch", json={"id": store})
                self.assertEqual(client.get("/api/state").json["count"], 0)
                rows = {}
                for i, title in enumerate(["Крупа гречана 1 кг", "Молоко 2% 1 л",
                                           "Картопля", "Фарш курячий 500 г",
                                           "Макарони Спіраль 500 г", "Фарш свинячий 500 г",
                                           "Олія соняшникова 1 л"]):
                    pid = f"{store}:{i}"
                    item = dict(id=pid, title=title, weighted=i==2, displayPrice=40,
                                ratio="кг" if i==2 else "шт", price=40)
                    rows[pid] = app.norm(item, "Овочі та фрукти", store, 100, {})
                with patch("catalog.markets.scan", return_value=(100,rows)):
                    app.scrape(store)
                self.assertFalse(app.scan_state(None, store)["error"])
                plan = client.post("/api/menu",json=dict(days=7,meals=3,people=2,
                                                         batch=3,budget=300000)).json
                self.assertTrue(plan.get("items"), plan.get("error"))
                self.assertTrue(all(x["id"].startswith(store+":") for x in plan["items"]))
                plans[store] = dict(id=plan["id"])
            self.assertEqual(client.post("/api/purchases",json=plans["atb"]).status_code, 409)
            self.assertEqual(client.post("/api/purchases",json=plans["klass"]).status_code, 200)
            self.assertEqual(client.post("/api/purchases/delete",json=plans["klass"]).status_code, 200)
            self.assertEqual(client.get("/api/purchases").json, [])
