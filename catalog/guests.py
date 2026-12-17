"""Time-limited profiles bound to a Tailscale device, separate from the owner's data."""
from contextlib import closing, contextmanager
from pathlib import Path
import os
import re
import hashlib
import secrets
import sqlite3
import time

from flask import g, has_app_context, jsonify, request

from .paths import PUBLIC_ORIGIN_FILE


FOREVER = 253402300799


def init(c):
    c.executescript("""
        CREATE TABLE IF NOT EXISTS activated_links(invite TEXT PRIMARY KEY,session TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS activity(profile TEXT,day TEXT,first REAL,last REAL,visits INTEGER,PRIMARY KEY(profile,day));
        CREATE TABLE IF NOT EXISTS guest_codes(
          device TEXT PRIMARY KEY, code TEXT UNIQUE NOT NULL, deadline REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS guest_access(
          device TEXT PRIMARY KEY, profile TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
          deadline REAL NOT NULL);
    """)
    if "admin" not in {r[1] for r in c.execute("PRAGMA table_info(guest_access)")}:
        c.execute("ALTER TABLE guest_access ADD COLUMN admin INTEGER NOT NULL DEFAULT 0")
    if "issuer" not in {r[1] for r in c.execute("PRAGMA table_info(guest_access)")}:
        c.execute("ALTER TABLE guest_access ADD COLUMN issuer TEXT NOT NULL DEFAULT ''")


def current_profile():
    if has_app_context():
        guest=getattr(g,"guest",None)
        if guest and guest.get("admin"):
            return None
        return guest or getattr(g, "device", None)


@contextmanager
def connection(db):
    profile = current_profile()
    path = Path(db).resolve()
    if profile:
        directory = path.parent / ("device_profiles" if profile.get("device") else "guest_profiles")
        directory.mkdir(exist_ok=True)
        path = directory / (profile["profile"] + ".sqlite")
    market = getattr(g,"market",None) if has_app_context() else None
    if market in ("atb","klass"):
        with closing(sqlite3.connect(path.with_suffix("."+market+".sqlite"),timeout=30)) as c, c:
            c.row_factory=sqlite3.Row
            c.execute("ATTACH DATABASE ? AS personal",(str(path),))
            c.executescript("""
              CREATE TABLE IF NOT EXISTS main.cart(id TEXT PRIMARY KEY, qty REAL, ts REAL);
              CREATE TABLE IF NOT EXISTS main.fav(id TEXT PRIMARY KEY, ts REAL);
              CREATE TABLE IF NOT EXISTS main.products AS SELECT * FROM personal.products WHERE 0;
              CREATE UNIQUE INDEX IF NOT EXISTS main.pid ON products(branch,id);
              CREATE INDEX IF NOT EXISTS main.bycat ON products(branch,cat);
              CREATE TABLE IF NOT EXISTS main.history(branch TEXT,id TEXT,ts REAL,price REAL,old REAL,
                PRIMARY KEY(branch,id,ts)) WITHOUT ROWID;
            """)
            yield c
        return
    with closing(sqlite3.connect(path, timeout=30)) as c, c:
        c.row_factory = sqlite3.Row
        yield c


def _public_origin():
    value = os.getenv("SILPO_PUBLIC_ORIGIN")
    if value is None and PUBLIC_ORIGIN_FILE.is_file():
        value = PUBLIC_ORIGIN_FILE.read_text(encoding="utf-8-sig")
    return (value or "https://your-host.example.invalid:8443").strip().rstrip("/")


