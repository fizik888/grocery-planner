"""Recipe book and per-batch dish replacement; all state belongs to the current profile."""
import json
import secrets
import time

from flask import jsonify, request

from . import planner


NAMES = {
    "531296": "Картопля", "32573": "Цибуля", "887715": "Соняшникова олія",
    "16105": "Паприка", "32572": "Білоголова капуста", "34650": "Морква",
    "947912": "Молоко", "978679": "Вершкове масло", "32571": "Печериці",
    "95914": "Сушений кріп", "435223": "Яйця", "1016664": "Зелений горошок",
    "1024341": "Томати у власному соку", "947490": "Солоні огірки", "928704": "Сметана",
    "764208": "Тостовий хліб", "959550": "Макарони спіральки", "1362": "Сушений часник",
    "799510": "Спагеті", "851996": "Консервований тунець", "465006": "Курячий фарш",
    "637775": "Сосиски", "961192": "Рис", "954265": "Гречка",
    "705082": "Квасоля в томаті", "654880": "Кукурудзяна крупа", "32789": "Свинячий фарш",
}


NAMES.update({code: entry["name"] for code, entry in planner.EVERYDAY_PRODUCTS.items()})


def ingredient_name(key):
    prod = planner.REFS[key]["product"]
    return NAMES.get(prod["sku"], prod["title"])


def bookmarks(c):
    return [row[0] for row in c.execute("SELECT v FROM kv WHERE k GLOB 'recipe:*' ORDER BY k")]


def book_entry(rid, recipe, people, products):
    parts, total, missing, shopping = [], 0, 0, 0
    items, home = [], []
    groups = set()
    for key, need in planner.amounts_for(recipe, people).items():
        ref = planner.REFS[key]
        sku = ref["product"]["sku"]
        groups.update(name for name, skus in planner.EXCLUSIONS.items() if sku in skus)
        product = products.get(key)
        entry = planner.line(product, need) if product else None
        part = dict(name=ingredient_name(key), unit=ref["unit"], need=need, sku=sku,
                    home=product["home"] if product else 0)
        if not entry:
            missing += 1
            part["missing"] = True
        elif not entry["qty"]:
            home.append(entry)
        else:
            items.append(entry)
            shopping += 1
            total += entry["cents"]
            for field in ("cents", "title", "qty", "pack", "weighted", "estimate"):
                part[field] = entry[field]
        parts.append(part)
    check = None if missing else planner.quote_version(dict(menu=[rid], items=items, from_home=home, total=total))
    return dict(id=rid, check=check, title=recipe["title"], category=recipe["category"],
                new=recipe.get("new", False), equipment=recipe.get("equipment"),
                minutes=recipe["total_time_minutes"], batch=planner.allows_batch(recipe),
                instructions=[step["text"] for step in recipe["instructions"]],
                resources=recipe.get("kitchen_resources", []), groups=sorted(groups),
                parts=parts, total=None if missing else total, shopping=shopping, missing=missing)


def swap_scope(plan, index):
    if plan.get("singleRecipe"):
        raise ValueError("Оберіть іншу страву в книзі рецептів.")
    if type(index) != int or not 0 <= index < len(plan["menu"]):
        raise ValueError("Оберіть страву в меню.")
    slot_day, meal = divmod(index, plan["meals"])
    start = 0
    for length in plan.get("lengths", [1] * plan["days"]):
        if slot_day < start + length:
            return start, length, meal
        start += length
    raise ValueError("Перевірте дні меню.")


def replacements(plan, index, products, selected=None):
    start, length, meal = swap_scope(plan, index)
    current = plan["menu"][index]
    category = planner.RECIPES[current]["category"]
    for rid, recipe in planner.RECIPES.items():
        if selected is not None and selected != rid:
            continue
        if rid == current or recipe["category"] != category:
            continue
        if length > 1 and not planner.allows_batch(recipe):
            continue
        menu = list(plan["menu"])
        for day in range(start, start + length):
            menu[day * plan["meals"] + meal] = rid
        try:
            quote = planner.quote_menu(products, menu, plan["people"])
        except ValueError:
            continue
        fingerprint = planner.quote_version(quote)
        yield rid, quote, fingerprint


