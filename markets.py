import asyncio
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from planner import EVERYDAY_PRODUCTS

sys.path.insert(0, str(Path(__file__).with_name(".marketdeps")))
from selectolax.lexbor import LexborHTMLParser as HTMLParser
from playwright.async_api import async_playwright

STORES = {"klass": "КЛАСС · онлайн-каталог", "atb": "АТБ · онлайн-каталог"}
ROOT = {"klass": "https://klassmarket.ua", "atb": "https://www.atbmarket.com"}


def attr(node, name):
    return node.attributes.get(name, "") if node else ""


def text(node):
    return " ".join(node.text().split()) if node else ""


def price(node):
    match = re.search(r"\d+(?:[.,]\d+)?", attr(node,"value") or text(node))
    return float(match[0].replace(",", ".")) if match else None


def parse(doc, store, cat, ts, norm):
    atb = store == "atb"
    for card in doc.css(".catalog-item" if atb else ".j-catalog-card"):
        find = card.css_first
        link = find(".catalog-item__title a" if atb else ".catalogCard-image")
        title = text(link) if atb else text(find(".catalogCard-title"))
        href = attr(link,"href")
        cost = find(".product-price__top" if atb else ".catalogCard-price")
        value = price(cost)
        old = price(find(".product-price__bottom" if atb else ".catalogCard-oldPrice"))
        unit = text(find(".product-price__unit") if atb else cost).lower().split("/")[-1].strip()
        if not href or not title or not value:
            continue
        pid = attr(find(".j-product-container"),"data-id")
        if atb:
            match = re.search(r"[?&]id=(\d+)",attr(find("a[href*='wishlist']"),"href"))
            pid = match[1] if match else None
        weighted = unit in ("кг","кг.","100 гр","100 г","100г","100гр","100 гр.")
        factor = 10 if weighted and unit.startswith("100") else 1
        img = find(".catalog-item__img" if atb else ".catalogCard-img")
        src = attr(img,"data-src") or attr(img,"src")
        url = urljoin(ROOT[store],href)
        if urlsplit(url).netloc != urlsplit(ROOT[store]).netloc:
            continue
        entry = dict(id=store+":"+(pid or href),slug=url,title=title,weighted=weighted,
                     price=round(value*factor,2),displayPrice=value,displayOldPrice=old,
                     ratio="кг" if weighted else "шт",displayRatio=("100г" if factor==10 else "1кг") if weighted else "",
                     image=urljoin(ROOT[store],src) if src else "")
        row=norm(entry,cat,store,ts,{})
        if row:
            yield row


class RateLimited(Exception):
    def __init__(self,response):
        delay=response.headers.get("retry-after","")
        self.seconds=max(65,int(delay)) if delay.isdecimal() else 65
        super().__init__(f"HTTP 429 · повторіть через {self.seconds} с")


async def catalog_api(client, store, url):
    headers={"X-Requested-With":"XMLHttpRequest","Accept":"application/json","Referer":ROOT[store]+"/"}
    if store=="atb":
        slug=urlsplit(url).path.split("/catalog/",1)[1]
        number=int(urlsplit(url).query.removeprefix("page=") or 1)
        endpoint=f"{ROOT[store]}/catalog/load-more-products/{slug}?page={number}"
        response=await client.get(endpoint,headers=headers,timeout=20000)
    else:
        response=await client.post(url,form={"catalogBuilder":"1"},headers=headers,timeout=20000)
    try:
        if response.status==429:
            raise RateLimited(response)
        if not response.ok and not (store=="atb" and number==1 and response.status==301):
            raise ValueError(response.status)
        data=await response.json()
    finally:
        await response.dispose()
    if store=="atb":
        pages=int(data["page_count"])
        if pages<0 or pages>1000 or (not data["markup"] and pages):
            raise ValueError("Некоректна сторінка АТБ")
        return HTMLParser(data["markup"]),[f"/catalog/{slug}?page={n}" for n in range(2,pages+1)] if number==1 else []
    block=data["response"]
    parts=block["html"]
    doc=HTMLParser(parts["products"]+(parts.get("pagination") or ""))
    if int(block["products_count"]) and not doc.css_first(".j-catalog-card"):
        raise ValueError("Немає товарів у відповіді КЛАСС")
    if "page=all" in url and len(doc.css(".j-catalog-card"))<int(block["products_count"]):
        raise ValueError("Неповна категорія КЛАСС")
    return doc, []


