"""Shopping lists for the current profile. Menu lines and cart lines keep distinct checkmarks."""
import hashlib
import json
import secrets
import time

from flask import g, jsonify, request

from . import guests, planner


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
                      name="Кошик", missing=cart["missing"], items=extras))
    return lists, marks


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


def register(app, db):
    @app.route("/api/trip", methods=["GET", "POST"])
    def trip():
        writing = request.method == "POST"
        data = request.get_json(silent=True) if writing else None
        if writing and (not isinstance(data, dict) or not _valid_changes(data.get("changes"))):
            return jsonify(error="Перевірте позначки."), 400
        with db() as c:
            c.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
            settings = _settings(c)
            branch = settings.get("branch", "")
            if branch != g.market or (writing and (not branch or data.get("branch") != branch)):
                return jsonify(error="Магазин змінився. Оновіть список."), 409
            lists, marks = _snapshot(c, settings)
            if not writing:
                return jsonify(lists)
            # A client may come back online after other items on the list were checked.
            # Only reject stale changes to the very same line; a repeated request is harmless.
            rejected, dirty = [], False
            for change in data["changes"]:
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
            return jsonify(lists=lists, rejected=rejected)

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
