import re
from pathlib import Path
import unittest
from urllib.parse import urlsplit

from catalog import server
from catalog.paths import DATABASE, ROOT


class ProjectPaths(unittest.TestCase):
    def test_startup_paths_no_longer_depend_on_cwd(self):
        self.assertEqual(Path(server.DB), DATABASE)
        self.assertEqual(DATABASE.parent, ROOT)

    def test_public_asset_urls_stay_compatible(self):
        client = server.app.test_client()
        urls = {"/", "/shop.html", *("/" + name for name in server.ASSET_FILES)}
        for url in sorted(urls):
            with self.subTest(url=url):
                with client.get(url, environ_overrides={"silpo.local": True}) as response:
                    self.assertEqual(response.status_code, 200)
                    if url in ("/", "/shop.html"):
                        self.assertIn("window.localPC=true", response.text)
                        refs = re.findall(r'(?:href|src)="(/[^"]+)"', response.text)
                        for ref in refs:
                            self.assertIn(urlsplit(ref).path, urls)
        for url in ("/silpo.db", "/public-origin.txt", "/devices.json", "/data/recipes/home_recipes.json"):
            self.assertEqual(client.get(url, environ_overrides={"silpo.local": True}).status_code, 404)
