import os
import re
import time
import tempfile
import unittest
from unittest.mock import patch

from catalog import server as app
from catalog import phone as serve_phone

from tests.fixtures import FIXTURE_DB, copy_catalog


class GuestAccess(unittest.TestCase):
    @unittest.skipUnless(FIXTURE_DB.is_file(), "Requires a local catalog fixture")
    def test_access(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app, "DB", folder+"/test.db"), \
                patch.dict(os.environ, SILPO_PASSWORD="test"):
            copy_catalog(app.DB)
            app.kv("branch", app.planner.LIB["branch_id"])
            app.init()
            owner, guest = app.app.test_client(), app.app.test_client()
            owner.environ_base["HTTP_AUTHORIZATION"] = "Basic c2lscG86dGVzdA=="
            guest.environ_base["silpo.visitor"] = "test-device"
            self.assertEqual(guest.get("/api/state").status_code, 403)
            code = re.search(r">([A-F0-9]{10})</strong>",guest.get("/").text)[1]
            grant = dict(action="grant",code=code,name="Test",minutes=60)
            self.assertEqual(owner.post("/api/guests",json=dict(grant,minutes=0)).status_code,400)
            self.assertEqual(owner.post("/api/guests",json=grant).status_code,200)
            self.assertEqual(owner.post("/api/guests",json=grant).status_code,400)
            for url in ("/","/shop.html"):
                self.assertIn("window.guestProfile=",guest.get(url).text)
            profile = guest.get("/api/state").json["guest"]["profile"]
            for url in ("/api/guests","/api/snapshot","/sw.js","/silpo.db"):
                self.assertEqual(guest.get(url).status_code,403)
            self.assertEqual(guest.post("/api/guests",json=grant).status_code,403)
            original=owner.get("/api/state").json
            self.assertEqual(guest.get("/api/state").json["count"],0)
            branch="01234567-0123-4123-8123-012345678901"
            self.assertEqual(guest.post("/api/branch",json=dict(id=branch,label="Test")).status_code,200)
            with app.db() as c:
                products={x["id"]:dict(x,branch=branch,ts=100) for x in c.execute(
                    "SELECT * FROM products WHERE branch=?",(original["branch"],))}
            with patch.object(app,"collect",return_value=(100,products)),patch.object(app,"notify") as notify:
                self.assertEqual(guest.post("/api/update",json={}).status_code,200)
                for _ in range(200):
                    if not guest.get("/api/state").json["progress"]["running"]:
                        break
                    time.sleep(.05)
                notify.assert_not_called()
            self.assertEqual(guest.get("/api/state").json["count"],len(products))
            self.assertEqual(owner.get("/api/state").json,original)
            self.assertEqual(guest.get("/api/state").json["branch"],branch)
            self.assertEqual(guest.get("/api/purchases").json,[])
            self.assertEqual(guest.get("/api/marks").json,dict(fav=[],cart={}))
            old_marks=owner.get("/api/marks").json
            old_pantry=owner.get("/api/menu").json["pantry"]
            old_history=owner.get("/api/purchases").json
            pid=guest.get("/api/products").json["items"][0]["id"]
            guest.post("/api/cart",json=dict(id=pid,qty=1))
            guest.post("/api/fav",json=dict(id=pid,on=True))
            self.assertEqual(guest.get("/api/products?fav=1").json["total"],1)
            self.assertEqual(guest.get("/api/trip").json[0]["items"][0]["id"],pid)
            src=guest.get("/api/menu").json["pantry"][0]["source"]
            self.assertEqual(guest.post("/api/pantry",json=dict(source=src,before=0,amount=10)).status_code,200)
            plan=guest.post("/api/menu",json=dict(days=3,meals=3,people=2,batch=3,budget=150000))
            self.assertEqual(plan.status_code,200,plan.text[:200])
            self.assertEqual(plan.json["branch"],branch)
            self.assertEqual(guest.post("/api/purchases",json=dict(id=plan.json["id"])).status_code,200)
            self.assertEqual(owner.get("/api/marks").json,old_marks)
            self.assertEqual(owner.get("/api/menu").json["pantry"],old_pantry)
            self.assertEqual(owner.get("/api/purchases").json,old_history)
            with patch("catalog.guests.time.time",return_value=guest.get("/api/state").json["guest"]["deadline"]+1):
                self.assertEqual(guest.get("/api/trip").status_code,403)
            owner.post("/api/guests",json=dict(action="renew",profile=profile,minutes=20))
            self.assertEqual(len(guest.get("/api/purchases").json),1)
            stats = next(x for x in owner.get("/api/guests").json if x["profile"] == profile)
            self.assertGreaterEqual(stats["activity"][0]["visits"], 1)
            saved = guest.get("/api/menu").json["pantry"]
            self.assertEqual(guest.post("/api/purchases/delete", json={"all":True}).status_code, 200)
            self.assertEqual(guest.get("/api/purchases").json, [])
            self.assertEqual(guest.get("/api/menu").json["pantry"], saved)
            self.assertEqual(owner.get("/api/purchases").json, old_history)
            owner.post("/api/guests",json=dict(action="revoke",profile=profile))
            self.assertEqual(guest.get("/api/state").status_code,403)
            self.assertEqual(guest.post("/api/cart/clear",json={}).status_code,403)


if __name__ == "__main__":
    unittest.main()
