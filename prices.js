// All plotted prices are observations for the current store. Keep the exact times.
let priceSeq=0, priceTimer, chartSeq=0;
const pricesWindow=$("#priceBrowser");
async function browsePrices(more=false){
  clearTimeout(priceTimer);
  const n=++priceSeq, rows=$("#priceRows"), next=$("#morePrices");
  if(!more){
    rows.replaceChildren();
    pricesWindow.querySelector(".dialogBody").scrollTop=0;
    $("#priceCount").textContent="Шукаємо товари…";
  }
  next.hidden=true;
  const query=new URLSearchParams({q:$("#priceQuery").value.trim(),limit:60,offset:rows.childElementCount});
  if($("#onlyDrops").checked){query.set("drop",1);query.set("sort","drop")}
  else query.set("sort","everyday");
  if($("#onlyFav").checked)query.set("fav",1);
  try{
    const result=await j("/api/products?"+query);
    if(priceSeq!==n||!pricesWindow.open)return;
    for(const p of result.items){
      const b=document.createElement("button");
      b.innerHTML=`<span class="pricePhoto">${productPhoto(p.img,true)}</span><span>${esc(p.title)}
        ${packLabel(p)?`<small>${packLabel(p)}</small>`:""}</span>
        <b>${money(p.price)}${p.prev>p.price?`<small>↓ ${money(p.prev-p.price)}</small>`:""}</b>`;
      b.onclick=()=>showHistory(p);
      rows.append(b);
    }
    const count=rows.childElementCount;
    $("#priceCount").textContent=result.total?"Показано "+count+" із "+result.total:"Немає збігів. Спробуйте змінити фільтри.";
    next.hidden=count>=result.total;
  }catch{if(n===priceSeq)$("#priceCount").textContent="Не вдалося завантажити ціни. Спробуйте ще раз."}
}
function openPrices(drop){
  $("#priceQuery").value=drop?"":$("#q").value;
  $("#onlyDrops").checked=drop;
  $("#onlyFav").checked=false;
  pricesWindow.showModal();
  browsePrices();
}
$("#prices").onclick=()=>openPrices(false);
$("#drops").onclick=()=>openPrices(true);
$("#morePrices").onclick=()=>browsePrices(true);
$("#onlyDrops").onchange=$("#onlyFav").onchange=()=>browsePrices();
$("#priceQuery").oninput=()=>{
  priceSeq++;
  clearTimeout(priceTimer);
  priceTimer=setTimeout(()=>browsePrices(),220);
};
pricesWindow.addEventListener("close",()=>{priceSeq++;clearTimeout(priceTimer)});
async function showHistory(p){
  const modal=$("#chart"), plot=$("#plot"), n=++chartSeq;
  if(!p)return;
  if(!modal.open)modal.showModal();
  plot.scrollTop=0;
  plot.innerHTML=`<div class="priceHeading">
      <span class="pricePhoto">${productPhoto(p.img,true)}</span>
      <div><h3>${esc(p.title)}</h3><small>${[packLabel(p),$("#store").textContent].filter(Boolean).map(esc).join(" · ")}</small></div>
    </div><div class="ranges" role="group" aria-label="Період цін">
    ${[7,30,90].map(d=>`<button data-days="${d}" aria-pressed="${d===90}" disabled>${d} днів</button>`).join("")}</div>
    <div class="stats" role="status">Завантаження…</div>`;
  const stats=plot.querySelector(".stats");
  const date=t=>new Date(t*1000).toLocaleString("uk-UA",{day:"numeric",month:"short",hour:"2-digit",minute:"2-digit"});
  const shortDate=t=>new Date(t*1000).toLocaleDateString("uk-UA",{day:"numeric",month:"short"});
  try{
    const {points:allPoints,raised}=await j("/api/history?id="+encodeURIComponent(p.id));
    if(n!==chartSeq||!modal.open)return;
    const tabs=[...plot.querySelectorAll("[data-days]")];
    function draw(days){
      tabs.forEach(button=>{
        button.disabled=false;
        button.setAttribute("aria-pressed",+button.dataset.days===days);
        button.onclick=()=>draw(+button.dataset.days);
      });
      const points=allPoints.filter(x=>x.ts>=Date.now()/1000-days*86400);
      if(!points.length){
        stats.innerHTML='<p class="priceNone">За цей період ще немає спостережень.</p>';
        return;
      }
      const prices=points.map(x=>x.price),low=Math.min(...prices),high=Math.max(...prices);
      const first=points[0], last=points.at(-1), diff=last.price-first.price;
      const xy=points.map(x=>[last.ts===first.ts?180:12+336*(x.ts-first.ts)/(last.ts-first.ts),
                               high===low?68:116-96*(x.price-low)/(high-low)]);
      const line=xy.map(([x,y])=>x.toFixed(2)+","+y.toFixed(2)).join(" ");
      const change=prices.length===1?"Одне спостереження":!diff?"Ціна не змінилася":
        (diff>0?"↑ +":"↓ −")+money(Math.abs(diff))+" за період";
      stats.innerHTML=`<div class="priceMetrics">
          <div>Остання ціна<b>${money(last.price)}</b></div>
          <div>Мінімум<b>${money(low)}</b></div>
          <div>Максимум<b>${money(high)}</b></div>
        </div>
        <div class="priceChange ${diff>0?"unavailable":diff<0?"kGood":""}">${change}</div>
        <div class="pricePanel">
          <div class="priceReadout"><small></small><b></b></div>
          <svg viewBox="0 0 360 140" role="slider" tabindex="0" aria-label="Ціна за датою" aria-valuemin="1" aria-valuemax="${points.length}">
            <defs><linearGradient id="priceFill" x1="0" y1="0" x2="0" y2="1">
             <stop offset="0%" stop-color="currentColor" stop-opacity=".24"/><stop offset="100%" stop-color="currentColor" stop-opacity="0"/>
            </linearGradient></defs>
            ${[20,68,116].map(v=>`<path d="M12 ${v}H348" stroke="currentColor" stroke-opacity=".18" stroke-dasharray="3 4"/>`).join("")}
            ${points.length>1?`<polygon points="12,134 ${line} 348,134" fill="url(#priceFill)"/>
              <polyline points="${line}" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/>`:""}
            ${xy.length<35?xy.map(([x,y])=>`<circle cx="${x}" cy="${y}" r="3.4" fill="currentColor"/>`).join(""):""}
            <line class="priceCursor" y1="6" y2="132" stroke="currentColor" stroke-dasharray="4 3" stroke-opacity=".75"/>
            <circle class="priceDot" r="6" fill="currentColor" stroke-width="2.5" stroke="var(--card)"/>
          </svg>
          <div class="priceAxis"><small>${shortDate(first.ts)}</small>
             <small>${points.length===1?"":shortDate(last.ts)}</small></div>
        </div>
        ${points.length>1?'<p class="u chartHelp">Торкніться графіка, щоб перевірити ціну на дату.</p>':""}
        ${raised||p.old?`<p class="priceNote">${raised?"За 14 днів перед акцією звичайна ціна зросла.":"Зростання перед акцією не підтверджено. Спостережень може бути замало."}</p>`:""}
        <details><summary>Усі спостереження · ${points.length}</summary>
          ${[...points].reverse().map(x=>`<div class="priceObservation"><span>${date(x.ts)}${x.old?" · акція":""}</span><b>${money(x.price)}</b></div>`).join("")}
        </details>`;
      const svg=stats.querySelector("svg"),dot=svg.querySelector(".priceDot"),cursor=svg.querySelector(".priceCursor");
      let index=-1;
      function select(i){
        i=Math.max(0,Math.min(i,points.length-1));
        if(i===index)return;
        index=i;
        const [x,y]=xy[index], item=points[index];
        cursor.setAttribute("x1",x);cursor.setAttribute("x2",x);
        dot.setAttribute("cx",x);dot.setAttribute("cy",y);
        svg.setAttribute("aria-valuenow",i+1);
        svg.setAttribute("aria-valuetext",date(item.ts)+" · "+money(item.price));
        stats.querySelector(".priceReadout small").textContent=date(item.ts)+(item.old?" · акція":"");
        stats.querySelector(".priceReadout b").textContent=money(item.price);
      }
      function track(e){
        const rect=svg.getBoundingClientRect(), x=(e.clientX-rect.left)*360/rect.width;
        let left=0,right=xy.length-1;
        while(left<right){
          const mid=(left+right)>>1;
          if(x>(xy[mid][0]+xy[mid+1][0])/2)left=mid+1;else right=mid;
        }
        select(left);
      }
      svg.onpointerdown=e=>{svg.setPointerCapture(e.pointerId);track(e)};
      svg.onpointermove=e=>{if(e.pointerType==="mouse"||svg.hasPointerCapture(e.pointerId))track(e)};
      svg.onkeydown=e=>{
        const keys={ArrowLeft:index-1,ArrowRight:index+1,Home:0,End:xy.length-1};
        if(Object.hasOwn(keys,e.key)){e.preventDefault();select(keys[e.key])}
      };
      select(points.length-1);
    }
    draw(90);
  }catch{if(n===chartSeq)stats.textContent="Не вдалося отримати історію. Спробуйте ще раз."}
}
