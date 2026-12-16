import os, tempfile, time, unittest
from unittest.mock import patch
from catalog import server as app
from catalog import planner
import json

from tests.fixtures import FIXTURE_DB, copy_catalog


class Catalog(unittest.TestCase):
    def test_startup_retry(self):
        branch = planner.LIB["branch_id"]
        values = {"branch": branch}
        attempts = []
        def refresh(b):
            attempts.append(b)
            if len(attempts) == 2:
                values["updated:" + b] = "done"
        with patch.object(app, "kv", values.get), patch.object(app, "scrape", refresh), patch.object(
                app.time, "sleep", side_effect=[None]) as wait:
            app.update_on_start()
            wait.assert_called_once_with(60)
            self.assertEqual(attempts, [branch, branch])

    @unittest.skipUnless(FIXTURE_DB.is_file(), "Requires a local catalog fixture")
    def test_pantry(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(app, "DB", tmp+"/copy.db"), patch.dict(os.environ, SILPO_PASSWORD="test"):
            copy_catalog(app.DB)
            app.kv("branch", app.planner.LIB["branch_id"])
            app.init()
            client = app.app.test_client()
            client.environ_base["HTTP_AUTHORIZATION"] = "Basic c2lscG86dGVzdA=="
            def balances():
                return {x["source"]:x["amount"] for x in client.get("/api/menu").json["pantry"]}
            before = balances()
            print("restored",sum(v>0 for v in before.values()))
            app.init()
            self.assertEqual(before, balances())
            with app.db() as c:
                c.execute("DELETE FROM purchases")
                c.execute("DELETE FROM pantry")
                c.execute("DELETE FROM kv WHERE k='pantry_v1'")
                key=next(iter(planner.REFS))
                old=json.dumps({"items":[dict(source=key,qty=2,weighted=False,pack=400,need=650)]})
                c.executemany("INSERT INTO purchases VALUES (?,1,?,?)",[("old",1,old),("draft",None,old)])
            app.init()
            app.init()
            self.assertEqual(balances()[key],150)
            with app.db() as c:
                p=planner.catalog(c)[key]
                p.update(weighted=False,pack=400,price=10,stock=1)
                self.assertEqual(planner.line(p,500)["left"],50)
                self.assertEqual(planner.line(p,500)["qty"],1)
                c.execute("UPDATE products SET stock=0")
                c.executemany("INSERT OR REPLACE INTO pantry VALUES (?,10000)",[(k,) for k in planner.REFS])
            params=dict(days=1,meals=3,people=2,budget=0)
            draft=client.post("/api/menu",json=params).json
            self.assertEqual(draft["items"],[])
            self.assertEqual(draft["total"],0)
            key=draft["from_home"][0]["source"]
            self.assertEqual(balances()[key],10000)
            edit=dict(source=key,before=10000,amount=9999)
            self.assertEqual(client.post("/api/pantry",json=edit).status_code,200)
            self.assertEqual(client.post("/api/pantry",json=edit).status_code,409)
            self.assertEqual(client.post("/api/purchases",json={"id":draft["id"]}).status_code,409)
            fresh=client.post("/api/menu",json=params).json
            expected=balances()
            for item in fresh["from_home"]:
                expected[item["source"]]-=item["need"]
            self.assertEqual(client.post("/api/purchases",json={"id":fresh["id"]}).status_code,200)
            app.init()
            self.assertEqual(balances(),expected)

    @unittest.skipUnless(FIXTURE_DB.is_file(), "Requires a local catalog fixture")
    def test_catalog(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, SILPO_PASSWORD="test",
                TELEGRAM_BOT_TOKEN="dummy", TELEGRAM_CHAT_ID="1"), patch.object(app, "DB", tmp+"/copy.db"):
            copy_catalog(app.DB)
            app.kv("branch", app.planner.LIB["branch_id"])
            app.init()
            app.init()
            client = app.app.test_client()
            self.assertEqual(client.get("/api/products").status_code, 401)
            client.environ_base["HTTP_AUTHORIZATION"] = "Basic c2lscG86dGVzdA=="
            for path in ["/", "/api/products", "/api/snapshot", "/sw.js", "/manifest.webmanifest", "/192.png"]:
                with client.get(path) as res:
                    self.assertEqual(res.status_code, 200, path)
            self.assertEqual(client.get("/silpo.db").status_code, 404)
            settings = dict(days=7, meals=3, people=2, budget=150000)
            for batch, lengths in [(3,[3,2,2]),(2,[2,2,2,1])]:
                grouped=client.post("/api/menu",json=dict(settings,batch=batch)).json
                self.assertEqual(grouped["lengths"],lengths)
                self.assertLessEqual(grouped["total"],settings["budget"])
                expected=planner.Counter()
                pos=0
                for n in lengths:
                    block=grouped["menu"][pos:pos+3*n]
                    self.assertEqual(block,block[:3]*n)
                    pos+=3*n
                for rid in grouped["menu"]:
                    for x in planner.RECIPES[rid]["ingredients"]:
                        if x["shopping_required"]:
                            expected[x["product"]["product_id"]]+=x["quantity"]
                self.assertEqual(expected,{x["source"]:x["need"] for x in grouped["items"]+grouped["from_home"]})
            self.assertEqual(client.post("/api/menu",json=dict(settings,batch=4)).status_code,400)
            with client.get("/menu.js") as script:
                self.assertEqual(script.status_code,200)
            self.assertEqual(client.get("/api/menu").status_code, 200)
            self.assertEqual(client.post("/api/menu", json=dict(settings,budget=1)).status_code, 400)
            plan = client.post("/api/menu", json=settings).json
            self.assertIn("menu", plan, plan)
            print(len(set(plan["menu"])), plan["total"], len(plan["items"]))
            self.assertEqual(len(plan["menu"]), 21)
            self.assertLessEqual(plan["total"], settings["budget"])
            self.assertEqual(sum(x["cents"] for x in plan["items"]), plan["total"])
            payload = {"id":plan["id"]}
            self.assertEqual(client.post("/api/purchases",json=payload).status_code,200)
            self.assertEqual(client.post("/api/purchases",json=payload).status_code,409)
            self.assertEqual(client.get("/api/purchases").json[0]["items"],plan["items"])
            draft = client.post("/api/menu",json=settings).json
            with app.db() as c:
                c.execute("UPDATE products SET price=price+1 WHERE branch=? AND weighted=0", (plan["branch"],))
            self.assertEqual(client.post("/api/purchases",json={"id":draft["id"]}).status_code,409)
            self.assertEqual(client.get("/api/purchases").json[0]["total"],plan["total"])
            branch = "00000000-0000-0000-0000-000000000000"
            app.kv("branch", branch)
            client.post("/api/fav", json={"id":"example","on":True})
            def norm(item, cat, branch, ts, pm):
                return dict(branch=branch,id="example",ts=ts,price=price,old=old,title="Test",
                            lc="test",cat=cat,slug="",img="",unit_price=None,unit="",weighted=0,
                            ratio="",until=None,stock=1,pack=None)
            with patch.object(app,"categories",return_value=[("test","test")]), patch.object(
                    app,"promo_map",return_value={}), patch.object(app,"page",return_value={
                        "items":[{"id":"example"}],"limit":100,"offset":0,"total":1}), patch.object(
                    app,"norm",norm), patch.object(app.requests,"post") as send:
                for price, old in [(10,None),(12,None),(9,12),(9,12)]:
                    app.scrape(branch)
                    self.assertFalse(app.scan_state(None, branch)["error"],app.scan_state(None, branch)["error"])
                send.assert_called_once()
            data = client.get("/api/history?id=example").json
            self.assertTrue(data["raised"])
            self.assertEqual(len(data["points"]),4)
            self.assertEqual(client.get("/api/products").json["items"][0]["low"],9)
            self.assertEqual(client.get("/api/snapshot").json["items"][0][1],9)


if __name__ == "__main__":
    unittest.main()
