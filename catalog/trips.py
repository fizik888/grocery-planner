"""Shopping lists for the current profile. Menu lines and cart lines keep distinct checkmarks."""
import hashlib
import json
import re
import secrets
import time

from flask import g, jsonify, request

from . import guests, planner


def init(c):
    # The profile database is also attached when ATB or Klass is selected.
    # Keep handwritten rows out of the products, recipes and pantry tables.
    c.executescript("""
        CREATE TABLE IF NOT EXISTS trip_entries(
            id TEXT PRIMARY KEY, branch TEXT NOT NULL, list_id TEXT NOT NULL,
            title TEXT NOT NULL, quantity TEXT NOT NULL, cents INTEGER,
            revision TEXT NOT NULL, stamp TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS trip_list ON trip_entries(branch, list_id);
        CREATE TRIGGER IF NOT EXISTS delete_trip_entries AFTER DELETE ON purchases
        BEGIN
            DELETE FROM trip_entries WHERE list_id=OLD.id;
        END;
    """)


def _budget(c, branch):
    row = c.execute("SELECT v FROM kv WHERE k=?", ("trip-budget:" + branch,)).fetchone()
    return int(row[0]) if row else None


def _valid_amount(value):
    return value is None or (type(value) is int and 0 <= value <= 100_000_000)


def _text(value, limit):
    if not isinstance(value, str) or len(value) > limit:
        return ""
    value = value.replace("\u00a0", " ").replace("\u202f", " ")
    if not value.isprintable():
        return ""
    return " ".join(value.split())


def _fingerprint(*values):
    return hashlib.sha256(json.dumps(values, separators=(",", ":")).encode()).hexdigest()[:32]


def _settings(c):
    return dict(c.execute("SELECT k,v FROM kv WHERE k IN ('branch','label')"))


def _progress_key(branch):
    return "trip:" + branch


def _rate(p):
    return (p["unit_price"] or p["price"] * 10) if p["weighted"] else p["price"]


def _amount(p, qty):
    # Shelf rates are per kg for weighed products. Round each line the same way as planner.line.
    return planner.cost_cents(qty, _rate(p), p["weighted"])


def cart_data(c, branch):
    rows = c.execute("""SELECT p.*, k.qty, k.ts AS cart_stamp FROM cart k
                        JOIN products p ON p.id=k.id AND p.branch=? ORDER BY k.rowid""", (branch,))
    items, cents, saving = [], 0, 0
    for row in rows:
        p = dict(row)
        cost = _amount(p, p["qty"])
        p["cost"] = cost / 100
        cents += cost
        if p["old"] and p["price"]:
            saving += cost * (p["old"] / p["price"] - 1)
        items.append(p)
    missing = c.execute("SELECT COUNT(*) FROM cart").fetchone()[0] - len(items)
    return dict(items=items, total=cents / 100, save=round(saving / 100, 2), missing=missing)


def cart_preview(c, branch):
    """Include handwritten lines for the catalogue drawer, without changing product quantities."""
    data = cart_data(c, branch)
    manual = [dict(r) for r in c.execute("""SELECT title,quantity,cents FROM trip_entries
                                            WHERE branch=? AND list_id=? ORDER BY rowid""",
                                         (branch, "cart-" + branch))]
    data.update(manual=manual, budget=_budget(c, branch),
                knownCents=round(data["total"] * 100) + sum(x["cents"] or 0 for x in manual))
    return data


def set_quantity(c, pid, qty):
    if qty > 0:
        c.execute("""INSERT INTO cart(id,qty,ts) VALUES (?,?,?)
                     ON CONFLICT(id) DO UPDATE SET qty=excluded.qty, ts=excluded.ts
                     WHERE cart.qty<>excluded.qty""", (pid, qty, time.time()))
    else:
        c.execute("DELETE FROM cart WHERE id=?", (pid,))


