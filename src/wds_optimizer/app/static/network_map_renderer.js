(function (global) {
"use strict";
const NS = "http://www.w3.org/2000/svg";
const colors = {junction:"#dce8f2", reservoir:"#7dd3fc", tank:"#fbbf24"};
const finite = n => typeof n === "number" && Number.isFinite(n);
function validate(payload) {
  if (!payload || payload.schema_version !== 1 || payload.coordinate_space !== "model_xy" ||
      !Array.isArray(payload.nodes) || !Array.isArray(payload.links)) throw Error("Invalid network-map schema.");
  const nodes = new Map(), links = new Map();
  payload.nodes.forEach(n => {
    if (!n || typeof n.id !== "string" || !["junction","reservoir","tank"].includes(n.kind) ||
        !finite(n.x) || !finite(n.y) || nodes.has(n.id)) throw Error("Invalid or duplicate node.");
    nodes.set(n.id,n);
  });
  payload.links.forEach(l => {
    if (!l || typeof l.id !== "string" || l.kind !== "pipe" || links.has(l.id) ||
        !nodes.has(l.source) || !nodes.has(l.target) || !Array.isArray(l.geometry) ||
        l.geometry.length < 2 || l.geometry.some(p => !Array.isArray(p) || p.length !== 2 || !finite(p[0]) || !finite(p[1])))
      throw Error("Invalid pipe geometry or endpoint.");
    links.set(l.id,l);
  });
  return {nodes,links};
}
function el(name, attrs) {
  const e=document.createElementNS(NS,name);
  Object.entries(attrs||{}).forEach(([k,v])=>e.setAttribute(k,String(v)));
  return e;
}
function valueText(v) {
  if (!v || v.status !== "available" || !finite(v.value))
    return v && v.status === "multiple_categories" ? "Multiple categories" : (v && v.status === "invalid" ? "Invalid" : "Unavailable");
  return new Intl.NumberFormat(undefined,{maximumFractionDigits:4}).format(v.value)+(v.unit ? " "+v.unit : "");
}
function colorAt(value, domain, scale) {
  const palettes = {
    Viridis: ["#440154","#3b528b","#21918c","#5ec962","#fde725"],
    RdYlGn: ["#d73027","#fee08b","#1a9850"],
    RdYlGn_r: ["#1a9850","#fee08b","#d73027"]
  };
  const stops=palettes[scale]||palettes.Viridis;
  const low=Array.isArray(domain)&&finite(domain[0])?domain[0]:0;
  const high=Array.isArray(domain)&&finite(domain[1])&&domain[1]>low?domain[1]:low+1;
  const t=Math.max(0,Math.min(1,(value-low)/(high-low)))*(stops.length-1);
  const i=Math.min(stops.length-2,Math.floor(t)),f=t-i;
  const rgb=hex=>[1,3,5].map(offset=>parseInt(hex.slice(offset,offset+2),16));
  const a=rgb(stops[i]),b=rgb(stops[i+1]);
  return "rgb("+a.map((v,j)=>Math.round(v+(b[j]-v)*f)).join(",")+")";
}
function availableValue(value) {
  return value&&value.status==="available"&&finite(value.value)?value.value:null;
}
function mount(root,payload,options={}) {
  const onSelection=typeof options.onSelection==="function"?options.onSelection:()=>{};
  if (!(root instanceof Element)) throw TypeError("mount target must be an element");
  const index=validate(payload);
  root.replaceChildren();
  const shell=document.createElement("section");
  shell.className="wds-map";
  shell.innerHTML='<header class="wds-map__toolbar"><div><strong>Network map</strong> <span class="wds-map__meta"></span></div><div class="wds-map__actions"><button data-action="fit">Fit</button><button data-action="reset">Reset</button><button data-action="clear">Clear selection</button></div></header><div class="wds-map__legend" aria-live="polite"></div><div class="wds-map__workspace"><div class="wds-map__canvas"><svg class="wds-map__svg" role="img" aria-label="Water distribution network schematic"></svg><div class="wds-map__empty" hidden>No elements with valid coordinates.</div></div><aside class="wds-map__inspector" aria-live="polite"><h3>Inspector</h3><p class="wds-map__hint">Select a node or pipe to inspect its properties.</p><div class="wds-map__details"></div></aside></div><footer class="wds-map__footer"></footer>';
  root.append(shell);
  const svg=shell.querySelector("svg"), scene=el("g");
  svg.append(scene);
  const hint=shell.querySelector(".wds-map__hint"), details=shell.querySelector(".wds-map__details");
  const points=[];
  payload.nodes.forEach(n=>points.push([n.x,n.y]));
  payload.links.forEach(l=>l.geometry.forEach(p=>points.push(p)));
  const elements=new Map();
  let selected=null, view=null, drag=null, moved=false;
  function applyView(){if(view) svg.setAttribute("viewBox",[view.x,view.y,view.width,view.height].join(" "));}
  function fit(){
    if(!points.length){svg.hidden=true;shell.querySelector(".wds-map__empty").hidden=false;return;}
    let minX=Infinity,maxX=-Infinity,minY=Infinity,maxY=-Infinity;
    points.forEach(([x,y])=>{minX=Math.min(minX,x);maxX=Math.max(maxX,x);minY=Math.min(minY,y);maxY=Math.max(maxY,y);});
    const span=Math.max(maxX-minX,maxY-minY,1),pad=span*.08+1;
    minX-=pad;maxX+=pad;minY-=pad;maxY+=pad;
    view={x:minX,y:-maxY,width:maxX-minX,height:maxY-minY};applyView();
  }
  function inspect(kind,id,notify=true){
    const key=kind+":"+id;
    if(!elements.has(key))return false;
    if(selected===key)return true;
    if(selected&&elements.has(selected))elements.get(selected).classList.remove("is-selected");
    selected=key;elements.get(key).classList.add("is-selected");
    const record=kind==="node"?index.nodes.get(id):index.links.get(id);
    hint.hidden=true;details.replaceChildren();
    const title=document.createElement("div");title.className="wds-map__selected-name";title.textContent=record.label||record.id;details.append(title);
    const rows=[];
    if(kind==="link"){rows.push(["Type","Pipe"],["From",record.source],["To",record.target]);}
    else rows.push(["Type",record.kind]);
    Object.entries(record.model||{}).forEach(([k,v])=>rows.push([k.replaceAll("_"," "),v&&typeof v==="object"&&"status" in v?valueText(v):String(v)]));
    Object.entries(record.run||{}).forEach(([k,v])=>rows.push([k.replaceAll("_"," "),valueText(v)]));
    const dl=document.createElement("dl");
    rows.forEach(([k,v])=>{const dt=document.createElement("dt"),dd=document.createElement("dd");dt.textContent=k;dd.textContent=v;dl.append(dt,dd);});
    details.append(dl);
    if(notify)onSelection({kind,id});
    return true;
  }
  function clear(notify=true){
    const hadSelection=selected!==null;
    if(selected&&elements.has(selected))elements.get(selected).classList.remove("is-selected");
    selected=null;hint.hidden=false;details.replaceChildren();
    if(hadSelection&&notify)onSelection(null);
  }
  function setSelection(kind,id){return inspect(kind,id);}
  function focusSelection(kind,id){
    const key=kind+":"+id;
    if(!elements.has(key))return false;
    if(!view){fit();return true;}
    const record=kind==="node"?index.nodes.get(id):index.links.get(id);
    let x,y;
    if(kind==="node"){x=record.x;y=-record.y;}
    else {
      const points=record.geometry;
      const point=points[Math.floor((points.length-1)/2)];
      x=point[0];y=-point[1];
    }
    const marginX=view.width*.08,marginY=view.height*.08;
    const inside=x>=view.x+marginX&&x<=view.x+view.width-marginX&&
      y>=view.y+marginY&&y<=view.y+view.height-marginY;
    if(!inside){view={...view,x:x-view.width/2,y:y-view.height/2};applyView();}
    return true;
  }
  payload.links.forEach(link=>{
    const fixed=link.model&&link.model.design_status==="fixed";
    const group=el("g",{class:"wds-map__link"+(fixed?" is-fixed":""),"data-kind":"link","data-id":link.id});
    const d=link.geometry.map((p,i)=>(i?"L":"M")+p[0]+" "+(-p[1])).join(" ");
    const visible=el("path",{d,class:"wds-map__pipe-visible"});
    const hit=el("path",{d,class:"wds-map__pipe-hit","data-kind":"link","data-id":link.id});
    const title=el("title");title.textContent=link.label||link.id;group.append(visible,hit,title);scene.append(group);elements.set("link:"+link.id,group);
  });
  payload.nodes.forEach(node=>{
    const group=el("g",{class:"wds-map__node","data-kind":"node","data-id":node.id}),x=node.x,y=-node.y;
    let shape;
    if(node.kind==="tank")shape=el("rect",{x:x-5,y:y-5,width:10,height:10,rx:1});
    else if(node.kind==="reservoir")shape=el("polygon",{points:[[x,y-6],[x+6,y],[x,y+6],[x-6,y]].map(p=>p.join(",")).join(" ")});
    else shape=el("circle",{cx:x,cy:y,r:3.2});
    shape.setAttribute("class","wds-map__node-shape");shape.setAttribute("fill",colors[node.kind]);
    const hit=el("circle",{cx:x,cy:y,r:8,class:"wds-map__node-hit","data-kind":"node","data-id":node.id});
    const label=el("text",{x:x+7,y:y-7,class:"wds-map__node-label"});label.textContent=node.label||node.id;
    const title=el("title");title.textContent=node.label||node.id;group.append(hit,shape,label,title);scene.append(group);elements.set("node:"+node.id,group);
  });
  const visual=payload.visualization||{mode:"preview"};
  function paintVisualization(){
    const mode=visual.mode||"preview", variable=visual.variable, unit=visual.unit||"";
    const constraints=visual.constraints||{}, domain=visual.color_domain;
    elements.forEach((group,key)=>{
      const parts=key.split(":");const kind=parts[0],id=parts.slice(1).join(":");
      const record=kind==="node"?index.nodes.get(id):index.links.get(id);
      const datum=kind==="node"?(record.run||{}).pressure:
        mode==="velocity"?(record.run||{}).velocity:
        mode==="diameter"?(record.run||{}).solution_diameter:null;
      const shape=kind==="node"?group.querySelector(".wds-map__node-shape"):group.querySelector(".wds-map__pipe-visible");
      const applies=(mode==="pressure"&&kind==="node"&&record.kind==="junction")||
        ((mode==="velocity"||mode==="diameter")&&kind==="link");
      const value=applies?availableValue(datum):null;
      let color="#aeb9c4";
      if(value!==null){
        const lower=mode==="pressure"?constraints.pmin:constraints.vmin;
        const upper=mode==="pressure"?constraints.pmax:constraints.vmax;
        if((lower&&value<lower.value)||(upper&&value>upper.value))color="#d73027";
        else if(lower||upper){
          const lo=lower?lower.value:domain[0],hi=upper?upper.value:domain[1];
          const span=Math.max(1e-12,hi-lo);
          color=colorAt(Math.max(0,Math.min(1,(value-lo)/span)),[0,1],"RdYlGn");
        } else color=colorAt(value,domain,visual.color_scale);
      }
      if(shape){
        if(kind==="node")shape.style.fill=applies?color:"#dce8f2";
        else shape.style.stroke=applies?color:"#8395a7";
      }
      group.dataset.valueState=applies?(value===null?(datum&&datum.status||"missing"):"available"):"not_applicable";
    });
    const legend=shell.querySelector(".wds-map__legend");legend.replaceChildren();
    const title=document.createElement("strong");
    title.textContent=mode==="preview"?"Preview":(mode==="diameter"?"Optimized diameter":(variable||mode).replaceAll("_"," "))+" · "+unit;
    legend.append(title);
    if(mode!=="preview"){
      const active=Object.entries(constraints).filter(([,v])=>v!==null);
      const bar=document.createElement("span");bar.className="wds-map__legend-bar";
      bar.style.background=visual.color_scale==="Viridis"
        ?"linear-gradient(90deg,#440154,#3b528b,#21918c,#5ec962,#fde725)"
        :(active.length||visual.color_scale==="RdYlGn"
          ?"linear-gradient(90deg,#d73027,#fee08b,#1a9850)"
          :"linear-gradient(90deg,#1a9850,#fee08b,#d73027)");
      legend.append(bar);
      const range=document.createElement("span");range.className="wds-map__legend-range";
      range.textContent=Array.isArray(domain)?domain[0]+" – "+domain[1]+" "+unit:"No available range";
      legend.append(range);
      if(active.length){
        const limits=document.createElement("span");limits.className="wds-map__legend-limits";
        limits.textContent=active.map(([k,v])=>k+" "+v.value+" "+(v.unit||unit)).join(" · ");
        legend.append(limits);
      }
      const missing=document.createElement("span");missing.className="wds-map__legend-missing";
      missing.textContent="Grey: unavailable · Red: outside active constraints";
      legend.append(missing);
    } else {
      const note=document.createElement("span");note.textContent="Neutral schematic · model-space XY";
      legend.append(note);
    }
  }
  paintVisualization();
  svg.addEventListener("pointerdown",event=>{
    if(event.button!==0||!view)return;
    const target=event.target.closest("[data-kind][data-id]");
    const selection=target&&svg.contains(target)?{kind:target.dataset.kind,id:target.dataset.id}:null;
    drag={id:event.pointerId,x:event.clientX,y:event.clientY,view:Object.assign({},view),selection};
    moved=false;
    svg.setPointerCapture(event.pointerId);
  });
  svg.addEventListener("pointermove",event=>{
    if(!drag||drag.id!==event.pointerId)return;
    const r=svg.getBoundingClientRect(),dx=(event.clientX-drag.x)*drag.view.width/r.width,dy=(event.clientY-drag.y)*drag.view.height/r.height;
    if(Math.abs(dx)+Math.abs(dy)>.003*Math.max(drag.view.width,drag.view.height))moved=true;
    if(moved){view=Object.assign({},drag.view,{x:drag.view.x-dx,y:drag.view.y-dy});applyView();}
  });
  svg.addEventListener("pointerup",event=>{
    if(!drag||drag.id!==event.pointerId)return;
    const selection=drag.selection;
    const shouldSelect=!moved&&selection;
    drag=null;
    moved=false;
    if(shouldSelect)inspect(selection.kind,selection.id);
  });
  svg.addEventListener("pointercancel",event=>{
    if(drag&&drag.id===event.pointerId)drag=null;
    moved=false;
  });
  svg.addEventListener("wheel",event=>{
    if(!view)return;event.preventDefault();const r=svg.getBoundingClientRect(),px=(event.clientX-r.left)/r.width,py=(event.clientY-r.top)/r.height;
    const f=Math.exp(Math.max(-1,Math.min(1,event.deltaY*.0015))),w=Math.max(1e-6,Math.min(1e12,view.width*f)),h=Math.max(1e-6,Math.min(1e12,view.height*f));
    view={x:view.x+(view.width-w)*px,y:view.y+(view.height-h)*py,width:w,height:h};applyView();
  },{passive:false});
  shell.addEventListener("click",event=>{
    const b=event.target.closest("[data-action]");if(!b)return;
    if(b.dataset.action==="fit"||b.dataset.action==="reset")fit();
    if(b.dataset.action==="clear")clear();
  });
  shell.querySelector(".wds-map__meta").textContent=payload.nodes.length+" nodes · "+payload.links.length+" pipes";
  shell.querySelector(".wds-map__footer").textContent="Coordinate space: model XY · Schema "+payload.schema_version+" · "+((payload.diagnostics||[]).length)+" diagnostics";
  fit();
  return {getSelection:()=>selected,setSelection,focusSelection,clearSelection:clear,fit,destroy:()=>root.replaceChildren()};
}
global.WDSNetworkMap=Object.freeze({mount,validatePayload:validate});
})(window);
