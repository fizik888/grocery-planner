"""Product previews only resolve a catalog ID in the active Silpo branch."""
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

from catalog import server as app
from catalog import planner
from catalog import silpo_card


class CardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db = patch.object(app, "DB", os.path.join(temp.name, "shop.db"))
        db.start()
        self.addCleanup(db.stop)
        app.init()
        silpo_card._CACHE.clear()
        self.addCleanup(silpo_card._CACHE.clear)
        self.client = app.app.test_client()
        self.client.environ_base["silpo.local"] = True
        self.branch = planner.LIB["branch_id"]
        self.sku = "813069"
        product = planner.EVERYDAY_PRODUCTS[self.sku]["product"]
        self.pid = product["product_id"]
        app.kv("branch", self.branch)
        self.slug = "plastivtsi-813069"
        with app.db() as c:
            c.execute("INSERT INTO products(branch,id,title,slug,price) VALUES(?,?,?,?,?)",
                      (self.branch,self.pid,product["title"],self.slug,42))
        self.data = dict(branchId=self.branch, id=self.pid, slug=self.slug, displayPrice=43,
                         media=["first-photo.png","second-photo.jpg","first-photo.png","https://invalid.invalid"],
                         attributeGroups=[dict(tag="Склад", key="composition", attributes=[
                             dict(attribute={"title":"Склад"}, value=dict(title="<b>Овес</b>"))]),
                             dict(tag="Харчова цінність", key="nutrient", attributes=[
                             dict(attribute={"title":"Жир"}, value=dict(title=0)),
                             dict(attribute={"title":"Вода"}, value=dict(title=None))])],
                         barcodes=["12345678", "invalid"], description="no desc yet")
        mock = patch.object(app.S, "get")
        self.fetch = mock.start()
        self.addCleanup(mock.stop)
        self.fetch.return_value = Mock(status_code=200, json=Mock(return_value=self.data))

    def get(self, **kw):
        return self.client.get("/api/product", query_string={**dict(branch=self.branch,id=self.pid), **kw})

    def test_read_and_cache(self):
        out = self.get().json
        self.assertEqual(out["ingredient"]["sku"], self.sku)
        d = out["detail"]
        self.assertEqual(len(d["images"]),2)
        self.assertTrue(all(url.startswith("https://images.silpo.ua/") for url in d["images"]))
        self.assertEqual(d["groups"][0]["rows"], [["Склад", "Овес"]])
        self.assertEqual(d["groups"][1]["rows"], [["Жир", "0"]])
        self.assertEqual(d["codes"],["12345678"])
        self.assertEqual(self.get().json, out)
        self.assertEqual(self.fetch.call_count,1)
        self.assertEqual(self.fetch.call_args.args[0],f"{app.API}/branches/{self.branch}/products/{self.slug}")
        self.assertEqual(self.fetch.call_args.kwargs["params"],{"deliveryType":"SelfPickup"})
        with app.db() as c:
            self.assertEqual(c.execute("SELECT price FROM products").fetchone()[0],42)
        self.fetch.side_effect=requests.Timeout()
        with patch("catalog.silpo_card.time.time",return_value=d["fetched"]+800):
            self.assertTrue(self.get().json["detail"]["stale"])
        with patch("catalog.silpo_card.time.time",return_value=d["fetched"]+90000):
            self.assertIsNone(self.get().json["detail"])

    def test_other_store_or_invalid_id_not_loaded(self):
        for other in ("klass","atb","", "00000000-0000-0000-0000-000000000000"):
            self.assertEqual(self.get(branch=other).status_code,400)
        self.assertEqual(self.get(id="absent").status_code,404)
        with app.db() as c:
            c.execute("UPDATE products SET slug='../../invalid'")
        self.assertEqual(self.get().status_code,404)
        self.fetch.assert_not_called()

    def test_missing_data_and_wrong_product(self):
        self.data["id"]="different"
        self.assertIsNone(self.get().json["detail"])
        self.fetch.side_effect=requests.Timeout()
        self.assertIsNone(self.get().json["detail"])
        self.assertEqual(self.fetch.call_count,2)


if __name__=="__main__":
    unittest.main()