def _item(product, item, unit, cents):
    stock = product["stock"] if product else 0
    capacity = None if stock is None else round(stock * (1000 if item["weighted"] else 1), 4)
    return dict(id=item["id"], title=item["title"], qty=item["qty"], unit=unit, cents=cents,
                cat=product["cat"] if product else "", img=product["img"] if product else "",
                capacity=capacity, weighted=bool(item["weighted"]))


def _snapshot(c, settings):
    """Read one consistent view of the selected store, including the attached profile DB."""
    branch = settings.get("branch", "")
    scope = (guests.current_profile() or {}).get("profile", "owner")
    state = c.execute("SELECT v FROM kv WHERE k=?", (_progress_key(branch),)).fetchone()
    saved = json.loads(state[0]) if state else {}
    lists, marks = [], {}

    def mark(*identity):
        token = _fingerprint(scope, branch, *identity)
        value, rev = saved.get(token, [False, ""])
        result = dict(key=token, on=value, rev=rev)
        marks[token] = result
        return result

    confirmed = c.execute("""SELECT * FROM purchases WHERE confirmed IS NOT NULL
                             AND json_extract(data,'$.branch')=? ORDER BY confirmed DESC LIMIT 1""",
                          (branch,)).fetchone()
    products = {}
    for row in [*planner.drafts(c, branch), confirmed]:
        if not row:
            continue
        p = json.loads(row["data"])
        items = []
        for x in p["items"]:
            pid = x["id"]
            if pid not in products:
                products[pid] = c.execute("SELECT cat,img,stock FROM products WHERE branch=? AND id=?",
                                          (branch, pid)).fetchone()
            line = _item(products[pid], x, "г" if x["weighted"] else "уп.", x["cents"])
            line["mark"] = mark("menu", row["id"], x.get("source"), pid, x["qty"])
            items.append(line)
        lists.append(dict(id=row["id"], branch=branch, label=p["label"], items=items,
                          kind="confirmed" if row["confirmed"] else "draft", days=p["days"],
                          dish=planner.RECIPES.get(p.get("singleRecipe"), {}).get("title"), people=p.get("people"),
                          name="Підтверджене меню" if row["confirmed"] else "Чернетка",
                          budget=None if p.get("singleRecipe") else p.get("budget"),
                          includeCart=mark("include", row["id"]), ts=row["confirmed"] or row["created"]))

    cart = cart_data(c, branch)
    extras = []
    for x in cart["items"]:
        line = _item(x, x, "г" if x["weighted"] else "шт.", round(x["cost"] * 100))
        line["mark"] = mark("cart", x["id"], x["qty"], x["cart_stamp"])
        line["rate"] = _rate(x)
        extras.append(line)
    lists.append(dict(id="cart-" + branch, branch=branch, label=settings.get("label", ""),
                      name="Кошик", missing=cart["missing"], items=extras, budget=_budget(c, branch)))
    for target in lists:
        target["manual"] = []
        for row in c.execute("""SELECT id,title,quantity,cents,revision,stamp FROM trip_entries
                                WHERE branch=? AND list_id=? ORDER BY rowid""", (branch, target["id"])):
            item = dict(row)
            item["mark"] = mark("manual", target["id"], item["id"], item.pop("stamp"))
            target["manual"].append(item)
    return lists, marks


def _active_list(c, branch, key):
    if key == "cart-" + branch:
        return True
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        return False
    if planner.drafts(c, branch, key).fetchone():
        return True
    latest = c.execute("""SELECT id FROM purchases WHERE confirmed IS NOT NULL
                          AND json_extract(data,'$.branch')=? ORDER BY confirmed DESC LIMIT 1""",
                       (branch,)).fetchone()
    return bool(latest and latest[0] == key)


