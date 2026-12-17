import os, tempfile, threading, subprocess
from pathlib import Path
from tests.fixtures import copy_catalog
from werkzeug.serving import make_server
from catalog import server as app
with tempfile.TemporaryDirectory() as temp:
    app.DB = copy_catalog(temp+"/test.db")
    app.init()
    app.kv("branch",app.planner.LIB["branch_id"])
    with app.db() as c:
        c.execute("DELETE FROM guest_access")
        c.execute("DELETE FROM guest_codes")
        c.execute("DELETE FROM trip_entries")
        c.execute("DELETE FROM kv WHERE k GLOB 'trip-budget:*'")
    client = app.app.test_client()
    if not client.get("/api/purchases").json:
        sample = client.post("/api/menu",json=dict(days=7,meals=3,people=2,batch=3,budget=300000)).json
        assert client.post("/api/purchases",json={"id":sample["id"]}).status_code == 200
    os.environ["SILPO_PASSWORD"]="temporary-test"
    def test_site(environ, start_response):
        if environ.get("HTTP_X_TEST_DEVICE") == "guest" or "testDevice=guest" in environ.get("HTTP_COOKIE",""):
            environ["silpo.visitor"] = "browser-test-only"
        return app.app(environ,start_response)
    server=make_server("127.0.0.1",5214,test_site,threaded=True)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    try:
        subprocess.run(["node",str(Path(__file__).with_name("test_mobile.cjs"))],check=True,timeout=50)
    finally:
        server.shutdown()
