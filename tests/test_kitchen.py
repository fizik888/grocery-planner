"""Exercise the new workflows using generated products and disposable profiles."""
import gzip
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from werkzeug.test import Client

from catalog import server as app
from catalog import guests
from catalog import planner
from catalog import phone as serve_phone


class Kitchen(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        db = patch.object(app, "DB", os.path.join(directory.name, "catalog.db"))
        db.start()
        self.addCleanup(db.stop)
        app.init()
        self.owner = app.app.test_client()
        self.owner.environ_base["silpo.local"] = True
        self.branch = planner.LIB["branch_id"]
        app.kv("branch", self.branch)
        app.kv("label", "Тестовий магазин")
        self.by_sku = {}
        with app.db() as c:
            for i, (key, ref) in enumerate(planner.REFS.items()):
                prod = ref["product"]
                self.by_sku[prod["sku"]] = key
                c.execute("""INSERT INTO products(branch,id,title,lc,cat,slug,price,unit_price,weighted,stock,pack)
                    VALUES(?,?,?,?,'Овочі',?,?,?, ?,1000,?)""",
                          (self.branch, key, prod["title"], prod["title"].lower(), prod["sku"],
                           i + 5, 10 * (i + 5), prod["weighted"], None if prod["weighted"] else 500))

    def get(self, path):
        res = self.owner.get(path)
        self.assertEqual(res.status_code, 200, res.status)
        return res.json

    def post(self, path, body, expect=200):
        res = self.owner.post(path, json=body)
        self.assertEqual(res.status_code, expect, res.text[:140])
        return res.json

    def test_cart_quantity_notifies_phone(self):
        pid = self.by_sku["435223"]
        self.post("/api/cart", dict(id=pid, qty=1))
        first = self.get("/api/profile-sync")
        self.post("/api/cart", dict(id=pid, qty=2))
        self.assertNotEqual(first["marks"], self.get("/api/profile-sync")["marks"])
        self.assertEqual(self.get("/api/trip")[-1]["items"][0]["qty"], 2)

    def test_cart_sum_matches_rounded_lines(self):
        with app.db() as c:
            c.execute("UPDATE products SET unit_price=17.55 WHERE weighted=1")
        for code in ("531296", "32573"):
            self.post("/api/cart", dict(id=self.by_sku[code], qty=100))
        cart = self.get("/api/cart")
        self.assertEqual(cart["total"], 3.52)
        self.assertEqual(sum(x["cents"] for x in self.get("/api/trip")[-1]["items"]),352)

    def test_invalid_qty_does_not_remove_item(self):
        pid = self.by_sku["435223"]
        self.post("/api/cart", dict(id=pid, qty=1))
        for qty in (None, "bad", -1, 1.5, True, "Infinity"):
            self.post("/api/cart", dict(id=pid, qty=qty), 400)
        self.assertEqual(self.get("/api/cart")["items"][0]["qty"], 1)

    def payload(self, r, people=2):
        return dict(singleRecipe=r["id"], branch=self.branch, budget=r["total"], people=people,
                    days=1, meals=1, check=r["check"], startDate="2027-03-02")

    def test_cookbook_preview_edit_confirm(self):
        for count in ("", 0, 11, -1, "1.5", "bad"):
            self.assertEqual(self.owner.get("/api/cookbook?people="+str(count)).status_code, 400)
        for value in ("null", "[]", "{}", '{"bad":0}'):
            res = self.owner.get("/api/cookbook", query_string={"packs":value})
            self.assertEqual(res.status_code, 200 if value == "{}" else 400)
        book = self.get("/api/cookbook")
        self.assertGreaterEqual(len(book["recipes"]), 100)
        self.assertEqual(len(book["recipes"]), len(planner.RECIPES))
        self.assertTrue(book["ready"])
        for r in book["recipes"]:
            self.assertTrue(r["parts"] and r["instructions"])
            self.assertEqual(r["missing"], 0, r["title"])
            self.assertEqual(sum(x.get("cents", 0) for x in r["parts"]), r["total"])
        recipe = book["recipes"][0]
        p = self.payload(recipe)
        for wrong in (dict(budget=1), dict(singleRecipe="unknown"), dict(branch="klass"), dict(days=3)):
            self.post("/api/menu", dict(p, **wrong), 400)
        self.post("/api/menu", dict(p, check="stale"), 409)
        draft = self.post("/api/menu", p)
        self.assertEqual(draft["menu"], [recipe["id"]])
        self.assertEqual(draft["total"], recipe["total"])
        self.assertEqual(self.get("/api/trip")[0]["dish"], recipe["title"])
        self.assertEqual(self.get("/api/purchases"), [])
        new = self.get("/api/cookbook?people=4")["recipes"][0]
        edit = dict(self.payload(new, 4), draftId=draft["id"], revision=draft["revision"])
        updated = self.post("/api/menu", edit)
        self.assertEqual(updated["id"], draft["id"])
        self.assertNotEqual(updated["revision"], draft["revision"])
        self.assertEqual(len(self.get("/api/drafts")), 1)
        self.post("/api/menu", edit, 409)
        self.post("/api/purchases", dict(id=draft["id"], revision=draft["revision"]), 409)
        current = dict(id=updated["id"], revision=updated["revision"])
        self.post("/api/drafts/swap", dict(current, index=0), 400)
        self.post("/api/purchases", current)
        self.post("/api/purchases", current, 409)
        self.assertEqual(self.get("/api/drafts"), [])
        self.assertEqual(self.get("/api/purchases")[0]["people"], 4)

    def test_home_packs_and_changed_inventory(self):
        previous = self.get("/api/cookbook")["recipes"][0]
        key = self.by_sku["887715"]
        with app.db() as c:
            c.execute("INSERT INTO pantry VALUES(?,1)", (key,))
        # One ml of oil changes the balance, but does not change the cost of the pack.
        current = self.get("/api/cookbook")["recipes"][0]
        self.assertEqual(previous["total"], current["total"])
        self.post("/api/menu", self.payload(previous), 409)
        egg = self.by_sku["435223"]
        packs = {egg: 6}
        book = self.owner.get("/api/cookbook", query_string={"packs":json.dumps(packs)}).json
        omelette = next(r for r in book["recipes"] if any(x["sku"]=="435223" for x in r["parts"]))
        draft = self.post("/api/menu", dict(self.payload(omelette), packs=packs))
        self.assertEqual(next(x for x in draft["items"] if x["source"] == egg)["pack"], 6)
        with app.db() as c:
            c.execute("UPDATE products SET stock=0")
            c.executemany("INSERT OR REPLACE INTO pantry VALUES(?,5000)", [(k,) for k in planner.REFS])
        home = self.get("/api/cookbook")["recipes"][0]
        self.assertEqual((home["total"],home["shopping"],home["missing"]), (0,0,0))
        d = self.post("/api/menu", self.payload(home))
        self.assertFalse(d["items"])
        self.assertTrue(d["from_home"])
        self.post("/api/purchases", dict(id=d["id"], revision=d["revision"]))
        with app.db() as c:
            self.assertLess(planner.pantry(c)[key], 5000)

    def test_swap_batch_and_recalculate(self):
        exclude = list(planner.EXCLUSIONS)[:2]
        draft = self.post("/api/menu", dict(days=7, people=2, meals=3, batch=3, budget=300000,
                                            exclude=exclude))
        ref = dict(id=draft["id"], revision=draft["revision"])
        for value in (-1, 999, 0.2, False, None):
            self.post("/api/drafts/swap", dict(ref, index=value), 400)
        params = dict(ref, index=4)
        preview = self.post("/api/drafts/swap", params)
        self.assertEqual((preview["start"], preview["length"]), (0, 3))
        self.assertGreater(len(preview["choices"]), 1)
        blocked = set().union(*(planner.EXCLUSIONS[group] for group in exclude))
        for option in preview["choices"]:
            recipe = planner.RECIPES[option["id"]]
            self.assertTrue(planner.allows_batch(recipe))
            self.assertEqual(recipe["category"], "обід")
            self.assertFalse(blocked.intersection(i["product"]["sku"] for i in recipe["ingredients"]))
        choice = preview["choices"][0]
        swap = dict(params, recipeId=choice["id"], check=choice["check"])
        self.post("/api/drafts/swap", dict(swap, check="wrong"), 409)
        updated = self.post("/api/drafts/swap", swap)
        self.assertEqual(updated["total"], choice["total"])
        self.assertEqual(updated["total"], sum(x["cents"] for x in updated["items"]))
        self.assertNotEqual(updated["revision"], draft["revision"])
        for i, rid in enumerate(updated["menu"]):
            self.assertEqual(rid, choice["id"] if i in (1,4,7) else draft["menu"][i])
        self.assertEqual(len(updated["items"]), len({x["source"] for x in updated["items"]}))
        self.post("/api/drafts/swap", swap, 409)
        self.assertEqual(self.get("/api/menu?draft="+ref["id"])["draft"], updated)
        self.post("/api/purchases", dict(id=ref["id"],revision=updated["revision"]))
        self.post("/api/drafts/swap", dict(params, revision=updated["revision"]), 409)

    def test_quote_budget_and_store(self):
        d = self.post("/api/menu", dict(days=3, people=1, meals=3, batch=3, budget=100000))
        params = dict(index=0,id=d["id"],revision=d["revision"])
        offered = self.post("/api/drafts/swap", params)["choices"]
        choice = max(offered, key=lambda item:item["total"])
        self.assertGreater(choice["total"], d["total"])
        with app.db() as c:
            c.execute("UPDATE purchases SET data=? WHERE id=?", (json.dumps(dict(d,budget=d["total"])), d["id"]))
        self.post("/api/drafts/swap",dict(params,recipeId=choice["id"],check=choice["check"]),400)
        app.kv("branch","another-store")
        self.post("/api/drafts/swap",params,409)
        self.assertFalse(self.get("/api/cookbook")["ready"])
        self.assertFalse(self.get("/api/drafts"))

    def test_admin_sharing_and_guest_privacy(self):
        origin = guests.PUBLIC_ORIGIN
        headers = {"Origin":origin}
        def invite(admin):
            url = self.post("/api/guests", dict(action="invite", name="Test", admin=admin, minutes=15))["url"]
            client = Client(serve_phone.guest_site)
            res = client.post(origin+"/redeem", json={"token":url.split("#")[1]}, headers=headers)
            self.assertEqual(res.status_code, 200)
            return client
        guest = invite(False)
        phone = invite(True)
        book = self.get("/api/cookbook")
        rid = book["recipes"][0]["id"]
        star = dict(id=rid,on=True)
        before = self.get("/api/profile-sync")
        self.post("/api/cookbook/star", star)
        self.assertNotEqual(before["recipes"], self.get("/api/profile-sync")["recipes"])
        self.assertEqual(phone.get(origin+"/api/cookbook").json["saved"], [rid])
        self.assertEqual(guest.get(origin+"/api/cookbook").json["saved"], [])
        self.assertEqual(guest.get(origin+"/api/profile-sync").status_code,403)
        self.assertEqual(guest.post(origin+"/api/cookbook/star",headers=headers,json=star).json["saved"],[rid])
        self.assertEqual(phone.post(origin+"/api/cookbook/star",headers=headers,json=dict(star,on=False)).json["saved"],[])
        self.assertFalse(self.get("/api/cookbook")["saved"])
        self.assertEqual(guest.get(origin+"/api/cookbook").json["saved"], [rid])
        for body in (dict(star,on="yes"),dict(star,id="missing"),{},[]):
            self.post("/api/cookbook/star",body,400)
        draft=self.post("/api/menu",self.payload(book["recipes"][0]))
        self.assertEqual(phone.get(origin+"/api/drafts").json[0]["id"],draft["id"])
        self.assertEqual(guest.get(origin+"/api/drafts").json,[])
        self.assertEqual(guest.post(origin+"/api/drafts/swap",headers=headers,
                                     json=dict(id=draft["id"],revision=draft["revision"],index=0)).status_code,409)

    def test_staples_pagination(self):
        with app.db() as c:
            c.execute("UPDATE products SET stock=0 WHERE rowid%4=0")
        for opts in ({},{"stock":"1"},{"q":"к"},{"minp":"10"}):
            args = dict(opts,sort="everyday")
            n, full = app.query_products(args, 100, 0)
            _, first = app.query_products(args, 8, 0)
            _, rest = app.query_products(args, 100, 8)
            self.assertEqual(n,len(full))
            self.assertEqual(first + rest, full)
            self.assertEqual(len(set(p["id"] for p in full)), n)
            self.assertEqual([r["stock"]==0 for r in full],sorted(r["stock"]==0 for r in full))

    def test_compressed_menu(self):
        for url in ("/api/menu","/api/recipes","/api/cookbook"):
            raw = self.owner.get(url,headers={"Accept-Encoding":"gzip;q=0"})
            packed = self.owner.get(url,headers={"Accept-Encoding":"gzip"})
            self.assertEqual(packed.headers["Content-Encoding"], "gzip")
            self.assertEqual(gzip.decompress(packed.data),raw.data)
            self.assertLess(len(packed.data),len(raw.data))
            self.assertIn("Accept-Encoding",packed.vary)


if __name__ == "__main__":
    unittest.main()