def _edit_entry(c, branch, data):
    key, eid = data.get("listId"), data.get("id")
    if not isinstance(eid, str) or not re.fullmatch("[0-9a-f]{32}", eid):
        return "Перевірте ідентифікатор товару.", 400
    if not _active_list(c, branch, key):
        return "Список уже недоступний. Виберіть інший.", 409
    action = data.get("action")
    row = c.execute("SELECT * FROM trip_entries WHERE id=? AND branch=? AND list_id=?",
                    (eid, branch, key)).fetchone()
    if action not in ("add", "edit", "delete"):
        return "Невідома дія.", 400
    if action != "add" and (not row or row["revision"] != data.get("revision")):
        return "Запис змінився на іншому пристрої. Відкрийте його знову.", 409
    if action == "delete":
        c.execute("DELETE FROM trip_entries WHERE id=?", (eid,))
        return None
    title = _text(data.get("title"), 120)
    quantity = _text(data.get("quantity"), 40)
    cents = data.get("cents")
    if not title or not quantity or not _valid_amount(cents):
        return "Перевірте назву, кількість і суму.", 400
    revision = secrets.token_hex(12)
    if action == "add":
        # A retry after a lost response must not add the same entry twice.
        if row and (row["title"], row["quantity"], row["cents"]) == (title, quantity, cents):
            return None
        if c.execute("SELECT 1 FROM trip_entries WHERE id=?", (eid,)).fetchone():
            return "Такий запис уже існує. Оновіть список.", 409
        if c.execute("SELECT COUNT(*) FROM trip_entries WHERE branch=? AND list_id=?",
                     (branch, key)).fetchone()[0] >= 100:
            return "У списку може бути до 100 власних товарів.", 400
        c.execute("INSERT INTO trip_entries VALUES (?,?,?,?,?,?,?,?)",
                  (eid, branch, key, title, quantity, cents, revision, revision))
    else:
        # Correcting a price should not uncheck a purchase already in the basket.
        stamp = row["stamp"] if (title, quantity) == (row["title"], row["quantity"]) else revision
        c.execute("UPDATE trip_entries SET title=?, quantity=?, cents=?, revision=?, stamp=? WHERE id=?",
                  (title, quantity, cents, revision, stamp, eid))
    return None


def _valid_changes(changes):
    if not isinstance(changes, list) or not 1 <= len(changes) <= 256:
        return False
    seen = set()
    for edit in changes:
        if (not isinstance(edit, dict) or type(edit.get("on")) is not bool or
                not isinstance(edit.get("rev"), str) or len(edit["rev"]) > 32 or
                not isinstance(edit.get("key"), str) or len(edit["key"]) != 32 or edit["key"] in seen):
            return False
        seen.add(edit["key"])
    return True


def _valid_sync(data):
    if not isinstance(data, dict):
        return False
    additions = data.get("adds", [])
    if not isinstance(additions, list) or len(additions) > 12:
        return False
    seen = set()
    for row in additions:
        if (not isinstance(row, dict) or row.get("action") != "add" or
                row.get("branch") != data.get("branch") or type(row.get("on")) is not bool or
                not isinstance(row.get("id"), str) or not re.fullmatch("[0-9a-f]{32}", row["id"]) or
                row["id"] in seen):
            return False
        seen.add(row["id"])
    return (bool(additions) and data.get("changes") == []) or _valid_changes(data.get("changes"))


