import tempfile
import unittest
from unittest.mock import patch
from werkzeug.test import Client
from catalog import server as app
from catalog import guests
from catalog import phone as serve_phone


class InviteTest(unittest.TestCase):
    def test_invite(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app,"DB",folder+"/test.db"):
            app.init()
            admin=app.app.test_client()
            admin.post("/api/branch",json=dict(id="atb"))
            friend=Client(serve_phone.guest_site)
            other=Client(serve_phone.guest_site)
            url=guests.PUBLIC_ORIGIN
            for path in ("/","/api/state","/api/guests","/api/marks","/api/branch","/api/snapshot","/shop.html"):
                self.assertEqual(other.get(url+path).status_code,403)
            invite=admin.post("/api/guests",json=dict(action="invite",name="Friend",minutes=60)).json["url"]
            token=invite.split("#")[1]
            def redeem(client):
                return client.post(url+"/redeem",json=dict(token=token),headers={"Origin":url})
            self.assertTrue(redeem(friend).status_code==200)
            self.assertEqual(redeem(friend).status_code,200)
            self.assertEqual(redeem(other).status_code,403)
            self.assertEqual(friend.get(url+"/api/guests").status_code,403)
            self.assertIn("window.guestProfile",friend.get(url+"/").text)
            self.assertEqual(friend.get(url+"/api/state").json["branch"],"")
            self.assertEqual(friend.post(url+"/api/branch",json={"id":"klass"},headers={"Origin":url}).status_code,200)
            self.assertEqual(admin.get("/api/state").json["branch"],"atb")
            ref=admin.get("/api/guests").json[0]
            self.assertEqual(ref["kind"],"active")
            self.assertEqual(friend.get(url+"/sw.js").status_code,403)
            self.assertNotIn('rel="manifest"',friend.get(url+"/").text)
            self.assertEqual(admin.post("/api/guests",json=dict(action="renew",profile=ref["profile"],permanent=True)).status_code,200)
            self.assertTrue(friend.get(url+"/api/state").json["guest"]["permanent"])
            self.assertIn('rel="manifest"',friend.get(url+"/").text)
            with friend.get(url+"/manifest.webmanifest") as response:
                self.assertEqual(response.status_code,200)
            self.assertEqual(friend.get(url+"/sw.js").status_code,200)
            role=dict(action="admin",profile=ref["profile"],admin=True)
            admin.environ_base["silpo.local"]=True
            self.assertEqual(admin.post("/api/guests",json=role).status_code,200)
            self.assertEqual(friend.get(url+"/api/state").json["branch"],"atb")
            self.assertEqual(friend.get(url+"/api/guests").status_code,200)
            self.assertEqual(friend.post(url+"/api/guests",headers={"Origin":url},json=role).status_code,403)
            friend.post(url+"/api/fav",headers={"Origin":url},json=dict(id="atb:test",on=True))
            self.assertIn("atb:test",admin.get("/api/marks").json["fav"])
            self.assertEqual(admin.post("/api/guests",json=dict(role,admin=False)).status_code,200)
            self.assertEqual(friend.get(url+"/api/state").json["branch"],"klass")
            self.assertEqual(friend.get(url+"/api/guests").status_code,403)
            admin.post("/api/guests",json=dict(action="revoke",profile=ref["profile"]))
            self.assertEqual(friend.get(url+"/api/state").status_code,403)
            self.assertEqual(friend.get(url+"/").status_code,403)
            self.assertEqual(friend.get(url+"/sw.js").status_code,403)
            from pathlib import Path
            directory=Path(folder)/"guest_profiles"
            self.assertTrue(list(directory.glob(ref["profile"]+"*.sqlite")))
            admin.post("/api/guests",json=dict(action="invite",name="Other",permanent=True))
            self.assertEqual(admin.post("/api/guests",json=dict(action="delete",profile=ref["profile"])).status_code,200)
            self.assertFalse(list(directory.glob(ref["profile"]+"*.sqlite")))
            self.assertEqual(redeem(friend).status_code,403)
            self.assertEqual([x["name"] for x in admin.get("/api/guests").json],["Other"])
            self.assertTrue(admin.get("/api/guests").json[0]["permanent"])

    def test_timed_admin_link(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app,"DB",folder+"/test.db"):
            app.init()
            owner=app.app.test_client()
            owner.environ_base["silpo.local"]=True
            owner.post("/api/branch",json={"id":"atb"})
            phone=Client(serve_phone.guest_site)
            url=guests.PUBLIC_ORIGIN
            headers={"Origin":url}
            options=dict(action="invite",name="phone",admin=True,minutes=15)
            link=owner.post("/api/guests",json=options).json["url"]
            ref=owner.get("/api/guests").json[0]
            self.assertTrue(ref["admin"])
            role=dict(action="admin",profile=ref["profile"])
            for enabled in (False,True):
                self.assertEqual(owner.post("/api/guests",json=dict(role,admin=enabled)).status_code,200)
            self.assertEqual(phone.post(url+"/redeem",json={"token":link.split("#")[1]},headers=headers).status_code,200)
            self.assertEqual(phone.get(url+"/api/state").json["branch"],"atb")
            self.assertEqual(phone.post(url+"/api/guests",headers=headers,json=options).status_code,403)
            renew=dict(action="renew",profile=ref["profile"],minutes=10)
            self.assertEqual(phone.post(url+"/api/guests",headers=headers,json=renew).status_code,403)
            owner.post("/api/guests",json=renew)
            self.assertTrue(phone.get(url+"/api/access").json["admin"])
            with patch("catalog.guests.time.time",return_value=ref["deadline"]+1):
                self.assertEqual(phone.get(url+"/api/state").status_code,403)
