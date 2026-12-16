import gzip, hashlib, hmac, math, random
import asyncio
from . import planner, guests, markets, kitchen, silpo_card
from .paths import CATEGORIES_FILE, DATABASE, PAGES_DIR, STATIC_DIR
from flask import g
import sqlite3, threading, time, re, json, sys, os, webbrowser
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import date, timedelta
import requests
from flask import Flask, jsonify, request, send_from_directory

API = "https://sf-ecom-api.silpo.ua/v1/uk"
IMG = "https://images.silpo.ua/v2/products/300x300/webp/"
DB = str(DATABASE)
LIMIT = 100  # товаров на страницу; если сервер отдаёт меньше — подстраиваемся сами
WORKERS = max(1, min(16, int(os.environ.get("SILPO_WORKERS", 12))))  # параллельных запросов; при ошибках 429 уменьшите
NEW_COLS = {"until": "TEXT", "prev": "REAL", "changed": "REAL", "stock": "REAL", "pack": "REAL"}

S = requests.Session()
S.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
    "Accept": "application/json", "Origin": "https://silpo.ua", "Referer": "https://silpo.ua/"})
app = Flask(__name__, static_folder=None)
app.json.ensure_ascii = False
lock = threading.Lock()
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


def db():
    return guests.connection(DB)


planner.register(app, db)
kitchen.register(app, db)
silpo_card.register(app, db, S, API, IMG)


@app.after_request
def compact_catalog(response):
    """Keep large JSON reads small over the phone connection."""
    if (request.method == "GET" and response.status_code == 200 and
            request.path in {"/api/recipes", "/api/menu", "/api/cookbook",
                             "/api/products", "/api/snapshot", "/api/trip", "/api/purchases"}
            and response.is_json and (response.content_length or 0) >= 4096):
        response.vary.add("Accept-Encoding")
        if request.accept_encodings["gzip"] > 0 and "Content-Encoding" not in response.headers:
            response.set_data(gzip.compress(response.get_data(), compresslevel=2))
            response.headers["Content-Encoding"] = "gzip"
    return response


def guest_scan_busy(profile):
    with lock:
        return any(key[0]==profile and state["running"] for key,state in scan_states.items())


guests.register(app, db, guest_scan_busy)


scan_states = {}
klass_slot = threading.Lock()
scan_slots = threading.BoundedSemaphore(2)


def scan_state(profile, branch):
    key = (profile["profile"] if profile else None, branch)
    return scan_states.setdefault(key, dict(running=False, done=0, total=0, msg="", error=""))


