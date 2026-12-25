const $ = (id) => document.getElementById(id);
let currentPage = 1;
let currentPages = 1;
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
async function api(url, options={}) {
  const response = await fetch(url, {headers:{"Content-Type":"application/json",...(options.headers||{})},...options});
  if (!response.ok) {
    let message = response.statusText;
    try { const body = await response.json(); message = body.detail || message; } catch (e) {}
    throw new Error(message);
  }
  return response.json();
}
function priorityPill(priority) {
  const cls = priority === "P0" ? "p0" : priority === "P1" ? "p1" : priority === "P2" ? "p2" : "neutral";
  return '<span class="pill '+cls+'">'+esc(priority || "未分析")+'</span>';
}
async function loadOverview() {
  const data = await api("/api/overview");
  const c = data.counts;
  $("statPapers").textContent = c.papers.toLocaleString();
  $("statAnalyzed").textContent = c.analyzed.toLocaleString();
  $("statQualified").textContent = c.qualified.toLocaleString();
  $("statPending").textContent = c.pending_deliveries.toLocaleString();
  $("analysisToggle").checked = data.settings.daily_analysis_enabled;
  $("pushToggle").checked = data.settings.daily_push_enabled;
  $("timezoneLabel").textContent = data.timezone;
  $("scheduleLabel").textContent = "每日分析 " + data.analysis_schedule + " · " + data.timezone;
}
async function loadPapers() {
  const params = new URLSearchParams({
    page:String(currentPage),page_size:"25",q:$("searchInput").value,
    priority:$("priorityFilter").value,start_date:$("fromFilter").value,end_date:$("toFilter").value
  });
  const data = await api("/api/papers?"+params.toString());
  currentPages = Math.max(data.pages,1);
  $("paperCount").textContent = data.total.toLocaleString() + " 篇";
  $("pageLabel").textContent = data.page + " / " + currentPages;
  $("prevPage").disabled = currentPage <= 1;
  $("nextPage").disabled = currentPage >= currentPages;
  if (!data.items.length) {
    $("paperRows").innerHTML = '<tr><td colspan="5" class="empty">没有找到论文。可以调整筛选条件，或先运行历史补跑。</td></tr>';
    return;
  }
  $("paperRows").innerHTML = data.items.map(p => {
    const subtitle = p.one_line_summary || p.abstract || "";
    const analysis = p.analyzed_at ? '<span class="pill sent">已分析</span>' : '<span class="pill pending">待分析</span>';
    return '<tr><td><a class="paper-title-link" href="/papers/'+encodeURIComponent(p.arxiv_id)+'">'+esc(p.title)+'</a><div class="paper-subtitle">'+esc(subtitle)+'</div></td>'
      + '<td>'+esc((p.published||"").slice(0,10))+'</td><td>'+(p.score == null ? "—" : esc(p.score+"/10"))+'</td>'
      + '<td>'+priorityPill(p.priority)+'</td><td>'+analysis+'</td></tr>';
  }).join("");
}
async function loadJobs() {
  const data = await api("/api/jobs?limit=12");
  if (!data.items.length) { $("jobList").innerHTML = '<div class="empty">暂无任务记录</div>'; return; }
  $("jobList").innerHTML = data.items.map(j => {
    const pct = j.progress_total ? Math.round(j.progress_current/j.progress_total*100) : 0;
    const titles = {backfill:"历史补跑",daily_analysis:"每日分析",manual_collect_analyze:"立即抓取并分析",manual_fetch:"立即抓取（旧任务）",manual_analysis:"立即分析（旧任务）",manual_push:"立即推送",news_refresh:"刷新热点资讯",resource_check:"历史开源资源补查",news_digest:"每日 AI 趋势简报"};
    const title = (titles[j.kind] || j.kind) + " #" + j.id;
    const progress = j.progress_total ? " · " + pct + "% (" + j.progress_current + "/" + j.progress_total + ")" : "";
    const error = j.error ? '<small class="error-text">'+esc(j.error)+'</small>' : "";
    const retry = j.status === "failed" ? '<button class="button secondary" data-retry-job="'+j.id+'">重新排队</button>' : "";
    return '<div class="record"><div class="record-top"><strong>'+esc(title)+'</strong>'+priorityPill(j.status)+'</div><small>'+esc(j.message||"")+progress+'</small>'+error+retry+'</div>';
  }).join("");
  document.querySelectorAll("[data-retry-job]").forEach(button => button.addEventListener("click", async () => {
    try { await api("/api/jobs/"+button.dataset.retryJob+"/retry",{method:"POST"}); await loadJobs(); }
    catch(e) { alert(e.message); }
  }));
}
async function loadDeliveries() {
  const data = await api("/api/deliveries?limit=12");
  if (!data.items.length) { $("deliveryList").innerHTML = '<div class="empty">暂无推送记录</div>'; return; }
  $("deliveryList").innerHTML = data.items.map(d => {
    const pill = d.status === "sent" ? "sent" : "pending";
    const retry = d.status !== "sent" ? '<button class="button secondary" data-retry-delivery="'+d.id+'">立即重试</button>' : "";
    const error = d.last_error ? '<small class="error-text">'+esc(d.last_error)+'</small>' : "";
    return '<div class="record"><div class="record-top"><strong>'+esc(d.period_key)+'</strong><span class="pill '+pill+'">'+esc(d.status)+'</span></div>'
      + '<small>尝试 '+d.attempts+' 次 · '+esc(d.sent_at||d.created_at)+'</small>'+error+retry+'</div>';
  }).join("");
  document.querySelectorAll("[data-retry-delivery]").forEach(button => button.addEventListener("click", async () => {
    try { await api("/api/deliveries/"+button.dataset.retryDelivery+"/retry",{method:"POST"}); await loadDeliveries(); }
    catch(e) { alert(e.message); }
  }));
}
async function refreshAll() {
  try { await Promise.all([loadOverview(),loadPapers(),loadJobs(),loadDeliveries()]); }
  catch(e) { $("settingsFeedback").textContent = "加载失败：" + e.message; }
}
async function updateSwitch(key, checked, input) {
  input.disabled = true;
  try {
    const result = await api("/api/settings",{method:"PUT",body:JSON.stringify({[key]:checked})});
    $("settingsFeedback").textContent = "设置已保存";
    input.checked = result[key];
  } catch(e) {
    input.checked = !checked;
    $("settingsFeedback").textContent = "设置保存失败：" + e.message;
  } finally { input.disabled = false; }
}
$("analysisToggle").addEventListener("change", e => updateSwitch("daily_analysis_enabled",e.target.checked,e.target));
$("pushToggle").addEventListener("change", e => updateSwitch("daily_push_enabled",e.target.checked,e.target));
$("filterButton").addEventListener("click", () => {currentPage=1;loadPapers();});
$("searchInput").addEventListener("keydown", e => {if(e.key==="Enter"){currentPage=1;loadPapers();}});
$("prevPage").addEventListener("click", () => {if(currentPage>1){currentPage--;loadPapers();}});
$("nextPage").addEventListener("click", () => {if(currentPage<currentPages){currentPage++;loadPapers();}});