PUBLIC_ORIGIN = _public_origin()
COOKIE = "__Host-catalogGuest"


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def public_entry(db):
    if request.method == "GET" and request.path == "/join":
        return """<!doctype html><html lang="uk"><meta charset="utf-8">
        <meta name="viewport" content="width=device-width,initial-scale=1">
        <title>Запрошення до каталогу</title>
        <body style="background:#202020;color:white;font:18px system-ui;text-align:center;padding:12vh 20px">
        <h2>Мій каталог</h2><p id="notice">Відкриваємо гостьовий профіль…</p>
        <script>
        (async()=>{
          const token=location.hash.slice(1);
          history.replaceState(null,"","/join");
          if(!token){location.replace("/");return}
          try{
            const r=await fetch("/redeem",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({token})});
            if(r.ok){location.replace("/");return}
            document.querySelector("#notice").textContent="Запрошення вже використане або термін його дії минув. Попросіть нове посилання.";
          }catch{document.querySelector("#notice").textContent="Немає зв’язку. Відкрийте посилання ще раз."}
        })();
        </script></body></html>"""
    if request.method=="POST" and request.headers.get("Origin")!=PUBLIC_ORIGIN:
        return "",403
    if request.method=="POST" and request.path=="/redeem":
        data=request.get_json(silent=True)
        token=data.get("token") if isinstance(data,dict) else None
        if not isinstance(token,str) or len(token)!=43:
            return "",403
        session=secrets.token_urlsafe(32)
        with db() as c:
            changed=c.execute("UPDATE guest_access SET device=? WHERE device=? AND deadline>?",
                              ("session:"+digest(session),"invite:"+digest(token),time.time())).rowcount
            if changed:
                c.execute("INSERT INTO activated_links VALUES(?,?)",(digest(token),digest(session)))
            else:
                existing=digest(request.cookies.get(COOKIE,""))
                if c.execute("""SELECT 1 FROM activated_links l JOIN guest_access a
                           ON a.device='session:'||l.session
                           WHERE l.invite=? AND l.session=? AND a.deadline>?""",
                           (digest(token),existing,time.time())).fetchone():
                    return jsonify(ok=True)
                return "",403
        res=jsonify(ok=True)
        res.set_cookie(COOKIE,session,secure=True,httponly=True,samesite="Lax",max_age=365*86400,path="/")
        return res
    session=request.cookies.get(COOKIE,"")
    if len(session)!=43:
        return "Відкрийте персональне посилання-запрошення від власника каталогу.",403
    request.environ["silpo.visitor"]="session:"+digest(session)


def authorize(db, device):
    now = time.time()
    with db() as c:
        row = c.execute("SELECT profile,name,deadline,admin FROM guest_access WHERE device=? AND deadline>?",
                        (device, now)).fetchone()
        if not row:
            if request.environ.get("silpo.public") or request.path not in ("/", "/shop.html"):
                return jsonify(error="Гостьовий доступ неактивний"), 403
            c.execute("DELETE FROM guest_codes WHERE deadline<=?", (now,))
            c.execute("INSERT OR IGNORE INTO guest_codes VALUES(?,?,?)",
                      (device, secrets.token_hex(5).upper(), now+900))
            code = c.execute("SELECT code FROM guest_codes WHERE device=?", (device,)).fetchone()[0]
            return f"""<!doctype html><html lang="uk"><meta charset="utf-8">
              <meta name="viewport" content="width=device-width,initial-scale=1">
              <title>Гостьовий доступ</title>
              <body style="font:17px/1.5 system-ui;max-width:440px;margin:10vh auto;padding:20px;color:#164d42">
              <h2>Гостьовий доступ</h2>Передайте цей код власнику каталогу протягом 15 хвилин.
              <p><strong style="letter-spacing:3px;font-size:26px">{code}</strong></p>
              <p>Після підтвердження відкрийте каталог. Якщо код застарів, оновіть сторінку.</p>
              <a href="/">Відкрити каталог →</a></body></html>""", 403
        if request.path in ("/","/shop.html","/api/products","/api/menu","/api/purchases","/api/purchases/delete","/api/history","/api/cart","/api/trip/cart","/api/trip/entry","/api/fav","/api/pantry","/api/update","/api/branch","/api/cookbook","/api/cookbook/star","/api/drafts/swap"):
            c.execute("""INSERT INTO activity VALUES(?,?,?,?,1) ON CONFLICT(profile,day)
                         DO UPDATE SET visits=visits+(excluded.last-last>=1800),last=excluded.last""",
                      (row["profile"],time.strftime("%Y-%m-%d"),now,now))
    g.guest = dict(row,permanent=row["deadline"]==FOREVER,
                   admin=bool(row["admin"] and request.environ.get("silpo.public")))
    if g.guest["admin"] and request.path in ("/api/guests","/api/profile-sync"):
        return None
    if request.path in ("/sw.js","/manifest.webmanifest"):
        if not g.guest["permanent"]:
            return "",403
        if request.path=="/sw.js":
            return ("self.addEventListener('install',e=>e.waitUntil(self.skipWaiting()));"
                    "self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));"
                    "self.addEventListener('fetch',e=>e.respondWith(fetch(e.request)));",
                    200,{"Content-Type":"application/javascript"})
        return None
    if request.path not in {
        "/", "/shop.html", "/menu.js", "/mobile.css", "/kitchen.js", "/kitchen.css",
        "/pasta.webp", "/Manrope.ttf", "/Manrope-OFL.txt", "/prices.js", "/product.js", "/product.css", "/api/product",
        "/api/cookbook", "/api/cookbook/star", "/api/drafts/swap", "/192.png", "/512.png", "/manifest.webmanifest",
        "/api/state", "/api/categories", "/api/products", "/api/history", "/api/marks", "/api/fav",
        "/api/cart", "/api/cart/clear", "/api/menu", "/api/recipes", "/api/purchases", "/api/pantry", "/api/pantry/search",
        "/api/trip", "/api/trip/cart", "/api/trip/entry", "/trip.js", "/trip.css", "/api/drafts", "/api/drafts/delete", "/api/purchases/delete", "/api/access", "/api/branches", "/api/branch", "/api/update", "/api/update/stop"
    }:
        return jsonify(error="Доступно лише власнику"), 403


