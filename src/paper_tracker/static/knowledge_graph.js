const $ = (id) => document.getElementById(id);
const NS = "http://www.w3.org/2000/svg";
let graphData = {nodes:[],edges:[]};
const RELATIONS = {about_topic:"研究主题",has_code:"关联代码库",uses_dataset:"关联数据集"};
const TYPE_NAMES = {paper:"论文",topic:"研究主题",code:"代码仓库",dataset:"数据集"};

function svgElement(name, attrs = {}) {
  const node = document.createElementNS(NS, name);
  for (const [key,value] of Object.entries(attrs)) node.setAttribute(key, String(value));
  return node;
}
function shortLabel(value, max = 42) {
  const text = String(value || "");
  return text.length > max ? text.slice(0,max-1) + "…" : text;
}
function makeLink(href, label) {
  const link = document.createElement("a");
  link.href = href;
  link.textContent = label;
  if (/^https?:\/\//i.test(href)) { link.target = "_blank"; link.rel = "noopener"; }
  return link;
}
function showNodeDetails(node) {
  const panel = $("graphDetail");
  panel.replaceChildren();
  const heading = document.createElement("strong");
  heading.textContent = node.name || node.id;
  panel.appendChild(heading);
  const type = document.createElement("span");
  type.textContent = " · " + (TYPE_NAMES[node.type] || node.type);
  panel.appendChild(type);
  if (node.metadata && node.metadata.evidence) {
    const evidence = document.createElement("p");
    evidence.textContent = "证据：" + node.metadata.evidence;
    panel.appendChild(evidence);
  }
  if (node.type === "paper") {
    const arxivId = node.metadata?.arxiv_id || node.id.replace(/^paper:/, "");
    panel.appendChild(makeLink("/library/papers/" + encodeURIComponent(arxivId), "打开论文详情"));
  } else if (node.url && /^https?:\/\//i.test(node.url)) {
    panel.appendChild(makeLink(node.url, "打开相关链接"));
  }
  const relations = graphData.edges.filter(edge => edge.source_id === node.id || edge.target_id === node.id);
  const relatedTitle = document.createElement("div");
  relatedTitle.className = "graph-related-title";
  relatedTitle.textContent = "关联关系（" + relations.length + "）";
  panel.appendChild(relatedTitle);
  if (!relations.length) {
    const empty = document.createElement("p"); empty.textContent = "暂无其他关联节点。"; panel.appendChild(empty); return;
  }
  const list = document.createElement("ul"); list.className = "graph-related-list";
  const nodes = new Map(graphData.nodes.map(item => [item.id,item]));
  for (const edge of relations.slice(0,40)) {
    const otherId = edge.source_id === node.id ? edge.target_id : edge.source_id;
    const other = nodes.get(otherId); if (!other) continue;
    const li = document.createElement("li");
    li.textContent = (RELATIONS[edge.relation] || edge.relation) + " → " + (other.name || other.id);
    list.appendChild(li);
  }
  panel.appendChild(list);
}

function renderGraph(query = "") {
  const q = query.trim().toLocaleLowerCase();
  let nodes = graphData.nodes.slice();
  let edges = graphData.edges.slice();
  if (q) {
    const matched = new Set(nodes.filter(n => (n.name || "").toLocaleLowerCase().includes(q) || (n.id || "").toLocaleLowerCase().includes(q)).map(n => n.id));
    const connected = new Set(matched);
    for (const edge of edges) {
      if (matched.has(edge.source_id)) connected.add(edge.target_id);
      if (matched.has(edge.target_id)) connected.add(edge.source_id);
    }
    nodes = nodes.filter(n => connected.has(n.id));
    edges = edges.filter(e => connected.has(e.source_id) && connected.has(e.target_id));
  }
  const degree = new Map();
  for (const edge of edges) {
    degree.set(edge.source_id,(degree.get(edge.source_id)||0)+1);
    degree.set(edge.target_id,(degree.get(edge.target_id)||0)+1);
  }
  const byDegree = (a,b) => (degree.get(b.id)||0) - (degree.get(a.id)||0) || String(a.name).localeCompare(String(b.name));
  const paperTotal = nodes.filter(n => n.type === "paper").length;
  const entityTotal = nodes.filter(n => n.type !== "paper").length;
  const papers = nodes.filter(n => n.type === "paper").sort(byDegree).slice(0,36);
  const entities = nodes.filter(n => n.type !== "paper").sort((a,b) => {
    const order = {topic:0,code:1,dataset:2};
    return (order[a.type] ?? 3) - (order[b.type] ?? 3) || byDegree(a,b);
  }).slice(0,72);
  const visibleIds = new Set([...papers,...entities].map(n => n.id));
  edges = edges.filter(e => visibleIds.has(e.source_id) && visibleIds.has(e.target_id));
  const graphHeight = Math.max(650, Math.max(papers.length * 76,entities.length * 56) + 170);
  const svg = svgElement("svg",{viewBox:"0 0 1280 " + graphHeight,role:"img","aria-label":"论文与研究主题、代码仓库、数据集之间的关系图"});
  const defs = svgElement("defs");
  for (const [id,color] of [["topic","#7184a5"],["code","#16855b"],["dataset","#bd842b"]]) {
    const marker = svgElement("marker",{id:"arrow-"+id,viewBox:"0 0 10 10",refX:"9",refY:"5",markerWidth:"6",markerHeight:"6",orient:"auto-start-reverse"});
    marker.appendChild(svgElement("path",{d:"M 0 0 L 10 5 L 0 10 z",fill:color})); defs.appendChild(marker);
  }
  svg.appendChild(defs);
  const positions = new Map();
  const paperTop = 100, entityTop = 100;
  papers.forEach((node,index) => positions.set(node.id,{x:250,y:paperTop+(index+1)*(graphHeight-150)/(papers.length+1)}));
  entities.forEach((node,index) => positions.set(node.id,{x:1030,y:entityTop+(index+1)*(graphHeight-150)/(entities.length+1)}));
  const leftTitle = svgElement("text",{x:250,y:42,class:"graph-column-title","text-anchor":"middle"}); leftTitle.textContent = "论文"; svg.appendChild(leftTitle);
  const rightTitle = svgElement("text",{x:1030,y:42,class:"graph-column-title","text-anchor":"middle"}); rightTitle.textContent = "主题 / 代码 / 数据集"; svg.appendChild(rightTitle);
  const nodeById = new Map([...papers,...entities].map(n => [n.id,n]));
  for (const edge of edges) {
    let paperId = edge.source_id, entityId = edge.target_id;
    if (nodeById.get(paperId)?.type !== "paper" && nodeById.get(entityId)?.type === "paper") [paperId,entityId] = [entityId,paperId];
    const paperPos = positions.get(paperId), entityPos = positions.get(entityId);
    if (!paperPos || !entityPos) continue;
    const otherType = nodeById.get(entityId)?.type || "topic";
    const relationKind = otherType === "code" ? "code" : otherType === "dataset" ? "dataset" : "topic";
    const path = svgElement("path",{d:"M "+paperPos.x+" "+paperPos.y+" C 480 "+paperPos.y+" 790 "+entityPos.y+" "+(entityPos.x-15)+" "+entityPos.y,class:"graph-edge "+relationKind,"marker-end":"url(#arrow-"+relationKind+")"});
    const group = svgElement("g",{class:"graph-edge-group"});
    const title = svgElement("title"); title.textContent = (RELATIONS[edge.relation] || edge.relation) + (edge.evidence ? " · " + edge.evidence : "");
    path.appendChild(title); group.appendChild(path);
    const labelX = 640, labelY = (paperPos.y + entityPos.y) / 2;
    const label = RELATIONS[edge.relation] || edge.relation;
    const labelWidth = label === "研究主题" ? 78 : 88;
    group.appendChild(svgElement("rect",{x:labelX-labelWidth/2,y:labelY-10,width:labelWidth,height:20,rx:8,class:"graph-edge-label-bg"}));
    const text = svgElement("text",{x:labelX,y:labelY+4,class:"graph-edge-label","text-anchor":"middle"}); text.textContent = label; group.appendChild(text);
    svg.appendChild(group);
  }
  function addNode(node,position,side) {
    const group = svgElement("g",{class:"graph-node "+node.type,tabindex:"0",role:"button","aria-label":(TYPE_NAMES[node.type]||node.type)+": "+node.name});
    const radius = node.type === "paper" ? 10 : 9;
    group.appendChild(svgElement("circle",{cx:position.x,cy:position.y,r:radius}));
    const label = svgElement("text",{x:side==="left"?position.x-20:position.x+20,y:position.y+4,"text-anchor":side==="left"?"end":"start"});
    label.textContent = shortLabel(node.name,side==="left"?48:38); group.appendChild(label);
    const fullTitle = svgElement("title"); fullTitle.textContent = node.name || node.id; group.appendChild(fullTitle);
    const activate = () => showNodeDetails(node);
    group.addEventListener("click",activate);
    group.addEventListener("keydown",event=>{if(event.key==="Enter"||event.key===" "){event.preventDefault();activate();}});
    svg.appendChild(group);
  }
  papers.forEach(node=>addNode(node,positions.get(node.id),"left"));
  entities.forEach(node=>addNode(node,positions.get(node.id),"right"));
  $("graphCanvas").replaceChildren(svg);
  const trimmed = papers.length < paperTotal || entities.length < entityTotal;
  $("graphCounts").textContent = papers.length+" 篇论文 / "+paperTotal+" 篇 · "+entities.length+" 个实体 / "+entityTotal+" 个 · "+edges.length+" 条关系" + (trimmed ? "（展示关联度较高的部分节点）" : "");
  if (!nodes.length || !papers.length || !entities.length || !edges.length) {
    const note = document.createElement("div"); note.className="empty";
    note.textContent = !graphData.nodes.length ? "当前没有图谱数据；完成论文分析后会逐步生成主题和资源关联。" : "当前筛选结果没有可呈现的论文—实体关系，请清除筛选或先完成论文分析。";
    $("graphCanvas").appendChild(note);
  }
}
async function loadGraph() {
  try {
    const response = await fetch("/api/public/knowledge-graph?limit=160",{cache:"no-store"});
    if (!response.ok) throw new Error("图谱数据加载失败");
    graphData = await response.json();
    renderGraph();
  } catch(error) { $("graphCanvas").textContent=error.message; $("graphCounts").textContent="加载失败"; }
}
$("graphSearch").addEventListener("input",event=>renderGraph(event.target.value));
$("graphReset").addEventListener("click",()=>{$("graphSearch").value="";renderGraph();});
loadGraph();
