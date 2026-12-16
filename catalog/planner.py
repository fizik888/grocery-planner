import json
import hashlib
import math
from datetime import date
import random
import re
import secrets
import time
from collections import Counter
from .paths import RECIPES_DIR

from flask import jsonify, request

LIB = json.loads((RECIPES_DIR / "silpo_recipes_verified.json").read_text(encoding="utf8"))
RECIPES = {r["id"]: r for r in LIB["recipes"]}
SUBS = {
    "531296": "Картопля домашня біла",
    "34650": "Морква мита",
    "435223": "Яйця курячі Ситий двір С2",
    "654880": "Крупа «Козацький стандарт» кукурудзяна",
    "961192": "Рис Attuale круглозернистий",
    "954265": "Крупа Повна Чаша гречана ядриця швидкорозварювана",
    "799510": "Вироби макаронні Ситий двір Вермішель Спагетті",
    "1362": "Часник «Повна Чаша»® сушений гранульований",
    "959550": "Вироби макаронні Ситий двір Спіральки",
}
ESTIMATES = {"435223": 10, "764208": 16}
SLOTS = {1: ["обід"], 2: ["сніданок", "вечеря"], 3: ["сніданок", "обід", "вечеря"],
         4: ["сніданок", "обід", "сніданок", "вечеря"],
         5: ["сніданок", "сніданок", "обід", "сніданок", "вечеря"]}


REFS = {x["product"]["product_id"]: x for r in RECIPES.values()
        for x in r["ingredients"] if x["shopping_required"]}
EVERYDAY_PRODUCTS = json.loads((RECIPES_DIR / "everyday_products.json").read_text(encoding="utf8"))
for entry in EVERYDAY_PRODUCTS.values():
    product = entry["product"]
    REFS[product["product_id"]] = dict(product=product, unit=entry["unit"], shopping_required=True)


def add_variant(key, title, category, minutes, portions, *steps):
    by_sku = {x["product"]["sku"]: x for x in REFS.values()}
    RECIPES[key] = dict(id=key, title=title, category=category, servings=2,
                        total_time_minutes=minutes,
                        ingredients=[dict(by_sku[sku], quantity=qty) for sku, qty in portions.items()],
                        kitchen_resources=[dict(name="Питна вода", quantity="за потреби")],
                        instructions=[dict(text=step) for step in steps])


add_variant("market-buckwheat", "Молочна гречка без масла", "сніданок", 25,
            {"954265": 140, "947912": 350},
            "Промийте крупу й залийте подвійним об’ємом води.",
            "Варіть під кришкою на малому вогні до м’якості.",
            "Долийте молоко, доведіть до кипіння й прогрійте ще 2 хвилини, помішуючи.")
add_variant("market-soup", "Картопляний суп із курячими фрикадельками", "обід", 35,
            {"531296": 320, "465006": 240, "959550": 50},
            "Наріжте картоплю кубиками, залийте водою та відваріть до напівготовності.",
            "Сформуйте з фаршу маленькі кульки. Опустіть у киплячий суп і варіть до повної готовності.",
            "Додайте макарони і варіть за інструкцією на упаковці.")
add_variant("market-pasta", "Спіральки зі свинячим фаршем", "вечеря", 30,
            {"959550": 180, "32789": 220, "887715": 10},
            "Відваріть макарони за інструкцією на пачці й відкладіть трохи відвару.",
            "Обсмажте фарш на олії до повної готовності, розбиваючи грудочки.",
            "Додайте макарони й трохи відвару, перемішайте та прогрійте разом.")


def _add_collection(filename):
    for recipe in json.loads((RECIPES_DIR / filename).read_text(encoding="utf8")):
        key = recipe["id"]
        if key in RECIPES:
            raise ValueError(f"Duplicate recipe: {key}")
        add_variant(key, recipe["title"], recipe["category"], recipe["minutes"],
                    recipe["portions"], *recipe["steps"])
        item = RECIPES[key]
        item["fresh_only"] = recipe.get("fresh_only", False)
        if "equipment" in recipe:
            item["equipment"] = recipe["equipment"]
            item["new"] = True
            item["kitchen_resources"] = []
            if recipe.get("water_ml"):
                ml = recipe["water_ml"]
                item["kitchen_resources"].append(dict(name="Питна вода", quantity=f"{ml} мл",
                                                       ml_per_serving=ml / item["servings"]))


