const $ = (id) => document.getElementById(id);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let page = 1;
let pages = 1;
let loaded = false;

function formatDate(value) {
  if (!value) return "发布时间未提供";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value).slice(0,10) : date.toLocaleString();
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
      $("newsList").innerHTML = '<div class="empty">暂无匹配资讯。可调整筛选条件，或在管理员页面手动刷新。</div>';
      return;
    }
    $("newsList").innerHTML = data.items.map(item => {
      const url = /^https?:\/\//i.test(item.url || "") ? item.url : "#";
      const sources = (item.source_names || []).map(esc).join("、") || "未知来源";
      const summary = item.summary ? '<p class="news-summary">'+esc(item.summary)+'</p>' : "";
      const multi = item.mention_count > 1 ? '<span class="news-chip">多来源提及 ×'+item.mention_count+'</span>' : "";
      return '<article class="news-card"><div class="news-card-top"><span class="news-category">'+esc(item.category || "相关资讯")+'</span><span class="news-score">热度 '+esc(item.hot_score ?? item.relevance_score)+'</span></div>'
        +'<h3><a href="'+esc(url)+'" target="_blank" rel="noopener">'+esc(item.title)+'</a></h3>'+summary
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
loadNews();
