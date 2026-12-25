const $ = (id) => document.getElementById(id);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let page = 1;
let pages = 1;
let loaded = false;

function safeLink(url, label) {
  if (!/^https:\/\//i.test(url || "")) return esc(label);
  return '<a href="'+esc(url)+'" target="_blank" rel="noopener">'+esc(label)+'</a>';
}
function renderEvidenceArticles(articles) {
  return (articles || []).slice(0,5).map(article =>
    '<li>'+safeLink(article.url,article.title)+'</li>'
  ).join("");
}
function formatDate(value) {
  if (!value) return "发布时间未提供";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value).slice(0,10) : date.toLocaleString();
}
async function loadDigest() {
  try {
    const response = await fetch("/api/public/news/digest");
    if (!response.ok) throw new Error("趋势简报加载失败");
    const digest = await response.json();
    if (!digest.date_key) {
      $("digestDate").textContent = "等待首次生成";
      return;
    }
    $("digestDate").textContent = digest.date_key;
    $("digestOverview").textContent = digest.overview || "本次没有生成总体趋势摘要。";
    $("digestMeta").textContent = "分析 " + (digest.article_count || 0) + " 条资讯 · 模型 " + (digest.model || "—") + " · 生成于 " + formatDate(digest.created_at);
    const signals = digest.signals || [];
    $("digestSignals").innerHTML = signals.length ? signals.map(signal =>
      '<article class="digest-signal"><h4>'+esc(signal.title)+'</h4><p>'+esc(signal.summary)+'</p><ul class="digest-evidence">'+renderEvidenceArticles(signal.articles)+'</ul></article>'
    ).join("") : '<div class="muted">暂无需要单独强调的重点信号。</div>';
    const clusters = digest.clusters || [];
    $("digestClusters").innerHTML = clusters.length ? clusters.map(cluster =>
      '<article class="digest-cluster"><div class="digest-cluster-top"><strong>'+esc(cluster.label)+'</strong><span>'+esc(cluster.category)+' · 重要性 '+esc(cluster.importance)+'/5</span></div><p>'+esc(cluster.summary)+'</p><ul class="digest-evidence">'+renderEvidenceArticles(cluster.articles)+'</ul></article>'
    ).join("") : '<div class="muted">当前没有可展示的聚类主题。</div>';
    const watch = digest.watch_items || [];
    $("digestWatch").innerHTML = watch.length ? watch.map(item=>'<li>'+esc(item)+'</li>').join("") : '<li>暂无</li>';
    const cad = digest.cad_implications || [];
    $("digestCad").innerHTML = cad.length ? cad.map(item=>'<li>'+esc(item)+'</li>').join("") : '<li>本次新闻中没有足够证据形成明确的 CAD / 工业软件启示。</li>';
  } catch(error) {
    $("digestOverview").textContent = error.message;
  }
}
async function loadNews() {
  const params = new URLSearchParams({
    page:String(page),page_size:"25",q:$("newsSearch").value,
    category:$("newsCategory").value
  });
  try {
    const response = await fetch("/api/public/news?" + params.toString());
    if (!response.ok) throw new Error("热点资讯加载失败");
    const data = await response.json();
    pages = Math.max(1,data.pages || 1);
    $("newsCount").textContent = data.total.toLocaleString() + " 条";
    $("newsTotal").textContent = data.total.toLocaleString();
    $("newsSources").textContent = new Set(data.items.flatMap(item=>item.source_names||[])).size.toLocaleString();
    $("newsHigh").textContent = data.items.filter(item=>(item.hot_score||0)>=80).length.toLocaleString();
    $("newsPage").textContent = data.page + " / " + pages;
    $("newsPrev").disabled = page<=1;
    $("newsNext").disabled = page>=pages;
    const category = $("newsCategory");
    if (!loaded) {
      for (const item of data.categories || []) {
        if (!item.category) continue;
        const option = document.createElement("option");
        option.value = item.category;
        option.textContent = item.category + " (" + item.total + ")";
        category.appendChild(option);
      }
      loaded = true;
    }
    if (!data.items.length) {
      $("newsList").innerHTML = '<div class="empty">暂无匹配资讯。调整筛选条件，或在管理页面执行每日综合分析以刷新资讯。</div>';
      return;
    }
    $("newsList").innerHTML = data.items.map(item => {
      const url = /^https:\/\//i.test(item.url || "") ? item.url : "#";
      const sources = (item.source_names || []).map(esc).join("、") || "未知来源";
      const summary = item.summary ? '<p class="news-summary">'+esc(item.summary)+'</p>' : "";
      const multi = item.mention_count > 1 ? '<span class="news-chip">多来源提及 ×'+item.mention_count+'</span>' : "";
      const cluster = item.ai_cluster_label
        ? '<span class="news-cluster-chip">'+esc(item.ai_cluster_label)+'</span>'
        : "";
      const clusterSummary = item.ai_cluster_summary
        ? '<p class="news-cluster-summary">'+esc(item.ai_cluster_summary)+'</p>'
        : "";
      return '<article class="news-card"><div class="news-card-top"><span class="news-category">'+esc(item.category || "相关资讯")+'</span><span class="news-score">热度 '+esc(item.hot_score ?? item.relevance_score)+'</span></div>'
        +'<h3><a href="'+esc(url)+'" target="_blank" rel="noopener">'+esc(item.title)+'</a></h3>'+summary
        +cluster+clusterSummary
        +'<div class="news-meta"><span>'+esc(sources)+'</span><span>'+esc(formatDate(item.published_at))+'</span>'+multi+'</div></article>';
    }).join("");
  } catch(error) {
    $("newsList").textContent = error.message;
  }
}
$("newsFilterButton").addEventListener("click",()=>{page=1;loadNews();});
$("newsSearch").addEventListener("keydown",event=>{if(event.key==="Enter"){page=1;loadNews();}});
$("newsCategory").addEventListener("change",()=>{page=1;loadNews();});
$("newsPrev").addEventListener("click",()=>{if(page>1){page--;loadNews();}});
$("newsNext").addEventListener("click",()=>{if(page<pages){page++;loadNews();}});
loadDigest();
loadNews();