async def scan(store, progress, norm):
    base=ROOT[store]
    atb=store=="atb"
    ts=time.time()
    rows,seen,failures={},set(),[]
    queue=asyncio.Queue()
    pace=asyncio.Lock()
    next_request=0.0
    async def scheduled_api(url):
        nonlocal next_request
        async with pace:
            while next_request>time.monotonic():
                await asyncio.sleep(next_request-time.monotonic())
            if not atb:
                next_request=time.monotonic()+1.12
        return await catalog_api(client,store,url)
    def enqueue(path,cat,full=True):
        url=urljoin(base,path).split("#")[0]
        if full and not atb and "/filter/" not in url and not urlsplit(url).query:
            url=url.rstrip("/")+"/filter/page=all/"
        if urlsplit(url).netloc==urlsplit(base).netloc and url not in seen:
            seen.add(url)
            queue.put_nowait((url,cat))
            progress["total"]=len(seen)
    async with async_playwright() as pw:
        browser=None if atb else await pw.chromium.launch(channel="chrome",headless=True,args=["--blink-settings=imagesEnabled=false"])
        ctx=None if atb else await browser.new_context(locale="uk-UA")
        client=await pw.request.new_context() if atb else ctx.request
        async def catalog_page():
            tab=await ctx.new_page()
            if not atb:
                session=await ctx.new_cdp_session(tab)
                await session.send("Network.enable")
                await session.send("Network.setBlockedURLs",{"urls":["*.js*","*.css*","*.woff*","*.png*","*.webp*","*.jpg*"]})
            return tab
        if atb:
            response=await client.get(base,timeout=20000)
            home=HTMLParser(await response.text())
            await response.dispose()
        else:
            page=await catalog_page()
            await page.goto(base,wait_until="domcontentloaded",timeout=35000)
            await page.wait_for_selector(".productsMenu-submenu-a",state="attached",timeout=20000)
            home=HTMLParser(await page.content())
        progress.update(api_pages=0,html_pages=0)
        for a in home.css(".category-menu__link-wrap" if atb else ".productsMenu-submenu-a"):
            links=[a] if atb else a.parent.css("a")
            if atb and attr(a,"href") in ("/catalog/economy","/catalog/novetly","/catalog/388-aktsiya-7-dniv"):
                continue
            for link in links[1:] or links:
                enqueue(attr(link,"href"),text(a).capitalize())
        fast=store=="klass" and progress.get("fast",False)
        async def worker():
            nonlocal next_request
            tab=None
            while True:
                url,cat=await queue.get()
                try:
                    for attempt in range(3):
                        try:
                            if not fast:
                                try:
                                    doc,extra=await scheduled_api(url)
                                    for path in extra:
                                        enqueue(path,cat)
                                    progress["api_pages"]+=1
                                    break
                                except RateLimited:
                                    raise
                                except Exception:
                                    if not atb and "page=all" in url and attempt<2:
                                        url=url.split("/filter/")[0]+"/"
                                        continue
                            progress["html_pages"]+=1
                            if not atb:
                                if not tab:
                                    tab=await catalog_page()
                                response=await tab.goto(url,wait_until="domcontentloaded",timeout=25000)
                                await tab.wait_for_selector(".productsMenu-submenu-a",state="attached",timeout=5000 if "page=all" in url else 12000)
                                if response and not response.ok:
                                    raise ValueError(response.status)
                                doc=HTMLParser(await tab.content())
                                if not doc.css_first(".j-catalog-card, .catalogCard.__category") and "/filter/" in url:
                                    raise ValueError("Порожня сторінка категорії")
                                break
                            response=await client.get(url,timeout=20000)
                            try:
                                if not response.ok:
                                    raise ValueError(response.status)
                                doc=HTMLParser(await response.text())
                            finally:
                                await response.dispose()
                            if not doc.css_first(".category-menu__link-wrap" if atb else ".productsMenu-submenu-a"):
                                raise ValueError("каталог недоступний")
                            break
                        except RateLimited as exc:
                            if attempt==2 or exc.seconds>300:
                                raise
                            next_request=max(next_request,time.monotonic()+exc.seconds)
                            progress["msg"]=str(exc)
                            await asyncio.sleep(exc.seconds)
                        except Exception:
                            if attempt<2 and tab and "page=all" in url:
                                url=url.split("/filter/")[0]+"/"
                                continue
                            if attempt==2: raise
                            await asyncio.sleep(2**attempt)
                    for x in parse(doc,store,cat,ts,norm):
                        rows.setdefault(x["id"],x)
                    links=doc.css("a[href*='page='], a[href*='/page-'], .catalogCard.__category a.catalogCard-a")
                    if not atb:
                        if "page=all" in url:
                            links=doc.css(".catalogCard.__category a.catalogCard-a")
                        else:
                            full=next((a for a in links if "page=all" in attr(a,"href")),None)
                            if full and urljoin(url,attr(full,"href")) not in seen:
                                links=[full]
                            else:
                                links=[a for a in links if "page=all" not in attr(a,"href")
                                       and not urlsplit(attr(a,"href")).query]
                    for link in links:
                        href=attr(link,"href")
                        if href and (not atb or href.startswith("/catalog/")):
                            enqueue(urljoin(url,href),cat,full=not "/filter/" in href and "page=" not in href)
                except Exception as exc:
                    failures.append((url,str(exc)[:90]))
                finally:
                    progress["done"]+=1
                    progress["msg"]=f'{STORES[store]} · {len(rows)} товарів'
                    queue.task_done()
                    await asyncio.sleep(.08)
        tasks=[asyncio.create_task(worker()) for _ in range(4 if atb else 2)]
        while not progress.get("cancel") and not failures:
            try:
                await asyncio.wait_for(queue.join(),timeout=.5)
                break
            except asyncio.TimeoutError:
                pass
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        if browser: await browser.close()
        else: await client.dispose()
    if progress.get("cancel"):
        raise InterruptedError()
    if failures or not rows:
        raise ValueError(f"Неповний каталог: {len(rows)} товарів, помилок {len(failures)}. {failures[:1]}")
    return ts,rows