def register(app, db):
    @app.post("/api/trip/entry")
    def edit_entry():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error="Перевірте дані списку."), 400
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            branch = _settings(c).get("branch")
            if not branch or branch != g.market or branch != data.get("branch"):
                return jsonify(error="Магазин змінився. Оновіть список."), 409
            if data.get("action") != "budget":
                error = _edit_entry(c, branch, data)
                if error:
                    return jsonify(error=error[0]), error[1]
                return jsonify(ok=True)
            limit = data.get("cents")
            if ("cents" not in data or "before" not in data or not _valid_amount(data["before"])
                    or not _valid_amount(limit) or limit == 0):
                return jsonify(error="Вкажіть додатний бюджет або приберіть ліміт."), 400
            if data["before"] != _budget(c, branch):
                return jsonify(error="Бюджет уже змінено. Відкрийте його знову."), 409
            key = "trip-budget:" + branch
            if limit is None:
                c.execute("DELETE FROM kv WHERE k=?", (key,))
            else:
                c.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, str(limit)))
            return jsonify(ok=True)

    @app.route("/api/trip", methods=["GET", "POST"])
    def trip():
        writing = request.method == "POST"
        data = request.get_json(silent=True) if writing else None
        if writing and not _valid_sync(data):
            return jsonify(error="Перевірте позначки."), 400
        with db() as c:
            c.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
            settings = _settings(c)
            branch = settings.get("branch", "")
            if branch != g.market or (writing and (not branch or data.get("branch") != branch)):
                return jsonify(error="Магазин змінився. Оновіть список."), 409
            failures, checked = {}, set()
            if writing:
                for entry in data.get("adds", []):
                    error = _edit_entry(c, branch, entry)
                    if error:
                        failures[entry["id"]] = error[0]
                    elif entry["on"]:
                        checked.add(entry["id"])
            lists, marks = _snapshot(c, settings)
            if not writing:
                return jsonify(lists)
            # A client may come back online after other items on the list were checked.
            # Only reject stale changes to the very same line; a repeated request is harmless.
            rejected, dirty = [], False
            changes = data["changes"]
            if checked:
                # Replay an offline tick only if the server has never changed this entry's mark.
                changes += [dict(item["mark"], on=True) for target in lists for item in target["manual"]
                            if item["id"] in checked and not item["mark"]["rev"]]
            for change in changes:
                target = marks.get(change["key"])
                if not target or (target["rev"] != change["rev"] and target["on"] != change["on"]):
                    rejected.append(change["key"])
                    continue
                if target["on"] != change["on"]:
                    target.update(on=change["on"], rev=secrets.token_hex(8))
                    dirty = True
            if dirty:
                # Keep tombstones for unticked lines, discard obsolete quantities and expired drafts.
                updated = {k:[x["on"],x["rev"]] for k,x in marks.items() if x["rev"]}
                c.execute("INSERT OR REPLACE INTO kv(k,v) VALUES(?,?)",
                          (_progress_key(branch), json.dumps(updated, separators=(",", ":"))))
            return jsonify(lists=lists, rejected=rejected, failedAdds=failures)

    @app.post("/api/trip/cart")
    def edit_cart():
        d = request.get_json(silent=True)
        if (not isinstance(d, dict) or not isinstance(d.get("id"), str)
                or type(d.get("qty")) != int or not 0 <= d["qty"] <= 100000
                or not isinstance(d.get("before"), str)):
            return jsonify(error="Перевірте товар і кількість."), 400
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            settings = _settings(c)
            branch = settings.get("branch")
            if not branch or branch != g.market or branch != d.get("branch"):
                return jsonify(error="Магазин змінився. Оновіть список."), 409
            pid, qty = d["id"], d["qty"]
            product = c.execute("SELECT * FROM products WHERE branch=? AND id=?", (branch, pid)).fetchone()
            if not product:
                return jsonify(error="Товару вже немає в каталозі."), 409
            current = c.execute("SELECT qty,ts FROM cart WHERE id=?", (pid,)).fetchone()
            scope = (guests.current_profile() or {}).get("profile","owner")
            token = _fingerprint(scope,branch,"cart",pid,*current) if current else ""
            if d["before"] != token:
                return jsonify(error="Кошик змінився. Перевірте кількість ще раз."), 409
            if qty:
                if not product["weighted"] and qty > 1000:
                    return jsonify(error="Максимум 1000 одиниць."), 400
                if d.get("rate") != _rate(product) or d.get("weighted") is not bool(product["weighted"]):
                    return jsonify(error="Ціна або фасування змінилися. Виберіть товар ще раз."), 409
                available = product["stock"]
                if available is not None and qty > available * (1000 if product["weighted"] else 1) + 1e-6:
                    return jsonify(error="У магазині недостатньо товару. Зменште кількість."), 409
            set_quantity(c, pid, qty)
            return jsonify(ok=True)
