# Paper Tracker · CAD + AI Research Intelligence

Runtime: Python 3.14 (Docker image: `python:3.14-slim`).

Paper Tracker 是一个面向三维 CAD 团队的轻量研究情报服务。生产运行方式为 **Docker Compose + FastAPI + SQLite**，不依赖 GitHub Actions 定时运行，也不需要独立数据库服务器。

## 功能

- 每日从 arXiv 检索 CAD 原生研究，以及可迁移到 CAD 的 3D / AI / 几何研究。
- 使用可配置的 OpenAI 兼容 LLM 接口（DeepSeek、Qwen 等）分析论文，按 CAD 相关性、算法创新和产品影响打分，划分 P0/P1/P2。
- SQLite 保存论文元数据、摘要、分析结论、任务记录和待发送 outbox。
- Web 页面浏览历史论文，查看摘要、作者、提交日期、PDF 下载链接、技术贡献、CAD 产品启示、工程成熟度、推送原因，以及从 arXiv 标题/摘要/作者备注中识别的开源代码与数据集线索。
- 支持按历史日期区间手动补跑，自动跳过已有分析；历史回填只入库，不创建推送。
- 每日分析和每日推送有独立开关。
- 聚合与 CAD、三维几何、参数化建模、机械/产品设计和工程软件直接相关的资讯；来源覆盖 TrendRadar 的 NewsNow 热榜、RSS/Atom、厂商及研究机构公开页面，通用 AI 新闻不会单独入库或进入简报。
- 可选使用 DeepSeek Search 按主题主动检索全网最新 AI/CAD 动态；默认关闭，可在 .env 启用和定制搜索词。
- 每日统一采集论文与资讯，分别完成论文评分、代码/数据集线索识别和资讯语义聚类，最终形成一份论文+资讯综合简报并推送。

- Webhook 失败时 outbox 持久化保留，并按指数退避持续重试；恢复后自动补发。
- 后台任务和 outbox 状态持久化，容器重启后恢复未完成任务。

## 架构

```text
arXiv API
   │
   ▼
论文采集 ─┐
资讯采集 ─┴─► 统一 LLM 分析与聚类 ─► 综合简报 ─► SQLite / Webhook
                                  │
                         ┌────────┴────────┐
                         ▼                 ▼
                     Web 前端          持久化 Outbox
                                           │
                                     Webhook 推送
```

SQLite 数据库默认放在容器内 `/data/paper_tracker.db`，由 Compose named volume `paper-tracker-data` 持久化。采集游标、论文、分析、任务和待发送通知都存储在这里。

## Docker 部署

### 1. 准备配置

```bash
git clone https://github.com/miminiao/paper-tracker.git
cd paper-tracker
cp .env.example .env
```

编辑 `.env`，至少填写：

| 变量 | 说明 |
|---|---|
| APP_USERNAME | Web 页面 Basic Auth 用户名 |
| APP_PASSWORD | Web 页面密码。请替换示例值，使用长随机密码 |
| APP_TIMEZONE | 定时任务时区，例如 Asia/Shanghai 或 America/Los_Angeles |
| OPENAI_API_BASE_URL | LLM 的 OpenAI 兼容 API 地址 |
| OPENAI_API_MODEL | 你账户可用的模型名，例如 DeepSeek 或 Qwen 模型 ID |
| OPENAI_API_KEY | 当前 LLM 服务商的 API Key |
| LLM_PROVIDER | `auto`、`deepseek`、`qwen`、`qwen-vllm` 或 `openai-compatible`；默认 `auto` |
| LLM_THINKING_ENABLED | 是否开启思考模式，默认 `0`（关闭） |
| PUBLIC_BASE_URL | 通知中的论文详情链接前缀；留空默认 `http://localhost:8000`。若其他用户需要打开链接，请设置为公网 HTTPS 地址 |

不要把真实 `.env` 提交到 Git。LLM API Key 保存在服务器环境文件中；Webhook URL 在管理界面中配置，并持久化保存在 SQLite 数据卷内。

### LLM 服务商与思考模式

