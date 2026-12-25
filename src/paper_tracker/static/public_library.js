const $ = (id) => document.getElementById(id);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let currentPage = 1, currentPages = 1;
async function api(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error("请求失败：" + response.status);
  return response.json();
}
function priorityPill(priority) {
  const cls = priority === "P0" ? "p0" : priority === "P1" ? "p1" : priority === "P2" ? "p2" : "";
  return '<span class="priority-badge '+cls+'">'+esc(priority || "待分析")+'</span>';
}
async function loadOverview() {
  const data = await api("/api/public/overview"), c = data.counts;
  $("statPapers").textContent = Number(c.papers || 0).toLocaleString();
  $("statAnalyzed").textContent = Number(c.analyzed || 0).toLocaleString();
  $("statHigh").textContent = Number(c.high_priority || 0).toLocaleString();
  $("statAverage").textContent = c.average_score == null ? "—" : c.average_score.toFixed(1);
  const priorities = data.priority_counts || {}, maxPriority = Math.max(1, ...Object.values(priorities));
  $("priorityChart").innerHTML = Object.entries(priorities).map(([name,count]) =>
    '<div class="priority-row"><span class="priority-name">'+esc(name)+'</span><div class="bar-track"><div class="bar-fill" style="width:'+Math.round(count/maxPriority*100)+'%"></div></div><span class="priority-count">'+count+'</span></div>'
  ).join("") || '<div class="empty">暂无统计数据</div>';
  const months = data.monthly_counts || [], maxMonth = Math.max(1, ...months.map(x=>x.total));
  $("monthlyChart").innerHTML = months.map(item =>
    '<div class="month-row"><span>'+esc(item.month)+'</span><div class="month-track"><div class="month-fill" style="width:'+Math.round(item.total/maxMonth*100)+'%"></div></div><span class="month-count">'+item.total+'</span></div>'
  ).join("") || '<div class="empty">暂无月度数据</div>';
}
function resourceCell(status, resources) {
  const labels = {
    found:"已发现", mentioned_no_link:"有提及", not_mentioned:"未提及",
    uncertain:"不确定", not_checked:"未检测"
  };
  const cls = status === "found" ? "found" : status === "mentioned_no_link" ? "mentioned" : "";
  const items = (resources || []).filter(r => r && typeof r === "object");
  const links = items.filter(r => /^https?:\/\//i.test(r.url || "")).slice(0,2);
  if (links.length) {
    return '<span class="resource-status '+cls+'">'+esc(labels[status] || "已发现")+'</span>'
      + links.map(r => '<a class="resource-table-link" href="'+esc(r.url)+'" target="_blank" rel="noopener">'+esc(r.name || "资源链接")+'</a>').join("");
  }
  const names = items.map(r => esc(r.name || "")).filter(Boolean).slice(0,2);
  return '<span class="resource-status '+cls+'">'+esc(labels[status] || "不确定")+'</span>'
    +(names.length ? '<small class="resource-table-name">'+names.join("、")+'</small>' : "");
}
async function loadPapers() {
  const params = new URLSearchParams({
    page:String(currentPage),page_size:"25",q:$("searchInput").value,
    priority:$("priorityFilter").value,
    start_date:$("fromFilter").value,end_date:$("toFilter").value
  });
  const data = await api("/api/public/papers?"+params.toString());
  currentPages = Math.max(data.pages,1);
  $("paperCount").textContent = data.total.toLocaleString()+" 篇";
  $("pageLabel").textContent = data.page+" / "+currentPages;
  $("prevPage").disabled = currentPage<=1;
  $("nextPage").disabled = currentPage>=currentPages;
  if (!data.items.length) {
    $("paperRows").innerHTML = '<tr><td colspan="7" class="empty">没有找到论文，请调整筛选条件。</td></tr>';
    return;
  }
  $("paperRows").innerHTML = data.items.map(p => {
    const summary = p.one_line_summary || p.abstract || "";
    const status = p.analyzed_at ? '<span class="priority-badge">已分析</span>' : '<span class="priority-badge">待分析</span>';
    const priority = p.priority || (p.analyzed_at ? "不推送" : "待分析");
    return '<tr><td><a class="paper-link" href="/library/papers/'+encodeURIComponent(p.arxiv_id)+'">'+esc(p.title)+'</a><div class="paper-subtitle">'+esc(summary)+'</div></td>'
      +'<td>'+esc((p.published||"").slice(0,10))+'</td><td>'+(p.score==null?"—":esc(p.score+"/10"))+'</td><td>'+priorityPill(priority)+'</td><td>'+status+'</td>'
      +'<td>'+resourceCell(p.code_status,p.code_resources)+'</td><td>'+resourceCell(p.dataset_status,p.dataset_resources)+'</td></tr>';
  }).join("");
}
async function refresh() {
  try { await Promise.all([loadOverview(),loadPapers()]); }
  catch (e) {
    $("priorityChart").innerHTML = '<div class="empty">加载失败：'+esc(e.message)+'</div>';
    $("paperRows").innerHTML = '<tr><td colspan="7" class="empty">论文列表加载失败：'+esc(e.message)+'</td></tr>';
  }
}
$("filterButton").addEventListener("click",()=>{currentPage=1;loadPapers();});
$("searchInput").addEventListener("keydown",e=>{if(e.key==="Enter"){currentPage=1;loadPapers();}});
$("prevPage").addEventListener("click",()=>{if(currentPage>1){currentPage--;loadPapers();}});
$("nextPage").addEventListener("click",()=>{if(currentPage<currentPages){currentPage++;loadPapers();}});
refresh();
