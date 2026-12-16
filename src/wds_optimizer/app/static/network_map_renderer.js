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
function mount(root,payload) {
  if (!(root instanceof Element)) throw TypeError("mount target must be an element");
  const index=validate(payload);
  root.replaceChildren();
  const shell=document.createElement("section");
  shell.className="wds-map";
  shell.innerHTML='<header class="wds-map__toolbar"><div><strong>Network map</strong> <span class="wds-map__meta"></span></div><div class="wds-map__actions"><button data-action="fit">Fit</button><button data-action="reset">Reset</button><button data-action="clear">Clear selection</button></div></header><div class="wds-map__workspace"><div class="wds-map__canvas"><svg class="wds-map__svg" role="img" aria-label="Water distribution network schematic"></svg><div class="wds-map__empty" hidden>No elements with valid coordinates.</div></div><aside class="wds-map__inspector" aria-live="polite"><h3>Inspector</h3><p class="wds-map__hint">Select a node or pipe to inspect its properties.</p><div class="wds-map__details"></div></aside></div><footer class="wds-map__footer"></footer>';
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
    const xs=points.map(p=>p[0]),ys=points.map(p=>p[1]),span=Math.max(Math.max(...xs)-Math.min(...xs),Math.max(...ys)-Math.min(...ys),1),pad=span*.08+1;
    const minX=Math.min(...xs)-pad,maxX=Math.max(...xs)+pad,minY=Math.min(...ys)-pad,maxY=Math.max(...ys)+pad;
    view={x:minX,y:-maxY,width:maxX-minX,height:maxY-minY};applyView();
  }
  function inspect(kind,id){
    const key=kind+":"+id;if(selected===key)return;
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
  }
  function clear(){if(selected&&elements.has(selected))elements.get(selected).classList.remove("is-selected");selected=null;hint.hidden=false;details.replaceChildren();}
  payload.links.forEach(link=>{
    const group=el("g",{class:"wds-map__link","data-kind":"link","data-id":link.id});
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
  return {getSelection:()=>selected,clearSelection:clear,fit,destroy:()=>root.replaceChildren()};
}
global.WDSNetworkMap=Object.freeze({mount,validatePayload:validate});
})(window);