`LLM_PROVIDER=auto` 会根据 `OPENAI_API_BASE_URL` 的域名或模型 ID 自动识别 DeepSeek / Qwen；无法识别时按普通 OpenAI 兼容接口处理。也可显式指定：
- `deepseek`：使用 `thinking.type=enabled/disabled`。
- `qwen`：阿里云百炼 OpenAI 兼容接口，使用 `enable_thinking=true/false`。
- `qwen-vllm`：使用 vLLM 的 `chat_template_kwargs.enable_thinking`。
- `openai-compatible`：不附加厂商专属 thinking 参数。

思考模式默认关闭（`LLM_THINKING_ENABLED=0`），保持此前的调用行为。需要开启时设为 `1`，前提是所选模型支持该能力。

阿里云百炼 Qwen 示例：

```dotenv
OPENAI_API_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
OPENAI_API_MODEL=qwen-plus
OPENAI_API_KEY=你的百炼API密钥
LLM_PROVIDER=auto
LLM_THINKING_ENABLED=0
```

国际站可使用 `https://dashscope-intl.aliyuncs.com/compatible-mode/v1`。

其他可选变量：
- `ANALYSIS_HOUR` / `ANALYSIS_MINUTE`：每日分析时间，默认 08:00。
- `DAILY_FETCH_DAYS`：arXiv 检索回溯天数，默认 7 天；每日任务游标续跑时从上次游标向前重叠该天数，以降低漏抓风险。“立即执行”综合分析也使用该配置，允许 1–365。
- `MIN_RELEVANCE_SCORE`：入推送队列最低分数，默认 5。
- `LLM_BATCH_SIZE`：每批交给模型的论文数，默认 4。
- `ARXIV_MAX_RESULTS_PER_QUERY`：单个查询时间段的分页上限；超出时会拆分时间段继续检索，默认 2000。
- `APP_PORT`：主机本地监听端口，默认 8000。
- `NEWS_ENABLED`：是否启用热点资讯聚合，默认 1。

- `NEWS_MAX_PER_FEED`：每个 RSS/HTML 来源每次最多收取条数，默认 60，范围 1–200。
- `NEWS_FEEDS`：可选，替换内置 RSS 列表；格式为分号分隔的 `来源名|Feed URL`。
- `NEWS_EXTRA_FEEDS`：可选，在内置 RSS 或 `NEWS_FEEDS` 后追加订阅源，格式同上。
- `NEWS_HTML_SOURCES`：可选，覆盖默认 Anthropic News/Research 官方页面来源；填 `off` 可关闭 HTML 来源。
- `NEWSNOW_ENABLED`：TrendRadar 风格热榜聚合开关，默认 1。
- `NEWSNOW_API_URL`：NewsNow API 地址，默认 `https://newsnow.busiyi.world/api/s`；也可指向自托管 NewsNow 实例。
- `NEWSNOW_LATEST`：是否在请求中附加 TrendRadar 使用的 `latest` 参数，默认 1；遇到共享 API 限流时可关闭。
- `NEWSNOW_SOURCE_IDS`：逗号或分号分隔的 NewsNow source IDs；默认包含今日头条、百度、华尔街见闻、澎湃、Bilibili、财联社、凤凰网、贴吧、微博、抖音和知乎。
- `NEWSNOW_MAX_PER_SOURCE`：每个平台每次最多读取条数，默认 35，范围 1–100。
- `NEWSNOW_REQUEST_INTERVAL_SECONDS`：NewsNow 平台请求之间的间隔，默认 2 秒；顺序请求以降低共享 API 被限流的概率。
- `NEWS_AI_MAX_ITEMS`：每日综合分析中提交给模型聚类的新闻上限，默认 80，范围 10–150。
- `NEWS_AI_LOOKBACK_HOURS`：热点资讯唯一时间窗口配置，默认 36 小时，可设为 1–168 小时。采集、每日语义分析、候选查询和数据库保留清理均使用同一窗口；无发布时间或超过窗口的资讯不入库、不参与简报，超期资讯及旧资讯摘要会在应用启动、每小时清理任务和每次综合分析时清理。
- `NEWS_WEB_SEARCH_ENABLED`：是否在每日综合分析中启用 TrendRadar 风格 DeepSeek 联网搜索，默认 0（关闭，避免自动产生额外搜索调用）。
- `NEWS_WEB_SEARCH_API_BASE_URL`：DeepSeek Search API 根地址，默认 `https://api.deepseek.com`；不带 `/v1`。
- `NEWS_WEB_SEARCH_API_KEY`：可选，默认复用 `DEEPSEEK_API_KEY` 或 `OPENAI_API_KEY`。
- `NEWS_WEB_SEARCH_COUNT`：每个搜索主题最多返回条数，默认 8，范围 1–20。
- `NEWS_WEB_SEARCH_INTERVAL_SECONDS`：主题搜索之间的间隔，默认 2 秒。

