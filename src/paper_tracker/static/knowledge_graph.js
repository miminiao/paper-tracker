const $ = (id) => document.getElementById(id);
const NS = "http://www.w3.org/2000/svg";
let graphData = {nodes:[],edges:[]};

function svgElement(name, attrs = {}) {
  const node = document.createElementNS(NS, name);
  for (const [key,value] of Object.entries(attrs)) node.setAttribute(key, String(value));
  return node;
}
function shortLabel(value, max = 42) {
  const text = String(value || "");
  return text.length > max ? text.slice(0,max-1) + "…" : text;
}
function showNodeDetails(node) {
  const panel = $("graphDetail");
  panel.replaceChildren();
  const title = document.createElement("strong");
  title.textContent = node.name || node.id;
  panel.appendChild(title);
  const type = document.createElement("span");
  type.textContent = " · " + ({paper:"论文",topic:"研究主题",code:"代码仓库",dataset:"数据集"}[node.type] || node.type);
  panel.appendChild(type);
  if (node.metadata && node.metadata.evidence) {
    const evidence = document.createElement("div");
    evidence.textContent = "证据：" + node.metadata.evidence;
    panel.appendChild(evidence);
  }
  if (node.url && /^https?:\/\//i.test(node.url)) {
    const link = document.createElement("a");
    link.href = node.url; link.target = "_blank"; link.rel = "noopener";
    link.textContent = "打开相关链接";
    panel.appendChild(link);
  }
  if (node.type === "paper") {
    const link = document.createElement("a");
    link.href = "/library/papers/" + encodeURIComponent(node.metadata.arxiv_id || node.id.slice(6));
    link.textContent = "打开论文详情";
    panel.appendChild(link);
  }
}
function renderGraph(query = "") {
  const q = query.trim().toLowerCase();
  let nodes = graphData.nodes;
  let edges = graphData.edges;
  if (q) {
    const matched = new Set(nodes.filter(n => (n.name || "").toLowerCase().includes(q) || (n.id || "").toLowerCase().includes(q)).map(n => n.id));
    const connected = new Set(matched);
    for (const edge of edges) {
      if (matched.has(edge.source_id)) connected.add(edge.target_id);
      if (matched.has(edge.target_id)) connected.add(edge.source_id);
    }
    nodes = nodes.filter(n => connected.has(n.id));
    edges = edges.filter(e => connected.has(e.source_id) && connected.has(e.target_id));
  }
  const papers = nodes.filter(n => n.type === "paper").slice(0,45);
  const entities = nodes.filter(n => n.type !== "paper").slice(0,65);
  const paperIds = new Set(papers.map(n => n.id));
  const entityIds = new Set(entities.map(n => n.id));
  edges = edges.filter(e => paperIds.has(e.source_id) && entityIds.has(e.target_id));
  const height = Math.max(520, Math.max(papers.length,entities.length) * 66 + 70);
  const svg = svgElement("svg",{viewBox:"0 0 1120 " + height,role:"img","aria-label":"论文、研究主题和开放资源关联图"});
  const positions = new Map();
  papers.forEach((node,index) => positions.set(node.id,{x:285,y:40+(index+1)*height/(papers.length+1)}));
  entities.forEach((node,index) => positions.set(node.id,{x:805,y:40+(index+1)*height/(entities.length+1)}));
  for (const edge of edges) {
    const a = positions.get(edge.source_id), b = positions.get(edge.target_id);
    if (!a || !b) continue;
    svg.appendChild(svgElement("line",{x1:a.x,y1:a.y,x2:b.x,y2:b.y,class:"graph-edge"}));
  }
  function addNode(node, position, side) {
    const group = svgElement("g",{class:"graph-node "+node.type,tabindex:"0",role:"button"});
    group.appendChild(svgElement("circle",{cx:position.x,cy:position.y,r:node.type==="paper"?9:8}));
    const label = svgElement("text",{x:side==="left"?position.x-18:position.x+18,y:position.y+4,"text-anchor":side==="left"?"end":"start"});
    label.textContent = shortLabel(node.name,side==="left"?48:42);
    group.appendChild(label);
    const title = svgElement("title");
    title.textContent = node.name || node.id;
    group.appendChild(title);
    const activate = () => {
      if (node.type === "paper") {
        window.location.href = "/library/papers/" + encodeURIComponent(node.metadata.arxiv_id || node.id.slice(6));
      } else showNodeDetails(node);
    };
    group.addEventListener("click",activate);
    group.addEventListener("keydown",event=>{if(event.key==="Enter"||event.key===" "){event.preventDefault();activate();}});
    svg.appendChild(group);
  }
  papers.forEach(node=>addNode(node,positions.get(node.id),"left"));
  entities.forEach(node=>addNode(node,positions.get(node.id),"right"));
  $("graphCanvas").replaceChildren(svg);
  $("graphCounts").textContent = papers.length + " 篇论文 · " + entities.length + " 个关联实体 · " + edges.length + " 条关系" + ((papers.length>=45 || entities.length>=65)?"（仅显示部分节点）":"");
  if (!nodes.length) $("graphCanvas").innerHTML='<div class="empty">当前没有图谱数据，完成论文分析后会逐步生成主题和资源关联。</div>';
}
async function loadGraph() {
  try {
    const response = await fetch("/api/public/knowledge-graph?limit=160");
    if (!response.ok) throw new Error("图谱数据加载失败");
    graphData = await response.json();
    renderGraph();
  } catch (error) {
    $("graphCanvas").textContent = error.message;
    $("graphCounts").textContent = "加载失败";
  }
}
$("graphSearch").addEventListener("input",event=>renderGraph(event.target.value));
$("graphReset").addEventListener("click",()=>{$("graphSearch").value="";renderGraph();});
loadGraph();
