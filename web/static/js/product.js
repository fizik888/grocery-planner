// The catalog works immediately, the optional details are loaded on the first click.
const openProduct = (()=>{
  const dialog=$("#productCard"), notice=$("#productNotice"), facts=$("#productFacts");
  const picture=$("#productMain"), thumbs=$("#productThumbs"), recipes=$("#productRecipes");
  let request;
  const zoom=$("#productZoom");
  picture.onclick=()=>{
    const img=picture.querySelector("img");
    if(!img)return;
    zoom.querySelector(".dialogBody").replaceChildren(img.cloneNode());
    zoom.showModal();
    const scroller=zoom.querySelector(".dialogBody");
    scroller.scrollTop=0;scroller.scrollLeft=Math.max(0,(scroller.scrollWidth-scroller.clientWidth)/2);
  };
  dialog.addEventListener("close",()=>{request?.abort();request=null});
  function gallery(p,images){
    if(!images?.length)images=p.img?[p.img]:[];
    let selected=0;
    const show=i=>{
      selected=i;
      picture.innerHTML=productPhoto(images[i]);
      const image=picture.querySelector("img");
      picture.disabled=!image;
      if(image){
        picture.insertAdjacentHTML("beforeend",'<svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="6.5"/><path d="m15 15 6 6M7 10h6m-3-3v6"/></svg>');
        image.alt=p.title;
        image.onerror=()=>{
          if(i===0&&p.img&&p.img!==images[i])picture.innerHTML=productPhoto(p.img);
          else {picture.innerHTML=noPhoto;picture.disabled=true}
        };
      }
      [...thumbs.children].forEach((b,n)=>b.setAttribute("aria-pressed",n===i));
    };
    thumbs.replaceChildren();
    thumbs.hidden=images.length<2;
    if(!thumbs.hidden)images.forEach((url,i)=>{
      const b=document.createElement("button");
      b.setAttribute("aria-label","Фото "+(i+1)+" з "+images.length);
      b.innerHTML=productPhoto(url.replace("/600x600/","/300x300/"),true);
      b.onclick=()=>show(i);
      thumbs.append(b);
    });
    thumbs.scrollLeft=0;
    let start;
    picture.ontouchstart=e=>{start=e.touches.length===1?e.touches[0]:null};
    picture.ontouchend=e=>{
      if(!start||images.length<2)return;
      const dx=e.changedTouches[0].clientX-start.clientX, dy=e.changedTouches[0].clientY-start.clientY;
      if(Math.abs(dx)>44&&Math.abs(dx)>Math.abs(dy)*1.5){
        if(e.cancelable)e.preventDefault();
        show((selected+(dx<0?1:-1)+images.length)%images.length);
      }
      start=null;
    };
    show(0);
  }
  function details(d){
    const groups=d.groups.map(g=>{
      const prose=["description","composition","ingredients"].includes(g.key);
      const body=prose?g.rows.map(([k,v])=>`<p>${g.rows.length>1&&k?"<strong>"+esc(k)+"</strong> ":""}${esc(v)}</p>`).join(""):
        `<dl>${g.rows.map(([k,v])=>`<div><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl>`;
      return `<section class="factGroup ${g.key==="nutrient"?"nutrition":""}"><h3>${esc(g.title)}</h3>${body}</section>`;
    });
    if(d.sku||d.codes.length){
      groups.push(`<details class="productCodes"><summary>Артикул і штрихкоди</summary>${d.sku?"<p>Артикул "+esc(d.sku)+"</p>":""}${d.codes.map(x=>"<code>"+esc(x)+"</code>").join("")}</details>`);
    }
    facts.innerHTML=groups.join("");
  }
  function meta(p,d){
    const tags=[d?.brand,p.weighted?"":d?.ratio||packLabel(p)].filter(Boolean);
    if(d?.reviews&&d.rating)tags.push("★ "+f1(d.rating)+" ("+d.reviews+")");
    $("#productMeta").textContent=tags.join(" · ");
  }
  function unavailable(p){
    notice.textContent="Не вдалося завантажити деталі із Сільпо. ";
    const retry=document.createElement("button");
    retry.textContent="Спробувати ще";
    retry.onclick=()=>load(p);
    notice.append(retry);
  }
  async function load(p){
    request?.abort();
    const current=request=new AbortController();
    const timer=setTimeout(()=>current.abort(),10000);
    notice.textContent="Завантажуємо дані з Сільпо…";
    try{
      const params=new URLSearchParams({branch:p.branch,id:p.id});
      const response=await fetch("/api/product?"+params,{cache:"no-store",signal:current.signal});
      if(!response.ok)throw Error();
      const {detail:d,ingredient}=await response.json();
      if(current!==request||!dialog.open)return;
      if(ingredient){
        recipes.hidden=false;
        recipes.onclick=()=>kitchen.openIngredient(ingredient);
      }
      if(!d)return unavailable(p);
      const notes=[];
      if(d.stale)notes.push("Збережені дані Сільпо від "+new Date(d.fetched*1000).toLocaleString("uk-UA")+".");
      else{
        if(d.price>0&&Math.abs(d.price-p.price)>.004)
          notes.push("У Сільпо вже "+money(d.price)+". У кошику діє ціна останнього оновлення каталогу.");
        if(d.stock!=null&&p.stock!=null&&(p.stock===0)!==(d.stock===0))
          notes.push(d.stock===0?"За даними Сільпо товару вже немає.":"Товар знову є у Сільпо. Оновіть каталог.");
      }
      notice.textContent=notes.join(" ");
      gallery(p,d.images);meta(p,d);details(d);
    }catch{
      if(current===request&&dialog.open)unavailable(p);
    }finally{clearTimeout(timer)}
  }
  return p=>{
    $("#productSection").textContent=p.cat;
    $("#productName").textContent=p.title;
    $("#productExternal").href="https://silpo.ua/product/"+encodeURIComponent(p.slug);
    $("#productChart").onclick=()=>showHistory(p);
    recipes.hidden=true;
    facts.replaceChildren();
    gallery(p);meta(p);
    $("#productPrice").innerHTML=`<strong>${money(p.price)}</strong>${p.weighted&&p.ratio?" / "+esc(p.ratio):""}${p.old?"<del>"+money(p.old)+"</del>":""}`;
    $("#productUnits").textContent=[unitLine(p),p.until?"Акція до "+dm(p.until):""].filter(Boolean).join(" · ");
    $("#productStock").textContent=p.stock===0?"Немає в наявності":p.stock>0?"У наявності · "+f1(p.stock)+(p.weighted?" кг":" шт."):"";
    $("#productStock").classList.toggle("absent",p.stock===0);
    if(!dialog.open)dialog.showModal();
    $("#productScroll").scrollTop=0;
    load(p);
  };
})();