def init(private=False):
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS purchases(id TEXT PRIMARY KEY, created REAL, confirmed REAL, data TEXT);
        CREATE TABLE IF NOT EXISTS history(
          branch TEXT, id TEXT, ts REAL, price REAL, old REAL,
          PRIMARY KEY(branch,id,ts)) WITHOUT ROWID;
        CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS products(branch TEXT, id TEXT, title TEXT, lc TEXT, slug TEXT, cat TEXT,
          img TEXT, price REAL, old REAL, unit_price REAL, unit TEXT, weighted INT, ratio TEXT, ts REAL,
          PRIMARY KEY(branch, id));
        CREATE INDEX IF NOT EXISTS ix ON products(branch, cat);
        CREATE TABLE IF NOT EXISTS cart(id TEXT PRIMARY KEY, qty REAL, ts REAL);
        CREATE TABLE IF NOT EXISTS fav(id TEXT PRIMARY KEY, ts REAL);""")
        if private:
            # Legacy guest balances already account for purchases.
            c.execute("INSERT OR IGNORE INTO kv VALUES ('pantry_v1','1')")
        else:
            guests.init(c)
        planner.init_pantry(c)
        have = {r[1] for r in c.execute("PRAGMA table_info(products)")}
        for k, t in NEW_COLS.items():  # миграция старой базы
            if k not in have:
                c.execute(f"ALTER TABLE products ADD COLUMN {k} {t}")

        if not c.execute("SELECT 1 FROM history LIMIT 1").fetchone():
            c.execute("""INSERT INTO history SELECT branch,id,ts,price,old FROM products
                         WHERE ts IS NOT NULL AND price IS NOT NULL""")


def kv(k, v=None):
    with db() as c:
        if v is None:
            r = c.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
            return r["v"] if r else ""
        c.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (k, str(v)))


_clients = threading.local()
_pause_until = 0.0
_pause_lock = threading.Lock()


def get(path, **params):
    global _pause_until
    if not hasattr(_clients, "session"):
        _clients.session = requests.Session()
        _clients.session.headers.update(S.headers)
    for attempt in range(4):
        while (pause := _pause_until - time.monotonic()) > 0:
            time.sleep(pause + random.uniform(0, 0.3))
        try:
            r = _clients.session.get(API + path, params=params, timeout=(5, 15))
            if r.status_code == 429:
                delay = max(3 * 2**attempt, num(r.headers.get("Retry-After")) or 0)
                with _pause_lock:
                    _pause_until = max(_pause_until, time.monotonic() + delay)
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as exc:
            response = getattr(exc, "response", None)
            if attempt == 3 or (response is not None and response.status_code < 500
                                and response.status_code not in (408, 429)):
                raise
            time.sleep(0.35 * 2**attempt + random.uniform(0, 0.15))


def items(j):
    return j if isinstance(j, list) else (j.get("items") or j.get("data") or [])


_br = []


def branches():
    global _br
    if _br:
        return _br
    out, off = [], 0
    while True:
        j = get("/branches", limit=500, offset=off)
        it = items(j)
        out += it
        if not it or len(out) >= (j.get("total") or 0):
            break
        off += len(it)
    for b in out:
        if b.get("branchId"):
            label = ", ".join(x for x in (b.get("cityFull"), b.get("addressFull")) if x)
            _br.append({"id": b["branchId"], "label": label or b["branchId"], "q": label.lower(),
                        "pick": bool(b.get("hasPickup"))})
    _br.sort(key=lambda b: not b["pick"])
    return _br


def pretty(slug):
    return re.sub(r"-\d+$", "", slug).replace("-", " ").capitalize()


def categories(branch, sections=None):
    if CATEGORIES_FILE.is_file():
        with CATEGORIES_FILE.open(encoding="utf-8-sig") as f:
            rows = [ln.strip().split("=", 1) for ln in f if ln.strip()]
        if rows:
            return [(r[0], r[1] if len(r)>1 else pretty(r[0])) for r in rows]
    # Use only the store's own hierarchy. Homepage links may cover a subset.
    result = get(f"/branches/{branch}/categories", limit=3000)
    entries = list(items(result))
    total = result["total"]
    while len(entries) < total:
        part = get(f"/branches/{branch}/categories", limit=3000, offset=len(entries))
        if part.get("offset") != len(entries) or not items(part) or part["total"] != total:
            raise ValueError("Неповна відповідь зі списком категорій")
        entries.extend(items(part))
    tree = {x["id"]: x for x in entries}
    if not tree or len(tree) != total or len(entries) != total:
        raise ValueError("Неповний список категорій")
    roots = {}
    for entry in entries:
        root, seen = entry, set()
        while root.get("parentId") in tree:
            if root["id"] in seen:
                raise ValueError("Помилка ієрархії категорій")
            seen.add(root["id"])
            root = tree[root["parentId"]]
        slug = root["slug"]
        if not slug:
            raise ValueError("Порожня категорія")
        if entry is root:
            roots[slug] = root.get("title") or pretty(slug)
        if sections is not None and entry.get("slug"):
            sections[entry["slug"]] = slug
    return list(roots.items())


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def grams(text):
    t = str(text).lower()
    mp = re.search(r"(\d+)\s*[xх×]\s*(\d+(?:[.,]\d+)?)\s*(кг|г|мл|л)(?![а-яіїє])", t)  # мультипак: 6x0,33 л
    if mp:
        v, u = int(mp.group(1)) * float(mp.group(2).replace(",", ".")), mp.group(3)
        return (v * 1000 if u in ("кг", "л") else v), ("кг" if u in ("кг", "г") else "л")
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(кг|г|мл|л)(?![а-яіїє])", t)
    if not m:
        return None, None
    v, u = float(m.group(1).replace(",", ".")), m.group(2)
    return (v * 1000 if u in ("кг", "л") else v), ("кг" if u in ("кг", "г") else "л")


def to_date(v):
    if isinstance(v, (int, float)) and v > 1e9:
        try:
            return date.fromtimestamp(v / 1000 if v > 1e11 else v).isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(v, str) and re.match(r"\d{4}-\d{2}-\d{2}", v):
        return v[:10]
    return None


END_KEY = re.compile(r"end|until|expir|finish|dateto|validto|to$", re.I)


def find_until(o):  # ближайшая будущая дата в полях вроде endDate / dateTo / validUntil, на любой глубине
    found = []
    if isinstance(o, dict):
        for k, v in o.items():
            found.append(find_until(v) if isinstance(v, (dict, list)) else (to_date(v) if END_KEY.search(str(k)) else None))
    elif isinstance(o, list):
        found = [find_until(x) for x in o]
    found = [d for d in found if d and d >= date.today().isoformat()]
    return min(found) if found else None


def promo_map(branch):  # id акции -> дата окончания (если у магазина есть список акций с датами)
    out = {}
    try:
        for p in items(get(f"/branches/{branch}/promotions", limit=1000)):
            d = find_until(p)
            for k in ("id", "slug", "code"):
                if d and isinstance(p, dict) and p.get(k):
                    out[str(p[k])] = d
    except Exception:
        pass
    return out


def noapos(s):
    return re.sub(r"[’ʼ'`]", "", s)  # «м'ясо» и «мясо» ищутся одинаково


def norm(it, cat, branch, ts, pm):
    title = it.get("title") or it.get("name") or ""
    price = num(it.get("displayPrice"))
    price = price if price is not None else num(it.get("price"))
    if not price or not math.isfinite(price) or price <= 0 or not title or not (it.get("id") or it.get("slug")):
        return None
    old = num(it.get("displayOldPrice") or it.get("oldPrice"))
    old = old if old and old > price else None
    weighted = bool(it.get("weighted")) or any(str(it.get(k) or "").lower() in ("кг", "kg") for k in ("unit", "ratio"))
    ratio = str(it.get("displayRatio") or "")
    unit_price, unit, pack = None, "", None
    if weighted:
        g, _ = grams(ratio)
        unit_price = num(it.get("price")) if it.get("ratio") == "кг" else None
        unit_price = unit_price or (price / g * 1000 if g else price)
        unit = "кг"
    else:
        g, unit = grams(ratio)
        if not g or re.search(r"\d\s*[xх×]\s*\d", title.lower()):
            size, measure = grams(title)
            if size:
                g, unit = size, measure
        if g:
            unit_price, pack = price / g * 1000, g
    img = it.get("image") or it.get("mainImage") or it.get("icon") or ""
    if isinstance(img, dict):
        img = img.get("url") or ""
    if img and not str(img).startswith("http"):
        img = IMG + img + ("" if "." in img else ".png")
    promos = [p for p in (it.get("promotions") or []) if isinstance(p, dict)]
    until = None
    if old or promos:
        c = [pm.get(str(p.get("id"))) for p in promos] + [find_until(it.get(k)) for k in ("promotions", "promos", "specialPrices")]
        c = [d for d in c if d]
        until = min(c) if c else None
    stock = num(it.get("stock"))
    if it.get("available") is False:
        stock = 0.0
    return dict(branch=branch, id=str(it.get("id") or it.get("slug")), title=title, lc=noapos(title.lower()),
                slug=it.get("slug") or "", cat=cat, img=img, price=price, old=old, unit_price=unit_price, unit=unit,
                weighted=int(weighted), ratio=ratio if weighted else "", ts=ts, until=until, stock=stock, pack=pack)


def page(branch, slug, off):
    return get(f"/branches/{branch}/products", limit=LIMIT, offset=off, deliveryType="SelfPickup", category=slug,
               includeChildCategories="true", sortBy="popularity", sortDirection="desc", inStock="false")


INSERT = """INSERT OR REPLACE INTO products(branch,id,title,lc,slug,cat,img,price,old,unit_price,unit,weighted,ratio,ts,until,stock,pack)
 VALUES(:branch,:id,:title,:lc,:slug,:cat,:img,:price,:old,:unit_price,:unit,:weighted,:ratio,:ts,:until,:stock,:pack)"""
UPDATE = """UPDATE products SET title=:title, slug=:slug, cat=:cat, img=:img,
 weighted=:weighted, unit=:unit, ratio=:ratio, lc=:lc, prev=CASE WHEN price<>:price THEN price ELSE prev END,
 changed=CASE WHEN price<>:price THEN :ts ELSE changed END,
 price=:price, old=:old, unit_price=:unit_price, until=:until, stock=:stock, pack=:pack, ts=:ts
 WHERE branch=:branch AND id=:id"""


def checked_page(branch, slug, offset, expected):
    result = page(branch, slug, offset)
    total, limit = result["total"], result["limit"]
    batch = result["items"]
    if (type(total) is not int or type(limit) is not int or not isinstance(batch, list)
            or result["offset"] != offset or not 0 < limit <= LIMIT or total < 0
            or (expected is not None and expected != (total, limit))
            or len(batch) != min(limit, total-offset)):
        raise ValueError(f"неповна сторінка {offset}")
    for x in batch:
        if (not isinstance(x.get("id"), str) or not x["id"] or x.get("branchId", branch) != branch
                or x.get("deliveryType", "SelfPickup") != "SelfPickup"):
            raise ValueError(f"некоректний товар на сторінці {offset}")
    return total, limit, batch


def collect(branch, progress):
    sections, complete = {}, {}
    with ThreadPoolExecutor(WORKERS) as pool:
        promos = pool.submit(promo_map, branch)
        cats = dict(categories(branch, sections))
        pending = list(cats)
        progress["total"] = len(pending)
        # Re-read only inconsistent categories, with fresh totals and offsets.
        for attempt in range(2):
            errors, totals = {}, {}
            found = {slug: {} for slug in pending}
            jobs = {pool.submit(checked_page, branch, slug, 0, None): (slug, 0)
                    for slug in pending}
            while jobs:
                finished, _ = wait(jobs, return_when=FIRST_COMPLETED)
                for future in finished:
                    slug, offset = jobs.pop(future)
                    progress["done"] += 1
                    try:
                        total, step, batch = future.result()
                    except Exception as e:
                        errors[slug] = str(e)
                        continue
                    if not offset:
                        totals[slug] = total
                        for off in range(step, total, step):
                            job = pool.submit(checked_page, branch, slug, off, (total, step))
                            jobs[job] = (slug, off)
                            progress["total"] += 1
                    found[slug].update((x["id"], x) for x in batch)
                progress["msg"] = ("Повторна перевірка" if attempt else "Завантаження") + f" · {len(complete)+sum(len(v) for v in found.values())} записів"
            for slug in pending:
                if slug in errors:
                    continue
                if len(found[slug]) != totals[slug]:
                    errors[slug] = f'{len(found[slug])} унікальних із {totals[slug]}'
                    continue
                for key, x in found[slug].items():
                    # Prefer the product's own department over promotional collections.
                    rank = (sections.get(x.get("sectionSlug")) != slug, slug)
                    if key not in complete or rank < complete[key][0]:
                        complete[key] = (rank, x)
            if not errors:
                break
            if attempt:
                first = next(iter(errors))
                raise RuntimeError(f"Каталог не змінено. {cats[first]}: {errors[first]}")
            pending = list(errors)
            progress["total"] += len(pending)
        pm = promos.result()
    if not complete:
        raise ValueError("Порожній каталог. Попередні дані збережено.")
    progress["msg"] = f"Перевірка {len(complete)} товарів"
    ts = time.time()
    rows = {}
    for key, ((_, slug), x) in complete.items():
        row = norm(x, cats[slug], branch, ts, pm)
        if not row:
            raise ValueError(f"Товар {key} без назви або ціни. Каталог не змінено.")
        rows[row["id"]] = row
    return ts, rows


def scrape(branch, profile=None, reserved=False):
    progress = scan_state(profile, branch)
    if not reserved:
        with lock:
            if progress["running"]:
                return
            progress.update(fast=False, cancel=False, running=True, done=0, total=0, msg="Завантажую категорії…", error="")
    try:
        with app.app_context(), scan_slots:
            if profile:
                if profile.get('device'):
                    g.device = profile
                else:
                    g.guest = profile
            g.market = branch
            if branch == "klass":
                with klass_slot:
                    if progress.get("cancel"):
                        raise InterruptedError()
                    run_scan(branch, progress, profile)
            else:
                run_scan(branch, progress, profile)
    except InterruptedError:
        progress["msg"] = "Оновлення зупинено. Збережено попередній каталог."
    except Exception as e:
        progress["error"] = str(e)
    finally:
        progress["running"] = False


def run_scan(branch, progress, profile):
    t0 = time.time()

    custom = CATEGORIES_FILE.is_file()
    ts, rows = asyncio.run(markets.scan(branch, progress, norm)) if branch in markets.STORES else collect(branch, progress)
    custom = custom or CATEGORIES_FILE.is_file()
    progress["msg"] = f"Збереження {len(rows)} товарів"
    with db() as c:
        old = {r[0]: r[1] for r in c.execute("SELECT id, price FROM products WHERE branch=?", (branch,))}
        missing = 0 if custom else len(old.keys() - rows.keys())
        if missing > max(10, len(old)*0.10):
            raise ValueError("Зникло понад 10% асортименту. Попередній каталог збережено.")
        new = [r for i, r in rows.items() if i not in old]
        exist = [r for i, r in rows.items() if i in old]
        changed = sum(1 for r in exist if old[r["id"]] != r["price"])
        favorites = {r[0] for r in c.execute("SELECT id FROM fav")}
        drops = [r for r in exist if r["id"] in favorites and old[r["id"]] > r["price"]]
        c.executemany("INSERT INTO history VALUES (:branch,:id,:ts,:price,:old)", rows.values())
        c.executemany(INSERT, new)
        c.executemany(UPDATE, exist)
        if not custom:
            c.execute("DELETE FROM products WHERE branch=? AND ts<?", (branch, ts))
        c.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", ("updated:" + branch, str(ts)))
    progress["msg"] = (f"Готово за {time.time() - t0:.1f} с · {len(rows)} товарів · "
                       f"нових {len(new)} · змін цін {changed} · вилучено {missing} · сторінок {progress['done']}")
    if branch in markets.STORES and "api_pages" in progress:
        progress["msg"] += f" · API: {progress['api_pages']} · HTML: {progress['html_pages']}"
    if not profile:
        notify(drops, old, progress)


def notify(drops, old, progress):
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat and drops):
        return
    lines = [f"{p['title'][:120]} · {old[p['id']]:.2f} → {p['price']:.2f} ₴" for p in drops]
    try:
        for i in range(0, len(lines), 10):
            msg = "Подешевшало в обраному\n" + "\n".join(lines[i:i+10])
            response = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                                     json={"chat_id": chat, "text": msg}, timeout=10)
            response.raise_for_status()
            if not response.json().get("ok"):
                raise ValueError()
            if i+10 < len(lines):
                time.sleep(1)
    except (requests.RequestException, ValueError):
        progress["msg"] += " · Помилка доставки в Telegram"


def update_on_start():
    branch = kv("branch")
    if branch not in markets.STORES and not UUID.fullmatch(branch):
        return
    key = "updated:" + branch
    previous = kv(key)
    delay = 60
    while kv("branch") == branch and kv(key) == previous:
        if not scan_state(None, branch)["running"]:
            scrape(branch)
            if kv(key) != previous or scan_state(None,branch).get("cancel"):
                return
        # Windows may start the server before Wi-Fi is connected.
        time.sleep(delay)
        delay = min(delay * 2, 900)


def prepare_profile():
    with db() as c:
        if c.execute("PRAGMA user_version").fetchone()[0] >= 2:
            return
    with lock:
        init(private=True)
        with db() as c:
            c.execute("PRAGMA user_version=2")


@app.before_request
def protect():
    if request.environ.get("silpo.public"):
        entry=guests.public_entry(db)
        if entry is not None:
            return entry
        if not request.environ.get("silpo.visitor"):
            return "",403
    visitor = request.environ.get("silpo.visitor")
    if visitor:
        if request.method == "POST" and not request.is_json:
            return "", 415
        denial = guests.authorize(db, visitor)
        if denial is not None:
            return denial
        if not g.guest["admin"]:
            prepare_profile()
        return None
    if request.environ.get("silpo.allowed_device") is True:
        if request.method == "POST" and not request.is_json:
            return "", 415
        node = request.environ.get("silpo.device")
        if node and request.method=="GET" and request.path in ("/","/shop.html") and request.cookies.get(guests.COOKIE):
            session = "session:"+guests.digest(request.cookies[guests.COOKIE])
            with db() as c:
                if c.execute("SELECT 1 FROM guest_access WHERE device=? AND admin=1 AND deadline>?", (session,time.time())).fetchone():
                    return "",302,{"Location":guests.PUBLIC_ORIGIN+request.full_path.rstrip("?"),"Cache-Control":"no-store"}
        if node and request.path != "/api/guests":
            g.device = dict(device=True, profile=hashlib.sha256(node.encode()).hexdigest())
            prepare_profile()
        return None
    password = os.getenv("SILPO_PASSWORD")
    if request.environ.get("silpo.local"):
        password = None
    if not password:
        if (request.remote_addr != "127.0.0.1" or request.host not in
                ("localhost:5000", "127.0.0.1:5000", "localhost") or
                "X-Forwarded-For" in request.headers):
            return "Set SILPO_PASSWORD for remote access", 403
    else:
        auth = request.authorization
        if not (auth and auth.type == "basic" and auth.username == "silpo"
                and hmac.compare_digest((auth.password or "").encode(), password.encode())):
            return "Sign in", 401, {"WWW-Authenticate": 'Basic realm="Silpo", charset="UTF-8"'}
    if request.method == "POST" and not request.is_json:
        return "", 415


@app.before_request
def select_network():
    if request.path.startswith("/api/") and request.path not in ("/api/access","/api/guests","/api/branch","/api/branches"):
        g.market = kv("branch")


def page_file(name):
    device = getattr(g, "device", None)
    if device and name in ("index.html", "shop.html"):
        with (PAGES_DIR / name).open(encoding="utf-8") as src:
            return src.read().replace("<!--PROFILE-->", "<script>window.deviceProfile=" +
                                      json.dumps(device["profile"]) + ";</script>", 1)
    guest = getattr(g, "guest", None)
    if guest and name in ("index.html", "shop.html"):
        with (PAGES_DIR / name).open(encoding="utf-8") as src:
            html=src.read()
            if not guest["permanent"]:
                html=html.replace('<link rel="manifest" href="/manifest.webmanifest" crossorigin="use-credentials">',"")
            return html.replace("<!--PROFILE-->", '<script>window.pcAdmin='+json.dumps(guest['admin'])+';window.permanentGuest='+json.dumps(guest["permanent"])+';window.guestProfile=' +
                                      json.dumps(guest["profile"]+('-pc' if guest['admin'] else '')) + ''';</script>
            <script>
            (() => {
              let timer, running = false, failures = 0, notice;
              function schedule(delay) {
                clearTimeout(timer);
                if (!document.hidden) timer = setTimeout(check, delay);
              }
              function gate(denied) {
                if (!notice) {
                  notice = document.createElement("dialog");
                  notice.style.cssText = "max-width:min(28rem,85vw);box-sizing:border-box;padding:1.5rem;border:1px solid #888;border-radius:.75rem;color:CanvasText;background:Canvas";
                  const style = document.createElement("style");
                  style.textContent = "dialog.silpo-access::backdrop{background:Canvas}";
                  notice.className = "silpo-access";
                  document.head.append(style);
                  const text = document.createElement("p");
                  text.setAttribute("role","status");
                  const button = document.createElement("button");
                  button.type = "button";
                  button.textContent = "Перевірити знову";
                  button.addEventListener("click", check);
                  notice.addEventListener("cancel", e => e.preventDefault());
                  notice.append(text, button);
                  document.body.append(notice);
                }
                notice.firstElementChild.textContent = denied
                  ? "Доступ не підтверджено. Перевіряємо повторно. Якщо запрошення закінчилося, зверніться до власника."
                  : "З’єднання перервано. Пробуємо відновити його автоматично.";
                if (!notice.open) notice.showModal();
              }
              async function check() {
                if (document.hidden || running) return;
                clearTimeout(timer);
                running = true;
                const controller = new AbortController();
                const timeout = setTimeout(() => controller.abort(), 8000);
                try {
                  const r = await fetch("/api/access", {cache:"no-store", signal:controller.signal});
                  if (r.status === 401 || r.status === 403) {
                    gate(true);
                    schedule(15000);
                    return;
                  }
                  if (!r.ok) throw Error("Access check unavailable");
                  const {seconds, permanent, admin} = await r.json();
                  if (!(Number.isFinite(seconds) && seconds > 0)) {
                    gate(true);
                    schedule(15000);
                    return;
                  }
                  if (admin !== window.pcAdmin || permanent !== window.permanentGuest) {
                    gate(true);
                    location.reload();
                    return;
                  }
                  failures = 0;
                  if (notice?.open) notice.close();
                  schedule(Math.min(15000, seconds * 1000 + 100));
                } catch {
                  gate(false);
                  schedule(Math.min(15000, 1000 * 2 ** Math.min(failures++, 4)));
                } finally {
                  clearTimeout(timeout);
                  running = false;
                }
              }
              document.addEventListener("visibilitychange", () => {
                if (document.hidden) clearTimeout(timer);
                else check();
              });
              window.addEventListener("pageshow", check);
              window.addEventListener("online", check);
            })();
            </script>''', 1)
    if name in ("index.html","shop.html") and request.environ.get("silpo.local"):
        with (PAGES_DIR / name).open(encoding="utf-8") as src:
            return src.read().replace("<!--PROFILE-->","<script>window.localPC=true;</script>",1)
    return send_from_directory(PAGES_DIR, name)


# Keep public URLs stable for the installed PWA and guest access rules.
ASSET_FILES = {
    "menu.js": "js/menu.js",
    "product.js": "js/product.js",
    "kitchen.js": "js/kitchen.js",
    "prices.js": "js/prices.js",
    "mobile.css": "css/mobile.css",
    "product.css": "css/product.css",
    "kitchen.css": "css/kitchen.css",
    "192.png": "img/192.png",
    "512.png": "img/512.png",
    "pasta.webp": "img/pasta.webp",
    "Manrope.ttf": "fonts/Manrope.ttf",
    "Manrope-OFL.txt": "fonts/Manrope-OFL.txt",
    "sw.js": "pwa/sw.js",
    "manifest.webmanifest": "pwa/manifest.webmanifest",
}


@app.get("/<name>")
def asset(name):
    if name == "shop.html":
        return page_file(name)
    if name not in ASSET_FILES:
        return "", 404
    return send_from_directory(STATIC_DIR, ASSET_FILES[name])


@app.get("/api/trip")
def trip():
    lists = []
    with db() as c:
        confirmed = c.execute("SELECT * FROM purchases WHERE confirmed IS NOT NULL AND json_extract(data,'$.branch')=? ORDER BY confirmed DESC LIMIT 1",(kv("branch"),)).fetchone()
        for row in [*planner.drafts(c,kv("branch")), confirmed]:
            if not row:
                continue
            p = json.loads(row["data"])
            items = []
            for x in p["items"]:
                cat = c.execute("SELECT cat FROM products WHERE branch=? AND id=?", (p["branch"], x["id"])).fetchone()
                items.append(dict(id=x["id"], title=x["title"], cat=cat[0] if cat else "",
                                  qty=x["qty"], unit="г" if x["weighted"] else "уп.", cents=x["cents"]))
            lists.append(dict(id=row["id"], label=p["label"], items=items,
                              kind="confirmed" if row["confirmed"] else "draft", days=p["days"],
                              dish=planner.RECIPES.get(p.get("singleRecipe"), {}).get("title"), people=p.get("people"),
                              name="Підтверджене меню" if row["confirmed"] else "Чернетка",
                              ts=row["confirmed"] or row["created"]))
    cart = api_cart().get_json()
    lists.append(dict(id="cart-"+kv("branch"), label=kv("label"), name="Кошик", missing=cart["missing"],
                      items=[dict(id=x["id"], title=x["title"], cat=x["cat"], qty=x["qty"],
                                  unit="г" if x["weighted"] else "шт.", cents=round(x["cost"]*100))
                             for x in cart["items"]]))
    return jsonify(lists)


@app.get("/api/history")
def history():
    with db() as c:
        points = [dict(r) for r in c.execute(
            "SELECT ts,price,old FROM history WHERE branch=? AND id=? AND ts>=? ORDER BY ts",
            (kv("branch"), request.args.get("id"), time.time()-90*86400))]
    # Compare regular prices immediately before the current promotion.
    raised = False
    i = len(points)-1
    while i >= 0 and points[i]["old"]:
        i -= 1
    if 0 < i < len(points)-1:
        start = points[i+1]["ts"]
        for j in range(i, 0, -1):
            before, after = points[j-1:j+1]
            if before["old"] or start-before["ts"] > 14*86400:
                break
            if after["price"] != before["price"]:
                raised = after["price"] > before["price"]
                break
    return jsonify(points=points, raised=raised)


@app.get("/api/snapshot")
def snapshot():
    branch = kv("branch")
    with db() as c:
        c.execute("BEGIN")
        updated = c.execute("SELECT v FROM kv WHERE k=?", ("updated:"+branch,)).fetchone()
        rows = c.execute("SELECT title,price,cat FROM products WHERE branch=? ORDER BY lc", (branch,))
        return jsonify(branch=branch, updated=updated[0] if updated else None,
                       items=[tuple(r) for r in rows])


@app.get("/")
def index():
    return page_file("index.html")


def last_silpo(c):
    settings = dict(c.execute("SELECT k,v FROM kv WHERE k IN ('branch','label','silpo_id','silpo_label')"))
    for key, label in (("branch","label"), ("silpo_id","silpo_label")):
        bid = settings.get(key, "")
        if UUID.fullmatch(bid):
            return dict(id=bid, label=settings.get(label) or bid)
    # Recover the last updated Silpo branch for profiles already on another network.
    for row in c.execute("SELECT substr(k,9) FROM kv WHERE k LIKE 'updated:%' ORDER BY CAST(v AS REAL) DESC"):
        if UUID.fullmatch(row[0]):
            prior = c.execute("""SELECT json_extract(data,'$.label') FROM purchases
                                 WHERE json_extract(data,'$.branch')=? ORDER BY created DESC LIMIT 1""",
                              (row[0],)).fetchone()
            return dict(id=row[0], label=(prior and prior[0]) or row[0])
    return None


@app.get("/api/profile-sync")
def profile_sync():
    if not (request.environ.get("silpo.local") or getattr(g,"guest",{}).get("admin")):
        return "",403
    with db() as c:
        def version(query):
            return hashlib.sha256(repr([tuple(r) for r in c.execute(query)]).encode()).hexdigest()[:20]
        return jsonify(branch=g.market,
                       recipes=version("SELECT v FROM kv WHERE k GLOB 'recipe:*' ORDER BY k"),
                       menu=version("SELECT id,confirmed FROM purchases WHERE confirmed IS NOT NULL ORDER BY id"),
                       draft=version("SELECT id,created FROM purchases WHERE confirmed IS NULL ORDER BY created DESC"),
                       pantry=version("SELECT source,amount FROM pantry ORDER BY source"),
                       marks=version("SELECT id,ts FROM fav UNION ALL SELECT id,ts FROM cart"))


@app.get("/api/state")
def state():
    b = kv("branch")
    b = b if UUID.match(b) or b in markets.STORES else ""
    with db() as c:
        n = c.execute("SELECT COUNT(*) FROM products WHERE branch=?", (b,)).fetchone()[0]
        u = c.execute("SELECT 1 FROM products WHERE branch=? AND until IS NOT NULL LIMIT 1", (b,)).fetchone()
        silpo = last_silpo(c)
        recent = json.loads(kv("recent_silpo") or "[]")
    return jsonify(branch=b, silpo=silpo, recent=recent, label=kv("label"), count=n, has_until=bool(u), updated=kv("updated:" + b) or None,
                   guest=getattr(g, "guest", None), progress=scan_state(guests.current_profile(), b).copy())


@app.get("/api/branches")
def api_branches():
    words = request.args.get("q", "").lower().replace(",", " ").split()
    try:
        res = [{"id": b["id"], "label": b["label"]} for b in branches() if all(w in b["q"] for w in words)]
    except Exception as e:
        return jsonify(error=str(e), items=[])
    return jsonify(items=res[:40])


@app.post("/api/branch")
def set_branch():
    d = request.json
    m = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", str(d.get("id", "")), re.I)
    bid = m.group(0) if m else ""  # можно вставить целый адрес запроса — UUID вытащится сам
    if d.get("id") in markets.STORES:
        bid=d["id"]
        d["label"]=markets.STORES[bid]
    if not bid:
        return jsonify(error="Потрібен ID магазину у вигляді UUID (xxxxxxxx-xxxx-…)."), 400
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        label = d.get("label") or bid
        saved = last_silpo(c) if bid in markets.STORES else dict(id=bid, label=label)
        changes = [("branch", bid), ("label", label)]
        if saved:
            old = c.execute("SELECT v FROM kv WHERE k='recent_silpo'").fetchone()
            recent = json.loads(old[0]) if old else []
            previous = last_silpo(c)
            if previous and previous not in recent:
                recent.insert(0,previous)
            recent = [saved] + [x for x in recent if x["id"] != saved["id"]][:2]
            changes.extend([("silpo_id", saved["id"]), ("silpo_label", saved["label"]),
                            ("recent_silpo", json.dumps(recent))])
        c.executemany("INSERT OR REPLACE INTO kv VALUES (?,?)", changes)
    return jsonify(ok=True)


@app.post("/api/update/stop")
def stop_update():
    branch = kv("branch")
    state = scan_state(guests.current_profile(), branch)
    if branch in markets.STORES and state["running"]:
        state["cancel"] = True
    return jsonify(ok=True)


@app.post("/api/update")
def update():
    b = kv("branch")
    if b not in markets.STORES and not UUID.match(b):
        return jsonify(error="Спочатку виберіть магазин"), 400
    profile = guests.current_profile()
    with lock:
        state = scan_state(profile, b)
        if state["running"]:
            return jsonify(ok=True)
        options = request.get_json(silent=True)
        fast = b=="klass" and isinstance(options,dict) and options.get("fast") is True
        state.update(fast=fast,cancel=False, running=True, done=0, total=0, msg="Очікування оновлення…", error="")
        threading.Thread(target=scrape, args=(b,profile,True), daemon=True).start()
    return jsonify(ok=True)


@app.get("/api/categories")
def api_cats():
    with db() as c:
        r = c.execute("SELECT cat, COUNT(*) n FROM products WHERE branch=? GROUP BY cat ORDER BY cat", (kv("branch"),))
        return jsonify([dict(x) for x in r])


SORTS = {"price": "price", "price_d": "price DESC", "unit": "unit_price IS NULL, unit_price",
         "unit_d": "unit_price IS NULL, unit_price DESC", "disc": "old IS NULL, (old-price)/old DESC",
         "ends": "until IS NULL, until", "drop": "prev IS NULL OR prev<=price, price-prev", "up": "prev IS NULL OR prev>=price, price-prev DESC"}

# Rotate through staples first, without hiding other products or mixing stores.
STAPLES = ("авокадо", "молоко", "полуниця", "хліб", "яйця", "банан", "сир",
           "апельсин", "огірок", "куряче", "яблуко", "сметана",
           "картопля", "груша", "вершки", "лимон", "спагеті", "йогурт")
STAPLE_GROUP = ("CASE substr(lc,1,instr(lc || ' ',' ')-1) " +
                " ".join(f"WHEN '{word}' THEN {i}" for i, word in enumerate(STAPLES)) + " END")


def everyday_rows(c, where, parameters):
    """Rank only staples. Page by lightweight keys before loading product images and details."""
    return c.execute(f"""
        WITH pool AS MATERIALIZED (
            SELECT rowid rid, id, lc, stock IS 0 sold_out, {STAPLE_GROUP} grp
            FROM products WHERE {where}
        ), ranked AS (
            SELECT rid, ROW_NUMBER() OVER (
                PARTITION BY grp ORDER BY stock IS 0, img IS NULL OR img='',
                    (lc LIKE 'молоко %' AND (lc LIKE '%сух%' OR lc LIKE '%кокос%' OR lc LIKE '%згущ%'))
                    OR (lc LIKE 'картопля %' AND (lc LIKE '%фрі%' OR lc LIKE '%чипс%' OR lc LIKE '%діпи%'))
                    OR (lc LIKE 'куряче %' AND lc NOT LIKE 'куряче філе%'),
                    length(lc), old IS NULL, lc, id
            ) AS position
            FROM (SELECT rid, grp FROM pool WHERE grp IS NOT NULL) candidates
            JOIN products ON products.rowid=candidates.rid
        ), page AS (
            SELECT p.*, position FROM pool p LEFT JOIN ranked USING(rid)
            ORDER BY sold_out, grp IS NULL, position, grp, lc, id LIMIT ? OFFSET ?
        )
        SELECT products.* FROM page JOIN products ON products.rowid=page.rid
        ORDER BY sold_out, grp IS NULL, position, grp, page.lc, page.id
    """, parameters).fetchall()


def query_products(a, limit=60, offset=0):
    """Общий поиск по базе: a — словарь фильтров (q, cat, minp, maxp, minu, maxu, mind, type, stock, drop, up, fav, ends, sale, sort)."""
    w, p = ["branch=?"], [kv("branch")]
    for word in noapos(a.get("q", "").lower()).split():  # «-слово» исключает товары с этим словом
        neg = word.startswith("-") and len(word) > 1
        w.append("lc NOT LIKE ?" if neg else "lc LIKE ?")
        p.append(f"%{word[1:] if neg else word}%")
    for key, col, op in (("minp", "price", ">="), ("maxp", "price", "<="), ("minu", "unit_price", ">="), ("maxu", "unit_price", "<=")):
        v = num(a.get(key))
        if v is not None:
            w.append(f"{col}{op}?")
            p.append(v)
    if a.get("cat"):
        w.append("cat=?")
        p.append(a["cat"])
    d = num(a.get("mind"))
    if a.get("sale") == "1" or d:
        w.append("old IS NOT NULL")
    if d:
        w.append("(old-price)*100.0/old >= ?")
        p.append(d)
    if a.get("type") in ("w", "p"):
        w.append("weighted=?")
        p.append(1 if a["type"] == "w" else 0)
    if a.get("stock") == "1":
        w.append("(stock IS NULL OR stock>0)")
    if a.get("drop") == "1":
        w.append("prev IS NOT NULL AND prev>price")
    if a.get("up") == "1":
        w.append("prev IS NOT NULL AND prev<price")
    if a.get("fav") == "1":
        w.append("id IN (SELECT id FROM fav)")
    n = num(a.get("ends"))
    if n is not None:
        w.append("until BETWEEN ? AND ?")
        p += [date.today().isoformat(), (date.today() + timedelta(days=n)).isoformat()]
    where = " AND ".join(w)
    with db() as c:
        total = c.execute(f"SELECT COUNT(*) FROM products WHERE {where}", p).fetchone()[0]
        order = SORTS.get(a.get("sort"), "lc")
        everyday = a.get("sort") == "everyday"
        if everyday and not any(a.get(k) for k in ("cat", "q", "fav")):
            rows = everyday_rows(c, where, p + [limit, offset])
        else:
            if everyday:
                order = "stock IS 0, lc"
            rows = c.execute(f"SELECT * FROM products WHERE {where} ORDER BY {order}, id LIMIT ? OFFSET ?",
                             p + [limit, offset]).fetchall()
        products = [dict(r) for r in rows]
        for p in products:
            p["low"], p["samples"] = c.execute(
                "SELECT min(price),count(*) FROM history WHERE branch=? AND id=? AND ts>=?",
                (p["branch"], p["id"], time.time()-90*86400)).fetchone()
    return total, products


@app.get("/api/products")
def products():
    a = request.args
    total, rows = query_products(a, min(int(a.get("limit", 60)), 300), int(a.get("offset", 0)))
    return jsonify(total=total, items=rows)


@app.get("/api/marks")
def api_marks():
    with db() as c:
        return jsonify(fav=[r[0] for r in c.execute("SELECT id FROM fav")], cart={r[0]: r[1] for r in c.execute("SELECT id, qty FROM cart")})


@app.post("/api/fav")
def api_fav():
    d = request.json or {}
    with db() as c:
        if d.get("on"):
            c.execute("INSERT OR REPLACE INTO fav VALUES (?,?)", (str(d.get("id")), time.time()))
        else:
            c.execute("DELETE FROM fav WHERE id=?", (str(d.get("id")),))
    return jsonify(ok=True)


@app.post("/api/cart")
def api_cart_set():
    d = request.json or {}
    qty = num(d.get("qty")) or 0
    with db() as c:
        if qty > 0:
            c.execute("INSERT INTO cart VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET qty=excluded.qty", (str(d.get("id")), qty, time.time()))
        else:
            c.execute("DELETE FROM cart WHERE id=?", (str(d.get("id")),))
    return jsonify(ok=True)


@app.post("/api/cart/clear")
def api_cart_clear():
    with db() as c:
        c.execute("DELETE FROM cart")
    return jsonify(ok=True)


@app.get("/api/cart")
def api_cart():
    """Корзина с ценами выбранного магазина. qty: штуки, а у весовых товаров — граммы."""
    b = kv("branch")
    with db() as c:
        rows = c.execute("SELECT p.*, k.qty FROM cart k JOIN products p ON p.id=k.id AND p.branch=? ORDER BY k.ts", (b,)).fetchall()
        missing = c.execute("SELECT COUNT(*) FROM cart WHERE id NOT IN (SELECT id FROM products WHERE branch=?)", (b,)).fetchone()[0]
    items_, total, save = [], 0.0, 0.0
    for r in rows:
        p = dict(r)
        if p["weighted"]:
            cost = p["qty"] / 1000 * (p["unit_price"] or p["price"] * 10)
        else:
            cost = p["qty"] * p["price"]
        old_cost = cost * p["old"] / p["price"] if p["old"] else cost
        p["cost"] = round(cost, 2)
        total += cost
        save += old_cost - cost
        items_.append(p)
    return jsonify(items=items_, total=round(total, 2), save=round(save, 2), missing=missing)


def main():
    init()
    if len(sys.argv) > 1 and sys.argv[1] == "probe":  # python app.py probe [UUID магазина]
        bid = sys.argv[2] if len(sys.argv) > 2 else kv("branch")
        cs = categories(bid)
        print("категорий:", len(cs), cs[:5])
        sale = None
        for slug, _ in cs[:6]:
            j = page(bid, slug, 0)
            its = items(j)
            print(f"{slug}: limit={LIMIT} -> получено {len(its)} из {j.get('total')}")
            sale = sale or next((x for x in its if x.get("displayOldPrice") or x.get("promotions")), None)
        print("товар со скидкой (сырой JSON):")
        print(json.dumps(sale, ensure_ascii=False, indent=1)[:2500])
        try:
            print("promotions:", json.dumps(get(f"/branches/{bid}/promotions", limit=2), ensure_ascii=False)[:1500])
        except Exception as e:
            print("promotions: недоступно —", e)
    else:
        threading.Thread(target=update_on_start, daemon=True).start()
        threading.Timer(1.2, lambda: webbrowser.open("http://127.0.0.1:5000")).start()
        app.run(host="127.0.0.1", port=5000)
