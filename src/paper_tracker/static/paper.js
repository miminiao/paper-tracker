const $ = (id) => document.getElementById(id);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
async function loadPaper(){
  try{
    const response=await fetch("/api/papers/"+encodeURIComponent(window.PAPER_ID));
    if(!response.ok) throw new Error("无法加载论文详情");
    const p=await response.json();
    $("detailLoading").hidden=true;$("paperDetail").hidden=false;
    $("paperTitle").textContent=p.title;
    $("paperAuthors").textContent=(p.authors||[]).join(", ");
    $("publishedDate").textContent=(p.published||"").slice(0,10);
    $("priorityBadge").textContent=p.priority||"未分析";
    $("priorityBadge").className="pill "+(p.priority==="P0"?"p0":p.priority==="P1"?"p1":p.priority==="P2"?"p2":"neutral");
    $("scoreBadge").textContent=p.score==null?"尚未分析":String(p.score)+"/10";
    $("paperCategories").innerHTML=(p.categories||[]).map(x=>'<span class="tag">'+esc(x)+'</span>').join("");
    $("arxivLink").href=p.url;$("pdfLink").href=p.pdf_url;
    $("paperAbstract").textContent=p.abstract||"";
    $("summary").textContent=p.one_line_summary||"尚未分析";
    $("contribution").textContent=p.technical_contribution||"尚未分析";
    $("implication").textContent=p.cad_product_implication||"尚未分析";
    $("readiness").textContent=p.engineering_readiness||"尚未分析";
    $("reason").textContent=p.reason||"尚未分析";
    $("followup").textContent=p.follow_up||"尚未分析";
    $("model").textContent=p.model||"—";
    $("analyzedAt").textContent=p.analyzed_at||"—";
    $("analysisSource").textContent=p.analysis_source==="backfill"?"历史补跑":p.analysis_source==="daily"?"每日分析":"—";
    if(!(p.deliveries||[]).length){$("paperDeliveries").innerHTML='<div class="empty">该论文尚无推送记录</div>';}
    else {$("paperDeliveries").innerHTML=p.deliveries.map(d=>{
      const pill=d.status==="sent"?"sent":"pending";
      return '<div class="record"><div class="record-top"><strong>推送任务 #'+d.id+'</strong><span class="pill '+pill+'">'+esc(d.status)+'</span></div><small>'+esc(d.sent_at||d.created_at)+' · 尝试 '+d.attempts+' 次</small>'+(d.last_error?'<small>'+esc(d.last_error)+'</small>':"")+'</div>';
    }).join("");}
  }catch(e){$("detailLoading").textContent=e.message;}
}
loadPaper();
