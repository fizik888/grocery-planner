"""Fetch just the requested product from the Silpo store selected by this profile."""
import html
import math
import re
import threading
import time
from collections import OrderedDict

import requests
from flask import g, jsonify, request

from . import planner, kitchen

_CACHE = OrderedDict()
_LOCK = threading.Lock()
# Do not let a burst of clicks occupy all worker threads or compete with a full scan.
_FETCHES = threading.BoundedSemaphore(3)
_FRESH, _STALE = 600, 86400
_ALLOWED_GROUPS = {"description", "ingredients", "composition", "generalInfo", "nutrient",
                   "storage", "conditions", "allergens", "additionalInfo", "characteristics"}


def _text(value, limit=2400):
    if type(value) not in (str, int, float):
        return ""
    value = html.unescape(str(value))
    value = re.sub(r"<[^>]*>", " ", value)
    value = " ".join(value.split())
    if value.lower() in ("no desc yet", "implement with filters", "null", "undefined", "-"):
        return ""
    return value[:limit]


def _number(value):
    try:
        n = float(value)
        if math.isfinite(n) and n >= 0:
            return n
    except (TypeError, ValueError, OverflowError):
        return None


def _groups(data):
    groups = []
    for group in data.get("attributeGroups") or []:
        if not isinstance(group, dict) or group.get("key") not in _ALLOWED_GROUPS:
            continue
        rows = []
        for field in group.get("attributes") or []:
            if not isinstance(field, dict):
                continue
            key, value = field.get("attribute"), field.get("value")
            if not (isinstance(key, dict) and isinstance(value, dict)):
                continue
            title, text = _text(key.get("title"), 120), _text(value.get("title"))
            if text and (title, text) not in rows:
                rows.append((title, text))
        if rows:
            groups.append(dict(key=group["key"], title=_text(group.get("tag"), 120), rows=rows[:40]))
    description = _text(data.get("description"))
    if description and not any(x["key"] == "description" for x in groups):
        groups.insert(0, dict(key="description", title="Опис", rows=[("", description)]))
    return groups


def _details(data, images):
    photos = []
    for src in data.get("media") or []:
        if not isinstance(src, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{5,120}(?:\.(?:jpg|jpeg|png|webp))?", src, re.I):
            continue
        url = images.replace("300x300", "600x600") + src + ("" if "." in src else ".png")
        if url not in photos:
            photos.append(url)
    return dict(groups=_groups(data), images=photos[:8], rating=_number(data.get("guestProductRating")),
                reviews=_number(data.get("guestProductRatingCount")), brand=_text(data.get("brandTitle"), 100),
                ratio=_text(data.get("displayRatio"), 60), sku=_text(data.get("externalProductId"), 40),
                price=_number(data.get("displayPrice")), stock=_number(data.get("stock")),
                codes=[str(x) for x in data.get("barcodes") or [] if re.fullmatch(r"\d{8,14}", str(x))][:6])


def _get(key, session, api, images):
    branch, pid, slug = key
    with _LOCK:
        saved = _CACHE.get(key)
        if saved:
            _CACHE.move_to_end(key)
            if time.time() - saved[0] < _FRESH:
                return dict(saved[1], fetched=saved[0], stale=False)
    if _FETCHES.acquire(timeout=0.5):
        try:
            resp = session.get(f"{api}/branches/{branch}/products/{slug}",
                               params={"deliveryType": "SelfPickup"}, timeout=(2.5, 5), allow_redirects=False)
            if resp.status_code == 200:
                data = resp.json()
                if (isinstance(data, dict) and data.get("id") == pid and data.get("slug") == slug
                        and data.get("branchId", branch) == branch):
                    info = _details(data, images)
                    now = time.time()
                    with _LOCK:
                        _CACHE[key] = (now, info)
                        if len(_CACHE) > 256:
                            _CACHE.popitem(last=False)
                    return dict(info, fetched=now, stale=False)
        except (requests.RequestException, ValueError, TypeError, RecursionError):
            pass
        finally:
            _FETCHES.release()
    if saved and time.time() - saved[0] < _STALE:
        return dict(saved[1], fetched=saved[0], stale=True)
    return None


def _ingredient(product):
    for ref in planner.REFS.values():
        orig = ref["product"]
        sku = orig["sku"]
        if (product["id"] == orig["product_id"] or product["title"] == orig["title"]
                or product["title"] == planner.SUBS.get(sku)
                or product["title"] in planner.EVERYDAY_PRODUCTS.get(sku, {}).get("alternatives", [])):
            return dict(sku=sku, name=kitchen.ingredient_name(orig["product_id"]))


def register(app, db, session, api, images):
    @app.get("/api/product")
    def detail():
        branch, pid = g.market, request.args.get("id", "")
        if (not branch or not re.fullmatch(r"[0-9a-f-]{36}", branch)
                or branch != request.args.get("branch") or not 1 <= len(pid) <= 128):
            return jsonify(error="Перевірте вибраний магазин Сільпо."), 400
        with db() as c:
            product = c.execute("SELECT id,slug,title FROM products WHERE branch=? AND id=?", (branch,pid)).fetchone()
        if not product or not re.fullmatch(r"[a-zA-Z0-9_-]{1,300}", product["slug"] or ""):
            return jsonify(error="Не знайшли товар у каталозі цього магазину."), 404
        # Only a server-stored slug goes upstream. No profile, cookie or client URL leaves this PC.
        info = _get((branch, pid, product["slug"]), session, api, images)
        return jsonify(detail=info, ingredient=_ingredient(product))