- `NEWS_WEB_SEARCH_QUERIES`：可选，分号分隔的自定义搜索主题；留空使用内置的 CAD 自动化、Text-to-CAD、三维几何、机械设计和 CAE/CAM/PLM 相关主题。联网搜索结果同样必须在 `NEWS_AI_LOOKBACK_HOURS` 窗口内且带有可验证发布时间。

### 2. 启动服务

```bash
docker compose up -d --build
docker compose logs -f paper-tracker
```

默认只绑定到服务器的 `127.0.0.1:8000`。建议通过 Nginx 或 Caddy 反向代理并启用 HTTPS 后再远程访问。若确实需要直接暴露端口，请修改 compose 的端口映射，并确保防火墙和 HTTPS 访问策略合适。

浏览器打开 `http://127.0.0.1:8000/admin`，使用 `APP_USERNAME` / `APP_PASSWORD` 登录管理员控制台；根路径 `/` 会跳转到 `/admin`。

普通用户可直接访问 `https://你的域名/library` 浏览论文库，无需登录。通知中的论文详情链接使用 `PUBLIC_BASE_URL` 生成；留空时默认 `http://localhost:8000`（仅适用于本机访问）。若其他用户需要打开链接，请设置为公网用户实际访问的 HTTPS 地址；反向代理也需要将 `/library` 和 `/api/public/*` 路径转发到本服务。

### 3. 数据持久化和备份

Compose named volume：`paper-tracker-data`，容器内路径：`/data`。升级镜像、重建容器不会删除该卷；不要执行 `docker compose down -v`，除非明确要删除数据库。

建议定期用 SQLite Backup API 备份。示例（在宿主机执行）：

```bash
CONTAINER=$(docker compose ps -q paper-tracker)
docker exec "$CONTAINER" python -c "import sqlite3; s=sqlite3.connect('/data/paper_tracker.db'); d=sqlite3.connect('/tmp/paper-tracker-backup.db'); s.backup(d); d.close(); s.close()"
docker cp "$CONTAINER":/tmp/paper-tracker-backup.db ./paper-tracker-backup.db
```

## Web 页面使用

首页顺序为：统计信息、每日综合分析（含立即执行、执行日志和历史论文补跑）、每日综合推送（含多 Webhook 配置及推送日志）、论文库。

首页布局从上到下为统计信息、每日综合分析、每日综合推送和论文库。

1. **每日综合分析**：每日自动分析开关下方有“立即执行”按钮；一次任务采集并分析新论文和资讯，分别完成论文评分/资源识别与资讯语义聚类，再形成综合简报。历史论文补跑紧接在分析区域下方。
2. **每日综合推送**：每日自动推送开关下方有“立即执行”按钮；下面配置多个 Webhook，每个目标有独立格式、启用状态和单独推送操作，并显示逐目标推送日志。
3. **论文库**：按标题/摘要/arXiv ID 搜索，按优先级和提交日期筛选；打开论文详情页查看完整分析，以及识别到的开源代码库和数据集链接。列表不展示资源列，保持阅读宽度。
4. **论文详情**：查看原始摘要、PDF 下载链接、AI 分析、技术贡献、产品启示、工程成熟度、推送原因，以及代码仓库/数据集名称、链接和原文证据。
5. **热点资讯**：只展示与 CAD、三维几何、参数化设计及工程软件工作流相关的动态；泛 AI 模型发布、通用编程和无关科技资讯会被过滤。
6. **知识图谱**：以连线和关系标签展示论文与研究主题、代码仓库、数据集之间的关联；点击节点可查看相邻节点和证据。
7. **任务日志**：查看每日综合分析、历史补跑的状态、进度和失败原因。

