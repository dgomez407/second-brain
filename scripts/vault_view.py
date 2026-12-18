"""A self-contained, network-disabled, read-only snapshot."""
import json


def render(command, data):
    title = "Knowledge map" if command == "graph" else "Weekly overview"
    payload = json.dumps(data, ensure_ascii=True).replace("<", "\\u003c")
    return HTML.replace("@TITLE@", title).replace("@DATA@", payload)


HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>@TITLE@ · Second Brain</title>
<style>
*{box-sizing:border-box}body{margin:auto;padding:4vw;max-width:1440px;background:#f4f5ef;color:#183934;
font:16px/1.55 system-ui,sans-serif}header,.tools{display:flex;gap:12px;align-items:center;flex-wrap:wrap}
header{justify-content:space-between;border-bottom:1px solid #adc4b9;padding-bottom:14px}
small,summary{font-weight:650;letter-spacing:.05em}h1,h2{font:normal clamp(32px,5vw,60px)/1.1 Georgia;margin:28px 0}
h2{font-size:28px}input,select,button,details,.canvas,aside{color:inherit;background:white;
border:1px solid #ccdad3;border-radius:10px;font:inherit;padding:10px;max-width:100%}
button,summary,circle{cursor:pointer}button:hover,button:focus-visible{background:#def2ea}
#cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(265px,100%),1fr));gap:12px}
details{align-self:start;padding:16px;overflow-wrap:anywhere;max-height:340px;overflow:auto}
summary{color:#126455}p{margin:12px 0;white-space:pre-wrap}
.map{display:grid;grid-template-columns:3fr minmax(240px,1fr);gap:14px;margin-top:14px}
.canvas{overflow:auto;background:radial-gradient(#dce7df 1px,white 1px);background-size:18px 18px}
svg{display:block;width:100%;min-width:520px}aside{max-height:650px;overflow:auto}
aside button{display:block;text-align:left;width:100%;margin:4px 0;border:0;overflow-wrap:anywhere}
text{font:13px system-ui;fill:#163d37;paint-order:stroke;stroke:white;stroke-width:4px;pointer-events:none}
@media(max-width:760px){.map{grid-template-columns:1fr}.canvas{max-height:60vh}}
</style></head><body>
<header><small>SECOND BRAIN / LOCAL SNAPSHOT</small><span id="date"></span></header>
<h1>@TITLE@</h1><section id="cards"></section>
<h2 id="heading">Connections</h2>
<div class="tools"><input type="search" id="q" aria-label="Search pages" placeholder="Find a page or tag">
<select id="group" aria-label="Cluster"><option value="">All clusters</option></select>
<select id="filter" aria-label="Filter"><option value="">All pages</option>
<option value="affected">Changed or missing evidence</option><option value="orphan">Orphans</option>
<option value="isolated">Disconnected</option><option value="hub">Multiple citations</option></select>
<button id="minus" aria-label="Zoom out">−</button><button id="plus" aria-label="Zoom in">+</button>
<button id="reset">Reset</button></div>
<div class="map"><div class="canvas"><svg viewBox="0 0 840 620" aria-label="Citation network"></svg></div>
<aside><small id="count" aria-live="polite"></small><div id="list"></div></aside></div>
<p>Size reflects incoming citations. Orange marks changed or missing evidence and affected pages.
Select a page to explore its direct links.</p>
<script type="application/json" id="data">@DATA@</script>
<script>
"use strict";
const $=id=>document.getElementById(id), data=JSON.parse($("data").textContent);
const svg=document.querySelector("svg"), nodes=data.nodes.sort((a,b)=>b.incoming-a.incoming);
const lookup=new Map(nodes.map(n=>[n.path,n]));
function add(parent,tag,text){
  const el=document.createElement(tag); el.textContent=text; parent.append(el); return el;
}
$("date").textContent=data.end ? data.start+" – "+data.end : nodes.length+" items · "+data.edges.length+" links";
if(data.end){
  for(const [key,label] of Object.entries({actions:"Priorities",queue:"Due for review",unresolved:"Open conflicts",
    source_changes:"Source changes",pending:"Pending sources",unprocessed:"Inbox",matches:"Overlap",created:"Created",updated:"Updated",
    new_sources:"New sources",ingested:"Ingested",captures:"Captured",decisions:"Decisions",timeline:"Recent history"})){
    const card=add($("cards"),"details","");
    add(card,"summary",label+" · "+data[key].length);
    card.open=key==="actions";
    for(const row of data[key]){
      const text=typeof row==="string"?row:row.left?row.kind+" · "+row.left+" ↔ "+row.right:
        row.path+" · "+(row.evidence||row.reasons.join(", "));
      add(card,"p",text);
    }
  }
}
const groups=[...new Set(nodes.map(n=>n.group))].sort();
for(const g of groups) add($("group"),"option",g).value=g;
function shape(tag,attrs){
  const el=document.createElementNS(svg.namespaceURI,tag);
  for(const [k,v] of Object.entries(attrs)) el.setAttribute(k,v);
  svg.append(el);return el;
}
let focus="",zoom=1;
const impacted=n=>n.affected.length||["changed","missing"].includes(n.state);
function draw(){
  svg.replaceChildren(); $("list").replaceChildren();
  const query=$("q").value.toLowerCase(), filter=$("filter").value;
  const adjacent=new Set([focus]);
  if(focus) for(const [a,b] of data.edges){if(a===focus) adjacent.add(b); if(b===focus) adjacent.add(a)}
  const shown=nodes.filter(n=>focus?adjacent.has(n.path):
    (!$("group").value||n.group===$("group").value)&&
    [n.path,n.title,...n.tags].some(t=>t.toLowerCase().includes(query))&&
    (!filter||(filter==="affected"?impacted(n):filter==="hub"?n.incoming>1:n[filter])));
  $("count").textContent=shown.length+" VISIBLE · BY CITATIONS";
  $("heading").textContent=focus?lookup.get(focus).title:"Connections";
  const clusters=new Map(), pos=new Map();
  for(const n of shown){
    if(!clusters.has(n.group))clusters.set(n.group,[]);
    clusters.get(n.group).push(n);
  }
  const cols=Math.ceil(Math.sqrt(clusters.size)),rows=Math.ceil(clusters.size/cols);
  let j=0;
  for(const [group,items] of clusters){
    const x=(j%cols+.5)*840/cols,y=(Math.floor(j/cols)+.5)*620/rows;
    const r=Math.min(340/cols,230/rows);
    shape("text",{x,y:y-r-12,"text-anchor":"middle"}).textContent=group.slice(0,34);
    items.forEach((n,i)=>{
      const d=r*Math.sqrt(i/items.length);
      pos.set(n.path,[x+d*Math.cos(i*2.4),y+d*Math.sin(i*2.4)]);
    });j++;
  }
  for(const [a,b] of data.edges){
    if(!pos.has(a)||!pos.has(b))continue;
    const [x1,y1]=pos.get(a),[x2,y2]=pos.get(b);
    shape("line",{x1,y1,x2,y2,stroke:"#adc4b9","stroke-width":1.5});
  }
  for(const n of shown){
    const [x,y]=pos.get(n.path);
    const fill=impacted(n)?"#c55323":"hsl("+((groups.indexOf(n.group)*71+163)%360)+" 47% 36%)";
    const dot=shape("circle",{cx:x,cy:y,r:6+Math.min(12,Math.sqrt(n.incoming)*3),fill,
      stroke:n.path===focus?"#102822":"white","stroke-width":3});
    const select=()=>{focus=focus===n.path?"":n.path;draw()};
    dot.onclick=select;
    if(shown.length<24)shape("text",{x,y:y+24,"text-anchor":"middle"}).textContent=n.title.slice(0,22);
    const btn=add($("list"),"button",n.incoming+" · "+n.path+(n.state?" · "+n.state:""));
    btn.onclick=select;
  }
}
for(const id of ["q","group","filter"]) $(id).oninput=()=>{focus="";draw()};
function scale(z){zoom=Math.max(1,Math.min(z,6));svg.style.width=zoom*100+"%"}
$("plus").onclick=()=>scale(zoom+.5); $("minus").onclick=()=>scale(zoom-.5);
$("reset").onclick=()=>{focus="";$("group").value=$("filter").value=$("q").value="";scale(1);draw()};
draw();
</script></body></html>"""