def delete_profile(c,profile,issuer):
    row=c.execute("SELECT device FROM guest_access WHERE profile=? AND issuer=?", (profile,issuer)).fetchone()
    if not row or not re.fullmatch("[a-f0-9]{32}",profile):
        return jsonify(error="Профіль не знайдено"),404
    root=Path(c.execute("PRAGMA database_list").fetchone()[2]).resolve().parent/"guest_profiles"
    if root.is_symlink() or root.resolve()!=root:
        return jsonify(error="Перевірте каталог профілів"),409
    c.execute("UPDATE guest_access SET deadline=0,admin=0 WHERE profile=?",(profile,))
    try:
        for network in ("",".atb",".klass"):
            for suffix in ("","-journal","-wal","-shm"):
                (root/(profile+network+".sqlite"+suffix)).unlink(missing_ok=True)
    except OSError:
        return jsonify(error="Доступ відкликано. База зайнята, повторіть видалення."),409
    if row["device"].startswith("session:"):
        c.execute("DELETE FROM activated_links WHERE session=?", (row["device"][8:],))
    c.execute("DELETE FROM guest_codes WHERE device=?",(row["device"],))
    c.execute("DELETE FROM activity WHERE profile=?",(profile,))
    c.execute("DELETE FROM guest_access WHERE profile=? AND issuer=?",(profile,issuer))
    return jsonify(ok=True)