def register(app, db):
    @app.get("/api/cookbook")
    def cookbook():
        people = request.args.get("people", type=int) if "people" in request.args else 2
        if type(people) != int or not 1 <= people <= 10:
            return jsonify(error="Оберіть від 1 до 10 порцій."), 400
        try:
            packs = json.loads(request.args.get("packs", "{}"))
            if not isinstance(packs, dict) or any(k not in planner.REFS or type(v) != int or
                                                   not 1 <= v <= 100000 for k,v in packs.items()):
                raise ValueError()
        except (ValueError, RecursionError):
            return jsonify(error="Перевірте фасування в налаштуваннях меню."), 400
        subs = request.args.get("subs") != "0"
        with db() as c:
            c.execute("BEGIN")
            settings = dict(c.execute("SELECT k,v FROM kv WHERE k IN ('branch','label')"))
            try:
                products = planner.configured_products(c, dict(subs=subs, packs=packs))
                ready = True
            except ValueError:
                # A new profile can still browse recipes before the first catalogue update.
                ready = False
                balances = planner.pantry(c)
                products = {k:dict(home=balances[k], unavailable=True, measure=x["unit"], source=k)
                            for k, x in planner.REFS.items() if balances.get(k)}
            saved = bookmarks(c)
        return jsonify(people=people, ready=ready, branch=settings.get("branch", ""), label=settings.get("label", ""),
                       saved=saved, recipes=[book_entry(k, r, people, products)
                                            for k, r in planner.RECIPES.items()])

    @app.post("/api/cookbook/star")
    def star():
        d = request.get_json(silent=True)
        if (not isinstance(d, dict) or not isinstance(d.get("id"), str)
                or d["id"] not in planner.RECIPES or type(d.get("on")) != bool):
            return jsonify(error="Перевірте рецепт."), 400
        key = "recipe:" + d["id"]
        with db() as c:
            if d["on"]:
                c.execute("INSERT OR REPLACE INTO kv(k,v) VALUES (?,?)", (key, d["id"]))
            else:
                c.execute("DELETE FROM kv WHERE k=?", (key,))
            return jsonify(saved=bookmarks(c))

    @app.post("/api/drafts/swap")
    def swap():
        d = request.get_json(silent=True)
        if not isinstance(d, dict) or not isinstance(d.get("id"), str):
            return jsonify(error="Відкрийте чернетку."), 400
        selected = d.get("recipeId")
        if selected is not None and (not isinstance(selected, str) or selected not in planner.RECIPES):
            return jsonify(error="Невідомий рецепт."), 400
        with db() as c:
            c.execute("BEGIN IMMEDIATE" if selected else "BEGIN")
            branch = c.execute("SELECT v FROM kv WHERE k='branch'").fetchone()
            row = branch and planner.drafts(c, branch[0], d["id"]).fetchone()
            if not row:
                return jsonify(error="Чернетка вже недоступна в цьому магазині."), 409
            plan = json.loads(row["data"])
            if d.get("revision") != plan.get("revision"):
                return jsonify(error="Чернетка змінилася. Відкрийте її знову."), 409
            index = d.get("index")
            try:
                start, length, _ = swap_scope(plan, index)
                products = planner.configured_products(c, plan)
            except ValueError as err:
                return jsonify(error=str(err)), 400
            choices = []
            for rid, quote, check in replacements(plan, index, products, selected):
                if selected:
                    if quote["total"] > plan["budget"]:
                        return jsonify(error="Вартість заміни перевищує бюджет."), 400
                    if d.get("check") != check:
                        return jsonify(error="Ціни або запаси змінилися. Відкрийте заміни ще раз."), 409
                    plan.update(quote, revision=secrets.token_hex(12))
                    c.execute("UPDATE purchases SET data=?,created=? WHERE id=? AND confirmed IS NULL",
                              (json.dumps(plan, ensure_ascii=False), time.time(), plan["id"]))
                    return jsonify(plan)
                choices.append(dict(id=rid, total=quote["total"], count=len(quote["items"]), check=check))
            if selected:
                return jsonify(error="Ця заміна вже недоступна."), 409
            return jsonify(start=start, length=length, choices=choices, saved=bookmarks(c))