### 两个开关的行为

- **每日自动分析关闭**：停止新建每日定时综合分析任务；已有任务继续执行，历史论文补跑仍可手动启动。
- **每日自动分析立即执行**：立即运行与每日定时任务相同的论文+资讯综合分析流程，不单独刷新资讯或单独生成新闻摘要。
- **每日自动推送关闭**：暂停自动发送，不删除 outbox。新分析产生的综合简报和已失败的推送继续保存在 SQLite；重新开启后自动继续发送。
- **每日推送立即执行**：尝试发送所有已启用 Webhook 的待发送综合简报，即使每日自动推送开关关闭也可执行。
- 两个开关互不影响。可以只分析并在 Web 页面浏览，不向外推送。

## 历史补跑规则

- 页面可选择起止日期，单次范围最多 366 天。
- 检索 arXiv 的提交日期，包含 CAD 设计、B-rep/几何表示、CAD Agent/代码生成及可迁移 3D 方法。
- 论文元数据先入库；只有数据库中尚无分析记录的论文才会调用配置的 LLM。
- 历史补跑分析结果写入论文库，标记来源为 backfill。
- **历史补跑永远不会创建 outbox，也不会调用 Webhook。**
- 重复提交同一时间范围不会重复分析已经分析过的论文。

管理界面提供多目标 Webhook 管理。每个目标可独立设置名称、URL、消息格式和启用状态；可点击“立即推送该目标”只处理该目标的待发送综合简报。添加或启用目标时，会将其加入尚未完成的日报队列；已经完成的历史日报不会自动补发给新目标。删除目标会将其未发送记录标记为跳过。Webhook URL 只在管理界面配置并保存在 SQLite，不从环境变量读取或导入。

推送日志的原始时间戳仍以 UTC 存储，管理界面统一按北京时间（Asia/Shanghai，UTC+8）显示。

## Webhook 消息格式

每个 Webhook 可在管理界面中独立选择以下格式，并可单独启用、停用或立即推送：

- `generic`：发送通用 JSON，适用于自建接收服务；若响应 JSON 提供 `errcode`、`code`、`success` 或 `status`，会检查业务层失败标记。通用 Webhook 没有统一的业务响应规范，未提供这些字段时只能以 HTTP 2xx 作为成功依据。注意：企业微信机器人地址必须选择 `wecom`，`generic` 不会自动改成企业微信消息体。
- `feishu`：飞书自定义机器人文本消息，要求响应 JSON 的 `code=0`。
- `wecom`：企业微信群机器人 Markdown 消息，要求响应 JSON 的 `errcode=0`。正文按 UTF-8 字节数限制在 3800 字节以内，为平台 4096 字节上限留出余量。
- `welink`：WeLink 群机器人文本消息（`messageType=text`，文本位于 `content.text`），要求响应 JSON 的 `code=0`。WeLink 自定义机器人 URL 示例为 `https://open.welink.huaweicloud.com/api/werobot/v1/webhook/send?token=...&channel=...`。

推送正文合并资讯主题/重点信号与论文标题、评分、优先级和简短摘要；论文资源链接也会随论文条目展示，完整分析放在公开论文详情页。所有格式的详情链接都由 `PUBLIC_BASE_URL` 加 `/library/papers/{arxiv_id}` 生成。WeLink 群机器人当前按文本消息发送。

## 推送失败与补发机制

每次综合分析完成后，只要有达到阈值的论文或可用资讯摘要，就形成一条包含两类内容的持久化综合简报；系统再为每个已启用 Webhook 建立独立的 `webhook_deliveries` 目标记录：

- 每个目标分别保存格式快照、发送状态、尝试次数、错误信息和下次重试时间。
- 某个目标成功后只将该目标标记为 sent；其他目标失败重试不会重复发送给已成功的目标。
- 单个目标失败后按指数退避重试，最长间隔 6 小时；服务重启时中断中的 sending 会恢复为 pending。
- 停用某个 Webhook 只暂停该目标；重新启用后继续发送。删除目标会将其未发送记录标记为 skipped。
- 添加或启用目标时，会把它加入尚未完成的日报；已完成的历史日报不会自动补发给新目标。
- 全局每日推送开关关闭时不发送，但队列会保留；单个 Webhook 的“立即推送”可单独处理该目标的待发送记录，并提前该目标的自动重试时间，不影响其他目标。