$("refreshButton").addEventListener("click", refreshAll);
async function triggerManualAction(kind, buttonId) {
  const button = $(buttonId);
  const feedback = $("manualActionFeedback");
  const original = button.textContent;
  button.disabled = true;
  button.textContent = "提交中…";
  feedback.textContent = "";
  try {
    const result = await api("/api/actions/" + kind, {method:"POST"});
    feedback.textContent = "任务 #" + result.job_id + " 已加入队列。" + result.message;
    await Promise.all([loadJobs(), loadOverview()]);
  } catch(e) {
    feedback.textContent = "提交失败：" + e.message;
  } finally {
    button.disabled = false;
    button.textContent = original;
  }
}
$("collectAnalyzeNowButton").addEventListener("click", () => triggerManualAction("collect-analyze", "collectAnalyzeNowButton"));
$("pushNowButton").addEventListener("click", () => triggerManualAction("push", "pushNowButton"));
$("newsRefreshButton").addEventListener("click", () => triggerManualAction("news-refresh", "newsRefreshButton"));
$("resourceCheckButton").addEventListener("click", () => triggerManualAction("resource-check", "resourceCheckButton"));
$("newsDigestButton").addEventListener("click", () => triggerManualAction("news-digest", "newsDigestButton"));
$("backfillForm").addEventListener("submit", async e => {
  e.preventDefault();
  const button=$("backfillButton");button.disabled=true;button.textContent="加入中…";
  try {
    const result=await api("/api/backfills",{method:"POST",body:JSON.stringify({start_date:$("backfillStart").value,end_date:$("backfillEnd").value})});
    $("backfillFeedback").textContent="已创建任务 #"+result.job_id+"。"+result.message;
    await loadJobs();
  } catch(err) {$("backfillFeedback").textContent="提交失败："+err.message;}
  finally {button.disabled=false;button.textContent="加入补跑队列";}
});
function dateLocal(d){const y=d.getFullYear(),m=String(d.getMonth()+1).padStart(2,"0"),day=String(d.getDate()).padStart(2,"0");return y+"-"+m+"-"+day;}
const today=new Date();const backStart=new Date();backStart.setDate(today.getDate()-90);
$("backfillStart").value=dateLocal(backStart);$("backfillEnd").value=dateLocal(today);
refreshAll();
setInterval(refreshAll,15000);
