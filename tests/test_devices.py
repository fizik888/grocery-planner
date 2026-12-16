import tempfile
import unittest
from unittest.mock import patch
from werkzeug.test import Client
from catalog import server as app
from catalog import phone as serve_phone


class DeviceProfiles(unittest.TestCase):
    def test_independent_devices(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app, "DB", folder+"/test.db"), \
                patch.object(serve_phone,"self_id","desktop"), \
                patch.object(serve_phone,"identify",side_effect=lambda ip:(ip,True)):
            app.init()
            pc = app.app.test_client()
            def remote(node):
                def site(env,start):
                    env.update(SERVER_PORT="5011",REMOTE_ADDR="127.0.0.1",
                               HTTP_X_FORWARDED_FOR=node,HTTP_X_FORWARDED_PROTO="https")
                    return serve_phone.site(env,start)
                return Client(site)
            a,b = remote("phone"),remote("tablet")
            pc.post("/api/branch",json={"id":"atb"})
            self.assertEqual(remote("desktop").get("/api/state").json["branch"],"atb")
            self.assertEqual(a.get("/api/state").json["branch"],"")
            for client in (a,b):
                self.assertEqual(client.post("/api/branch",json={"id":"klass"}).status_code,200)
            a.post("/api/cart",json=dict(id="example",qty=1))
            a.post("/api/fav",json=dict(id="example",on=True))
            self.assertEqual(b.get("/api/marks").json,dict(cart={},fav=[]))
            self.assertEqual(remote("phone").get("/api/marks").json["fav"],["example"])
            with patch("catalog.markets.scan",return_value=(100,{})):
                self.assertEqual(a.post("/api/update",json={}).status_code,200)
                import time
                for _ in range(100):
                    if not a.get("/api/state").json["progress"]["running"]:
                        break
                    time.sleep(.02)
            self.assertTrue(a.get("/api/state").json["updated"])
            self.assertFalse(b.get("/api/state").json["updated"])
            a.post("/api/branch",json={"id":app.planner.LIB["branch_id"],"label":"Private"})
            self.assertEqual(b.get("/api/state").json["branch"],"klass")
            self.assertEqual(pc.get("/api/state").json["branch"],"atb")
            self.assertIsNone(b.get("/api/state").json["silpo"])
            self.assertIn("window.deviceProfile",a.get("/").text)