**投递语义为至少一次（at-least-once）**：如果接收端已经处理请求，但响应在网络中丢失，客户端可能重试并造成重复通知。请求会带按日报和 Webhook 目标区分的 `Idempotency-Key`；接收端若支持幂等键，可进一步避免重复处理。

## 本地开发和测试

本地开发环境也建议使用 Python 3.14（仓库通过 `.python-version` 声明版本）。

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export DATABASE_PATH=/tmp/paper-tracker.db
export APP_PASSWORD=dev-password
export PYTHONPATH=src
python -m compileall -q src tests
python -m unittest discover -s tests -v
uvicorn paper_tracker.main:app --app-dir src --reload
```

需要通过 `OPENAI_API_KEY`、`OPENAI_API_BASE_URL`、`OPENAI_API_MODEL` 提供所选 LLM 服务商的凭证；Webhook 地址在管理界面添加。单元测试不调用外部服务。

## 研究评分原则

- CAD 相关性：0–4 分。
- AI/算法创新性：0–3 分。
- 对 CAD 产品、研发效率或技术路线的潜在影响：0–3 分。
- P0：9–10；P1：7–8；P2：5–6；低于阈值的论文仍保留分析记录，但不进入推送队列。

模型依据 arXiv 标题、摘要、作者和作者备注进行分析，不声称已阅读全文。代码与数据集线索只接受这些元信息中原样出现的链接；“未提及”不代表作者没有公开资源，链接和资源归属仍需人工打开核验。

## 运行边界

- 当前数据源为 arXiv；尚未接入 SIGGRAPH、CVPR、NeurIPS、专业期刊和专利。
- 检索采用关键词召回，仍可能漏掉摘要中未出现 CAD/几何术语但实际相关的论文。
- 单个任务执行时由一个应用进程的 APScheduler 管理；生产部署请保持 Uvicorn 单 worker，避免多个调度器重复触发。
- 内置 RSS 包括 Autodesk AutoCAD、Dassault CATIA、SOLIDWORKS、OpenAI、Google DeepMind、Google Research、Hugging Face、The Verge AI、TechCrunch AI，以及 TrendRadar 默认启用的 Hacker News 和 Yahoo Finance。TrendRadar 配置中默认禁用的阮一峰博客可通过 `NEWS_EXTRA_FEEDS=阮一峰的网络日志|http://www.ruanyifeng.com/blog/atom.xml` 单独启用。
- Anthropic 通过官方 `https://www.anthropic.com/news` 与 `https://www.anthropic.com/research` 页面采集公开文章，不使用第三方伪装成官方的 RSS。
- TrendRadar 的 11 个平台热榜通过 NewsNow API 单独采集：今日头条、百度、华尔街见闻、澎湃、Bilibili、财联社、凤凰网、贴吧、微博、抖音和知乎。API 地址和来源列表可在 `.env` 中关闭或覆盖。
- 资讯关键词召回覆盖 CAD 软件、CAD 自动化、三维几何、Text-to-CAD、机械设计及工程软件；初筛强制要求 CAD/三维工程相关证据，再由当前配置的 LLM 做语义聚类。旧库中的泛 AI 分类也会从公开资讯列表和后续日报候选中排除。热度分是内部启发式评分，不等于阅读量、榜单排名或真实热度。
- 同标题报道按标题指纹合并来源；AI 简报会将主题和重点信号关联到原始文章，供打开核验。语义聚类不代表报道事实已独立验证。
- 可在 `/news` 浏览 CAD 相关资讯与语义聚类结果；资讯采集和简报生成由每日综合分析任务统一触发，包括管理员点击“立即执行”的手动任务，不再配置独立刷新频率或独立调度时间。
- SQLite 适合单机、小规模并发服务。若将来扩成多副本/高并发，再考虑 PostgreSQL 与独立队列。