_add_collection("home_recipes.json")
_add_collection("everyday_recipes.json")


EXCLUSIONS = {
    "Риба": {"851996"},
    "Консерви": {"1016664", "1024341", "947490", "851996", "705082", "1044146", "753988"},
    "М’ясо та ковбаси": {"465006", "637775", "32789", "757310"},
    "Молочні продукти": {"947912", "978679", "928704", "967486", "1009993", "915181", "541678", "979708"},
    "Яйця": {"435223"},
    "Гриби": {"32571"},
    "Макарони": {"959550", "799510"},
    "Хліб": {"764208", "767856"},
    "Бобові": {"557800", "705082", "1016664"},
    "Пшеничні продукти": {"772089", "797928", "711084", "677190", "764208", "767856", "959550", "799510"},
}


def pantry_matches(c, branch, query):
    from . import markets
    words = query.lower().split()[:6]
    where = " AND ".join("instr(lc, ?) > 0" for _ in words)
    items = c.execute(f"""SELECT * FROM products WHERE branch=? AND {where}
                          ORDER BY instr(lc, ?), length(title), id LIMIT 25""",
                      (branch, *words, words[0]))
    for item in items:
        match = next((key for key,x in REFS.items()
                      if item["title"] in (x["product"]["title"], SUBS.get(x["product"]["sku"]))
                      or markets.ingredient_match(x["product"]["sku"], item)), "")
        yield dict(source="item:"+branch+":"+item["id"], title=item["title"], ingredient=match)


def init_pantry(c):
    c.execute("""CREATE TABLE IF NOT EXISTS pantry(
        source TEXT PRIMARY KEY, amount REAL NOT NULL CHECK(amount>=0))""")
    c.execute("CREATE TABLE IF NOT EXISTS pantry_items(source TEXT PRIMARY KEY, title TEXT, unit TEXT)")
    # The original recipe ID groups equivalent substitutes in the same unit.
    if c.execute("SELECT 1 FROM kv WHERE k='pantry_v1'").fetchone():
        return
    c.execute("INSERT INTO kv VALUES ('pantry_v1','1')")
    balances = Counter()
    for row in c.execute("SELECT data FROM purchases WHERE confirmed IS NOT NULL"):
        for x in json.loads(row["data"])["items"]:
            bought = x["qty"] * (1 if x["weighted"] else x["pack"])
            balances[x["source"]] += max(0, bought - x["need"])
    c.executemany("INSERT INTO pantry VALUES (?,?)", balances.items())


def pantry(c):
    return dict(c.execute("SELECT source,amount FROM pantry"))


