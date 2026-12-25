const $ = (id) => document.getElementById(id);
let currentPage = 1;
let currentPages = 1;
let webhookCache = [];
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
async function api(url, options={}) {
  const response = await fetch(url, {headers:{"Content-Type":"application/json",...(options.headers||{})},...options});
  if (!response.ok) {
    let message = response.statusText;
    try { const body = await response.json(); message = body.detail || message; } catch (e) {}
    throw new Error(message);
  }
  if (response.status === 204) return {};
  return response.json();
}
function priorityPill(priority) {
  const cls = priority === "P0" ? "p0" : priority === "P1" ? "p1" : priority === "P2" ? "p2" : "neutral";
  return '<span class="pill '+cls+'">'+esc(priority || "未分析")+'</span>';
}
function formatBeijingTime(value) {
  if (!value) return "—";
  let raw = String(value);
  if (!/[zZ]|[+-]\d{2}:?\d{2}$/.test(raw)) raw += "Z";
  const date = new Date(raw);
  if (Number.isNaN(date.getTime())) return esc(value);
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone:"Asia/Shanghai", year:"numeric", month:"2-digit", day:"2-digit",
    hour:"2-digit", minute:"2-digit", second:"2-digit", hour12:false
  }).format(date);
}
function formatLabel(value) {
  return ({generic:"Generic JSON",feishu:"飞书",wecom:"企业微信",welink:"WeLink"})[value] || value;
}
function statusLabel(value) {
  return ({sent:"已发送",pending:"待发送 / 重试中",sending:"发送中",skipped:"已跳过",failed:"失败"})[value] || value;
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
  $("timezoneLabel").textContent = "调度时区：" + data.timezone;
  $("scheduleLabel").textContent = "每日 " + data.analysis_schedule + " · " + data.timezone;
}
function resourceCell(status, resources) {
  const labels = {
    found:"已发现", mentioned_no_link:"有提及", not_mentioned:"未提及",
    uncertain:"不确定", not_checked:"未检测"
  };
  const cls = status === "found" ? "sent" : status === "mentioned_no_link" ? "pending" : "neutral";
  const items = (resources || []).filter(r => r && typeof r === "object");
  const links = items.filter(r => /^https?:\/\//i.test(r.url || "")).slice(0,2);
  if (links.length) {
    return '<span class="pill '+cls+'">'+esc(labels[status] || "已发现")+'</span> '
      + links.map(r => '<a class="resource-table-link" href="'+esc(r.url)+'" target="_blank" rel="noopener">'+esc(r.name || "链接")+'</a>').join(" ");
  }
  const mentions = items.map(r => esc(r.name || "")).filter(Boolean).slice(0,2);
  return '<span class="pill '+cls+'">'+esc(labels[status] || "不确定")+'</span>'
    +(mentions.length ? '<small class="resource-table-name">'+mentions.join("、")+'</small>' : "");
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
    $("paperRows").innerHTML = '<tr><td colspan="7" class="empty">没有找到论文。可以调整筛选条件，或先运行历史补跑。</td></tr>';
    return;
  }
  $("paperRows").innerHTML = data.items.map(p => {
    const subtitle = p.one_line_summary || p.abstract || "";
    const analysis = p.analyzed_at ? '<span class="pill sent">已分析</span>' : '<span class="pill pending">待分析</span>';
    return '<tr><td><a class="paper-title-link" href="/papers/'+encodeURIComponent(p.arxiv_id)+'">'+esc(p.title)+'</a><div class="paper-subtitle">'+esc(subtitle)+'</div></td>'
      + '<td>'+esc((p.published||"").slice(0,10))+'</td><td>'+(p.score == null ? "—" : esc(p.score+"/10"))+'</td>'
      + '<td>'+priorityPill(p.priority)+'</td><td>'+analysis+'</td>'
      + '<td>'+resourceCell(p.code_status,p.code_resources)+'</td>'
      + '<td>'+resourceCell(p.dataset_status,p.dataset_resources)+'</td></tr>';
  }).join("");
}
function renderJobRecords(items, emptyLabel) {
  if (!items.length) return '<div class="empty">'+emptyLabel+'</div>';
  const titles = {
    backfill:"历史补跑",daily_analysis:"每日分析",
    manual_collect_analyze:"立即综合分析",manual_fetch:"旧版抓取任务",
    manual_analysis:"旧版分析任务"
  };
  return items.slice(0,16).map(j => {
    const pct = j.progress_total ? Math.round(j.progress_current/j.progress_total*100) : 0;
    const title = (titles[j.kind] || j.kind) + " #" + j.id;
    const progress = j.progress_total ? " · " + pct + "% (" + j.progress_current + "/" + j.progress_total + ")" : "";
    const error = j.error ? '<small class="error-text">'+esc(j.error)+'</small>' : "";
    const retry = j.status === "failed" ? '<button class="button secondary" data-retry-job="'+j.id+'">重新排队</button>' : "";
    return '<div class="record"><div class="record-top"><strong>'+esc(title)+'</strong>'+priorityPill(j.status)+'</div>'
      + '<small>'+esc(j.message||"")+progress+'</small><small>'+esc(formatBeijingTime(j.finished_at||j.started_at||j.created_at))+'（北京时间）</small>'+error+retry+'</div>';
  }).join("");
}
async function loadJobs() {
  const data = await api("/api/jobs?limit=60");
  const kinds = new Set(["daily_analysis","manual_collect_analyze","backfill"]);
  $("jobList").innerHTML = renderJobRecords(
    data.items.filter(j => kinds.has(j.kind)), "暂无分析任务记录"
  );
  document.querySelectorAll("[data-retry-job]").forEach(button => button.addEventListener("click", async () => {
    try { await api("/api/jobs/"+button.dataset.retryJob+"/retry",{method:"POST"}); await loadJobs(); }
    catch(e) { alert(e.message); }
  }));
}
function maskedWebhookUrl(value) {
  try { return new URL(value).origin + "/••••"; }
  catch (e) { return "已配置"; }
}
async function loadWebhooks() {
  const data = await api("/api/webhooks");
  webhookCache = data.items || [];
  if (!webhookCache.length) {
    $("webhookList").innerHTML = '<div class="empty">还没有 Webhook。添加一个或多个推送目标后，新的日报会按各自的格式发送。</div>';
    return;
  }
  $("webhookList").innerHTML = webhookCache.map(w => {
    const enabled = w.enabled ? '<span class="pill sent">已启用</span>' : '<span class="pill neutral">已停用</span>';
    const pushLabel = w.enabled ? "立即推送该目标" : "启用后可推送";
    return '<article class="webhook-card"><div class="webhook-card-main"><div class="webhook-title-row"><strong>'+esc(w.name)+'</strong>'+enabled+'</div>'
      + '<div class="webhook-meta">'+esc(formatLabel(w.format))+' · '+esc(maskedWebhookUrl(w.url))+'</div></div>'
      + '<label class="webhook-toggle"><input type="checkbox" data-webhook-toggle="'+w.id+'" '+(w.enabled?'checked':'')+'> 启用</label>'
      + '<div class="webhook-actions"><button class="button primary" data-webhook-push="'+w.id+'" '+(w.enabled?'':'disabled')+'>'+pushLabel+'</button>'
      + '<button class="button secondary" data-webhook-edit="'+w.id+'">编辑</button><button class="button secondary" data-webhook-delete="'+w.id+'">删除</button></div></article>';
  }).join("");
  document.querySelectorAll("[data-webhook-toggle]").forEach(input => input.addEventListener("change", async () => {
    const item = webhookCache.find(w => w.id === Number(input.dataset.webhookToggle));
    if (!item) return;
    input.disabled = true;
    try {
      await api("/api/webhooks/"+item.id,{method:"PUT",body:JSON.stringify({...item,enabled:input.checked})});
      $("webhookFormFeedback").textContent = "Webhook「"+item.name+"」"+(input.checked?"已启用":"已停用");
      await Promise.all([loadWebhooks(),loadWebhookLogs()]);
    } catch(e) {
      input.checked = !input.checked;
      $("webhookFormFeedback").textContent = "更新失败："+e.message;
    } finally { input.disabled = false; }
  }));
  document.querySelectorAll("[data-webhook-edit]").forEach(button => button.addEventListener("click", () => {
    const item = webhookCache.find(w => w.id === Number(button.dataset.webhookEdit));
    if (!item) return;
    $("webhookId").value = item.id;
    $("webhookName").value = item.name;
    $("webhookUrl").value = item.url;
    $("webhookFormat").value = item.format;
    $("webhookEnabled").checked = item.enabled;
    $("webhookSaveButton").textContent = "保存修改";
    $("webhookCancelButton").hidden = false;
    $("webhookForm").scrollIntoView({behavior:"smooth",block:"center"});
  }));
  document.querySelectorAll("[data-webhook-delete]").forEach(button => button.addEventListener("click", async () => {
    const item = webhookCache.find(w => w.id === Number(button.dataset.webhookDelete));
    if (!item || !confirm("确定删除 Webhook「"+item.name+"」吗？未发送的该目标任务将标记为已跳过。")) return;
    button.disabled = true;
    try {
      await api("/api/webhooks/"+item.id,{method:"DELETE"});
      $("webhookFormFeedback").textContent = "已删除 Webhook「"+item.name+"」";
      resetWebhookForm();
      await Promise.all([loadWebhooks(),loadWebhookLogs(),loadOverview()]);
    } catch(e) { $("webhookFormFeedback").textContent = "删除失败："+e.message; }
    finally { button.disabled = false; }
  }));
  document.querySelectorAll("[data-webhook-push]").forEach(button => button.addEventListener("click", async () => {
    const item = webhookCache.find(w => w.id === Number(button.dataset.webhookPush));
    if (!item) return;
    button.disabled = true;
    const original = button.textContent;
    button.textContent = "提交中…";
    try {
      const result = await api("/api/webhooks/"+item.id+"/push",{method:"POST"});
      $("pushSettingsFeedback").textContent = "任务 #"+result.job_id+" 已加入队列。"+result.message;
      await Promise.all([loadJobs(),loadWebhookLogs()]);
    } catch(e) { $("pushSettingsFeedback").textContent = "提交失败："+e.message; }
    finally { button.disabled = false; button.textContent = original; }
  }));
}
async function loadWebhookLogs() {
  const data = await api("/api/webhook-deliveries?limit=50");
  if (!data.items.length) {
    $("deliveryList").innerHTML = '<div class="empty">暂无推送日志。新日报会在生成后为每个已启用 Webhook 建立独立发送记录。</div>';
    return;
  }
  $("deliveryList").innerHTML = data.items.map(d => {
    const cls = d.status === "sent" ? "sent" : d.status === "skipped" ? "neutral" : d.status === "sending" ? "p2" : "pending";
    const retry = d.status === "pending" ? '<button class="button secondary" data-retry-webhook-delivery="'+d.target_id+'">立即重试</button>' : "";
    const error = d.last_error ? '<small class="error-text">'+esc(d.last_error)+'</small>' : "";
    const time = d.sent_at || d.created_at;
    return '<div class="record"><div class="record-top"><strong>'+esc(d.webhook_name)+' · '+esc(d.period_key)+'</strong><span class="pill '+cls+'">'+esc(statusLabel(d.status))+'</span></div>'
      + '<small>'+esc(formatLabel(d.webhook_format))+' · 尝试 '+d.attempts+' 次 · '+esc(formatBeijingTime(time))+'（北京时间）</small>'+error+retry+'</div>';
  }).join("");
  document.querySelectorAll("[data-retry-webhook-delivery]").forEach(button => button.addEventListener("click", async () => {
    button.disabled = true;
    try { await api("/api/webhook-deliveries/"+button.dataset.retryWebhookDelivery+"/retry",{method:"POST"}); await loadWebhookLogs(); }
    catch(e) { alert(e.message); }
    finally { button.disabled = false; }
  }));
}
async function refreshAll() {
  try { await Promise.all([loadOverview(),loadPapers(),loadJobs(),loadWebhooks(),loadWebhookLogs()]); }
  catch(e) { $("settingsFeedback").textContent = "加载失败："+e.message; }
}
async function updateSwitch(key, checked, input, feedbackId) {
  input.disabled = true;
  try {
    const result = await api("/api/settings",{method:"PUT",body:JSON.stringify({[key]:checked})});
    $(feedbackId).textContent = "设置已保存";
    input.checked = result[key];
  } catch(e) {
    input.checked = !checked;
    $(feedbackId).textContent = "设置保存失败："+e.message;
  } finally { input.disabled = false; }
}
$("analysisToggle").addEventListener("change", e => updateSwitch("daily_analysis_enabled",e.target.checked,e.target,"settingsFeedback"));
$("pushToggle").addEventListener("change", e => updateSwitch("daily_push_enabled",e.target.checked,e.target,"pushSettingsFeedback"));
$("filterButton").addEventListener("click", () => {currentPage=1;loadPapers();});
$("searchInput").addEventListener("keydown", e => {if(e.key==="Enter"){currentPage=1;loadPapers();}});
$("prevPage").addEventListener("click", () => {if(currentPage>1){currentPage--;loadPapers();}});
$("nextPage").addEventListener("click", () => {if(currentPage<currentPages){currentPage++;loadPapers();}});
$("refreshButton").addEventListener("click", () => Promise.all([loadOverview(),loadJobs()]));
$("refreshPushLogsButton").addEventListener("click", () => Promise.all([loadWebhookLogs(),loadWebhooks(),loadOverview()]));
async function triggerManualAction(kind, buttonId, feedbackId) {
  const button = $(buttonId);
  const feedback = $(feedbackId);
  const original = button.textContent;
  button.disabled = true;
  button.textContent = "提交中…";
  feedback.textContent = "";
  try {
    const result = await api("/api/actions/"+kind, {method:"POST"});
    feedback.textContent = "任务 #"+result.job_id+" 已加入队列。"+result.message;
    await Promise.all([loadJobs(),loadOverview(),loadWebhookLogs()]);
  } catch(e) {
    feedback.textContent = "提交失败："+e.message;
  } finally {
    button.disabled = false;
    button.textContent = original;
  }
}
$("analysisNowButton").addEventListener("click", () => triggerManualAction("collect-analyze","analysisNowButton","analysisActionFeedback"));
$("pushNowButton").addEventListener("click", () => triggerManualAction("push","pushNowButton","pushSettingsFeedback"));
function resetWebhookForm() {
  $("webhookId").value = "";
  $("webhookForm").reset();
  $("webhookEnabled").checked = true;
  $("webhookSaveButton").textContent = "添加 Webhook";
  $("webhookCancelButton").hidden = true;
}
$("webhookCancelButton").addEventListener("click", resetWebhookForm);
$("webhookForm").addEventListener("submit", async e => {
  e.preventDefault();
  const button = $("webhookSaveButton");
  const original = button.textContent;
  button.disabled = true;
  button.textContent = "保存中…";
  $("webhookFormFeedback").textContent = "";
  const payload = {
    name:$("webhookName").value.trim(), url:$("webhookUrl").value.trim(),
    format:$("webhookFormat").value, enabled:$("webhookEnabled").checked
  };
  const id = $("webhookId").value;
  try {
    const item = await api(id?"/api/webhooks/"+id:"/api/webhooks",{
      method:id?"PUT":"POST",body:JSON.stringify(payload)
    });
    $("webhookFormFeedback").textContent = "Webhook「"+item.name+"」已保存。";
    resetWebhookForm();
    await Promise.all([loadWebhooks(),loadWebhookLogs(),loadOverview()]);
  } catch(err) { $("webhookFormFeedback").textContent = "保存失败："+err.message; }
  finally { button.disabled = false; if (button.textContent === "保存中…") button.textContent = $("webhookId").value ? "保存修改" : "添加 Webhook"; }
});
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
