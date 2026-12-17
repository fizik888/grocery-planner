const tripCache="shop-v7";
const assets=["/shop.html","/trip.css","/trip.js","/kitchen.css","/Manrope.ttf"];
self.addEventListener("install",e=>e.waitUntil((async()=>{
 const cache=await caches.open(tripCache);
 await cache.addAll(assets.map(path=>new Request(path,{credentials:"same-origin",cache:"reload"})));
 await self.skipWaiting();
})()));
self.addEventListener("activate",e=>e.waitUntil((async()=>{
 const old=(await caches.keys()).filter(key=>/^shop-v[1-6]$/.test(key)||key==="catalog-v1");
 await Promise.all(old.map(key=>caches.delete(key)));
 await self.clients.claim();
})()));
self.addEventListener("fetch",e=>{
  const url=new URL(e.request.url);
  if(url.origin!==location.origin||e.request.method!=="GET")return;
  if(assets.includes(url.pathname)){
    e.respondWith(fetch(e.request).catch(()=>caches.match(url.pathname,{cacheName:tripCache})));
    return;
  }
  if(e.request.mode==="navigate" && new URL(e.request.url).pathname==="/")
    e.respondWith(fetch(e.request).catch(()=>new Response(`<!doctype html>
<html lang="uk"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#212125"><title>Каталог офлайн</title>
<link rel="stylesheet" href="/kitchen.css">
<style>body{background:var(--bg);font-size:16px;margin:auto;max-width:640px;padding:16px;color:var(--ink)}
input,button{background:white;border:1px solid #e1e5e1;border-radius:12px;font:inherit;padding:12px;width:100%;box-sizing:border-box;margin:6px 0}
li{display:flex;justify-content:space-between;gap:14px;padding:12px 0;border-bottom:1px solid #ddd}
b{white-space:nowrap;color:var(--brandText)}ul{padding:0}
.dark body{background:#171717;color:#ececec}
.dark input,.dark button,.dark a{background:#292929!important;border-color:#383838;color:#eee}
.dark b{color:#ddd}.dark li{border-color:#383838}</style>
<script>const mode=localStorage.getItem("offlineTheme")||"auto";document.documentElement.classList.toggle("dark",mode==="dark"||(mode==="auto"&&matchMedia("(prefers-color-scheme: dark)").matches));document.querySelector('meta[name="theme-color"]').content=document.documentElement.classList.contains("dark")?"#212125":"#ffffff"</script>
<a href="/shop.html" style="display:block;background:var(--brand);color:white;text-align:center;text-decoration:none;padding:16px;border-radius:14px">Список покупок →</a>
<h2>Каталог офлайн</h2><p id="info">Збереженої копії немає</p>
<button onclick="location.reload()">Перевірити з’єднання</button>
<input type="search" placeholder="Товар або категорія" hidden><ul></ul><button hidden id="more">Ще товари</button>
<script>
(async()=>{
 const res=await (await caches.open("catalog-v2")).match("/offline-data");
 if(!res)return;
 const d=await res.json(),q=document.querySelector("input"),list=document.querySelector("ul"),btn=document.querySelector("#more");
 document.querySelector("#info").textContent=d.label+" · "+(d.updated?new Date(d.updated*1000).toLocaleString("uk"):"")+" · лише перегляд";
 q.hidden=false;
 let rows,offset;
 function page(){
   for(const [title,price] of rows.slice(offset,offset+60)){
     const row=document.createElement("li"),cost=document.createElement("b");
     cost.textContent=price.toFixed(2)+" ₴";row.append(title,cost);list.append(row);
   }
   offset+=60;btn.hidden=offset>=rows.length;
 }
 btn.onclick=page;
 q.oninput=()=>{
   const words=q.value.toLowerCase().trim().split(/\\s+/);
   rows=d.items.filter(([title,price,cat])=>words.every(w=>(title+" "+cat).toLowerCase().includes(w)));
   list.textContent=rows.length?"":"Нічого не знайдено";offset=0;page();
 };
 q.oninput();
})();
</script></html>`,{headers:{"Content-Type":"text/html; charset=utf-8"}})));
});