def catalog(c, subs=True):
    branch = c.execute("SELECT v FROM kv WHERE k='branch'").fetchone()
    if not branch or not c.execute("SELECT 1 FROM products WHERE branch=? LIMIT 1", (branch[0],)).fetchone():
        raise ValueError("Оберіть магазин та оновіть його каталог.")
    from . import markets
    network = branch[0] in markets.STORES
    selected = markets.match_products(c, branch[0], REFS) if network else {}
    balances = pantry(c)
    products = {}
    for key, x in REFS.items():
        home = balances.get(key, 0)
        if home:
            products[key] = dict(source=key, home=home, measure=x["unit"], estimate=False,
                                 title=x["product"]["title"], unavailable=True)
        if network:
            if key in selected:
                products[key] = dict(selected[key], home=home, source=key, measure=x["unit"], replacement="")
            continue
        row = c.execute("SELECT * FROM products WHERE branch=? AND id=? AND title=?",
                        (branch[0], key, x["product"]["title"])).fetchone()
        if not row and subs:
            row = c.execute("""SELECT * FROM products WHERE branch=? AND title=? AND price>0
                               ORDER BY stock IS 0, price, id LIMIT 1""",
                            (branch[0], x["product"]["title"])).fetchone()
        code = x["product"].get("sku") or (row["slug"].split("-")[-1] if row else None)
        if subs and code in EVERYDAY_PRODUCTS and (not row or row["stock"] == 0 or not row["price"]
                                                   or not (row["weighted"] or row["pack"])):
            for title in EVERYDAY_PRODUCTS[code]["alternatives"]:
                row = c.execute("""SELECT * FROM products WHERE branch=? AND title=?
                                   AND stock>0 AND price>0 AND (weighted OR pack>0)
                                   ORDER BY price,id LIMIT 1""", (branch[0], title)).fetchone()
                if row:
                    break
        if subs and (not row or row["stock"] == 0) and code in SUBS:
            row = c.execute("""SELECT * FROM products WHERE branch=? AND title=? AND weighted=?
                               AND stock>0 ORDER BY price,id LIMIT 1""",
                            (branch[0], SUBS[code], x["product"]["weighted"])).fetchone()
        if subs and not row and code == "34650":
            # Only named raw carrots with known net weight can replace loose carrots.
            packs = c.execute("""SELECT * FROM products WHERE branch=? AND stock>0 AND price>0
                               AND weighted=0 AND pack>0 AND cat='Фрукти, овочі'
                               AND title IN ('Морква «Моркішка» свіжа','Морква свіжа «Моркішка»','Морква Сільпо свіжа')
                               ORDER BY price,id""", (branch[0],)).fetchall()
            if packs:
                options = [dict(item, source=key, home=home, measure=x["unit"], estimate=False,
                                replacement=x["product"]["title"]) for item in packs]
                products[key] = dict(options[0], options=options)
                continue
        if not row or not row["price"] or row["stock"] == 0:
            continue
        p = dict(row)
        p["home"] = home
        p["source"] = key
        p["replacement"] = x["product"]["title"] if key != p["id"] else ""
        p["measure"] = x["unit"]
        p["estimate"] = code in ESTIMATES
        if p["estimate"]:
            p["pack"] = ESTIMATES[code]
            if not p["pack"]:
                continue
        if p["weighted"] or p["pack"]:
            products[key] = p
    return products


def cost_cents(qty, rate, weighted):
    """Round each line once. Weighted quantities are grams, rates are per kilogram."""
    return math.floor(qty * rate * (0.1 if weighted else 100) + 0.50000001)


def line(p, need):
    home = p["home"]
    used = min(home, need)
    if used == need:
        return dict(source=p["source"], title=REFS[p["source"]]["product"]["title"],
                    unit=p["measure"], need=need, used=used, left=home-need, qty=0, cents=0)
    if p.get("unavailable"):
        return None
    if p.get("options"):
        choices = (line(option, need) for option in p["options"])
        return min((item for item in choices if item), key=lambda i: (i["cents"], i["left"]), default=None)
    weighted = p["weighted"]
    size = 1 if weighted else p["pack"]
    qty = math.ceil((need-used) / size)
    if p["stock"] is not None and qty > p["stock"] * (1000 if weighted else 1) + 1e-6:
        return None
    rate = (p["unit_price"] or p["price"] * 10) if weighted else p["price"]
    cents = cost_cents(qty, rate, weighted)
    return dict(id=p["id"], source=p["source"], replacement=p["replacement"], title=p["title"], need=need, unit=p["measure"], qty=qty,
                weighted=weighted, pack=p["pack"], estimate=p["estimate"], rate=round(rate, 2), cents=cents,
                used=used, left=round(home + qty*size - need, 6))


def batch_lengths(days, batch):
    if type(batch) is not int or batch not in (1, 2, 3):
        raise ValueError("Оберіть приготування на 1, 2 або 3 дні.")
    # Balance the last two batches: four days become 2 + 2 instead of 3 + 1.
    count = math.ceil(days / batch)
    size, extra = divmod(days, count)
    return [size + (i < extra) for i in range(count)]


def amounts_for(recipe, portions):
    amounts = Counter()
    for ingredient in recipe["ingredients"]:
        if ingredient["shopping_required"]:
            key = ingredient["product"]["product_id"]
            amounts[key] += ingredient["quantity"] * portions / recipe["servings"]
    return amounts


