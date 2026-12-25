const $ = (id) => document.getElementById(id);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const RESOURCE_STATUS = {found:"发现链接",mentioned_no_link:"论文中提及，但未提供链接",not_mentioned:"论文元信息未提及",uncertain:"无法判断",not_checked:"旧分析未检查"};
function renderResources(targetId, status, resources) {
  const label = RESOURCE_STATUS[status] || RESOURCE_STATUS.uncertain;
  const rows = (resources || []).map(r => {
    const name = esc(r.name || "资源");
    const evidence = r.evidence ? '<small>'+esc(r.evidence)+'</small>' : "";
    const link = /^https?:\/\//i.test(r.url || "") ? '<a href="'+esc(r.url)+'" target="_blank" rel="noopener">'+name+'</a>' : name;
    return '<div class="resource-item">'+link+evidence+'</div>';
  }).join("");
  $(targetId).innerHTML = '<span class="resource-status '+(status==="found"?"found":"")+'">'+esc(label)+'</span>'+(rows || '<p class="muted">暂无可展示的资源</p>');
}
async function loadPaper() {
  try {
    const response = await fetch("/api/public/papers/"+encodeURIComponent(window.PAPER_ID));
    if (!response.ok) throw new Error(response.status===404?"没有找到这篇论文":"无法加载论文详情");
    const p = await response.json();
    $("detailLoading").hidden = true; $("paperDetail").hidden = false;
    $("paperTitle").textContent = p.title || "";
    $("paperAuthors").textContent = (p.authors || []).join(", ");
    $("publishedDate").textContent = (p.published || "").slice(0,10);
    const priority = p.priority || "待分析";
    $("priorityBadge").textContent = priority;
    $("priorityBadge").className = "priority-badge "+(priority==="P0"?"p0":priority==="P1"?"p1":priority==="P2"?"p2":"");
    $("scoreBadge").textContent = p.score==null?"尚未分析":String(p.score)+"/10";
    $("paperCategories").innerHTML = (p.categories||[]).map(x=>'<span class="tag">'+esc(x)+'</span>').join("");
    $("arxivLink").href = p.url || "#"; $("pdfLink").href = p.pdf_url || "#";
    $("paperAbstract").textContent = p.abstract || "";
    $("summary").textContent = p.one_line_summary || "尚未分析";
    $("contribution").textContent = p.technical_contribution || "尚未分析";
    $("implication").textContent = p.cad_product_implication || "尚未分析";
    $("readiness").textContent = p.engineering_readiness || "尚未分析";
    $("reason").textContent = p.reason || "尚未分析";
    $("followup").textContent = p.follow_up || "尚未分析";
    renderResources("codeResources",p.code_status,p.code_resources);
    renderResources("datasetResources",p.dataset_status,p.dataset_resources);
    $("resourceNotice").textContent=p.resource_check_scope==="arxiv_metadata"?"仅检查 arXiv 标题、摘要和作者备注；未发现不代表作者没有公开，链接请打开核验。":"旧分析未执行结构化资源识别。";
  } catch(e) { $("detailLoading").textContent = e.message; }
}
loadPaper();
