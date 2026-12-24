const $ = (id) => document.getElementById(id);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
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
  } catch(e) { $("detailLoading").textContent = e.message; }
}
loadPaper();
