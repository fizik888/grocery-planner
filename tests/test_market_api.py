import unittest
from unittest.mock import AsyncMock, Mock

from catalog import markets


class CatalogRequests(unittest.IsolatedAsyncioTestCase):
    def client(self, result, code=200):
        response = Mock(ok=code==200,status=code,headers={},
                        json=AsyncMock(return_value=result),dispose=AsyncMock())
        return Mock(get=AsyncMock(return_value=response),post=AsyncMock(return_value=response))

    async def test_atb(self):
        client = self.client({"page_count":3,"markup":'<div class="catalog-item"></div>'},301)
        doc, pages = await markets.catalog_api(client,"atb","https://www.atbmarket.com/catalog/demo")
        self.assertTrue(doc.css_first(".catalog-item"))
        self.assertEqual(pages,["/catalog/demo?page=2","/catalog/demo?page=3"])
        self.assertEqual(client.get.call_args.args[0],"https://www.atbmarket.com/catalog/load-more-products/demo?page=1")

    async def test_klass(self):
        data = {"response":{"products_count":1,"html":{"products":'<div class="j-catalog-card"></div>',"pagination":""}}}
        client = self.client(data)
        url = "https://klassmarket.ua/moloko/filter/page=all/"
        doc, pages = await markets.catalog_api(client,"klass",url)
        self.assertTrue(doc.css_first(".j-catalog-card"))
        self.assertEqual(client.post.call_args.kwargs["form"],{"catalogBuilder":"1"})
        data["response"]["products_count"]=2
        with self.assertRaises(ValueError):
            await markets.catalog_api(client,"klass",url)

    async def test_rate_limit(self):
        with self.assertRaises(markets.RateLimited):
            await markets.catalog_api(self.client({},429),"klass","https://klassmarket.ua/moloko/")
