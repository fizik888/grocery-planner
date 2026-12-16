// The recipe book, the guided cooking view and the replacement picker share the same profile.
const kitchen = (() => {
  const book = $("#cookbook"), detail = $("#recipeDetail"), picker = $("#swapDish");
  const cards = $("#bookCards"), content = $("#dishContent"), footer = $("#dishFooter");
  const filters = $("#bookFilters"), query = $("#recipeQuery"), portions = $("#bookPortions");
  const labels = {сніданок:"Сніданок", обід:"Обід", вечеря:"Вечеря"};
  const icon = id => `<svg class="ico" aria-hidden="true"><use href="#i-${id}"/></svg>`;
  const cost = cents => money(cents / 100);
  const number = n => Number(n.toFixed(3)).toLocaleString("uk-UA");
  const quantity = (n,u) => number(n) + " " + (u==="скибка" ? "скиб." : esc(u));
  const portionForms = new Intl.PluralRules("uk");
  const portionText = n => n+" "+({one:"порція",few:"порції",many:"порцій"}[portionForms.select(n)]||"порції");
  const normalize = t => t.toLocaleLowerCase("uk").replace(/['’ʼ]/g,"").replace(/\s+/g," ").trim();
  const today = () => new Date().toLocaleDateString("sv-SE",{timeZone:"Europe/Kyiv"});
  const prefsKey = (window.guestProfile||window.deviceProfile||"")+"menuFields.v1";
  const prefs = () => {try{return JSON.parse(localStorage.getItem(prefsKey)||"{}")||{}}catch{return {}}};
  let data, saved = new Set(), category="", exclusions=[], requestId=0, saving=false;
  let detailId="", original=null, startDate="", cookMode=false, starBusy=false, swapToken=0;
  let onDraft=()=>{}, packs={}, subs=true, ingredientSku="";
  const fromMenu = () => $("#planner").open && !$("#params").hidden;
  async function request(url, payload){
    const r = await (payload ? post(url,payload) : fetch(url,{cache:"no-store"}));
    const value = await r.json().catch(()=>({error:"Не вдалося отримати дані. Оновіть сторінку."}));
    if(!r.ok || value.error) throw Error(value.error||"Не вдалося зберегти зміни.");
    return value;
  }

  for (const modal of [book,detail,picker]){
    modal.querySelector(".kClose").onclick=()=>modal.close();
  }
  for(let i=1;i<=10;i++) portions.add(new Option(portionText(i), i));
  const isOn = el => el.getAttribute("aria-pressed")==="true";
  const allChips = [...document.querySelectorAll("#bookCategories button")];
  function selectCategory(value){
    category=value;
    for(const b of allChips)b.setAttribute("aria-pressed",b.dataset.category===value);
  }
  function clearFilters(){
    ingredientSku="";
    selectCategory("");
    query.value="";
    $("#savedOnly").setAttribute("aria-pressed",false);
    for(const el of filters.querySelectorAll("input"))el.checked=el.id==="respectGroups";
    $("#bookSort").value="stock";
    drawCards();
  }
  function mark(id){
    const on=saved.has(id);
    const label=on?"Вилучити зі збережених":"Зберегти рецепт";
    return `<button type="button" class="kStar" data-star="${esc(id)}" aria-label="${label}" title="${label}" aria-pressed="${on}">${icon("bookmark")}</button>`;
  }
  async function toggleSaved(el){
    if(starBusy)return;
    const id=el.dataset.star, focus=el===document.activeElement;
    el.disabled=true;
    starBusy=true;
    try{
      const updated=await request("/api/cookbook/star",{id,on:!saved.has(id)});
      saved=new Set(updated.saved);
      if(book.open)drawCards();
      if(detail.open && detailId===id && !cookMode){
        const star=detail.querySelector("[data-star]");
        if(star)star.outerHTML=mark(id);
      }
      if(focus){
        const container=detail.open?detail:book;
        const button=container.querySelector('[data-star="'+CSS.escape(id)+'"]');
        (button||$("#savedOnly")).focus({preventScroll:true});
      }
    }catch(e){alert(e.message)}
    finally{starBusy=false;el.disabled=false}
  }

  function foodIcon(r){
    const t=r.title.toLowerCase();
    if(/суп|юшка|капусняк|розсольник|мінестроне/.test(t))return "soup";
    if(/грінк|тост|бутерброд/.test(t))return "toast";
    if(/яйц|омлет|яєч|фритат/.test(t))return "egg";
    if(/салат|капуст/.test(t))return "leaves";
    if(/паст|макарон|спагеті|лазань|спірал/.test(t))return "pasta";
    if(/греч|каша|рис|плов|банош|полент|ризото|булгур|кускус|вівсян|пшон|манк|йогурт|сочевиц/.test(t))return "bowl";
    if(/гриб|печериц/.test(t))return "mushroom";
    if(/тунец|тунц|рибн/.test(t))return "fish";
    return "pan";
  }
  const drawings={
    soup:'<path d="M9 19h30v13a7 7 0 0 1-7 7H16a7 7 0 0 1-7-7z" fill="#df7951"/><path d="M9 23h30M4 23h5m30 0h5M17 14c-5-5 5-5 0-10m8 10c-5-5 5-5 0-10m8 10c-5-5 5-5 0-10"/><path stroke="#fff1d5" d="M15 28v5"/>',
    toast:'<path d="M14 11q11-12 26-2 6 6-1 11v16H15V20q-7-5-1-9" fill="#cb8551"/><path d="M8 16q12-12 26-2 7 6 0 11v16H9V25q-8-4-1-9" fill="#f5c986"/><path d="M16 26l10-4 3 8-10 4z" fill="#ffe994"/>',
    egg:'<path d="M8 17C9 4 28 2 33 13c9 1 14 11 8 19-6 10-14 4-21 8C8 45-2 28 8 17Z" fill="#fffdf4"/><circle cx="24" cy="24" r="9" fill="#f8ad39"/><path d="M20 23q0-3 4-3" stroke="white"/>',
    leaves:'<path d="M19 34Q3 32 5 9q23-2 21 21" fill="#9dbb79"/><path d="M19 39Q17 13 43 10q1 29-24 29" fill="#71a384"/><path d="M14 44l21-25M24 33l10-3m-7-1 1-7M13 18l8 10"/>',
    pasta:'<path d="M7 26q0-9 8-9c0-7 10-10 15-4 9-2 14 7 10 14" fill="#eeb456"/><path d="M12 26q2-8 10-7 10-7 14 8M17 26q3-4 10-3l4 3"/><path d="M3 27h42Q42 40 24 40T3 27" fill="#faf1de"/><path d="M21 13Q14 8 24 4q5 6-3 9" fill="#78a679"/>',
    bowl:'<path d="M37 24l5-14q2-7-4-5l-9 17" fill="#d39066"/><path d="M6 23q2-8 8-6 7-10 14-2 7-3 13 8" fill="#f4e3b9"/><path d="M4 24h40Q42 38 29 40H19Q6 38 4 24Z" fill="#84aeb6"/><path d="M17 42h14M13 29l3 4m5-4 3 4m6-4 3 3" stroke="#fff"/>',
    mushroom:'<path d="M20 23q-7 14-5 17 9 5 18 0 1-4-5-17" fill="#fff5df"/><path d="M4 23Q7 5 24 5t20 18q-1 6-19 4T4 23" fill="#ba8568"/><path d="M12 18q3-7 9-7" stroke="#fff4cd"/>',
    fish:'<path d="M4 24Q17 5 34 19l10-5v20l-10-5Q17 43 4 24Z" fill="#82b4be"/><path d="M17 15q8 9 0 18M12 23h.1M25 20l4 4-4 4"/>',
    pan:'<path d="M26 22l13-15q5-3 6 2L31 26" fill="#ba8969"/><ellipse cx="20" cy="28" rx="17" ry="14" fill="#839698"/><ellipse cx="20" cy="27" rx="13" ry="10" fill="#f4c37b"/><path d="M13 25h2m6-3 3 2m-6 7 3-2m5 1h1" stroke="#885941"/>'
  };
  function plate(r){
    const type=foodIcon(r);
    return `<span class="plate ${type}"><svg viewBox="0 0 48 48" fill="none" stroke="#493d35" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${drawings[type]}</svg></span>`;
  }
  function drawCards(){
    if(!data)return;
    const words=normalize(query.value).split(" ").filter(Boolean), onlySaved=isOn($("#savedOnly"));
    const skip=exclusions.length && $("#respectGroups").checked;
    const checked=["inStore","fromHome","quickOnly","batchOnly","newOnly","simpleOnly"].filter(k=>$("#"+k).checked);
    const shown=data.recipes.filter(r=>
      (!category||r.category===category)&&(!onlySaved||saved.has(r.id))&&
      (!$("#inStore").checked||!r.missing)&&(!$("#fromHome").checked||r.total===0)&&
      (!$("#quickOnly").checked||r.minutes<=20)&&(!$("#batchOnly").checked||r.batch)&&
      (!$("#newOnly").checked||r.new)&&(!$("#simpleOnly").checked||r.parts.length<=5)&&
      (!ingredientSku||r.parts.some(x=>x.sku===ingredientSku))&&
      (!skip||!r.groups.some(x=>exclusions.includes(x)))&&words.every(w=>r.search.includes(w))
    );
    const mode=$("#bookSort").value;
    const byTitle=(a,b)=>a.title.localeCompare(b.title,"uk");
    shown.sort((a,b)=>{
      if(mode==="title")return byTitle(a,b);
      if(mode==="fast")return a.minutes-b.minutes||byTitle(a,b);
      if(mode==="cheap")return (a.total??Infinity)-(b.total??Infinity)||byTitle(a,b);
      return a.missing-b.missing||a.shopping-b.shopping||a.minutes-b.minutes||byTitle(a,b);
    });
    $("#recipeFilters").classList.toggle("isFiltered",!!(checked.length||skip));
    $("#starCount").textContent=saved.size;
    $("#bookCount").textContent=shown.length+" із "+data.recipes.length;
    $("#bookReset").hidden=!(words.length||onlySaved||category||checked.length);
    cards.innerHTML=shown.map(r=>`<section class="bookCard">
      <button type="button" data-recipe="${esc(r.id)}" class="recipeOpen">
        <span class="rMeta">${plate(r)}<span>${labels[r.category]}<small>${icon("clock")} ${r.minutes} хв</small></span></span>
        <strong>${esc(r.title)}</strong>
        <span class="rParts">${esc(r.parts.slice(0,3).map(p=>p.name).join(" · "))}${r.parts.length>3?" +"+(r.parts.length-3):""}</span>
        <span class="rCost ${r.missing?"unavailable":""}">${r.missing?"Бракує продуктів · "+r.missing:r.total?"Докупити <b>"+cost(r.total)+"</b>":icon("home")+" Усе є вдома"}</span>
      </button>${mark(r.id)}</section>`).join("") ||
      `<div class="bookEmpty">${icon(onlySaved?"bookmark":"search")}<h3>${onlySaved&&!saved.size?"Немає збережених рецептів":"Немає збігів"}</h3>
      <p>${onlySaved&&!saved.size?"Натисніть закладку на картці страви, щоб зберегти її тут.":"Змініть пошук або фільтри."}</p>
      <button data-reset>Показати рецепти</button></div>`;
  }
  async function fetchBook(count){
    const n=++requestId;
    const params=new URLSearchParams({people:count,subs:subs?"1":"0"});
    if(Object.keys(packs).length)params.set("packs",JSON.stringify(packs));
    const value=await request("/api/cookbook?"+params);
    if(n!==requestId)return false;
    for(const r of value.recipes)r.search=normalize([r.title,...r.parts.map(x=>x.name)].join(" "));
    data=value;
    saved=new Set(data.saved);
    portions.value=String(count);
    $("#bookStore").textContent=data.label||"Оберіть магазин для розрахунку цін";
    if(book.open)drawCards();
    return true;
  }
  async function loadBook(count){
    cards.innerHTML='<p class="bookEmpty" role="status">Розраховуємо вартість…</p>';
    $("#bookCount").textContent="";
    const n=requestId+1;
    try{await fetchBook(count)}
    catch(err){
      if(requestId!==n)return;
      data=null;
      cards.innerHTML=`<div class="bookEmpty">${esc(err.message)}<p><button data-retry>Спробувати ще</button></p></div>`;
    }
  }
  function openBook(){
    const pref=prefs();
    subs=fromMenu()?$("#params").elements.subs.checked:pref.subs!==false;
    const sizes=fromMenu()?Object.fromEntries([...document.querySelectorAll("[data-pack]")].map(el=>[el.dataset.pack,el.value])):
      pref.market===$("#store").textContent?pref.packs||{}:{};
    packs=Object.fromEntries(Object.entries(sizes).map(([k,v])=>[k,+v]).filter(([,v])=>Number.isInteger(v)&&v>0&&v<=100000));
    const count=fromMenu()?Number($("#params").elements.people.value):Number(pref.people);
    exclusions=fromMenu()?[...document.querySelectorAll("[data-exclude]:checked")].map(x=>x.value):pref.exclude||[];
    $("#exclusionFilter").hidden=!exclusions.length;
    $("#exclusionFilter span").textContent="Без груп · "+exclusions.join(", ");
    $("#respectGroups").checked=true;
    if(!book.open)book.showModal();
    book.querySelector(".kScroll").scrollTop=0;
    data=null;
    loadBook(Number.isInteger(count)&&count>0&&count<=10?count:2);
  }
  $("#openBook").onclick=$("#browseRecipes").onclick=openBook;
  $("#savedOnly").onclick=e=>{
    const btn=e.currentTarget;btn.setAttribute("aria-pressed",!isOn(btn));drawCards();
  };
  $("#recipeFilters").onclick=e=>{
    filters.hidden=!filters.hidden;
    e.currentTarget.setAttribute("aria-expanded",!filters.hidden);
  };
  for(const b of allChips)b.onclick=()=>{selectCategory(b.dataset.category);drawCards()};
  query.oninput=()=>{ingredientSku="";drawCards()};
  filters.onchange=$("#bookSort").onchange=drawCards;
  function openIngredient(item){
    data=null;
    clearFilters();
    query.value=item.name;
    ingredientSku=item.sku;
    openBook();
  }
  portions.onchange=()=>loadBook(+portions.value);
  $("#bookReset").onclick=clearFilters;
  cards.onclick=e=>{
    const btn=e.target.closest("button");
    if(!btn)return;
    if(btn.hasAttribute("data-reset"))clearFilters();
    else if(btn.hasAttribute("data-retry"))loadBook(+portions.value||2);
    else if(btn.dataset.star)toggleSaved(btn);
    else if(btn.dataset.recipe)showRecipe(btn.dataset.recipe);
  };

  function partInfo(x){
    if(x.missing)return '<small class="unavailable">Недостатньо в магазині та вдома</small>';
    if(!x.qty)return '<small class="kGood">Є вдома</small>';
    const amount=x.weighted?quantity(x.qty,"г"):x.qty+" уп. × "+(x.estimate?"≈ ":"")+quantity(x.pack,x.unit);
    return `<small>${x.home?"Є "+quantity(x.home,x.unit)+" · ":""}Докупити ${amount} · ${cost(x.cents)}</small>`;
  }
  function resources(r,count){
    const equipment=r.equipment?.length?r.equipment.join(", "):r.equipment?"Без нагрівання":"";
    return (equipment?`<small class="rResource">${esc(equipment)}</small>`:"")+
      (r.resources||[]).map(x=>`<small class="rResource">${esc(x.name)} · ${x.ml_per_serving?quantity(x.ml_per_serving*count,"мл"):esc(x.quantity)}</small>`).join("");
  }
  function showRecipe(id,editing=null){
    detailId=id;
    original=editing;
    startDate=original?.startDate||today();
    cookMode=false;
    if(!detail.open)detail.showModal();
    content.scrollTop=0;
    renderDish();
  }
  function renderDish(){
    const r=data.recipes.find(x=>x.id===detailId);
    if(!r)return;
    const count=data.people;
    const available=!r.missing && data.ready;
    $("#dishTitle").textContent=r.title;
    $("#dishMeta").textContent=labels[r.category]+" · "+r.minutes+" хв"+(r.batch?" · На кілька днів":"");
    content.innerHTML=`<div class="portionLine">
      <div class="portionControl">
        <button aria-label="Зменшити кількість порцій" data-portions="-1" ${count<=1?"disabled":""}>−</button>
        <b>${portionText(count)}</b>
        <button aria-label="Збільшити кількість порцій" data-portions="1" ${count>=10?"disabled":""}>+</button>
      </div>
      <button id="startCooking">${icon("menu")}Готувати</button>${mark(r.id)}</div>
      <h3>Інгредієнти</h3>
      ${r.parts.map(x=>`<div class="partRow"><span>${esc(x.name)}${partInfo(x)}</span><b>${quantity(x.need,x.unit)}</b></div>`).join("")}
      ${resources(r,count)}
      ${r.shopping?`<details class="bookProducts"><summary>Товари для покупки · ${r.shopping}</summary>
        <small>${esc(data.label)}</small>
        ${r.parts.filter(x=>x.qty).map(x=>`<div class="partRow"><span>${esc(x.title)}</span><b>${cost(x.cents)}</b></div>`).join("")}
        <small>Розрахунок враховує запаси та цілі упаковки. Позначка ≈ означає орієнтовне фасування.</small></details>`:""}
      <h3>Приготування</h3>
      <ol class="dishSteps">${r.instructions.map(t=>`<li>${esc(t)}</li>`).join("")}</ol>
      <p id="dishNotice" role="status"></p>`;
    footer.innerHTML=available?`<div class="draftCost"><small>${r.total?"Докупити на":"Усе є вдома"}</small><b>${cost(r.total)}</b></div>
      <label>Дата меню<input type="date" id="dishDate" min="2000-01-01" max="2099-12-31" required value="${esc(startDate)}"></label>
      <button id="saveDish" class="kMain">${original?"Зберегти зміни":"Створити чернетку"}</button>`:
      `<span>${data.ready?"Для розрахунку бракує продуктів. Перевірте запаси в меню або оберіть інший магазин.":"Виберіть магазин і завантажте каталог, щоб створити чернетку."}</span>`;
    content.querySelectorAll("[data-portions]").forEach(b=>b.onclick=async()=>{
      const pos=content.scrollTop, id=detailId;
      content.inert=footer.inert=true;
      try{
        if(await fetchBook(count+Number(b.dataset.portions)) && detail.open && detailId===id){
          renderDish();content.scrollTop=pos;
        }
      }catch(err){showDishError(err.message)}
      finally{content.inert=footer.inert=false}
    });
    content.querySelector(".kStar").onclick=e=>toggleSaved(e.currentTarget);
    $("#startCooking").onclick=()=>guide(r,count,renderDish);
    if(!available)return;
    $("#dishDate").oninput=e=>{startDate=e.target.value};
    $("#saveDish").onclick=async()=>{
      if(saving||!$("#dishDate").reportValidity())return;
      const payload={branch:data.branch, singleRecipe:r.id, days:1, meals:1, batch:1, people:count,
                     budget:r.total, startDate, subs, packs, check:r.check};
      if(original)Object.assign(payload,{draftId:original.id,revision:original.revision});
      saving=true;
      footer.inert=content.inert=true;
      try{
        const draft=await request("/api/menu",payload);
        if(!detail.open||detailId!==r.id)return;
        detail.close();
        if(book.open)book.close();
        onDraft(draft);
      }catch(err){showDishError(err.message)}
      finally{saving=false;content.inert=footer.inert=false}
    };
  }
  function showDishError(message){
    const notice=$("#dishNotice");
    if(notice){notice.textContent=message;notice.scrollIntoView({block:"nearest"})}
  }
  async function editSingle(p){
    packs=p.packs||{};
    subs=p.subs!==false;
    if(!detail.open)detail.showModal();
    $("#dishMeta").textContent="Редагування чернетки";
    $("#dishTitle").textContent="Розраховуємо вартість…";
    content.replaceChildren();footer.replaceChildren();
    try{
      if(await fetchBook(p.people) && detail.open){
        if(data.branch!==p.branch)throw Error("Змінився магазин. Відкрийте чернетку знову.");
        showRecipe(p.singleRecipe,p);
      }
    }catch(err){$("#dishTitle").textContent=err.message}
  }

  function guide(r,count,back){
    cookMode=true;
    if(!detail.open)detail.showModal();
    $("#dishTitle").textContent=r.title;
    $("#dishMeta").textContent=portionText(count)+" · "+r.minutes+" хв";
    let step=0;
    const checked=new Set(),steps=r.instructions;
    function draw(){
      content.innerHTML=`<div class="guide">
        <div class="guideLine"><b>Крок ${step+1} із ${steps.length}</b>
        <progress value="${step+1}" max="${steps.length}" aria-label="Виконання рецепта"></progress></div>
        <p class="guideText" aria-live="polite">${esc(steps[step])}</p>
        <details ${step===0?"open":""}><summary>Інгредієнти · ${portionText(count)}</summary>
        ${r.parts.map((x,i)=>`<label class="guidePart"><input type="checkbox" data-part="${i}" ${checked.has(i)?"checked":""}>
          <span>${esc(x.name)}</span><b>${quantity(x.need,x.unit)}</b></label>`).join("")}
        ${resources(r,count)}</details>
        </div>`;
      content.querySelectorAll("[data-part]").forEach(el=>el.onchange=()=>checked[el.checked?"add":"delete"](+el.dataset.part));
      content.scrollTop=0;
      footer.innerHTML=`<button id="prevStep">${step?"Назад":back?"До рецепта":"Закрити"}</button>
        <button id="nextStep" class="kMain">${step+1===steps.length?"Готово":"Наступний крок"}</button>`;
      $("#prevStep").onclick=()=>{
        if(step){step--;draw()}else if(back){cookMode=false;back()}else detail.close();
      };
      $("#nextStep").onclick=()=>{
        if(step+1===steps.length){detail.close();return}
        step++;draw();
      };
    }
    draw();
  }
  function cookPlan(r,count){
    detailId="";
    guide({title:r.title,minutes:r.total_time_minutes,resources:r.kitchen_resources,equipment:r.equipment,
           instructions:r.instructions.map(x=>x.text),parts:r.ingredients.map(x=>({
             name:x.product.title,need:x.quantity*count/r.servings,unit:x.unit}))},count);
  }
  detail.addEventListener("close",()=>{detailId="";cookMode=false;original=null});
  picker.addEventListener("close",()=>{swapToken++});


  async function swap(plan,index,recipes,done){
    const token=++swapToken,box=$("#swapContent");
    const payload={id:plan.id, revision:plan.revision??null, index};
    $("#swapSubtitle").textContent=recipes[plan.menu[index]].title;
    box.textContent="Перевіряємо ціни й наявність…";
    if(!picker.open)picker.showModal();
    try{
      const res=await request("/api/drafts/swap",payload);
      if(token!==swapToken||!picker.open)return;
      const days=res.length===1?"День "+(res.start+1):"Дні "+(res.start+1)+"–"+(res.start+res.length);
      const choices=res.choices.sort((a,b)=>(a.total>plan.budget)-(b.total>plan.budget)||
        res.saved.includes(b.id)-res.saved.includes(a.id)||a.total-b.total);
      box.innerHTML=`<div class="swapInfo"><b>${days} · ${portionText(res.length*plan.people)}</b>
        <span>Зараз ${cost(plan.total)} · бюджет ${cost(plan.budget)}</span></div>
        <p>${res.length>1?"Заміна діятиме на всі дні цієї партії. ":""}Суми нижче враховують увесь список покупок.</p>
        <input type="search" aria-label="Пошук заміни" id="swapQuery" placeholder="Знайти іншу страву" ${choices.length?"":"hidden"}>
        <div id="swapRows"></div>
        <p id="swapNotice" role="status"></p>`;
      const rows=$("#swapRows");
      function filter(){
        const term=normalize($("#swapQuery").value);
        rows.innerHTML=choices.filter(x=>normalize(recipes[x.id].title).includes(term)).map(x=>{
          const r=recipes[x.id],diff=x.total-plan.total,over=x.total>plan.budget;
          const price=over?"Понад бюджет":diff===0?"Без змін":(diff>0?"+":"−")+cost(Math.abs(diff));
          return `<details class="swapOption"><summary><span>${res.saved.includes(x.id)?icon("bookmark"):""}${esc(r.title)}
            <small>${r.total_time_minutes} хв · позицій у списку ${x.count}</small></span>
            <span>${cost(x.total)}<small class="${over?"unavailable":diff<0?"kGood":""}">${price}</small></span>${icon("arrow")}</summary>
            ${r.ingredients.map(i=>`<div class="partRow"><span>${esc(i.product.title)}</span><b>${quantity(i.quantity*plan.people*res.length/r.servings,i.unit)}</b></div>`).join("")}
            <ol class="dishSteps">${r.instructions.map(i=>`<li>${esc(i.text)}</li>`).join("")}</ol>
            <button class="kMain" data-pick="${esc(x.id)}" ${over?"disabled":""}>${over?"Понад бюджет на "+cost(x.total-plan.budget):"Замінити страву"}</button>
          </details>`;
        }).join("")||`<p class="bookEmpty">${choices.length?"Страву не знайдено":"Для цього прийому їжі немає інших варіантів. Перевірте запаси, виключення й режим приготування."}</p>`;
      }
      $("#swapQuery").oninput=filter;
      filter();
      rows.onclick=async e=>{
        const button=e.target.closest("[data-pick]");
        if(!button||saving)return;
        const choice=choices.find(x=>x.id===button.dataset.pick);
        saving=true;box.inert=true;
        try{
          const next=await request("/api/drafts/swap",{...payload,recipeId:choice.id,check:choice.check});
          if(token===swapToken&&picker.open){picker.close();done(next)}
        }catch(err){
          if(token!==swapToken)return;
          $("#swapNotice").textContent=err.message;
          $("#swapNotice").scrollIntoView({block:"nearest"});
        }finally{box.inert=false;saving=false}
      };
      box.scrollTop=0;
    }catch(err){if(token===swapToken)box.textContent=err.message}
  }
  document.addEventListener("kitchen-sync",()=>{
    if(book.open&&!detail.open&&!starBusy)loadBook(+portions.value);
  });
  return {swap,cookPlan,editSingle,icon,openBook,openIngredient,bindDraft(fn){onDraft=fn}};
})();

