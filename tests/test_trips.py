"""Use generated products and temporary databases, never the real shopping lists."""
import unittest
from werkzeug.test import Client

from catalog import server as app, guests, planner, phone as serve_phone, trips
from tests import test_kitchen


class Shopping(unittest.TestCase):
    setUp = test_kitchen.Kitchen.setUp
    get = test_kitchen.Kitchen.get
    post = test_kitchen.Kitchen.post

    def entry(self, **changes):
        return dict(dict(branch=self.branch, listId="cart-"+self.branch, action="add",
                         id="a"*32, title="Чай", quantity="2 пачки", cents=4075), **changes)

    def test_manual_edits_and_totals_are_independent(self):
        start = self.get("/api/profile-sync")
        payload = self.entry(cents=None)
        self.post("/api/trip/entry",payload)
        self.post("/api/trip/entry",payload)
        manual, = self.get("/api/trip")[-1]["manual"]
        self.assertIsNone(manual["cents"])
        self.assertEqual(self.get("/api/cart")["items"], [])
        after = self.get("/api/profile-sync")
        self.assertNotEqual(after["trip"],start["trip"])
        for field in ("menu","pantry","draft","marks","recipes"):
            self.assertEqual(start[field],after[field])
        checked = self.check(dict(manual["mark"], on=True))["lists"][-1]["manual"][0]["mark"]
        edit = self.entry(action="edit",revision=manual["revision"])
        self.post("/api/trip/entry",edit)
        updated, = self.get("/api/trip")[-1]["manual"]
        self.assertEqual(updated["cents"],4075)
        self.assertEqual(updated["mark"],checked)
        for action in ("edit","delete"):
            self.post("/api/trip/entry",dict(edit,action=action),409)
        self.post("/api/trip/entry",dict(edit,quantity="3 пачки",revision=updated["revision"]))
        changed, = self.get("/api/trip")[-1]["manual"]
        self.assertFalse(changed["mark"]["on"])
        self.assertEqual(self.check(checked)["rejected"],[checked["key"]])
        self.post("/api/trip/entry",self.entry(action="delete",revision=changed["revision"]))
        self.assertEqual(self.get("/api/trip")[-1]["manual"],[])

    def test_v2_profile_upgrade_preserves_cart_and_marks(self):
        self.post("/api/cart",dict(id=self.by_sku["435223"],qty=3))
        mark = self.get("/api/trip")[-1]["items"][0]["mark"]
        self.check(dict(mark,on=True))
        before = self.get("/api/trip")
        # Recreate the previous schema in the temporary profile.
        with app.db() as c:
            c.executescript("""DROP TRIGGER delete_trip_entries;
                               DROP TABLE trip_entries;
                               PRAGMA user_version=2;""")
        app.prepare_profile()
        self.assertEqual(self.get("/api/trip"),before)
        self.post("/api/trip/entry",self.entry())
        app.prepare_profile()
        cart = self.get("/api/trip")[-1]
        self.assertEqual(cart["items"],before[-1]["items"])
        self.assertEqual(len(cart["manual"]),1)

    def test_custom_items_follow_only_their_menu(self):
        plan = self.draft()
        entry = self.entry(listId=plan["id"])
        self.post("/api/trip/entry",entry)
        draft,cart = self.get("/api/trip")
        self.assertEqual(cart["manual"],[])
        self.assertEqual(len(draft["manual"]),1)
        self.post("/api/purchases",dict(id=plan["id"],revision=plan["revision"]))
        self.assertEqual(self.get("/api/trip")[0]["manual"],draft["manual"])
        self.assertEqual(self.get("/api/purchases")[0]["total"],plan["total"])
        self.post("/api/purchases/delete",dict(id=plan["id"]))
        with app.db() as c:
            self.assertIsNone(c.execute("SELECT * FROM trip_entries").fetchone())
        self.post("/api/trip/entry",entry,409)

    def test_manual_validation(self):
        for bad in (dict(title="   "),dict(title="x"*121),dict(title=["abc"]),dict(quantity="x"*41),
                    dict(quantity="a\nb"),dict(id="bad"),dict(cents=True),dict(cents=0.9),dict(cents=-1),
                    dict(cents=100000001),dict(action="other")):
            self.post("/api/trip/entry",self.entry(**bad),400)
        for conflict in (dict(branch="atb"),dict(listId="cart-klass"),dict(listId="f"*32)):
            self.post("/api/trip/entry",self.entry(**conflict),409)
        self.assertFalse(self.get("/api/trip")[-1]["manual"])

    def test_catalogue_drawer_uses_list_amounts(self):
        self.post("/api/cart",dict(id=self.by_sku["435223"],qty=2))
        self.post("/api/trip/entry",self.entry())
        self.post("/api/trip/entry",self.entry(id="b"*32,cents=None))
        self.post("/api/trip/entry",dict(branch=self.branch,action="budget",before=None,cents=5000))
        data = self.get("/api/cart")
        cart = self.get("/api/trip")[-1]
        self.assertEqual(data["budget"],cart["budget"])
        self.assertEqual(data["knownCents"],sum(x["cents"] or 0 for x in cart["items"]+cart["manual"]))
        self.assertEqual(len(data["manual"]),2)
        self.post("/api/cart/clear",{})
        self.assertEqual(self.get("/api/cart")["knownCents"],4075)
        self.assertEqual(self.get("/api/trip")[-1]["manual"],cart["manual"])

    def test_offline_batch_retries_do_not_restore_old_ticks(self):
        entry = self.entry(on=True)
        plan = self.draft()
        draft = self.get("/api/drafts")[0]
        self.post("/api/drafts/delete",dict(id=draft["id"],ts=draft["ts"]))
        expired = self.entry(on=True,id="e"*32,listId=plan["id"])
        body = dict(branch=self.branch,changes=[],adds=[entry,expired])
        first = self.post("/api/trip",body)
        self.assertEqual(list(first["failedAdds"]),[expired["id"]])
        accepted, = first["lists"][-1]["manual"]
        self.assertTrue(accepted["mark"]["on"])
        self.check(dict(accepted["mark"],on=False))
        retry, = self.post("/api/trip",body)["lists"][-1]["manual"]
        self.assertEqual(retry["revision"],accepted["revision"])
        self.assertFalse(retry["mark"]["on"])
        for adds in ([entry,entry],[None],[dict(entry,action="delete")],[dict(entry,on="yes")],
                     [dict(entry,branch="klass")],{},[entry]*13):
            self.post("/api/trip",dict(body,adds=adds),400)
        self.assertEqual(self.get("/api/trip")[-1]["manual"],[retry])

    def test_cart_budget_and_entries_per_store(self):
        limit = dict(branch=self.branch,action="budget",cents=12050,before=None)
        for value in (0,-2,True,0.1,100000001):
            self.post("/api/trip/entry",dict(limit,cents=value),400)
        start = self.get("/api/profile-sync")["trip"]
        self.post("/api/trip/entry",limit)
        self.assertNotEqual(start,self.get("/api/profile-sync")["trip"])
        self.post("/api/trip/entry",dict(limit,cents=1),409)
        self.post("/api/trip/entry",self.entry())
        for branch,eid in (("atb","b"*32),("klass","c"*32)):
            self.post("/api/branch",dict(id=branch))
            other = self.get("/api/trip")[-1]
            self.assertIsNone(other["budget"])
            self.assertFalse(other["manual"])
            self.post("/api/trip/entry",dict(limit,branch=branch,cents=200))
            self.post("/api/trip/entry",self.entry(branch=branch,listId=other["id"],id=eid))
            self.assertEqual(self.get("/api/trip")[-1]["budget"],200)
            self.assertEqual(len(self.get("/api/trip")[-1]["manual"]),1)
            self.post("/api/trip/entry",self.entry(),409)
        self.post("/api/branch",dict(id=self.branch))
        cart = self.get("/api/trip")[-1]
        self.assertEqual(cart["budget"],12050)
        self.assertEqual(len(cart["manual"]),1)
        self.post("/api/trip/entry",dict(limit,cents=None,before=12050))
        self.assertIsNone(self.get("/api/trip")[-1]["budget"])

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
        self.assertEqual(phone.post(origin+"/api/trip/entry",json=self.entry(),headers=headers).status_code,200)
        self.assertEqual(self.get("/api/trip")[-1]["manual"][0]["title"],"Чай")
        visitor.post(origin+"/api/branch",json={"id":self.branch},headers=headers)
        self.assertEqual(visitor.get(origin+"/api/trip").json[-1]["manual"],[])
        self.assertEqual(visitor.post(origin+"/api/trip/entry",json=self.entry(title="Кава"),headers=headers).status_code,200)
        self.assertEqual(visitor.get(origin+"/api/trip").json[-1]["manual"][0]["title"],"Кава")
        self.assertEqual(phone.get(origin+"/api/trip").json[-1]["manual"][0]["title"],"Чай")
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
