const $ = (id) => document.getElementById(id);
const NS="http://www.w3.org/2000/svg";
const TYPE_NAMES={paper:"论文",topic:"研究主题",code:"代码仓库",dataset:"数据集"};
const COLORS={paper:"#3978d4",topic:"#7b8798",code:"#159568",dataset:"#c18a36"};
const RELATIONS={about_topic:"研究主题",has_code:"关联代码库",uses_dataset:"关联数据集"};
let data={nodes:[],edges:[]},view={x:0,y:0,scale:1},selected=null,frameId=0;
let focusLayout=()=>{},fitCurrentGraph=()=>{};
const enabled=new Set(Object.keys(TYPE_NAMES));
const nodeEls=new Map(),edgeEls=[];
function el(tag,attrs={}){const x=document.createElementNS(NS,tag);for(const [k,v] of Object.entries(attrs))x.setAttribute(k,String(v));return x;}
function makeLink(url,label){const a=document.createElement("a");a.href=url;a.textContent=label;if(/^https?:\/\//i.test(url)){a.target="_blank";a.rel="noopener";}return a;}
function radius(n){return n.type==="paper"?10:Math.max(8,Math.min(15,8+Math.sqrt(n.degree||1)));}
function detail(n){
 const changed=selected!==n.id;
 selected=n.id;const p=$("graphDetail");p.replaceChildren();const h=document.createElement("strong");h.textContent=n.name||n.id;p.append(h);
 const t=document.createElement("span");t.textContent=" · "+(TYPE_NAMES[n.type]||n.type);p.append(t);
 if(n.metadata&&n.metadata.evidence){const e=document.createElement("p");e.textContent="证据："+n.metadata.evidence;p.append(e);}
 if(n.type==="paper"){const id=n.metadata?.arxiv_id||n.id.replace(/^paper:/,"");p.append(makeLink("/library/papers/"+encodeURIComponent(id),"打开论文详情"));}
 else if(n.url&&/^https?:\/\//i.test(n.url))p.append(makeLink(n.url,"打开资源链接"));
 const edges=data.edges.filter(e=>e.source_id===n.id||e.target_id===n.id),title=document.createElement("div");title.className="graph-related-title";title.textContent="直接关联（"+edges.length+"）";p.append(title);
 const byId=new Map(data.nodes.map(x=>[x.id,x])),ul=document.createElement("ul");ul.className="graph-related-list";
 for(const e of edges.slice(0,50)){const other=byId.get(e.source_id===n.id?e.target_id:e.source_id);if(!other)continue;const li=document.createElement("li");li.textContent=(RELATIONS[e.relation]||e.relation)+" · "+(TYPE_NAMES[other.type]||other.type)+"："+other.name;ul.append(li);}
 if(edges.length)p.append(ul);else{const empty=document.createElement("p");empty.textContent="当前节点没有其他关联。";p.append(empty);}
 for(const g of nodeEls.values())g.classList.toggle("selected",g.dataset.nodeId===selected);
 if(changed)focusLayout(n.id);
}
function setView(){const g=$("graphViewport");if(g)g.setAttribute("transform","translate("+view.x+" "+view.y+") scale("+view.scale+")");}
function zoomAt(x,y,factor){const next=Math.max(.25,Math.min(3.5,view.scale*factor));const ratio=next/view.scale;view.x=x-(x-view.x)*ratio;view.y=y-(y-view.y)*ratio;view.scale=next;setView();}
function svgPoint(svg,clientX,clientY){const p=svg.createSVGPoint();p.x=clientX;p.y=clientY;return p.matrixTransform(svg.getScreenCTM().inverse());}
function render(){
 const q=$("graphSearch").value.trim().toLocaleLowerCase();let nodes=data.nodes.filter(n=>enabled.has(n.type));
 if(q){const hits=new Set(nodes.filter(n=>(n.name||"").toLocaleLowerCase().includes(q)||(n.id||"").toLocaleLowerCase().includes(q)).map(n=>n.id)),keep=new Set(hits);for(const e of data.edges){if(hits.has(e.source_id))keep.add(e.target_id);if(hits.has(e.target_id))keep.add(e.source_id);}nodes=nodes.filter(n=>keep.has(n.id));}
 const allDegree=new Map();for(const e of data.edges){allDegree.set(e.source_id,(allDegree.get(e.source_id)||0)+1);allDegree.set(e.target_id,(allDegree.get(e.target_id)||0)+1);}
 const caps={paper:140,topic:170,code:55,dataset:55},limited=[];
 for(const type of Object.keys(TYPE_NAMES)){limited.push(...nodes.filter(n=>n.type===type).sort((a,b)=>(allDegree.get(b.id)||0)-(allDegree.get(a.id)||0)).slice(0,caps[type]));}
 nodes=limited;
 const ids=new Set(nodes.map(n=>n.id)),edges=data.edges.filter(e=>ids.has(e.source_id)&&ids.has(e.target_id));
 const canvas=$("graphCanvas");canvas.replaceChildren();nodeEls.clear();edgeEls.length=0;
 if(!nodes.length){const empty=document.createElement("div");empty.className="empty";empty.textContent="没有匹配的节点。可调整搜索词或节点类型筛选。";canvas.append(empty);$("graphCounts").textContent="0 个节点";return;}
 const W=1400,H=950,svg=el("svg",{viewBox:"0 0 "+W+" "+H,role:"img","aria-label":"可拖拽、缩放和平移的力导向知识图谱"}),defs=el("defs");
 for(const [type,color] of Object.entries(COLORS)){const m=el("marker",{id:"arrow-"+type,viewBox:"0 0 10 10",refX:"9",refY:"5",markerWidth:"5",markerHeight:"5",orient:"auto"});m.append(el("path",{d:"M0 0 L10 5 L0 10z",fill:color}));defs.append(m);}svg.append(defs);
 const viewport=el("g",{id:"graphViewport"}),edgeLayer=el("g"),nodeLayer=el("g");viewport.append(edgeLayer,nodeLayer);svg.append(viewport);
 const degree=new Map();for(const e of edges){degree.set(e.source_id,(degree.get(e.source_id)||0)+1);degree.set(e.target_id,(degree.get(e.target_id)||0)+1);}
 const positions=new Map(),byId=new Map(nodes.map(n=>[n.id,n])),golden=Math.PI*(3-Math.sqrt(5));
 nodes.forEach((n,i)=>{const angle=i*golden,r=85+Math.sqrt(i+1)*36;n.degree=degree.get(n.id)||0;positions.set(n.id,{x:W/2+Math.cos(angle)*r,y:H/2+Math.sin(angle)*r,vx:0,vy:0,fx:null,fy:null});});
 for(const e of edges){const path=el("path",{class:"kg-edge "+(byId.get(e.target_id)?.type||"topic"),"marker-end":"url(#arrow-"+(byId.get(e.target_id)?.type||"topic")+")"}),tip=el("title");tip.textContent=(RELATIONS[e.relation]||e.relation)+(e.evidence?" · "+e.evidence:"");path.append(tip);edgeLayer.append(path);edgeEls.push({path,e});}
 for(const n of nodes){const g=el("g",{class:"kg-node "+n.type,tabindex:"0",role:"button"});g.dataset.nodeId=n.id;g.append(el("circle",{r:radius(n),fill:COLORS[n.type]||"#888"}));if(n.type==="paper")g.append(el("circle",{r:radius(n)+5,class:"kg-halo"}));const label=el("text",{x:radius(n)+7,y:4});label.textContent=(n.name||n.id).length>34?(n.name||n.id).slice(0,33)+"…":(n.name||n.id);g.append(label);const tip=el("title");tip.textContent=n.name||n.id;g.append(tip);g.addEventListener("click",ev=>{if(draggedNode){ev.preventDefault();draggedNode=false;return;}detail(n);});g.addEventListener("keydown",ev=>{if(ev.key==="Enter"||ev.key===" "){ev.preventDefault();detail(n);}});nodeLayer.append(g);nodeEls.set(n.id,g);}
 let drag=null,pan=null,draggedNode=false;
 nodeLayer.addEventListener("pointerdown",ev=>{const g=ev.target.closest(".kg-node");if(!g)return;const p=positions.get(g.dataset.nodeId);if(!p)return;const point=svgPoint(svg,ev.clientX,ev.clientY);drag={p,pointer:ev.pointerId,x:point.x,y:point.y,startX:point.x,startY:point.y};draggedNode=false;p.fx=p.x;p.fy=p.y;g.setPointerCapture(ev.pointerId);if(!frameId)frameId=requestAnimationFrame(step);ev.stopPropagation();});
 nodeLayer.addEventListener("pointermove",ev=>{if(!drag||drag.pointer!==ev.pointerId)return;const point=svgPoint(svg,ev.clientX,ev.clientY);if(Math.hypot(point.x-drag.startX,point.y-drag.startY)>4)draggedNode=true;const dx=(point.x-drag.x)/view.scale,dy=(point.y-drag.y)/view.scale;drag.p.x+=dx;drag.p.y+=dy;drag.p.fx=drag.p.x;drag.p.fy=drag.p.y;drag.x=point.x;drag.y=point.y;if(!frameId)frameId=requestAnimationFrame(step);});
 const endNodeDrag=ev=>{if(drag&&drag.pointer===ev.pointerId){drag.p.fx=null;drag.p.fy=null;drag=null;if(!frameId)frameId=requestAnimationFrame(step);}};
 nodeLayer.addEventListener("pointerup",endNodeDrag);nodeLayer.addEventListener("pointercancel",endNodeDrag);
 svg.addEventListener("pointerdown",ev=>{if(ev.target.closest(".kg-node"))return;const point=svgPoint(svg,ev.clientX,ev.clientY);pan={pointer:ev.pointerId,x:point.x,y:point.y,bx:view.x,by:view.y};svg.setPointerCapture(ev.pointerId);});
 svg.addEventListener("pointermove",ev=>{if(!pan||pan.pointer!==ev.pointerId)return;const point=svgPoint(svg,ev.clientX,ev.clientY);view.x=pan.bx+point.x-pan.x;view.y=pan.by+point.y-pan.y;setView();});
 const endPan=ev=>{if(pan&&pan.pointer===ev.pointerId)pan=null;};svg.addEventListener("pointerup",endPan);svg.addEventListener("pointercancel",endPan);
 svg.addEventListener("wheel",ev=>{ev.preventDefault();const point=svgPoint(svg,ev.clientX,ev.clientY);zoomAt(point.x,point.y,ev.deltaY<0?1.12:1/1.12);},{passive:false});
 canvas.append(svg);view={x:0,y:0,scale:1};setView();
 let tick=0;function step(){const ps=[...positions.values()],alpha=Math.max(.025,1-tick/230);
  for(let i=0;i<ps.length;i++){const a=ps[i];if(a.fx!==null)continue;let fx=(W/2-a.x)*.0018,fy=(H/2-a.y)*.0018;
   for(let j=i+1;j<ps.length;j++){const b=ps[j],dx=a.x-b.x,dy=a.y-b.y,d2=dx*dx+dy*dy+1,d=Math.sqrt(d2),f=1250/d2;fx+=dx/d*f;fy+=dy/d*f;if(b.fx===null){b.vx-=dx/d*f*.025;b.vy-=dy/d*f*.025;}}
   a.vx=(a.vx+fx*alpha)*.82;a.vy=(a.vy+fy*alpha)*.82;
  }
  for(const item of edgeEls){const a=positions.get(item.e.source_id),b=positions.get(item.e.target_id);if(!a||!b)continue;const dx=b.x-a.x,dy=b.y-a.y,d=Math.sqrt(dx*dx+dy*dy)||1,f=(d-135)*.0017*alpha;if(a.fx===null){a.vx+=dx/d*f;a.vy+=dy/d*f;}if(b.fx===null){b.vx-=dx/d*f;b.vy-=dy/d*f;}}
  for(const [id,p] of positions){if(p.fx===null){p.x+=p.vx;p.y+=p.vy;}else{p.x=p.fx;p.y=p.fy;}nodeEls.get(id).setAttribute("transform","translate("+p.x+" "+p.y+")");}
  for(const item of edgeEls){const a=positions.get(item.e.source_id),b=positions.get(item.e.target_id);if(!a||!b)continue;const dx=b.x-a.x,dy=b.y-a.y,d=Math.sqrt(dx*dx+dy*dy)||1,ra=radius(byId.get(item.e.source_id)),rb=radius(byId.get(item.e.target_id));item.path.setAttribute("d","M"+(a.x+dx/d*ra)+" "+(a.y+dy/d*ra)+" L"+(b.x-dx/d*rb)+" "+(b.y-dy/d*rb));}
  tick++;if(tick<230||drag)frameId=requestAnimationFrame(step);else frameId=0;
 }
 focusLayout=(nodeId)=>{
  const root=positions.get(nodeId);if(!root)return;
  for(const p of positions.values()){p.fx=null;p.fy=null;p.vx=0;p.vy=0;}
  const adjacency=new Map(nodes.map(n=>[n.id,[]]));
  for(const edge of edges){adjacency.get(edge.source_id)?.push(edge.target_id);adjacency.get(edge.target_id)?.push(edge.source_id);}
  const levels=new Map([[nodeId,0]]),queue=[nodeId];
  for(let qi=0;qi<queue.length;qi++){const id=queue[qi];for(const next of adjacency.get(id)||[]){if(!levels.has(next)){levels.set(next,levels.get(id)+1);queue.push(next);}}}
  const rings=new Map();for(const n of nodes){if(n.id===nodeId)continue;const level=levels.get(n.id)??4;if(!rings.has(level))rings.set(level,[]);rings.get(level).push(n.id);}
  for(const [level,idsInRing] of rings){const r=135+Math.min(level,4)*145;idsInRing.forEach((id,i)=>{const angle=(2*Math.PI*i/idsInRing.length)+(level%2)*.22,p=positions.get(id);p.x=W/2+Math.cos(angle)*r;p.y=H/2+Math.sin(angle)*r;});}
  root.x=W/2;root.y=H/2;root.fx=W/2;root.fy=H/2;
  view.x=W/2*(1-view.scale);view.y=H/2*(1-view.scale);setView();
  tick=0;if(frameId)cancelAnimationFrame(frameId);frameId=requestAnimationFrame(step);
 };
 fitCurrentGraph=()=>{
  const ps=[...positions.values()];if(!ps.length)return;
  const minX=Math.min(...ps.map(p=>p.x)),maxX=Math.max(...ps.map(p=>p.x)),minY=Math.min(...ps.map(p=>p.y)),maxY=Math.max(...ps.map(p=>p.y));
  const bw=Math.max(1,maxX-minX),bh=Math.max(1,maxY-minY),scale=Math.max(.25,Math.min(1.8,Math.min(W*.88/bw,H*.86/bh)));
  view.scale=scale;view.x=W/2-(minX+maxX)/2*scale;view.y=H/2-(minY+maxY)/2*scale;setView();
 };
 if(frameId)cancelAnimationFrame(frameId);frameId=requestAnimationFrame(step);
 $("graphCounts").textContent=nodes.length+" 个节点 · "+edges.length+" 条关系"+(data.truncated?" · 数据已截断":"");if(selected&&byId.has(selected))detail(byId.get(selected));
}
async function load(){try{const r=await fetch("/api/public/knowledge-graph?limit=300",{cache:"no-store"});if(!r.ok)throw Error("图谱数据加载失败");data=await r.json();const counts=data.counts_by_type||{};for(const type of Object.keys(TYPE_NAMES)){const c=$("count-"+type);if(c)c.textContent=counts[type]||0;}render();}catch(e){$("graphCanvas").textContent=e.message;$("graphCounts").textContent="加载失败";}}
$("graphSearch").addEventListener("input",render);
$("graphReset").addEventListener("click",()=>{$("graphSearch").value="";for(const t of Object.keys(TYPE_NAMES)){enabled.add(t);const c=$("filter-"+t);if(c)c.checked=true;}render();});
for(const type of Object.keys(TYPE_NAMES)){const c=$("filter-"+type);if(c)c.addEventListener("change",()=>{if(c.checked)enabled.add(type);else enabled.delete(type);render();});}
$("graphFit").addEventListener("click",()=>fitCurrentGraph());
$("graphZoomIn").addEventListener("click",()=>zoomAt(700,475,1.2));
$("graphZoomOut").addEventListener("click",()=>zoomAt(700,475,1/1.2));
load();