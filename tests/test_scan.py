import tempfile
import unittest
from unittest.mock import patch

from catalog import server as app


def product(key):
    return dict(id=key,title="Лимон",price=71.99,displayPrice=7.20,displayRatio="100г",
                ratio="кг",weighted=True,sectionSlug="citrus",stock=4)


class Scan(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for name, value in [("DB",folder.name+"/test.db"),("promo_map",lambda b:{}),
                            ("categories",self.categories),("notify",lambda *args:None)]:
            mock = patch.object(app,name,value)
            mock.start()
            self.addCleanup(mock.stop)
        app.init()
        self.bad = False
        self.calls = []

    def categories(self,b,sections):
        sections["citrus"]="fruit"
        return [("ads","Promo"),("fruit","Fruit")]

    def page(self,b,slug,offset):
        self.calls.append((slug,offset))
        x=product("a" if not offset else "b")
        if offset and self.bad:
            x["id"]="a"
        return dict(total=2 if slug=="fruit" else 1,limit=1,offset=offset,items=[x])

    def test_partial_is_not_committed(self):
        with patch.object(app,"page",self.page):
            app.scrape("branch")
            self.assertFalse(app.scan_state(None, "branch")["error"])
            previous=app.kv("updated:branch")
            self.bad=True
            app.scrape("branch")
            self.assertTrue(app.scan_state(None, "branch")["error"])
            self.assertEqual(self.calls.count(("fruit",1)),3)
            self.assertEqual(self.calls.count(("ads",0)),2)
            self.assertEqual(app.kv("updated:branch"),previous)
        with app.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM history").fetchone()[0],2)
            row=c.execute("SELECT * FROM products WHERE id='a'").fetchone()
            self.assertEqual(row["cat"],"Fruit")
            self.assertEqual(row["unit_price"],71.99)

    def test_retry_changed_total(self):
        def unstable(b,s,o):
            j=self.page(b,s,o)
            if o and self.calls.count((s,o))==1:
                j["total"]+=1
            return j
        with patch.object(app,"page",unstable):
            app.scrape("branch")
            self.assertFalse(app.scan_state(None, "branch")["error"])
            self.assertEqual(self.calls.count(("fruit",1)),2)
            self.assertEqual(self.calls.count(("ads",0)),1)

    def test_wrong_branch_and_truncated_page(self):
        for batch in ([],[dict(product("a"),branchId="wrong")]):
            with patch.object(app,"page",return_value=dict(total=1,limit=100,offset=0,items=batch)):
                app.scrape("branch")
                self.assertTrue(app.scan_state(None, "branch")["error"])
                self.assertFalse(app.kv("updated:branch"))