def allows_batch(recipe):
    if recipe.get("fresh_only") or any(x["product"]["sku"] == "961192" for x in recipe["ingredients"]):
        return False
    return not any(word in recipe["title"].lower() for word in
                   ("тост", "бутерброд", "салат", "яєчня", "омлет", "рис"))


def configured_products(c, settings):
    products = catalog(c, settings.get("subs") is not False)
    excluded = settings.get("exclude", [])
    if not isinstance(excluded, list) or any(not isinstance(v, str) or v not in EXCLUSIONS for v in excluded):
        raise ValueError("Перевірте виключені групи продуктів.")
    blocked = set().union(*(EXCLUSIONS[v] for v in excluded))
    products = {k:p for k,p in products.items() if REFS[k]["product"]["sku"] not in blocked}
    for key, size in settings.get("packs", {}).items():
        if key in products and products[key]["estimate"]:
            if type(size) != int or not 1 <= size <= 100000:
                raise ValueError("Перевірте фасування.")
            products[key]["pack"] = size
    return products


def quote_menu(products, menu, people):
    """Aggregate needs before rounding to packs and deducting stock, once per ingredient."""
    needs = Counter()
    for rid in menu:
        needs.update(amounts_for(RECIPES[rid], people))
    items, home = [], []
    for key, need in needs.items():
        entry = line(products[key], need) if key in products else None
        if not entry:
            raise ValueError("Не всі продукти доступні в цьому магазині або вдома.")
        (items if entry["qty"] else home).append(entry)
    return dict(menu=menu, items=items, from_home=home, total=sum(item["cents"] for item in items))


def quote_version(quote):
    """Detect changes to any quoted line, even if the overall price did not change."""
    return hashlib.sha256(json.dumps(quote, sort_keys=True).encode()).hexdigest()


def plan(products, days, meals, people, budget, batch=1, previous=()):
    lengths = batch_lengths(days, batch)
    options = {k: [] for k in set(SLOTS[meals])}
    for rid, r in RECIPES.items():
        if r["category"] not in options:
            continue
        amounts = amounts_for(r, people)
        if amounts.keys() <= products.keys():
            options[r["category"]].append((rid, amounts, allows_batch(r)))
    slots = [(category, length) for length in lengths for category in SLOTS[meals]]
    best = None
    # Price remains a hard cap. For another version, also reward dishes outside the last menu.
    rng = random.Random(None if previous else 42)
    prior = set(previous)
    attempts = zip((0, 500, 2000, 7000, 25000, 100000, 0, 1000, 5000),
                   (0, 500, 2000, 6000, 12000, 20000, 1500, 4000, 10000))
    for penalty, novelty in attempts:
        basket, chosen, uses = {}, [], Counter()
        total = 0
        for category, length in slots:
            candidates = []
            for rid, amounts, batch_ok in options[category]:
                title = RECIPES[rid]["title"].lower()
                if length > 1 and not batch_ok:
                    continue
                diff, changes = 0, {}
                for key, amount in amounts.items():
                    old = basket.get(key, {})
                    item = line(products[key], old.get("need", 0) + amount * length)
                    if not item:
                        break
                    changes[key] = item
                    diff += item["cents"] - old.get("cents", 0)
                else:
                    repeats = uses[rid] + 3 * (rid in chosen[-meals:])
                    score = diff + penalty * repeats + rng.random() * (150 if penalty else 0.1)
                    if prior and novelty:
                        score += novelty * (rid in prior) + rng.random() * min(novelty / 2, 2500)
                    if length > 1 and "суп" in title:
                        score -= min(penalty, 4500)
                    candidates.append((score, rid, changes, diff))
            if not candidates:
                break
            _, rid, changes, diff = min(candidates)
            basket.update(changes)
            total += diff
            chosen.append(rid)
            uses[rid] += 1
        else:
            if prior and set(chosen) == prior:
                continue
            rank = (total > budget, total if total > budget else sum(n*n for n in uses.values()),
                    len(prior.intersection(uses)), total)
            if best is None or rank < best[0]:
                best = rank, chosen, list(basket.values()), total
    if prior and (not best or best[3] > budget):
        raise ValueError("Не вдалося підібрати інші страви за цих умов. Спробуйте ще раз або змініть бюджет.")
    if not best:
        raise ValueError("Не вистачає доступних продуктів. Перевірте виключення або зменште кількість днів чи порцій.")
    _, chosen, items, total = best
    if total > budget:
        raise ValueError(f"Не вдалося вкластися в бюджет. Найдешевший знайдений варіант — {total/100:.2f} ₴. Спробуйте менше днів.")
    menu = []
    for i, length in enumerate(lengths):
        menu.extend(chosen[i*meals:(i+1)*meals] * length)
    return dict(days=days, meals=meals, people=people, budget=budget, total=total,
                batch=batch, lengths=lengths, menu=menu, items=[x for x in items if x["qty"]],
                from_home=[x for x in items if not x["qty"]])


