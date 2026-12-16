(function plannerUI(){
 const dialog=$("#planner"), form=$("#params"), result=$("#result");
 let recipes={}, seq=0, loaded=false;
 const profileKey=window.guestProfile||window.deviceProfile||"";
 const prefsKey=profileKey+"menuFields.v1";
 function exclusions(){
   const groups=[...form.querySelectorAll("[data-exclude]:checked")].map(x=>x.value);
   $("#excludeTitle").textContent="Виключити з меню"+(groups.length?" · "+groups.join(", "):"");
   return groups;
 }
 function remember(){
   const prefs=Object.fromEntries(new FormData(form));
   prefs.exclude=exclusions();
   prefs.subs=form.elements.subs.checked;
   prefs.market=$('#store').textContent;
   prefs.packs=Object.fromEntries([...form.querySelectorAll("[data-pack]")].map(x=>[x.dataset.pack,x.value]));
   localStorage.setItem(prefsKey,JSON.stringify(prefs));
 }
 function restore(){
   const prefs=JSON.parse(localStorage.getItem(prefsKey)||"{}");
   for(const key of ["budget","days","meals","people","batch"]){
     if(prefs[key]!=null)form.elements[key].value=prefs[key];
   }
   for(const x of form.querySelectorAll("[data-exclude]"))x.checked=prefs.exclude?.includes(x.value)||false;
   exclusions();
   if(typeof prefs.subs==="boolean")form.elements.subs.checked=prefs.subs;
   for(const x of form.querySelectorAll("[data-pack]")){
     if(prefs.market===$('#store').textContent&&prefs.packs?.[x.dataset.pack]!=null)x.value=prefs.packs[x.dataset.pack];
   }
 }
 const amount=c=>money(c/100);
 const unit=u=>["ломтик","скибка"].includes(u)?"скиб.":esc(u);
 const categories={сніданок:"Сніданок",обід:"Обід",вечеря:"Вечеря"};
 async function api(path,body){
   const res=await (body?post(path,body):fetch(path));
   const data=await res.json();
   if(!res.ok)throw Error(data.error||"Не вдалося виконати запит");
   return data;
 }
 function supplies(rows){
   const stocked=rows.filter(x=>x.amount>0);
   $("#supplyCount").textContent="Домашні запаси · "+stocked.length+" у наявності";
   function render(x){
     return `<div class="receipt"><label>${esc(x.title)}, ${unit(x.unit)}
       <input type="number" min="0" max="10000000" step="any" required value="${x.amount}" data-home="${esc(x.source)}"></label>
       <span class="stockActions"><button type="button" data-save="${esc(x.source)}" disabled>Зберегти</button>${x.amount?`<button type="button" class="removeStock" aria-label="Видалити залишок · ${esc(x.title)}">×</button>`:""}</span></div>`;
   }
   $("#pantryList").innerHTML=stocked.map(render).join("")||"Вільних залишків поки немає.";
   const box=$("#supplies"),status=$("#pantryStatus"),dirty=new Set();
   const search=$("#homeSearch"),hits=$("#homeResults"),editor=$("#homeEditor");
   const match=$("#homeMatch"),qty=$("#homeQty"),units=$("#homeUnit"),save=$("#homeSave");
   const ingredients=rows.filter(r=>r.recipe), branch=form.dataset.branch;
   let timer,chosen,version=0;
   function reset(){
     version++;clearTimeout(timer);search.value="";hits.replaceChildren();
     editor.hidden=true;qty.value="";chosen=null;
   }
   reset();
   function selectItem(item){
     chosen=item;editor.hidden=false;hits.replaceChildren();search.value=item.title;
     $("#homeTitle").textContent=item.title;
     match.innerHTML='<option value="">Лише облік запасів</option>'+ingredients.map(r=>`<option value="${esc(r.source)}">${esc(r.title)}</option>`).join("");
     match.value=item.recipe?item.source:item.ingredient||"";
     match.disabled=!!item.recipe;
     match.onchange();qty.focus();
   }
   match.onchange=()=>{
     const row=rows.find(r=>r.source===(match.value||chosen.source));
     const u=row?.unit;
     const options=u==="г"?["г","кг"]:u==="мл"?["мл","л"]:u?[u]:["шт","г","кг","мл","л"];
     units.innerHTML=options.map(v=>`<option value="${v}">${unit(v)}</option>`).join("");
     $("#homeBalance").textContent=(match.value?"Спільний запас для цього інгредієнта":"Не списується в меню")+
       (row?.amount?" · Є "+row.amount+" "+unit(u)+". Введіть, скільки додати.":"");
     qty.value="";
   };
   $("#homeCancel").onclick=reset;
   search.oninput=()=>{
     const token=++version,q=search.value.trim().toLowerCase();
     clearTimeout(timer);editor.hidden=true;qty.value="";hits.replaceChildren();
     if(!q)return;
     function hit(x,label){
       const b=document.createElement("button");b.type="button";
       b.textContent=x.title+" · "+label+(x.amount?" · "+x.amount+" "+unit(x.unit):"");
       b.onclick=()=>{version++;selectItem(x)};hits.append(b);
     }
     ingredients.filter(r=>[r.title,r.actual].some(t=>t.toLowerCase().includes(q))).forEach(r=>hit(r,"Інгредієнт"));
     if(q.length<2)return;
     timer=setTimeout(async()=>{
       try{
         const items=await api("/api/pantry/search?q="+encodeURIComponent(q));
         if(token!==version||search.oninput!==handler)return;
         items.forEach(x=>hit(x,"Каталог"));
         if(!hits.childElementCount)hits.textContent="Нічого не знайдено";
       }catch(err){if(token===version)status.textContent=err.message}
     },220);
   };
   const handler=search.oninput;
   save.disabled=false;
   save.onclick=async()=>{
     if(!chosen||!(qty.valueAsNumber>0)||!qty.reportValidity()){qty.focus();return}
     if(dirty.size){status.textContent="Спочатку збережіть зміни в запасах.";return}
     const source=match.value||chosen.source, before=rows.find(r=>r.source===source)?.amount||0;
     const u=units.value,base=({"кг":"г","л":"мл"})[u]||u;
     const amount=before+qty.valueAsNumber*(base===u?1:1000);
     save.disabled=true;seq++;result.textContent="";
     box.inert=true;box.dataset.dirty="yes";$("#build").disabled=true;
     try{
       await api("/api/pantry",{branch,source,before,amount,unit:base});
       const lib=await api("/api/menu");
       if(search.oninput!==handler)return;
       supplies(lib.pantry);
       status.textContent="Збережено · "+lib.pantry.find(r=>r.source===source).title+" · "+Number(amount.toFixed(6))+" "+unit(base);
     }catch(err){status.textContent=err.message}
     finally{box.inert=false;save.disabled=false;sync()}
   };
   box.onkeydown=e=>{
     if(e.key==="Enter"){e.preventDefault();if(e.target===qty)save.click();else if(e.target.dataset.home)e.target.closest(".receipt").querySelector("button").click();else if(e.target.tagName==="BUTTON")e.target.click()}
   };
   function sync(){
     box.dataset.dirty=dirty.size?"yes":"no";
     $("#build").disabled=dirty.size>0;
   }
   sync();
   box.oninput=e=>{
     e.stopPropagation();
     if(!e.target.dataset.home)return;
     seq++;
     result.textContent="";
     const input=e.target, row=rows.find(x=>x.source===input.dataset.home);
     input.closest(".receipt").querySelector("button").disabled=input.valueAsNumber===row.amount;
     if(input.valueAsNumber===row.amount)dirty.delete(row.source);else dirty.add(row.source);
     sync();
     status.textContent=$("#build").disabled?"Збережіть зміни перед розрахунком.":"";
   };
   box.onclick=async e=>{
     const btn=e.target,source=btn.dataset.save;
     if(btn.matches(".removeStock")){
       const input=btn.closest(".receipt").querySelector("input");
       if(input.disabled)return;
       input.value=0;
       input.dispatchEvent(new Event("input",{bubbles:true}));
       btn.previousElementSibling.click();
       return;
     }
     if(!source)return;
     const input=btn.closest(".receipt").querySelector("input");
     if(!input.reportValidity())return;
     const row=rows.find(x=>x.source===source);
     btn.disabled=true;input.disabled=true;
     try{
       await api("/api/pantry",{branch,source,before:row.amount,amount:input.valueAsNumber});
       row.amount=input.valueAsNumber;
       if(!row.recipe&&!row.amount)rows.splice(rows.indexOf(row),1);
       status.textContent="Збережено · "+row.title;
       dirty.delete(source);
       if(!dirty.size){
         supplies(rows);
         $("#build").disabled=false;
       }
     }catch(err){status.textContent=err.message;btn.disabled=false}
     finally{input.disabled=false}
   };
 }
 function shopping(p){
   const lines=[...p.items,...(p.from_home||[])];
   const used=lines.filter(x=>x.used);
   const leftovers=lines.filter(x=>x.left);
   const report=(title,rows,key)=>rows.length?`<details open><summary>${title}</summary>${rows.map(x=>`<div class="receipt"><span>${esc(x.title)}</span><b>${x[key]} ${unit(x.unit)}</b></div>`).join("")}</details>`:"";
   return `<div class="summary"><b>${amount(p.total)}</b> ${p.singleRecipe?"":`з ${amount(p.budget)} · залишок ${amount(p.budget-p.total)}`}
    <div>${p.singleRecipe?"Порцій — "+p.people:`Днів — ${p.days} · прийомів на день — ${p.meals} · людей — ${p.people}`}</div>
    <small>${esc(p.label)}</small></div>
    <h3>Список покупок · ${p.items.length}</h3>
    ${p.items.length?"":"Усі продукти є вдома."}
    ${p.items.map(x=>`<div class="receipt"><div>${esc(x.title)}
    ${x.replacement?`<small class="swap">Заміна для «${esc(x.replacement)}»</small>`:""}
    <small>${x.weighted?`${x.qty} г × ${money(x.rate)}/кг`:`${x.qty} уп. по ${x.estimate?"≈ ":""}${x.pack} ${unit(x.unit)} × ${money(x.rate)} · потрібно ${x.need} ${unit(x.unit)}`}</small></div>
    <b>${amount(x.cents)}</b></div>`).join("")}
    <small>≈ — орієнтовне фасування. Сума за цінами каталогу на момент розрахунку.</small>
    ${report("Із домашніх запасів",used,"used")}
    ${report("Залишок після цього меню · використані продукти",leftovers,"left")}`;
 }
 const dateKey=d=>d.toLocaleDateString("sv-SE",{timeZone:"Europe/Kyiv"});
 const localDay=d=>new Date(d+"T12:00:00Z");
 const shift=(d,n)=>new Date(+d+n*86400000);
 const fmt=(d,opts)=>d.toLocaleDateString("uk-UA",{...opts,timeZone:"UTC"});
 let selectedDate="",editing=false,activeDraft="";
 function calendar(list){
   const today=dateKey(new Date()),dates=new Map();
   let selected=localDay(selectedDate||today);
   for(const p of list){
     let i=0;
     const start=localDay(p.startDate||dateKey(new Date(p.confirmed*1000)));
     for(const length of p.lengths||Array(p.days).fill(1)){
       const cooked=shift(start,i);
       for(let j=0;j<length;j++,i++){
         const key=dateKey(shift(start,i));
         if(!dates.has(key))dates.set(key,[]);
         dates.get(key).push({p,i,cooked,fresh:j===0});
       }
     }
   }
   function draw(){
     selectedDate=dateKey(selected);
     const key=selectedDate,first=new Date(Date.UTC(selected.getUTCFullYear(),selected.getUTCMonth(),1,12));
     const offset=(first.getUTCDay()+6)%7,end=new Date(+first);
     end.setUTCMonth(end.getUTCMonth()+1,0);
     const plans=dates.get(key)||[];
     result.innerHTML=`<div class="mealCalendar"><section>
       <div class="monthBar"><button data-step="-1" aria-label="Попередній місяць">‹</button>
       <b>${fmt(first,{month:"long",year:"numeric"})}</b><button data-step="1" aria-label="Наступний місяць">›</button></div>
       <div class="mealGrid">${"Пн Вт Ср Чт Пт Сб Нд".split(" ").map(s=>"<small>"+s+"</small>").join("")}
       ${"<span></span>".repeat(offset)}${Array.from({length:end.getUTCDate()},(_,i)=>{
         const d=dateKey(shift(first,i)),entries=dates.get(d),kind=entries?.some(x=>x.fresh)?"cook":entries?"ready":"";
         return `<button data-date="${d}" class="${kind}" aria-pressed="${key===d}" ${today===d?'aria-current="date"':""} aria-label="${d} · ${kind==="cook"?"Готувати":kind?"Готові порції":"Немає меню"}">${i+1}</button>`;
       }).join("")}</div>
       <div class="mealLegend"><span class="cook">Готувати</span><span class="ready">Готові порції</span></div>
       <div class="dateShortcuts"><button data-date="${today}">Сьогодні</button>${list.length?`<button data-date="${list[0].startDate||dateKey(new Date(list[0].confirmed*1000))}">Останнє меню</button>`:""}</div>
       </section><section class="mealDetail"><h3>${fmt(selected,{weekday:"long",day:"numeric",month:"long"})}</h3>
       ${plans.map(({p,i,cooked,fresh})=>`<small>${esc(p.label||"")} · День ${i+1} з ${p.days}</small>
       <p class="mealNote">${fresh?key===today?"Готуємо сьогодні":"День приготування":"Беремо готові порції за "+fmt(cooked,{day:"numeric",month:"long"})}</p>
       ${schedule(p,i,true)}`).join("")||'<p>На цей день немає підтвердженого меню.</p><button id="planForDate">Скласти меню на цю дату</button>'}
       </section></div>`;
     result.querySelectorAll("[data-date]").forEach(b=>b.onclick=()=>{selected=localDay(b.dataset.date);draw()});
     result.querySelectorAll("[data-step]").forEach(b=>b.onclick=()=>{selected=new Date(+first);selected.setUTCMonth(first.getUTCMonth()+Number(b.dataset.step));draw()});
     if($("#planForDate"))$("#planForDate").onclick=()=>tab(false,"",false,key);
   }
   draw();
 }


 function schedule(p,selected=-1,compact=false,allowSwap=false){
   const lookup=new Map(p.items.map(x=>[x.source,x]));
   const days=[],starts=[];
   for(const length of p.lengths||Array(p.days).fill(1)){
     const start=days.length;
     starts.push(start+1);
     for(let i=0;i<length;i++)days.push({start,length});
   }
   const grouped=starts.length<p.days;
   return (compact||p.singleRecipe?"":`<h3>${p.days===1?"Меню дня":"Меню на кожен день"}</h3>`)+
     (grouped&&!compact?`<p class="summary">Готуємо у дні <b>${starts.join(", ")}</b><br>В інші дні беремо готові порції.</p>`:"")+
     `<div class="week${p.singleRecipe?" singleDish":""}">`+
     days.map(({start,length},day)=>selected>=0&&selected!==day?"":`<div class="day">${p.singleRecipe?"":"<b>День "+(day+1)+"</b>"}`+
       (grouped?`<small class="dayType">${start===day?"Готуємо · "+(length*p.people)+" порц. кожної страви":"Без готування · беремо з дня "+(start+1)}</small>`:"")+
       p.menu.slice(day*p.meals,(day+1)*p.meals).map((id,i)=>{
         const r=recipes[id];
         if(!r)return "";
         const label=p.meals>3&&i>0&&r.category==="сніданок"?"Перекус":categories[r.category];
         const left=(start+length-day-1)*p.people;
         const swap=allowSwap&&!p.singleRecipe;
         return `<div class="mealRow"><details><summary><small>${label} · ${day===start?r.total_time_minutes+" хв":"готово · "+p.people+" порц."}</small>${esc(r.title)}</summary>
           <button class="cookButton" data-cook="${esc(id)}" data-count="${p.people*length}">${kitchen.icon("menu")}Готувати покроково</button>
           ${length>1?`<p>Сьогодні — ${p.people} порц. Після цього залишиться ${left} порц.</p>
           <b>Рецепт на ${p.people*length} порц. · день приготування ${start+1}</b>`:""}
           ${r.ingredients.map(x=>`<p>${esc(lookup.get(x.product.product_id)?.title||x.product.title)} — <b>${x.quantity*p.people*length/r.servings} ${unit(x.unit)}</b></p>`).join("")}
           ${(r.kitchen_resources||[]).map(x=>`<small>${esc(x.name)} · ${x.ml_per_serving?x.ml_per_serving*p.people*length+" мл":esc(x.quantity)}</small>`).join("")}
           <ol class="dishSteps">${r.instructions.map(x=>`<li>${esc(x.text)}</li>`).join("")}</ol></details>
           ${swap?`<button data-swap="${day*p.meals+i}" title="Замінити страву" aria-label="Замінити · ${esc(r.title)}">${kitchen.icon("swap")}</button>`:""}</div>`;
       }).join("")+`</div>`).join("")+`</div>`;
 }
 let editTarget=null,activeRevision=null;
 function usePlanFields(p){
   for(const k of ["days","people","batch","meals"])form.elements[k].value=p[k]||1;
   form.elements.budget.value=p.budget/100;
   form.elements.subs.checked=p.subs!==false;
   for(const x of form.querySelectorAll("[data-exclude]"))x.checked=p.exclude?.includes(x.value)||false;
   $("#startDate").value=p.startDate||dateKey(new Date());
   for(const x of form.querySelectorAll("[data-pack]"))if(p.packs?.[x.dataset.pack])x.value=p.packs[x.dataset.pack];
   exclusions();
 }
 result.addEventListener("click",e=>{
   const b=e.target.closest("[data-cook]");
   if(b&&recipes[b.dataset.cook])kitchen.cookPlan(recipes[b.dataset.cook],+b.dataset.count);
 });
 function editDraft(p){
   if(p.singleRecipe)return kitchen.editSingle(p);
   usePlanFields(p);
   editTarget=p;
   editing=true;
   $("#editBanner").hidden=false;
   $("#resumeMenu").hidden=true;
   $("#build").textContent="Перерахувати й зберегти";
   result.replaceChildren();
   dialog.querySelector("article").scrollTop=0;
 }
 $("#drafts").onclick=()=>tab("drafts");
 $("#cancelEdit").onclick=()=>tab("drafts");
 async function tab(history,key="",edit=false,requestedDate=""){
   editTarget=null;
   $("#editBanner").hidden=true;
   $("#build").textContent="Розрахувати меню";
   $("#drafts").setAttribute("aria-pressed",history==="drafts");
   editing=false;activeDraft="";
   const calendarMode=history==="calendar";
   $("#mealCalendar").setAttribute("aria-pressed",calendarMode);
   if(!history)$("#startDate").value=requestedDate||dateKey(new Date());
   const n=++seq;
   $("#newMenu").setAttribute("aria-pressed",!history);
   $("#past").setAttribute("aria-pressed",history===true);
   form.hidden=!!history;
   form.inert=!history;
   dialog.querySelector("article").scrollTop=0;
   result.textContent="Завантаження…";
   $("#build").disabled=true;
   try{
     if(history==="drafts"){
       const list=await api("/api/drafts");
       if(n!==seq)return;
       result.innerHTML=`<h3>Чернетки · ${list.length}</h3><p class="u">Розрахунки для поточного магазину зберігаються 24 години або до підтвердження покупки. Редагування поновлює термін.</p>`+
         (list.map(p=>`<section class="draftCard"><small>${new Date(p.ts*1000).toLocaleString("uk")} · ${esc(p.label)}</small>
         <b>${amount(p.total)} · ${p.days} дн. · ${p.people} ос.</b>
         <p>${p.titles.map(esc).join(" · ")}</p>
         <div><button data-open="${p.id}">Рецепти</button><button data-edit="${p.id}" class="main">Редагувати</button>
         <a class="shopLink" href="/shop.html?from=plan#${p.id}">Список · ${p.count}</a>
         <button type="button" class="deleteDraft" title="Видалити чернетку" aria-label="Видалити чернетку за ${amount(p.total)}"><svg aria-hidden="true" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div></section>`).join("")||"<p>Поки немає чернеток. Розрахуйте меню, і воно з’явиться тут.</p>");
       result.querySelectorAll(".deleteDraft").forEach((b,i)=>b.onclick=async()=>{
         const p=list[i];
         if(!confirm(`Видалити чернетку на ${amount(p.total)} та її список покупок? Історія й запаси залишаться без змін.`))return;
         b.disabled=true;
         try{
           await api("/api/drafts/delete",{id:p.id,ts:p.ts});
           localStorage.removeItem(profileKey+"tripData");
           if(n===seq)await tab("drafts");
         }catch(err){b.disabled=false;alert(err.message)}
       });
       result.querySelectorAll("[data-open],[data-edit]").forEach(b=>b.onclick=()=>tab(false,b.dataset.open||b.dataset.edit,!!b.dataset.edit));
       return;
     }
     if(history){
       const [list,library]=await Promise.all([api("/api/purchases"),api("/api/recipes")]);
       if(n!==seq)return;
       recipes=library;
       if(calendarMode)return calendar(list);
       result.innerHTML=list.map((p,i)=>`<details ${i?"":"open"}><summary>✓ ${new Date(p.confirmed*1000).toLocaleString("uk")} · ${amount(p.total)}</summary>
         <p>${esc(p.label||"")} <button data-erase="${esc(p.id)}">Видалити запис</button></p>
         <label>Що готувати <select data-day="${i}">${Array.from({length:p.days},(_,d)=>`<option value="${d}">День ${d+1} з ${p.days}</option>`).join("")}<option value="-1">Усі дні</option></select></label>
         <div class="chosenDay"></div>
         <details><summary>Покупки та залишки</summary>${shopping(p)}</details></details>`).join("")||"Підтверджених покупок поки немає.";
       if(list.length)result.insertAdjacentHTML("afterbegin",'<button data-erase="all">Очистити мою історію</button>');
       result.querySelectorAll("[data-erase]").forEach(b=>b.onclick=async()=>{
         const id=b.dataset.erase,all=id==="all";
         if(!confirm((all?"Очистити історію покупок усіх магазинів вашого профілю?":"Видалити запис?")+" Домашні запаси залишаться без змін."))return;
         try{
           await api("/api/purchases/delete",all?{all:true}:{id});
           localStorage.removeItem(profileKey+"tripData");
           list.filter(p=>all||p.id===id).forEach(p=>localStorage.removeItem(profileKey+"day-"+p.id));
           if(n===seq)await tab(true);
         }catch(err){alert(err.message)}
       });
       result.querySelectorAll("[data-day]").forEach(select=>{
         const plan=list[+select.dataset.day],key=profileKey+"day-"+plan.id;
         select.value=localStorage.getItem(key)||"0";
         const draw=()=>select.closest("details").querySelector(".chosenDay").innerHTML=schedule(plan,+select.value);
         select.onchange=()=>{localStorage.setItem(key,select.value);draw()};
         draw();
       });
     }else{
       loaded=false;
       $("#resumeMenu").hidden=true;
       $("#planStore").textContent=$("#store").textContent;
       const lib=await api("/api/menu"+(key?"?draft="+encodeURIComponent(key):""));
       if(n!==seq)return;
       form.dataset.branch=lib.branch;
       recipes=lib.recipes;
       $("#excludeGroups").innerHTML=lib.exclusions.map(v=>`<label><input type="checkbox" data-exclude value="${esc(v)}"> ${esc(v)}</label>`).join("");
       $("#pantryStatus").textContent="";
       supplies(lib.pantry);
       $("#packs").innerHTML=lib.packs.map(x=>`<label>${esc(x.title)}, ${unit(x.unit)}<input type="number" required min="1" max="100000" data-pack="${esc(x.id)}" value="${x.size}"></label>`).join("");
       restore();
       loaded=true;
       form.inert=false;
       result.textContent="";
       $("#resumeMenu").hidden=!lib.draft;
       if(lib.draft)$("#resumeMenu").textContent="Чернетка · "+lib.draft.days+" дн. · "+amount(lib.draft.total)+" · До рецептів ↓";
       function resume(scroll,apply=false){
         if(!lib.draft)return;
         const p=lib.draft;
         if(apply&&!p.singleRecipe)usePlanFields(p);
         showDraft(p,++seq);
         if(scroll)$("#result").scrollIntoView({block:"start"});
       }
       $("#resumeMenu").onclick=()=>resume(true,true);
       if(!requestedDate)resume(!!key&&!edit,!!key||!localStorage.getItem(prefsKey));
       if(key&&!lib.draft)result.textContent="Чернетка вже недоступна.";
       if(edit&&lib.draft)editDraft(lib.draft);
       $("#build").disabled=false;
     }
   }catch(e){if(n===seq){form.inert=false;result.textContent=e.message}}
 }
 form.oninput=()=>{editing=true;remember();seq++;result.textContent="";$("#build").disabled=!loaded||$("#supplies").dataset.dirty==="yes"};
 form.onsubmit=async e=>{
   e.preventDefault();
   if(!loaded||$("#supplies").dataset.dirty==="yes")return;
   remember();
   const n=++seq,d=Object.fromEntries(new FormData(form));
   if(editTarget){d.draftId=editTarget.id;d.revision=editTarget.revision??null}
   d.exclude=exclusions();
   d.branch=form.dataset.branch;
   d.subs=!!d.subs;
   for(const k of ["days","people","meals","batch"])d[k]=Number(d[k]);
   d.budget=Math.round(d.budget*100);
   d.packs=Object.fromEntries([...form.querySelectorAll("[data-pack]")].map(x=>[x.dataset.pack,+x.value]));
   $("#build").disabled=true;
   result.textContent="Підбираємо страви…";
   try{
     const p=await api("/api/menu",d);
     if(n!==seq)return;
     const saved=!!editTarget;
     editTarget=null;
     $("#editBanner").hidden=true;
     $("#build").textContent="Розрахувати меню";
     $("#resumeMenu").hidden=true;
     showDraft(p,n);
     if(saved)result.insertAdjacentHTML("afterbegin",'<p role="status">Зміни збережено в цій чернетці.</p>');
     result.scrollIntoView({block:"start"});
   }catch(err){if(n===seq)result.textContent=err.message}
   finally{if(n===seq)$("#build").disabled=false}
 };
 function showDraft(p,n){
     activeDraft=p.id;activeRevision=p.revision;editing=false;
     result.innerHTML=`<div class="draftHead"><div><b>Чернетка · ${p.singleRecipe?"Одна страва":p.days+" дн."} · ${amount(p.total)}</b>
       <small>${p.startDate?fmt(localDay(p.startDate),{day:"numeric",month:"long"})+" · ":""}У календарі після підтвердження</small></div>
       <button id="editCurrent">Редагувати</button>${p.singleRecipe?"":'<button id="anotherMenu" title="Створити окрему чернетку з тими самими умовами">Ще варіант</button>'}<button id="toList">До списку ↓</button></div>
       <div id="swapStatus" role="status"></div>`+schedule(p,-1,false,true)+`<div id="purchaseList">${shopping(p)}</div>
       <a class="shopLink" href="/shop.html?from=plan#${esc(p.id)}">Відкрити список для магазину</a>
       <button id="confirmBuy" class="main">${p.items.length?"Підтвердити покупку":"Підтвердити меню"} · ${amount(p.total)}</button><small>Після підтвердження продукти для меню буде списано, а залишки збережено. Замовлення в магазин не надсилається.</small><p id="notice"></p>`;
     $("#editCurrent").onclick=()=>editDraft(p);
     if(!p.singleRecipe)$("#anotherMenu").onclick=async()=>{
       result.inert=true;
       $("#swapStatus").textContent="Підбираємо інші страви…";
       try{
         const next=await api("/api/menu",{variantOf:p.id,revision:p.revision??null});
         if(n!==seq||!dialog.open)return;
         $("#resumeMenu").hidden=true;
         usePlanFields(next);
         showDraft(next,++seq);
         $("#swapStatus").textContent="Новий варіант збережено. Попереднє меню залишилося у чернетках.";
         result.scrollIntoView({block:"start"});
       }catch(err){
         if(n===seq)$("#swapStatus").textContent=err.message;
       }finally{result.inert=false}
     };
     $("#toList").onclick=()=>$("#purchaseList").scrollIntoView({block:"start"});
     for(const btn of result.querySelectorAll("[data-swap]")){
       btn.onclick=()=>kitchen.swap(p,+btn.dataset.swap,recipes,next=>{
         if(!dialog.open||n!==seq)return;
         const top=btn.getBoundingClientRect().top;
         localStorage.removeItem(profileKey+"tripData");
         showDraft(next,++seq);
         $("#resumeMenu").hidden=true;
         const updated=result.querySelector('[data-swap="'+btn.dataset.swap+'"]');
         $("#swapStatus").textContent="Страву замінено. Новий список на "+amount(next.total);
         updated.focus({preventScroll:true});
         dialog.querySelector("article").scrollTop+=updated.getBoundingClientRect().top-top;
       });
     }
     $("#confirmBuy").onclick=async ev=>{
       ev.target.disabled=true;
       try{
         await api("/api/purchases",{id:p.id,revision:p.revision??null});
         if(n===seq)await tab(true);
       }catch(err){if(n===seq){$("#notice").textContent=err.message;ev.target.disabled=false}}
     };
 }
 $("#planOpen").onclick=()=>{dialog.showModal();loaded=false;tab(false)};
 $("#featurePlan").onclick=()=>{dialog.showModal();tab(false,"",false,dateKey(new Date()))};
 $("#featureBook").onclick=kitchen.openBook;
 $("#openToday").onclick=()=>{dialog.showModal();selectedDate="";tab("calendar")};
 kitchen.bindDraft(p=>{
   if(!dialog.open)dialog.showModal();
   localStorage.removeItem(profileKey+"tripData");
   tab(false,p.id);
 });
 $("#exitMenu").onclick=()=>dialog.close();
 $("#newMenu").onclick=()=>tab(false);
 $("#mealCalendar").onclick=()=>{selectedDate="";tab("calendar")};
 document.addEventListener("profile-menu",async({detail:{old,state}})=>{
   if(!dialog.open||$("#recipeDetail").open||$("#swapDish").open)return;
   if($("#drafts").getAttribute("aria-pressed")==="true"){await tab("drafts");return}
   if(form.hidden){
     if(old.menu!==state.menu)await tab($("#mealCalendar").getAttribute("aria-pressed")==="true"?"calendar":true);
     return;
   }
   if(editing||!loaded||$("#build").disabled||$("#homeSearch").value||$("#supplies").dataset.dirty==="yes")return;
   if(old.draft!==state.draft&&old.menu===state.menu&&old.pantry===state.pantry&&activeDraft){
     const n=seq;
     const lib=await api("/api/menu");
     if(n!==seq||(activeDraft===lib.draft?.id&&activeRevision===lib.draft?.revision)||editing)return;
   }
   const scroll=dialog.querySelector("article").scrollTop;
   await tab(false);
   dialog.querySelector("article").scrollTop=scroll;
 });
 $("#past").onclick=()=>tab(true);
 const target=location.hash.match(/^#(draft|confirmed)-([a-f0-9]{32})$/);
 if(location.hash==="#plan"||target)initialState.then(async state=>{
   if(!state.branch)return;
   const backDraft=new URLSearchParams(location.search).get("draft");
   history.replaceState(null,"",location.pathname);
   dialog.showModal();
   if(target?.[1]==="confirmed"){
     await tab(true);
     const entry=result.querySelector('[data-erase="'+target[2]+'"]')?.closest("details");
     if(entry){entry.open=true;entry.scrollIntoView({block:"start"})}
     return;
   }
   await tab(false,target?.[2]||backDraft||"");
   if(target&&activeDraft!==target[2]){
     result.insertAdjacentHTML("afterbegin","<p>Ця чернетка вже недоступна. Перевірте історію покупок.</p>");
   }
   if(target)result.scrollIntoView({block:"start"});
   else dialog.querySelector("article").scrollTop=0;
 });
})();
