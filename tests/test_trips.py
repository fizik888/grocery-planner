"""Use generated products and temporary databases, never the real shopping lists."""
import unittest
from werkzeug.test import Client

from catalog import server as app, guests, planner, phone as serve_phone, trips
from tests import test_kitchen


class Shopping(unittest.TestCase):
    setUp = test_kitchen.Kitchen.setUp
    get = test_kitchen.Kitchen.get
    post = test_kitchen.Kitchen.post

    def draft(self):
        return self.post("/api/menu",dict(budget=150000,days=7,people=2,batch=3,meals=3,
                                         exclude=["Консерви","М’ясо та ковбаси"],startDate="2027-01-20"))

    def check(self, *marks, branch=None, status=200):
        return self.post("/api/trip",dict(branch=branch or self.branch, changes=list(marks)),status)

    def test_menu_and_cart_are_independent(self):
        p = self.draft()
        item = p["items"][0]
        self.post("/api/cart",dict(id=item["id"],qty=item["qty"]))
        draft,cart = self.get("/api/trip")
        self.assertEqual(draft["budget"],p["budget"])
        self.assertEqual(sum(x["cents"] for x in draft["items"]),p["total"])
        self.assertEqual(cart["items"][0]["cents"],item["cents"])
        self.assertNotEqual(cart["items"][0]["mark"]["key"],draft["items"][0]["mark"]["key"])
        mark=draft["items"][0]["mark"]
        before=self.get("/api/profile-sync")
        result=self.check(dict(mark,on=True),dict(draft["includeCart"],on=True))
        self.assertEqual(result["rejected"],[])
        self.assertEqual(result["lists"],self.get("/api/trip"))
        self.assertTrue(result["lists"][0]["includeCart"]["on"])
        self.assertFalse(result["lists"][1]["items"][0]["mark"]["on"])
        after=self.get("/api/profile-sync")
        self.assertNotEqual(before["trip"],after["trip"])
        for key in ("menu","draft","marks","pantry"):
            self.assertEqual(before[key],after[key])
        self.assertFalse(self.get("/api/purchases"))
        self.post("/api/purchases",dict(id=p["id"],revision=p["revision"]))
        confirmed=self.get("/api/trip")[0]
        self.assertEqual(confirmed["kind"],"confirmed")
        self.assertTrue(confirmed["items"][0]["mark"]["on"])
        self.assertTrue(confirmed["includeCart"]["on"])

    def test_parallel_changes_and_old_retries(self):
        self.draft()
        a,b=[item["mark"] for item in self.get("/api/trip")[0]["items"][:2]]
        ack=self.check(dict(a,on=True))["lists"][0]["items"][0]["mark"]
        self.assertEqual(self.check(dict(a,on=True))["lists"][0]["items"][0]["mark"],ack)
        self.assertTrue(all(x["mark"]["on"] for x in self.check(dict(b,on=True))["lists"][0]["items"][:2]))
        self.check(dict(ack,on=False))
        retry=self.check(dict(a,on=True))
        self.assertEqual(retry["rejected"],[a["key"]])
        self.assertFalse(retry["lists"][0]["items"][0]["mark"]["on"])
        self.assertTrue(retry["lists"][0]["items"][1]["mark"]["on"])
        for edits in ([],[1],[a,a],[dict(a,on=1)],[dict(a,key="unknown")],[dict(a,rev=False)]):
            self.check(*edits,status=400)
        self.check(a,branch="klass",status=409)

    def test_cart_edit_and_price(self):
        for code,weighted,qty in (("531296",True,750),("435223",False,3)):
            pid=self.by_sku[code]
            with app.db() as c:
                entry=c.execute("SELECT * FROM products WHERE id=?",(pid,)).fetchone()
                rate=trips._rate(entry)
            args=dict(id=pid,qty=qty,before="",branch=self.branch,weighted=weighted,rate=rate)
            for wrong in (dict(branch="atb"),dict(rate=rate+1),dict(weighted=not weighted),dict(id="gone")):
                self.post("/api/trip/cart",dict(args,**wrong),409)
            for wrong in (-1,True,0.5,100001 if weighted else 1001):
                self.post("/api/trip/cart",dict(args,qty=wrong),400)
            self.post("/api/trip/cart",args)
            self.post("/api/trip/cart",args,409)
            line=self.get("/api/trip")[-1]["items"][0]
            self.assertEqual(line["qty"],qty)
            self.assertAlmostEqual(line["cents"]/100,self.get("/api/cart")["total"])
            mark=line["mark"]
            self.check(dict(mark,on=True))
            self.post("/api/cart",dict(id=pid,qty=qty))
            self.assertTrue(self.get("/api/trip")[-1]["items"][0]["mark"]["on"])
            previous=self.get("/api/profile-sync")["marks"]
            self.post("/api/trip/cart",dict(args,qty=qty+1,before=mark["key"]))
            self.assertNotEqual(previous,self.get("/api/profile-sync")["marks"])
            changed=self.check(dict(mark,on=True))
            self.assertEqual(changed["rejected"],[mark["key"]])
            next_mark=changed["lists"][-1]["items"][0]["mark"]
            self.assertFalse(next_mark["on"])
            self.post("/api/trip/cart",dict(args,qty=0,before=next_mark["key"]))
            self.assertEqual(self.get("/api/trip")[-1]["items"],[])
            # Removing and re-adding the same quantity must not revive the old checkmark.
            self.post("/api/trip/cart",args)
            self.assertNotEqual(self.get("/api/trip")[-1]["items"][0]["mark"]["key"],mark["key"])
            self.post("/api/cart",dict(id=pid,qty=0))

    def test_admin_shares_guest_does_not(self):
        origin=guests.PUBLIC_ORIGIN
        headers={"Origin":origin}
        def redeem(admin):
            url=self.post("/api/guests",dict(action="invite",name="Preview",admin=admin,minutes=30))["url"]
            client=Client(serve_phone.guest_site)
            self.assertEqual(client.post(origin+"/redeem",json={"token":url.split("#")[1]},headers=headers).status_code,200)
            return client
        self.draft()
        owner=self.get("/api/trip")
        phone,visitor=redeem(True),redeem(False)
        self.assertEqual(phone.get(origin+"/api/trip").json,owner)
        self.assertEqual(visitor.get(origin+"/api/trip").json[0]["items"],[])
        payload=dict(branch=self.branch,changes=[dict(owner[0]["items"][0]["mark"],on=True)])
        self.assertEqual(phone.post(origin+"/api/trip",json=payload,headers=headers).json["rejected"],[])
        self.assertTrue(self.get("/api/trip")[0]["items"][0]["mark"]["on"])
        blocked=visitor.post(origin+"/api/trip",json=payload,headers=headers)
        self.assertTrue(blocked.status_code==409 or blocked.json["rejected"])
        for path in ("/shop.html","/trip.js","/trip.css","/product.js","/product.css"):
            with visitor.get(origin+path) as resp:
                self.assertEqual(resp.status_code,200)

    def test_mark_does_not_follow_store(self):
        def switch(branch):
            self.post("/api/branch",dict(id=branch))
        self.post("/api/cart",dict(id=self.by_sku["531296"],qty=500))
        mark=self.get("/api/trip")[-1]["items"][0]["mark"]
        self.check(dict(mark,on=True))
        for branch in ("atb","klass"):
            switch(branch)
            with app.app.test_request_context():
                app.g.market=branch
                with app.db() as c:
                    c.execute("""INSERT INTO products(branch,id,title,stock,price,unit_price,weighted,cat)
                                 VALUES(?, 'item','Товар', NULL,22,220,1,'Овочі')""",(branch,))
            self.assertFalse(self.get("/api/trip")[-1]["items"])
            self.post("/api/trip/cart",dict(branch=branch,id="item",qty=125,rate=220,weighted=True,before=""))
            cart=self.get("/api/trip")[-1]
            self.assertEqual(cart["items"][0]["cents"],2750)
            self.assertFalse(cart["items"][0]["mark"]["on"])
            self.assertEqual(self.check(dict(mark,on=True),branch=branch)["rejected"],[mark["key"]])
            self.check(dict(cart["items"][0]["mark"],on=True),branch=branch)
        switch(self.branch)
        self.assertTrue(self.get("/api/trip")[-1]["items"][0]["mark"]["on"])


if __name__=="__main__":
    unittest.main()