def register(app, db, scan_busy):
    @app.get("/api/access")
    def check_access():
        guest = getattr(g, "guest", None)
        return jsonify(admin=bool(guest and guest["admin"]),permanent=bool(guest and guest["permanent"]),seconds=max(0, guest["deadline"]-time.time()) if guest else None)

    @app.after_request
    def private_response(response):
        if request.environ.get("silpo.public"):
            if request.path=="/" and getattr(g,"guest",{}).get("permanent"):
                response.set_cookie(COOKIE,request.cookies[COOKIE],secure=True,httponly=True,
                                    samesite="Lax",max_age=365*86400,path="/")
            response.headers["Cache-Control"]="private, no-store"
            response.headers["Referrer-Policy"]="no-referrer"
            response.headers["X-Frame-Options"]="DENY"
            response.headers["X-Content-Type-Options"]="nosniff"
        if request.environ.get("silpo.visitor") or request.path.startswith("/api/") or request.path in ("/","/shop.html"):
            response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.get("/api/guests")
    def guest_list():
        with db() as c:
            return jsonify([dict(r,permanent=r["deadline"]==FOREVER,activity=[dict(a) for a in c.execute(
                "SELECT day,first,last,visits FROM activity WHERE profile=? ORDER BY day DESC LIMIT 14",(r["profile"],))]) for r in c.execute(
                "SELECT profile,name,deadline,admin, CASE WHEN device LIKE 'invite:%' THEN 'pending' WHEN device LIKE 'session:%' THEN 'active' ELSE 'device' END AS kind FROM guest_access WHERE issuer=? ORDER BY deadline DESC",(request.environ.get("silpo.device",""),))])

    @app.post("/api/guests")
    def manage_guest():
        data = request.json
        if not isinstance(data, dict):
            return jsonify(error="Перевірте дані"), 400
        issuer = request.environ.get("silpo.device","")
        action = data.get("action")
        profile = str(data.get("profile",""))
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            now = time.time()
            local = request.environ.get("silpo.local") and not issuer and not request.environ.get("silpo.visitor")
            if not local and (data.get("admin") or c.execute(
                    "SELECT 1 FROM guest_access WHERE profile=? AND admin=1",(profile,)).fetchone()):
                return jsonify(error="Керувати адміністраторами можна лише на ПК."),403
            if action=="admin":
                if issuer or request.environ.get("silpo.visitor") or not request.environ.get("silpo.local"):
                    return jsonify(error="Роль змінюється лише на ПК."),403
                if type(data.get("admin")) is not bool:
                    return jsonify(error="Перевірте роль."),400
                if not c.execute("""UPDATE guest_access SET admin=? WHERE profile=? AND issuer=''
                                    AND (device LIKE 'session:%' OR device LIKE 'invite:%')""",
                                 (data["admin"],profile)).rowcount:
                    return jsonify(error="Виберіть пристрій із запрошенням за посиланням."),409
                return jsonify(ok=True)
            if action=="delete":
                if scan_busy(profile):
                    return jsonify(error="Дочекайтеся завершення оновлення каталогу гостя."),409
                return delete_profile(c,profile,issuer)
            if action == "revoke":
                c.execute("UPDATE guest_access SET deadline=0,admin=0 WHERE profile=? AND issuer=?", (profile,issuer))
                return jsonify(ok=True)
            permanent = data.get("permanent") is True
            minutes = 1 if permanent else data.get("minutes")
            if type(minutes) is not int or not 1 <= minutes <= 525600:
                return jsonify(error="Виберіть термін від 1 хвилини до 365 днів"), 400
            deadline = FOREVER if permanent else now + minutes*60
            if action=="invite":
                name=str(data.get("name","")).strip()[:50]
                if not name:
                    return jsonify(error="Вкажіть ім’я гостя"),400
                token=secrets.token_urlsafe(32)
                c.execute("INSERT INTO guest_access(device,profile,name,deadline,issuer,admin) VALUES(?,?,?,?,?,?)",
                          ("invite:"+digest(token),secrets.token_hex(16),name,deadline,issuer,data.get("admin") is True))
                return jsonify(url=PUBLIC_ORIGIN+"/join#"+token)
            if action == "renew":
                if not c.execute("UPDATE guest_access SET deadline=? WHERE profile=? AND issuer=?",
                                 (deadline,profile,issuer)).rowcount:
                    return jsonify(error="Профіль не знайдено"), 404
            elif action == "grant":
                code = str(data.get("code","")).strip().upper()
                name = str(data.get("name","")).strip()[:50]
                row = c.execute("SELECT device FROM guest_codes WHERE code=? AND deadline>?",
                                (code, now)).fetchone()
                if not row or not name:
                    return jsonify(error="Перевірте ім’я та код. Код діє 15 хвилин."), 400
                c.execute("""INSERT INTO guest_access(device,profile,name,deadline,issuer) VALUES (?,?,?,?,?)
                             ON CONFLICT(device) DO UPDATE SET name=excluded.name, deadline=excluded.deadline, issuer=excluded.issuer""",
                          (row["device"], secrets.token_hex(16), name, deadline, issuer))
                c.execute("DELETE FROM guest_codes WHERE device=?", (row["device"],))
            else:
                return jsonify(error="Невідома дія"), 400
        return jsonify(ok=True)