# Recipe keys stay stable across stores, so pantry amounts remain reusable.
MATCH = {
    "531296": r"картопля\b(?!не| фрі| по| зап| смаж| чип)",
    "32573": r"цибуля (ріпч|біла|жовт)",
    "887715": r"олія\b.*соняш",
    "16105": r"(?:спеції .*|приправа .*|)паприка\b",
    "32572": r"капуста(?:$| (?:біл|молод|ранн))",
    "34650": r"морква\b(?! по| кор| терт)",
    "947912": r"молоко\b(?!.*(?:згущ|сух|кокос|шокол|какао|пряж|аромат)).*%",
    "978679": r"масло\b.*вершков",
    "32571": r"(?:гриби? )?(?:печериц|шампіньйон)(?!.*(?:марин|стерил|по-корейськи))",
    "95914": r"кріп\b.*суш",
    "435223": r"яйц.*кур",
    "1016664": r"горошок\b.*зел",
    "1024341": r"томати\b.*(?:різан|шматоч)",
    "947490": r"огірки\b.*(?:марин|солон|кваш)",
    "928704": r"сметана\b",
    "764208": r"хліб\b.*тост",
    "959550": r"(?:мак[.]|макарон|вироби макарон).*(?:спірал|фузіл|fusill)",
    "1362": r"часник\b.*(?:суш|мелен|гранул)",
    "799510": r"(?:мак[.].*|макарон.*|вироби макарон.*|)спагет",
    "851996": r"(?:консерви .*?)?тунець\b(?!.*(?:овоч|соус)).*(?:соку|олії|шматоч)",
    "465006": r"фарш\b.*куряч",
    "637775": r"сосиски\b",
    "961192": r"(?:крупа .*?\b)?рис\b(?!.*(?:суміш|овоч|пластів|борош|подрібн))",
    "954265": r"(?:крупа .*греч|гречка\b)",
    "705082": r"квасоля\b.*(?:томат|том/соус)",
    "654880": r"крупа .*кукурудз",
    "32789": r"фарш\b.*свин(?!.*ялов)",
}


MATCH.update({code: item["match"] for code,item in EVERYDAY_PRODUCTS.items()})
_PATTERNS = {sku:re.compile(rule) for sku,rule in MATCH.items()}
_PRODUCE = {"531296","32573","34650","32571","32572"} | {
    code for code,item in EVERYDAY_PRODUCTS.items() if item.get("produce")}


def ingredient_match(sku, row):
    pattern = _PATTERNS.get(sku)
    if not pattern or not pattern.match(row["lc"]):
        return False
    cat = (row["cat"] or "").lower()
    if sku in _PRODUCE and "овоч" not in cat:
        return False
    if sku == "757310" and not re.match(r"м.?яс", cat):
        return False
    if sku in ("378704", "772346") and "овоч" not in cat and "заморож" not in cat:
        return False
    if sku in EVERYDAY_PRODUCTS and not row["weighted"]:
        return (row["pack"] or 0) >= EVERYDAY_PRODUCTS[sku].get("min_pack", 1)
    return True


def match_products(c, branch, refs):
    pending = {key:x["product"]["sku"] for key,x in refs.items() if x["product"].get("sku") in MATCH}
    best = {}
    for row in c.execute("""SELECT * FROM products WHERE branch=? AND price>0
                            AND (stock IS NULL OR stock>0) ORDER BY price,id""",(branch,)):
        name = row["lc"]
        if re.search("мішок|мішку|мариновані гриб|фарширован|для кот|для собак|консервовані печер",name):
            continue
        for key,sku in list(pending.items()):
            if not ingredient_match(sku, row):
                continue
            if sku not in ("378704", "772346") and ("заморож" in name or ("сушена" in name and sku!="557800")):
                continue
            p = dict(row)
            unit = refs[key]["unit"]
            p["estimate"] = False
            if unit == "шт":
                count = re.search(r"(\d+)\s*шт", name)
                if not count: continue
                p["pack"] = int(count[1])
            elif unit == "скибка":
                p.update(pack=16,estimate=True)
            elif unit == "мл" and p["unit"] == "кг" and p["pack"]:
                p.update(pack=round(p["pack"]/1.03),estimate=True)
            if p["weighted"] and unit!="г" or not p["weighted"] and not p["pack"]:
                continue
            best[key] = p
            del pending[key]
        if not pending:
            break
    return best
