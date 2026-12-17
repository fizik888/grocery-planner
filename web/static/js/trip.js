(() => {
"use strict";
const $ = s => document.querySelector(s);
const picker = $("#source"), main = $("#shoppingItems"), addWindow = $("#productDialog");
const fromPlan = new URLSearchParams(location.search).get("from")==="plan";
const draftBack = id => "/?draft="+encodeURIComponent(id)+"#plan";
const startId=location.hash.slice(1);
if(fromPlan){
  $("#backCatalog").href=/^[a-f0-9]{32}$/.test(startId)?draftBack(startId):"/#plan";
  $("#backCatalog span").textContent="До меню";
}
const prefix = window.guestProfile||window.deviceProfile||"";
const store = window.guestProfile?sessionStorage:localStorage;
const money = c => (c/100).toLocaleString("uk-UA",{minimumFractionDigits:2,maximumFractionDigits:2})+" ₴";
const number = x => x.toLocaleString("uk-UA",{maximumFractionDigits:3});
const quantity = (qty,u) => u==="г"&&qty>=1000?number(qty/1000)+" кг":number(qty)+" "+u;
const date = ts => new Date(ts*1000).toLocaleString("uk-UA",{day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit"});
const clock = ms => new Date(ms).toLocaleTimeString("uk-UA",{hour:"2-digit",minute:"2-digit",second:"2-digit"});
const normalize = text => text.toLocaleLowerCase("uk").replace(/[’'ʼ]/g,"").trim();
const element = (tag,cls,text) => {
  const el=document.createElement(tag);
  if(cls)el.className=cls;
  if(text!=null)el.textContent=text;
  return el;
};
const icon = id => {
  const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
  const use=document.createElementNS(svg.namespaceURI,"use");
  use.setAttribute("href","#"+id);
  svg.setAttribute("aria-hidden","true");
  svg.append(use);
  return svg;
};
function photo(src){
  const wrap=element("span","tripPhoto");
  if(/^https?:\/\//i.test(src||"")&&!/\/image\/none\.webp/i.test(src)){
    const img=element("img");
    img.alt="";img.loading="lazy";img.referrerPolicy="no-referrer";
    img.onerror=()=>wrap.replaceChildren(icon("noPhoto"));
    img.src=src;wrap.append(img);
  }else wrap.append(icon("noPhoto"));
  return wrap;
}
function warn(text){
  $("#alertBox span").textContent=text;
  $("#alertBox").hidden=!text;
}
$("#alertBox button").onclick=()=>warn("");
function read(key,fallback){
  try{return JSON.parse(store.getItem(prefix+key))??fallback}catch{return fallback}
}
function persist(key,value){
  try{store.setItem(prefix+key,JSON.stringify(value));return true}
  catch{warn("Бракує місця для збереження на пристрої. Не закривайте сторінку до синхронізації.");return false}
}
let cache=window.guestProfile?null:read("tripData",null);
let pending=read("tripQueue.v1",{});
const localAdds=window.guestProfile?{}:read("tripAdds.v1",{});
const localKey=id=>"local:"+id;
const waiting=branch=>Object.values(localAdds).filter(x=>x.branch===branch&&!x.error);
function manualItems(list){
  const saved=list.manual||[];
  const local=waiting(list.branch).filter(x=>x.listId===list.id&&!saved.some(entry=>entry.id===x.id));
  return [...saved,...local.map(x=>({...x,local:true,mark:{key:localKey(x.id),on:false,rev:""}}))];
}
let legacy=read("tripTicks",{});
let wanted=startId||store.getItem(prefix+"tripSelected")||"";
let current,cart,rows=[],sending=false,offline=false,needsReload=false,previous=null,toastTimer;
let rowViews=[],groupViews=[],refreshTimer,serial=0;
const active = m => pending[m.key]?.on??m.on;
const joined = () => !!current?.includeCart&&active(current.includeCart);
const sum = (parts,field="cents") => parts.reduce((s,p)=>s+p[field],0);
const listItems = list => [...list.items,...manualItems(list)];
const allMarks = lists => lists.flatMap(x=>[x.includeCart,...listItems(x).map(item=>item.mark)].filter(Boolean));
const hasPrice = part => part.cents!=null;
const subtotal = parts => {
  const known=parts.filter(hasPrice);
  if(!known.length&&parts.length)return "Без ціни";
  return (known.length<parts.length?"від ":"")+money(sum(known));
};
const partsTaken = row => row.parts.filter(x=>active(x.mark));
const partsLeft = row => row.parts.filter(x=>!active(x.mark));
const picked = row => row.parts.every(x=>active(x.mark));
function dismiss(){
  clearTimeout(toastTimer);
  previous=null;
  $("#toast").hidden=true;
}
function notify(message,undo=null){
  dismiss();
  previous=undo;
  $("#toast span").textContent=message;
  $("#undo").hidden=!undo;
  $("#toast").hidden=false;
  toastTimer=setTimeout(dismiss,undo?7500:3600);
}
$("#dismiss").onclick=dismiss;
$("#undo").onclick=()=>{
  const old=previous;
  dismiss();
  if(!old||!current)return;
  const marks=new Map(allMarks(cache.lists).map(m=>[m.key,m]));
  const edits=old.filter(x=>marks.has(x.key)&&active(marks.get(x.key))!==x.on);
  if(edits.length)changeMarks(edits.map(x=>({mark:marks.get(x.key),on:x.on})),false);
};
function status(text,level=""){
  $("#status").textContent=text;
  $("#status").dataset.level=level;
}
function localChange(mark,on){
  pending[mark.key]={branch:current.branch,key:mark.key,rev:mark.rev,on};
}
function changeMarks(changes,allowUndo=true){
  if(!changes.length)return;
  const undo=changes.map(({mark})=>({key:mark.key,on:active(mark)}));
  for(const {mark,on} of changes)localChange(mark,on);
  persist("tripQueue.v1",pending);
  if(allowUndo)notify(changes.length===1?(changes[0].on?"Товар взято":"Позначку знято"):"Позначки змінено",undo);
  if($("#hide").checked)renderItems();else updateRows();
  updateTotals();
  queueSave();
}
function queueSave(){
  clearTimeout(refreshTimer);
  status(offline?"Офлайн · є зміни":"Зберігаємо…",offline?"offline":"busy");
  refreshTimer=setTimeout(()=>sync(),100);
}
function mergeRows(){
  const result=new Map();
  for(const source of joined()?[current,cart]:[current]){
    for(const entry of manualItems(source)){
      result.set("entry-"+entry.id,{manual:entry,listId:source.id,title:entry.title,
        cat:"Мої товари",parts:[entry],menu:[],cart:[]});
    }
    for(const part of source.items){
      const token=JSON.stringify([part.id,part.weighted]);
      if(!result.has(token)){
        result.set(token,{key:token,id:part.id,title:part.title,cat:part.cat||"Інші товари",img:part.img,
                          unit:part.unit,capacity:part.capacity,parts:[],menu:[],cart:[]});
      }
      const row=result.get(token);
      row.parts.push(part);
      (source===cart?row.cart:row.menu).push(part);
    }
  }
  return [...result.values()];
}
function description(row){
  if(row.manual)return joined()?(row.listId===cart.id?"Кошик":"Список меню"):"";
  if(row.menu.length&&row.cart.length){
    return "Меню "+quantity(sum(row.menu,"qty"),row.unit)+" + кошик "+quantity(sum(row.cart,"qty"),row.unit);
  }
  return joined()?(row.cart.length?"Кошик":"Меню"):"";
}
function updateTotals(){
  const parts=rows.flatMap(x=>x.parts);
  const total=sum(parts.filter(hasPrice)),unknown=parts.filter(x=>!hasPrice(x)).length;
  const count=rows.filter(picked).length;
  $("#count").textContent="Взято "+count+" із "+rows.length;
  $("#spent").textContent=subtotal(parts.filter(x=>active(x.mark)));
  $("#remaining").textContent="Залишилось "+subtotal(parts.filter(x=>!active(x.mark)));
  $("#total").textContent="Усього "+subtotal(parts);
  $("#unpriced").hidden=!unknown;
  $("#unpriced").textContent="Без ціни · "+unknown+" поз. Не враховано в сумі.";
  $("#bar").max=rows.length||1;
  $("#bar").value=count;
  $("#totals").classList.toggle("complete",!!count&&count===rows.length);
  const budget=$("#budget");
  budget.hidden=current.budget==null;
  if(!budget.hidden){
    const delta=current.budget-total;
    budget.classList.toggle("over",delta<0);
    budget.textContent=(delta<0?"Понад бюджет на ":"До ліміту ")+money(Math.abs(delta))+" · бюджет "+money(current.budget);
  }
  $("#reset").disabled=!parts.some(x=>active(x.mark));
  $("#copy").disabled=!rows.length;
  if($("#copyDialog").open)makeCopy();
  const missing=current===cart||joined()?cart.missing:0;
  $("#missing").hidden=!missing;
  $("#missing").textContent="Не знайдено в каталозі "+missing+" поз. з кошика. Їх не враховано в сумі.";
}
function updateRows(){
  for(const {row,box,line,partInfo} of rowViews){
    const done=picked(row),some=!done&&partsTaken(row).length>0;
    box.checked=done;box.indeterminate=some;
    line.classList.toggle("done",done);
    partInfo.textContent=some?"Ще взяти "+quantity(sum(partsLeft(row),"qty"),row.unit):"";
    partInfo.hidden=!some;
  }
  for(const {node,items} of groupViews){
    const count=items.filter(picked).length;
    node.textContent=count+" / "+items.length;
    node.classList.toggle("done",count===items.length);
  }
}
function renderItems(){
  main.replaceChildren();
  rowViews=[];groupViews=[];
  const words=normalize($("#findItem").value).split(/\s+/).filter(Boolean);
  const dept=$("#department").value;
  $("#clearSearch").hidden=!words.length&&!dept;
  const groups=new Map();
  for(const row of rows){
    if(dept&&dept!==row.cat)continue;
    const text=normalize([row.title,row.cat,row.manual?.quantity,description(row)].join(" "));
    if(!words.every(x=>text.includes(x)))continue;
    if(!groups.has(row.cat))groups.set(row.cat,[]);
    groups.get(row.cat).push(row);
  }
  const hide=$("#hide").checked;
  for(const [name,items] of [...groups].sort(([a],[b])=>Number(b==="Мої товари")-Number(a==="Мої товари")||a.localeCompare(b,"uk"))){
    const visible=hide?items.filter(row=>!picked(row)):items;
    if(!visible.length)continue;
    const heading=element("h2","departmentTitle");
    const node=element("span","deptCount");
    heading.append(element("span",null,name),node);
    groupViews.push({node,items});
    const section=element("section","products");
    section.setAttribute("aria-label",name);
    for(const row of visible){
      const line=element("div","productLine");
      const box=element("input","tick");box.type="checkbox";
      box.id="tick"+rowViews.length;
      const photoButton=element("button","zoom");
      if(row.manual?.local){
        photoButton.classList.add("editEntry");
        photoButton.setAttribute("aria-label","Синхронізувати · "+row.title);
        photoButton.append(icon("reloadIcon"));
        photoButton.onclick=()=>sync(true);
      }else if(row.manual){
        photoButton.classList.add("editEntry");
        photoButton.setAttribute("aria-label","Редагувати · "+row.title);
        photoButton.append(icon("editIcon"));
        photoButton.onclick=()=>openEntry(row);
      }else{
        photoButton.setAttribute("aria-label","Деталі · "+row.title);
        photoButton.append(photo(row.img));
        photoButton.onclick=()=>openDetails(row);
      }
      const label=element("label","lineText");
      label.htmlFor=box.id;
      const details=element("span","lineDetails");
      const qty=row.manual?null:sum(row.parts,"qty");
      const partInfo=element("small","partial");
      details.append(element("span","itemName",row.title),element("small","qtyLine",row.manual?.quantity??quantity(qty,row.unit)),partInfo);
      if(description(row))details.append(element("small","partOrigin",description(row)));
      if(row.manual?.local)details.append(element("small","partOrigin","На пристрої · очікує синхронізації"));
      if(row.capacity!=null&&qty>row.capacity){
        details.append(element("small","stockWarning",row.capacity===0?"Немає в наявності":"У магазині лише "+quantity(row.capacity,row.unit)));
      }
      label.append(details,element("b","itemPrice",subtotal(row.parts)));
      line.append(box,photoButton,label);
      section.append(line);
      rowViews.push({row,box,line,partInfo});
      box.onchange=()=>changeMarks(row.parts.filter(part=>active(part.mark)!==box.checked)
                                  .map(part=>({mark:part.mark,on:box.checked})));
    }
    main.append(heading,section);
  }
  if(!rowViews.length){
    const empty=element("div","emptyList");
    const complete=rows.length&&rows.every(picked);
    const text=!rows.length?(current===cart?"Кошик порожній":"Немає товарів для покупки"):
       complete?"Усе взято":"Нічого не знайдено";
    empty.append(icon(complete?"checkIcon":rows.length?"searchIcon":"cartIcon"),element("h2",null,text));
    if(!rows.length)empty.append(element("p",null,!current.branch?"Спочатку виберіть магазин у каталозі.":current===cart||joined()?"Додайте товари з каталогу або впишіть свої вручну.":"Для меню все є вдома. За потреби додайте свої товари."));
    else {
      const reset=element("button",null,"Показати весь список");
      reset.onclick=()=>{$("#hide").checked=false;store.setItem(prefix+"hideTaken","0");resetFilters()};
      empty.append(reset);
    }
    main.append(empty);
  }
  updateRows();
}
function resetFilters(){
  $("#findItem").value="";$("#department").value="";
  renderItems();
}
$("#findItem").oninput=$("#department").onchange=renderItems;
$("#clearSearch").onclick=resetFilters;
$("#hide").checked=store.getItem(prefix+"hideTaken")==="1";
$("#hide").onchange=()=>{store.setItem(prefix+"hideTaken",$("#hide").checked?"1":"0");renderItems()};
$("#reset").onclick=()=>{
  if(!current||!confirm("Зняти позначки для всього списку"+(joined()?", включно з кошиком":"")+"?"))return;
  changeMarks(rows.flatMap(row=>partsTaken(row).map(part=>({mark:part.mark,on:false}))));
};
function render(){
  showUnsent();
  const menu=current!==cart;
  $("#layout").hidden=false;
  $("#loading").hidden=true;
  $(".storeLine").hidden=false;
  $("#store").textContent=current.label||"Виберіть магазин у каталозі";
  $("#menuInfo").hidden=!menu;
  $("#editBudget").hidden=menu||!current.branch;
  $("#editBudget span").textContent=cart.budget==null?"Задати бюджет кошика":"Змінити бюджет кошика";
  if(menu){
    $("#listHint").textContent=(current.kind==="draft"?"Чернетка на 24 год":"Підтверджено")+
      (current.dish?" · Порцій "+current.people:" · Днів "+current.days);
    $("#seeRecipes").href="/#"+current.kind+"-"+current.id;
    $("#includeCart").checked=joined();
    const extras=listItems(cart);
    $("#cartCaption").textContent="Додати кошик"+(extras.length?" · "+subtotal(extras):"");
    $("#extraHint").hidden=!joined();
    $("#extraHint").textContent=extras.length?"Кількість однакових товарів із каталогу додається.":"Кошик порожній. Додайте товари з каталогу.";
  }
  if(fromPlan)$("#backCatalog").href=current.kind==="draft"?draftBack(current.id):current.kind==="confirmed"?"/#confirmed-"+current.id:"/#plan";
  $("#addProduct").hidden=!current.branch;
  $("#addProduct span").textContent=menu&&!joined()?"Додати своє":"Додати товар";
  rows=mergeRows();
  const selected=$("#department").value;
  const categories=[...new Set(rows.map(x=>x.cat))].sort((a,b)=>a.localeCompare(b,"uk"));
  const select=$("#department");
  select.replaceChildren(new Option("Усі відділи",""));
  for(const name of categories)select.add(new Option(name,name));
  if(categories.includes(selected))select.value=selected;
  select.disabled=categories.length<2&&!select.value;
  renderItems();updateTotals();
}
function selectList(){
  dismiss();wanted=picker.value;
  store.setItem(prefix+"tripSelected",wanted);
  history.replaceState(null,"","#"+encodeURIComponent(wanted));
  current=cache.lists.find(x=>x.id===wanted);
  $("#findItem").value="";$("#department").value="";
  render();
}
picker.onchange=selectList;
$("#includeCart").onchange=()=>{
  dismiss();
  localChange(current.includeCart,$("#includeCart").checked);
  persist("tripQueue.v1",pending);
  $("#department").value="";
  render();queueSave();
};
function show(lists){
  const last=current;
  cart=lists.find(x=>!x.kind);
  const preferred=lists.find(x=>wanted==="cart"?x===cart:x.id===wanted);
  current=preferred||lists.find(x=>x.id===last?.id)||lists.find(x=>listItems(x).length)||cart;
  if(last&&last.id!==current.id){
    dismiss();
    $("#findItem").value="";$("#department").value="";
    if(addWindow.open)addWindow.close();
    if($("#copyDialog").open)$("#copyDialog").close();
  }
  picker.replaceChildren();
  for(const list of lists){
    const stamp=list.ts?" · "+date(list.ts):"";
    picker.add(new Option(list.name+(list.dish?" · "+list.dish:"")+stamp+" · "+listItems(list).length+" поз.",list.id));
  }
  picker.value=current.id;
  render();
}


function valid(lists){
  return Array.isArray(lists)&&lists.some(l=>!l.kind)&&lists.every(l=>
    typeof l.branch==="string"&&Array.isArray(l.items)&&(!l.manual||Array.isArray(l.manual))&&
      listItems(l).every(x=>typeof x.mark?.key==="string"));
}
function importTicks(lists){
  // Only import checkmarks the server has never seen on this exact list and quantity.
  if(!Object.keys(legacy).length)return;
  for(const list of lists){
    for(const x of list.items){
      const key=JSON.stringify([list.id,x.id,x.qty]);
      if(legacy[key]&&!x.mark.rev&&!pending[x.mark.key]){
        pending[x.mark.key]={branch:list.branch,key:x.mark.key,rev:"",on:true};
      }
      delete legacy[key];
    }
  }
  persist("tripQueue.v1",pending);
  persist("tripTicks",legacy);
}
function applyLists(lists,redraw=false){
  const prior=cache?.lists;
  const oldJoin=joined();
  // Preserve focus and scroll position after ticking products or receiving remote checkmarks.
  const structure=data=>JSON.stringify(data,(k,v)=>k==="on"||k==="rev"?undefined:v);
  if(current&&valid(prior)&&structure(prior)===structure(lists)){
    const updates=allMarks(lists);
    allMarks(prior).forEach((x,i)=>Object.assign(x,updates[i]));
    lists=prior;
  }
  cache={lists,time:Date.now()};
  if(!window.guestProfile)persist("tripData",cache);
  if(!current||prior!==lists||redraw)show(lists);
  else if(oldJoin!==joined())render();
  else{
    if($("#hide").checked)renderItems();else updateRows();
    updateTotals();
  }
}
async function send(url,body,options={}){
  const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),9000);
  try{
    const response=await fetch(url,{signal:controller.signal,cache:"no-store",...options,
      ...(body?{method:"POST",body:JSON.stringify(body),headers:{"Content-Type":"application/json"}}:{})});
    if(!response.ok){
      const data=await response.json().catch(()=>null);
      const error=Error(data?.error||"Не вдалося завантажити дані.");
      error.status=response.status;throw error;
    }
    return await response.json();
  }finally{clearTimeout(timeout)}
}
const outbox=()=>Object.values(pending).filter(x=>x.branch===current?.branch&&!x.key.startsWith("local:"));
const needsSync=()=>outbox().length||waiting(current?.branch).length;
function showUnsent(){
  const panel=$("#unsentEntries");
  panel.replaceChildren();
  for(const x of Object.values(localAdds)){
    if(x.branch!==current.branch||!x.error)continue;
    const box=element("div","unsent");
    const actions=element("div","unsentActions");
    if(x.listId!==cart.id&&!cache.lists.some(list=>list.id===x.listId)){
      const move=element("button",null,"До кошика");
      move.onclick=()=>{
        const recovered={...x,listId:cart.id};
        delete recovered.error;
        if(!persist("tripAdds.v1",{...localAdds,[x.id]:recovered}))return;
        localAdds[x.id]=recovered;
        picker.value=cart.id;selectList();queueSave();
      };
      actions.append(move);
    }
    const drop=element("button","discard","Видалити з пристрою");
    drop.onclick=()=>{
      if(!confirm("Видалити незбережений запис «"+x.title+"»?"))return;
      delete localAdds[x.id];delete pending[localKey(x.id)];
      persist("tripAdds.v1",localAdds);persist("tripQueue.v1",pending);showUnsent();
    };
    actions.append(drop);
    box.append(element("strong",null,x.title+" · "+x.quantity+(x.cents==null?"":" · "+money(x.cents))),
               element("span",null,"Не додано до списку. "+x.error),actions);
    panel.append(box);
  }
  panel.hidden=!panel.childElementCount;
}
function acknowledgeAdds(sent,data){
  if(!sent.length)return;
  const saved=new Map(data.lists.flatMap(list=>list.manual||[]).map(x=>[x.id,x.mark]));
  for(const entry of sent){
    const key=localKey(entry.id),mark=saved.get(entry.id);
    if(data.failedAdds?.[entry.id]||!mark){
      localAdds[entry.id].error=data.failedAdds?.[entry.id]||"Перевірте список.";
      continue;
    }else{
      // The user can change a checkmark while the addition is being sent.
      const change=pending[key];
      if(change&&change.on!==entry.on)localChange(mark,change.on);
      delete localAdds[entry.id];
    }
    delete pending[key];
  }
  persist("tripAdds.v1",localAdds);
}
async function sync(manual=false){
  if(sending){needsReload=true;return}
  sending=true;
  clearTimeout(refreshTimer);
  $("#reload").disabled=true;
  if(manual)status("Оновлюємо…","busy");
  try{
    const sent=outbox().slice(0,256);
    const adds=waiting(current?.branch).slice(0,12).map(x=>({...x,on:pending[localKey(x.id)]?.on??false}));
    const body=sent.length||adds.length?{branch:current.branch,changes:sent,adds}:null;
    const data=await send("/api/trip",body,{keepalive:!!body});
    const lists=body?data.lists:data;
    if(!valid(lists))throw Error("Оновіть сторінку, щоб отримати нову версію списку.");
    acknowledgeAdds(adds,data);
    const results=new Map(allMarks(lists).map(m=>[m.key,m]));
    const rejected=new Set(data.rejected||[]);
    for(const x of sent){
      if(pending[x.key]===x||rejected.has(x.key)||!results.has(x.key))delete pending[x.key];
      else if(pending[x.key])pending[x.key].rev=results.get(x.key).rev;
    }
    persist("tripQueue.v1",pending);
    importTicks(lists);
    applyLists(lists,adds.length>0||rejected.size>0);
    if(rejected.size)warn("Цей товар уже змінився. Показуємо актуальну кількість та позначки.");
    else if(manual){warn("");notify("Список оновлено")}
    offline=false;
    if(needsSync())needsReload=true;
    status(needsReload?"Зберігаємо…":"Оновлено "+clock(cache.time),needsReload?"busy":"");
  }catch(err){
    if(err.status===409&&current){
      // Reload the new store. Edits from the old one stay queued under its own branch.
      const selected=current.branch;
      try{
        const fresh=await send("/api/trip");
        if(valid(fresh)&&fresh[0].branch!==selected){applyLists(fresh);status("Оновлено "+clock(cache.time));offline=false}
        else throw Error();
      }catch{status("Оновіть сторінку","offline");offline=true}
      warn(err.message);
    }else{
      offline=true;
      status(needsSync()?"Офлайн · є зміни":cache?.time?"Офлайн · "+clock(cache.time):"Немає зв’язку","offline");
      if(!current)$("#loading").textContent="Список недоступний. Перевірте з’єднання та натисніть кнопку оновлення.";
      if(manual||err.status)warn(err.status?err.message:"Не вдалося з’єднатися з ПК. Спробуємо ще раз автоматично.");
    }
  }finally{
    sending=false;
    $("#reload").disabled=false;
    if(needsReload){needsReload=false;refreshTimer=setTimeout(()=>sync(),130)}
  }
}
$("#reload").onclick=()=>sync(true);
let signature="",checking=false;
async function checkUpdates(){
  if(document.hidden||checking||sending)return;
  if(offline||needsSync())return sync();
  if(!window.localPC&&!window.pcAdmin)return;
  checking=true;
  try{
    const s=await send("/api/profile-sync");
    const next=JSON.stringify([s.branch,s.trip,s.marks,s.menu,s.draft,Math.floor(Date.now()/60000)]);
    if(next!==signature)await sync();
    signature=next;
  }catch{offline=true;status("Немає зв’язку","offline")}
  finally{checking=false}
}
function makeCopy(){
  const remaining=$("#remainingOnly").checked;
  const prices=$("#includePrices").checked;
  const sections=new Map();
  const included=[];
  for(const row of rows){
    const parts=remaining?partsLeft(row):row.parts;
    if(!parts.length)continue;
    if(!sections.has(row.cat))sections.set(row.cat,[]);
    const qty=row.manual?.quantity??quantity(sum(parts,"qty"),row.unit);
    sections.get(row.cat).push("• "+row.title+" — "+qty+(prices?" · "+subtotal(parts):""));
    included.push(...parts);
  }
  const lines=[remaining?"Ще потрібно купити":"Список покупок"];
  if($("#includeStore").checked&&current.label)lines.push(current.label);
  for(const [name,items] of [...sections].sort(([a],[b])=>a.localeCompare(b,"uk")))lines.push("",name,...items);
  if(prices&&included.some(hasPrice))lines.push("","Разом "+subtotal(included));
  $("#copyText").value=sections.size?lines.join("\n"):"Усе взято";
  $("#copyHint").textContent=sections.size?"":"Зніміть позначку вище, щоб скопіювати весь список.";
  $("#copyNow").disabled=$("#shareNow").disabled=!sections.size;
}
$("#copy").onclick=()=>{
  $("#remainingOnly").checked=!rows.every(picked);
  $("#includeStore").checked=false;
  $("#includeStore").parentElement.hidden=!current.label;
  $("#shareNow").hidden=typeof navigator.share!=="function";
  makeCopy();
  $("#copyDialog").showModal();
};
$("#remainingOnly").onchange=$("#includePrices").onchange=$("#includeStore").onchange=makeCopy;
$("#shareNow").onclick=async()=>{
  try{
    await navigator.share({text:$("#copyText").value});
    $("#copyDialog").close();
  }catch(err){
    if(err.name!=="AbortError")$("#copyHint").textContent="Не вдалося відкрити меню. Скопіюйте список вручну.";
  }
};
$("#copyNow").onclick=async()=>{
  const text=$("#copyText");
  try{await navigator.clipboard.writeText(text.value)}
  catch{
    text.focus();text.select();
    try{if(!document.execCommand("copy"))throw Error()}
    catch{$("#copyHint").textContent="Текст виділено. Скопіюйте його через меню браузера.";return}
  }
  $("#copyDialog").close();
  notify("Список скопійовано");
};
for(const dialog of [$("#copyDialog"),addWindow]){
  dialog.querySelector(".closeDialog").onclick=()=>dialog.close();
  const outside=e=>{
    const r=dialog.getBoundingClientRect();
    return e.target===dialog&&(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom);
  };
  let started=false;
  dialog.addEventListener("pointerdown",e=>{started=outside(e)});
  dialog.addEventListener("click",e=>{if(started&&outside(e))dialog.close();started=false});
}

const hits=$("#productHits"), query=$("#productQuery"), detail=$("#productDetail");
const form=$("#entryForm"),tabs=$("#entryTabs"),amount=$("#entryAmount");
let entryDraft=null;
function tabMode(view,canSwitch=false){
  tabs.hidden=!canSwitch;
  $("#catalogTab").setAttribute("aria-pressed",String(view==="catalog"));
  $("#manualTab").setAttribute("aria-pressed",String(view==="manual"));
  form.hidden=view!=="manual";
  detail.hidden=view!=="detail";
  $("#catalogSearch").hidden=view!=="catalog";
  $("#productBody").scrollTop=0;
}
const entryId=()=>Array.from(crypto.getRandomValues(new Uint8Array(16)),x=>x.toString(16).padStart(2,"0")).join("");
function parseCents(text){
  const value=text.replace(/[ \u00a0\u202f]/g,"").replace(",",".");
  if(!value)return null;
  if(!/^\d{1,7}(?:\.\d{1,2})?$/.test(value))return NaN;
  const [whole,fraction=""]=value.split(".");
  return Number(whole)*100+Number(fraction.padEnd(2,"0"));
}
function openEntry(row=null,budget=false){
  clearTimeout(queryTimer);
  const token=++serial,entry=row?.manual,branch=current.branch;
  const listId=row?.listId||current.id;
  const before=budget?cart.budget??null:entry?.cents??null;
  const id=entry?.id||entryId();
  const name=$("#entryName"),qty=$("#entryQuantity"),del=$("#entryDelete"),error=$("#entryError");
  const canSwitch=!budget&&!entry&&!offline&&navigator.onLine&&(current===cart||joined());
  tabMode("manual",canSwitch);
  $("#productTitle").textContent=budget?"Бюджет кошика":entry?"Редагувати товар":"Додати товар";
  $("#entryFields").hidden=budget;
  name.disabled=qty.disabled=budget;
  const draft=canSwitch?entryDraft:null;
  name.value=entry?.title??draft?.title??(canSwitch?query.value.trim().slice(0,120):"");
  qty.value=entry?.quantity??draft?.quantity??"";
  amount.value=draft?.amount??(before==null?"":(before/100).toFixed(2).replace(".",","));
  amount.placeholder=budget?"Наприклад, 800":"Без ціни";
  amount.required=budget;
  $("#amountLabel").textContent=budget?"Ліміт, ₴":"Сума за все, ₴";
  $("#entryHelp").textContent=budget?"Ліміт діє для кошика цього магазину. У меню залишається його власний бюджет.":
    (listId===cart.id?"Додаємо до кошика цього магазину.":"Додаємо до списку меню. Рецепти не зміняться.")+
    " Суму можна вказати пізніше.";
  if(entry&&active(entry.mark))$("#entryHelp").textContent="Зміна назви або кількості зніме позначку «взято». Суму можна змінити окремо.";
  if((offline||!navigator.onLine)&&!budget&&!entry&&!window.guestProfile){
    $("#entryHelp").textContent="Збережемо на пристрої та додамо до цього списку, коли відновиться зв’язок.";
  }
  error.hidden=true;
  $("#entrySave").textContent=entry||budget?"Зберегти":"Додати до списку";
  del.hidden=budget?before==null:!entry;
  del.textContent=budget?"Прибрати ліміт":"Видалити зі списку";
  function problem(text){
    error.textContent=text;
    error.hidden=false;
  }
  async function submit(remove){
    if(form.inert||token!==serial)return;
    const cents=remove?null:parseCents(amount.value);
    if(!remove){
      if(!budget&&!name.value.trim()){problem("Вкажіть назву товару.");name.focus();return}
      if((budget&&!cents)||Number.isNaN(cents)||cents>100000000){
        problem("Вкажіть суму до 1 000 000 ₴, наприклад 49,90.");amount.focus();return;
      }
    }
    const payload=budget?{action:"budget",branch,cents,before}:{
      action:remove?"delete":entry?"edit":"add",branch,listId,id,revision:entry?.revision,
      title:name.value.trim(),quantity:qty.value.trim()||"1 шт.",cents
    };
    const canQueue=!window.guestProfile&&payload.action==="add";
    function queueEntry(){
      if(!persist("tripAdds.v1",{...localAdds,[id]:payload})){
        problem("Бракує місця на пристрої. Під’єднайтеся до мережі й повторіть спробу.");
        return;
      }
      localAdds[id]=payload;
      addWindow.close();
      $("#findItem").value="";$("#department").value="";
      offline=true;
      show(cache.lists);queueSave();
      notify("На пристрої · додамо після підключення");
    }
    if(canQueue&&(offline||!navigator.onLine)){queueEntry();return}
    form.inert=tabs.inert=true;
    error.hidden=true;
    try{
      await send("/api/trip/entry",payload);
      if(token===serial){
        addWindow.close();
        if(!entry&&!budget){$("#findItem").value="";$("#department").value=""}
        notify(budget?(remove?"Ліміт прибрано":"Бюджет збережено"):remove?"Товар видалено":entry?"Зміни збережено":"Додано до списку");
      }
      await sync();
    }catch(err){
      if(token===serial&&canQueue&&!err.status){queueEntry();return}
      if(token===serial)problem(err.status?err.message:"Немає зв’язку з ПК. Дані залишилися у формі. Повторіть спробу.");
      if(err.status===409)await sync();
    }finally{form.inert=tabs.inert=false}
  }
  form.onsubmit=e=>{e.preventDefault();submit(false)};
  del.onclick=()=>{if(budget||confirm("Видалити «"+entry.title+"» зі списку?"))submit(true)};
  if(!addWindow.open)addWindow.showModal();
  (budget?amount:name).focus({preventScroll:true});
}
$("#editBudget").onclick=()=>openEntry(null,true);
$("#manualTab").onclick=()=>{if(form.hidden)openEntry()};
$("#catalogTab").onclick=()=>{
  if(form.hidden)return;
  entryDraft={title:$("#entryName").value,quantity:$("#entryQuantity").value,amount:amount.value};
  showCatalog();
};
const productRate=p=>p.rate??(p.weighted?p.unit_price||p.price*10:p.price);
const costAt=(p,qty)=>Math.floor(qty*productRate(p)*(p.weighted?.1:100)+.50000001);
let queryTimer,searchTop=0;
function searchProducts(append=false){
  clearTimeout(queryTimer);
  const n=++serial,branch=cart.branch,offset=append?hits.childElementCount:0;
  if(!append)hits.replaceChildren();
  $("#moreHits").hidden=true;
  $("#productCount").textContent="Шукаємо…";
  queryTimer=setTimeout(async()=>{
    const params=new URLSearchParams({stock:"1",limit:"24",offset,q:query.value.trim(),sort:"everyday"});
    if($("#favoritesOnly").checked)params.set("fav","1");
    try{
      const data=await send("/api/products?"+params);
      if(n!==serial||!addWindow.open)return;
      if(branch!==cart.branch||data.items.some(x=>x.branch!==branch))throw Error();
      for(const p of data.items){
        const button=element("button","hit");
        const text=element("span","hitLabel");
        const inCart=cart.items.find(x=>x.id===p.id);
        const unit=p.weighted?"г":"шт.";
        const note=inCart?"У кошику "+quantity(inCart.qty,unit):
           !p.weighted&&p.pack?quantity(p.pack,p.unit==="л"?"мл":"г"):p.cat;
        text.append(element("b",null,p.title),element("small",null,note));
        const price=element("b","hitPrice",money(costAt(p,p.weighted?1000:1)));
        if(p.weighted)price.append(element("small",null,"за 1 кг"));
        button.append(photo(p.img),text,price);
        button.onclick=()=>openDetails(rows.find(x=>x.id===p.id),p);
        hits.append(button);
      }
      $("#productCount").textContent="Знайдено "+data.total;
      $("#moreHits").hidden=hits.childElementCount>=data.total||!data.items.length;
      if(!data.total)hits.append(element("p","noHits",$("#favoritesOnly").checked?
        "Серед обраних нічого не знайдено. Спробуйте пошук в усьому каталозі.":"Нічого не знайдено. Спробуйте іншу назву."));
    }catch{
      if(n===serial)$("#productCount").textContent="Пошук недоступний. Перевірте зв’язок.";
    }
  },append?0:220);
}
function showCatalog(back=false){
  $("#productTitle").textContent="Додати товар";
  tabMode("catalog",true);
  if(!back){
    if(!addWindow.open){
      query.value="";$("#favoritesOnly").checked=false;
      addWindow.showModal();
    }
    query.focus({preventScroll:true});
    searchProducts();
  }
  $("#productBody").scrollTop=back?searchTop:0;
}
$("#addProduct").onclick=()=>!offline&&navigator.onLine&&(current===cart||joined())?showCatalog():openEntry();
query.oninput=$("#favoritesOnly").onchange=()=>searchProducts();
$("#moreHits").onclick=()=>searchProducts(true);
addWindow.addEventListener("close",()=>{
  serial++;clearTimeout(queryTimer);detail.replaceChildren();hits.replaceChildren();form.reset();entryDraft=null;
  query.value="";
});
function openDetails(row,hit=null){
  const extra=row?.cart[0]||cart.items.find(x=>x.id===hit?.id);
  const p=hit||extra||row.menu[0];
  const branch=cart.branch;
  const fromSearch=!!hit, writable=!!hit||!!extra;
  const token=++serial;
  if(fromSearch)searchTop=$("#productBody").scrollTop;
  tabMode("detail");
  detail.replaceChildren();
  $("#productTitle").textContent=writable?"Товар у кошику":"Про товар";
  if(fromSearch){
    const back=element("button","backSearch","‹ До пошуку");
    back.onclick=()=>showCatalog(true);
    detail.append(back);
  }
  detail.append(photo(p.img),element("h3",null,p.title));
  if(row?.menu.length){
    const part=element("div","menuPart");
    part.append(element("b",null,"Для меню · "+quantity(sum(row.menu,"qty"),row.unit)),
                element("small",null,"Кількість для рецептів змінюється в меню."));
    detail.append(part);
  }
  if(!hit&&row.parts.length>1){
    const sources=element("div","sourceMarks");
    for(const line of row.parts){
      const b=element("input","tick");b.type="checkbox";b.checked=active(line.mark);
      const label=element("label");
      const source=line===extra?"Кошик":"Меню";
      label.append(b,element("span",null,source+" · "+quantity(line.qty,line.unit)),element("b",null,money(line.cents)));
      b.onchange=()=>{
        const latest=allMarks(cache.lists).find(x=>x.key===line.mark.key);
        if(latest)changeMarks([{mark:latest,on:b.checked}]);
        else warn("Товар змінився. Відкрийте його ще раз.");
        addWindow.close();
      };
      sources.append(label);
    }
    detail.append(sources);
  }
  if(writable){
    const rate=productRate(p);
    const weighted=!!p.weighted,step=weighted?100:1;
    const available=hit?(hit.stock==null?null:Math.floor(hit.stock*(weighted?1000:1))):extra.capacity;
    const limit=Math.min(weighted?100000:1000,available??Infinity);
    const label=element("label","amountCaption",weighted?"У кошику, г":"У кошику, шт.");
    label.htmlFor="editQty";
    label.append(element("small",null,money(Math.round(rate*100))+(weighted?" / кг":" / шт.")));
    const control=element("div","quantityEditor");
    const minus=element("button",null,"−"),plus=element("button",null,"+");
    minus.setAttribute("aria-label","Зменшити");plus.setAttribute("aria-label","Збільшити");
    const input=element("input");
    input.type="number";input.min="1";input.step="1";input.max=limit;input.required=true;
    input.id="editQty";input.inputMode="numeric";
    input.value=extra?.qty??Math.min(weighted?500:1,limit);
    control.append(minus,input,plus);
    const save=element("button","main saveExtra"),msg=element("small","editNotice");
    msg.setAttribute("role","status");
    detail.append(label,control,msg,save);
    const pendingChanges=()=>{
      const qty=input.valueAsNumber;
      save.disabled=!input.validity.valid||qty===extra?.qty;
      minus.disabled=!qty||qty<=1;plus.disabled=qty>=limit;
      save.textContent=(extra?"Зберегти":"Додати до кошика")+
        (input.validity.valid?" · "+money(costAt(p,qty)):"");
      const combined=(row?sum(row.menu,"qty"):0)+qty;
      msg.textContent=!input.validity.valid?"Вкажіть ціле число від 1 до "+limit+".":
        combined>limit&&available!=null?"Разом із меню потрібно більше, ніж є в магазині.":
        extra&&active(extra.mark)&&qty!==extra.qty?"Після зміни кількості позначку кошика буде знято.":"";
    };
    input.oninput=pendingChanges;
    input.onkeydown=e=>{if(e.key==="Enter"&&!save.disabled)save.click()};
    minus.onclick=()=>{input.value=Math.max(1,(input.valueAsNumber||step)-step);pendingChanges()};
    plus.onclick=()=>{input.value=Math.min(limit,Math.max(0,input.valueAsNumber||0)+step);pendingChanges()};
    async function submit(qty){
      detail.inert=true;msg.textContent="Зберігаємо…";
      try{
        await send("/api/trip/cart",{id:p.id,branch,rate,weighted,qty,before:extra?.mark.key||""});
        if(token===serial){
          addWindow.close();
          $("#findItem").value="";$("#department").value="";
          notify(!qty?"Товар прибрано з кошика":extra?"Кількість змінено":"Додано до кошика");
        }
        await sync();
      }catch(err){
        if(token===serial)msg.textContent=err.status?err.message:"Немає зв’язку з ПК. Перевірте кількість після оновлення.";
        if(err.status===409)await sync();
      }finally{detail.inert=false}
    }
    save.onclick=()=>submit(input.valueAsNumber);
    if(extra){
      const del=element("button","deleteExtra","Прибрати з кошика");
      del.onclick=()=>{if(confirm("Прибрати з кошика «"+p.title+"»?"))submit(0)};
      detail.append(del);
    }
    pendingChanges();
  }else{
    const recipes=element("a","recipeJump","Переглянути рецепти ↗");
    recipes.href=$("#seeRecipes").href;
    detail.append(recipes);
  }
  if(!addWindow.open)addWindow.showModal();
  $("#productBody").scrollTop=0;
}
if(valid(cache?.lists))show(cache.lists);
else cache=null;
if(!window.guestProfile&&"serviceWorker" in navigator)navigator.serviceWorker.register("/sw.js").catch(()=>{});
window.addEventListener("online",()=>sync());
window.addEventListener("pageshow",e=>{if(e.persisted)sync()});
function flush(){
  if(needsSync()&&!sending)sync();
}
window.addEventListener("pagehide",flush);
document.addEventListener("visibilitychange",()=>{
  if(document.hidden)flush();
  else sync();
});
setInterval(checkUpdates,5000);
sync();
})();