def drafts(c, branch, key=None):
    return c.execute("""SELECT * FROM purchases WHERE confirmed IS NULL
        AND json_extract(data,'$.branch')=? AND created>?
        AND created>COALESCE((SELECT max(confirmed) FROM purchases WHERE json_extract(data,'$.branch')=?),0)
        AND (? IS NULL OR id=?) ORDER BY created DESC""",
        (branch,time.time()-86400,branch,key,key))


def register(app, db):
    @app.get("/api/drafts")
    def draft_list():
        with db() as c:
            branch = c.execute("SELECT v FROM kv WHERE k='branch'").fetchone()
            result = []
            if branch:
                for row in drafts(c, branch[0]):
                    p = json.loads(row["data"])
                    result.append(dict(id=row["id"],ts=row["created"],days=p["days"],people=p["people"],
                                       total=p["total"],count=len(p["items"]),label=p["label"],
                                       titles=[RECIPES[k]["title"] for k in p["menu"][:p["meals"]] if k in RECIPES]))
            return jsonify(result)


    @app.post("/api/drafts/delete")
    def delete_draft():
        d = request.get_json(silent=True)
        if not isinstance(d, dict) or not isinstance(d.get("id"), str):
            return jsonify(error="Оберіть чернетку."), 400
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            branch = c.execute("SELECT v FROM kv WHERE k='branch'").fetchone()
            row = branch and drafts(c, branch[0], d["id"]).fetchone()
            if not row or row["created"] != d.get("ts"):
                return jsonify(error="Чернетка змінилася або вже недоступна. Оновіть список."), 409
            c.execute("DELETE FROM purchases WHERE id=? AND confirmed IS NULL", (d["id"],))
        return jsonify(ok=True)

    @app.get("/api/recipes")
    def recipe_library():
        return jsonify(RECIPES)

    @app.get("/api/pantry/search")
    def search_pantry():
        q = request.args.get("q", "").strip()[:100]
        if len(q)<2:
            return jsonify([])
        with db() as c:
            branch = c.execute("SELECT v FROM kv WHERE k='branch'").fetchone()[0]
            return jsonify(list(pantry_matches(c, branch, q)))

    @app.post("/api/pantry")
    def adjust():
        d = request.json
        if not isinstance(d, dict) or not isinstance(d.get("source"), str) or (
                type(d.get("amount")) not in (int, float) or not 0 <= d["amount"] <= 10000000):
            return jsonify(error="Перевірте кількість продукту."), 400
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            if "branch" in d and d["branch"] != c.execute("SELECT v FROM kv WHERE k='branch'").fetchone()[0]:
                return jsonify(error="Магазин змінено. Відкрийте меню знову."), 409
            source = d["source"]
            if source not in REFS and not c.execute("SELECT 1 FROM pantry_items WHERE source=?", (source,)).fetchone():
                prefix = "item:"+str(d.get("branch"))+":"
                item = c.execute("SELECT title FROM products WHERE branch=? AND id=?",
                                 (d.get("branch"),source[len(prefix):])).fetchone() if source.startswith(prefix) else None
                if not item or d.get("unit") not in ("г","мл","шт"):
                    return jsonify(error="Виберіть товар та одиницю виміру."), 400
                c.execute("INSERT INTO pantry_items VALUES (?,?,?)",(source,item[0],d["unit"]))
            if pantry(c).get(d["source"], 0) != d.get("before"):
                return jsonify(error="Запаси змінилися. Відкрийте меню знову."), 409
            if not d["amount"]:
                c.execute("DELETE FROM pantry_items WHERE source=?", (source,))
            c.execute("INSERT OR REPLACE INTO pantry VALUES (?,?)", (d["source"], round(d["amount"], 6)))
        return jsonify(ok=True)

    @app.get("/api/menu")
    def library():
        with db() as c:
            try:
                products = catalog(c)
            except ValueError as e:
                return jsonify(error=str(e)), 400
            balances = pantry(c)
            branch = c.execute("SELECT v FROM kv WHERE k='branch'").fetchone()[0]
            draft = drafts(c,branch,request.args.get("draft")).fetchone()
            extra = [dict(row) for row in c.execute("SELECT * FROM pantry_items JOIN pantry USING(source) WHERE amount>0")]
        return jsonify(branch=branch, draft=json.loads(draft["data"]) if draft else None, recipes=RECIPES, exclusions=list(EXCLUSIONS), pantry=extra+[dict(source=k, recipe=True, title=x["product"]["title"], actual=products.get(k,{}).get("title",""), unit=x["unit"],
                       amount=balances.get(k, 0)) for k,x in REFS.items()],
                       packs=[dict(id=k, title=p["title"], size=p["pack"], unit=p["measure"])
                       for k, p in products.items() if p["estimate"]])

    @app.post("/api/menu")
    def generate():
        d = request.json
        # A variant uses the saved draft parameters, never a client-supplied menu or quote.
        if isinstance(d, dict) and "variantOf" in d:
            if not isinstance(d["variantOf"], str) or "draftId" in d or "singleRecipe" in d:
                return jsonify(error="Виберіть чернетку меню."), 400
            with db() as c:
                branch = c.execute("SELECT v FROM kv WHERE k='branch'").fetchone()
                row = branch and drafts(c, branch[0], d["variantOf"]).fetchone()
                if not row:
                    return jsonify(error="Чернетка вже недоступна в цьому магазині."), 409
                original = json.loads(row["data"])
                if d.get("revision") != original.get("revision") or original.get("singleRecipe"):
                    return jsonify(error="Відкрийте актуальну чернетку меню."), 409
                d = {k:v for k,v in original.items() if k in (
                    "budget","branch","people","batch","meals","days","exclude","packs","subs","startDate")}
        else:
            original = None
        if not isinstance(d, dict) or not isinstance(d.get("packs", {}), dict) or any(type(d.get(k)) != int or not (0 if k=="budget" else 1) <= d[k] <= cap
                for k, cap in dict(days=31, meals=5, people=10, budget=100000000).items()):
            return jsonify(error="Перевірте бюджет, кількість днів, людей та прийомів їжі."), 400
        with db() as c:
            try:
                c.execute("BEGIN IMMEDIATE")
                if "branch" in d and c.execute("SELECT v FROM kv WHERE k='branch'").fetchone()[0] != d["branch"]:
                    raise ValueError("Магазин змінено. Відкрийте план меню знову.")
                if original:
                    active = drafts(c, d["branch"], original["id"]).fetchone()
                    if not active or active["data"] != row["data"]:
                        return jsonify(error="Чернетка змінилася. Відкрийте її ще раз."), 409
                products = configured_products(c, d)
                excluded = d.get("exclude", [])
                start = d.get("startDate", date.today().isoformat())
                try:
                    if not isinstance(start,str) or not 2000 <= date.fromisoformat(start).year <= 2099 or date.fromisoformat(start).isoformat()!=start:
                        raise ValueError()
                except ValueError:
                    raise ValueError("Перевірте дату початку меню.")
                if "singleRecipe" in d:
                    rid = d["singleRecipe"]
                    if not isinstance(rid, str) or rid not in RECIPES or d["days"] != 1 or d["meals"] != 1:
                        raise ValueError("Оберіть одну страву на один день.")
                    data = quote_menu(products, [rid], d["people"])
                    if data["total"] != d["budget"]:
                        raise ValueError("Вартість змінилася. Відкрийте рецепт знову та перевірте суму.")
                    if quote_version(data) != d.get("check"):
                        return jsonify(error="Ціни або запаси змінилися. Відкрийте рецепт знову."),409
                    data.update(singleRecipe=rid, days=1, meals=1, people=d["people"],
                                batch=1, lengths=[1], budget=d["budget"])
                else:
                    data = plan(products, d["days"], d["meals"], d["people"], d["budget"], d.get("batch", 1),
                                previous=original["menu"] if original else ())
            except ValueError as e:
                return jsonify(error=str(e)), 400
            data["branch"] = c.execute("SELECT v FROM kv WHERE k='branch'").fetchone()[0]
            data.update(startDate=start,exclude=excluded,subs=d.get("subs") is not False)
            data["label"] = c.execute("SELECT v FROM kv WHERE k='label'").fetchone()[0]
            data["packs"] = {k:v for k,v in d.get("packs",{}).items() if k in products and products[k]["estimate"]}
            key = d.get("draftId")
            data["revision"] = secrets.token_hex(12)
            if key is not None:
                row = drafts(c,data["branch"],key).fetchone() if isinstance(key,str) else None
                if not row or json.loads(row["data"]).get("revision") != d.get("revision"):
                    return jsonify(error="Чернетка змінилася або вже недоступна. Відкрийте її знову."),409
                data["id"] = key
                c.execute("UPDATE purchases SET created=?,data=? WHERE id=? AND confirmed IS NULL",
                          (time.time(),json.dumps(data,ensure_ascii=False),key))
            else:
                data["id"] = secrets.token_hex(16)
                c.execute("DELETE FROM purchases WHERE confirmed IS NULL AND created<?", (time.time()-86400,))
                c.execute("INSERT INTO purchases(id,created,data) VALUES(?,?,?)",
                          (data["id"],time.time(),json.dumps(data,ensure_ascii=False)))
            return jsonify(data)

    @app.post("/api/purchases")
    def confirm():
        if not isinstance(request.json, dict):
            return jsonify(error="Невірний запит"), 400
        with db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM purchases WHERE id=?", (str(request.json.get("id")),)).fetchone()
            if not row or row["confirmed"] or row["created"] < time.time()-86400:
                return jsonify(error="Меню вже підтверджене або застаріло."), 409
            try:
                data = json.loads(row["data"])
                products = configured_products(c, data)
                if data.get("revision") != request.json.get("revision") and "revision" in request.json:
                    return jsonify(error="Чернетку змінено на іншому пристрої. Відкрийте її знову."),409
                if data["branch"] != c.execute("SELECT v FROM kv WHERE k='branch'").fetchone()[0]:
                    raise ValueError()
                lines = data["items"] + data["from_home"]
                for item in lines:
                    p = products[item["source"]]
                    if p["estimate"] and item["qty"]:
                        p["pack"] = item["pack"]
                    if line(p, item["need"]) != item:
                        raise ValueError()
            except (KeyError, ValueError):
                return jsonify(error="Запаси, магазин, ціна або наявність змінилися. Розрахуйте меню ще раз."), 409
            c.executemany("INSERT OR REPLACE INTO pantry VALUES (:source,:left)", lines)
            c.execute("UPDATE purchases SET confirmed=? WHERE id=?", (time.time(), row["id"]))
        return jsonify(ok=True)

    @app.post("/api/purchases/delete")
    def delete_history():
        d = request.json
        if not isinstance(d, dict) or not (d.get("all") is True or isinstance(d.get("id"), str)):
            return jsonify(error="Оберіть запис."), 400
        with db() as c:
            c.execute("DELETE FROM purchases WHERE confirmed IS NOT NULL AND (? OR id=?)",
                      (d.get("all") is True, d.get("id")))
        return jsonify(ok=True)

    @app.get("/api/purchases")
    def purchases():
        with db() as c:
            return jsonify([dict(json.loads(r["data"]), confirmed=r["confirmed"]) for r in c.execute(
                "SELECT data,confirmed FROM purchases WHERE confirmed IS NOT NULL ORDER BY confirmed DESC")])
