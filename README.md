# paper-tracker

面向工业级三维 CAD 团队的 CAD + AI 研究情报服务。每日从 arXiv 检索 CAD 原生研究，以及可明确迁移到 CAD 的 AI、几何和 3D 研究，使用 LLM 进行相关性评分与中文技术分析，再通过 Webhook 推送。

## 每日工作流

1. GitHub Actions 定时启动（UTC 16:17，对应洛杉矶冬令时约 08:17、夏令时约 09:17；GitHub 可能延迟启动）。
2. 分组检索 arXiv：CAD 设计、B-rep/几何表示、CAD Agent/代码生成、可迁移的 3D 生成与重建。
3. 合并重复论文，并用 GitHub Actions Cache 记录已处理的 arXiv ID。
4. LLM 从 CAD 相关性、算法创新性、产品/研发影响三个维度打分，归类 P0/P1/P2。
5. 生成中文日报并推送 Webhook；即使没有符合阈值的新论文，也发送简短日报，帮助确认任务正常执行。

## 配置 GitHub Secrets

进入仓库 **Settings → Secrets and variables → Actions → New repository secret**，添加：

| Secret | 必需 | 用途 |
|---|---|---|
| OPENAI_API_KEY | 是 | DeepSeek API Key |
| OPENAI_API_BASE_URL | 是 | DeepSeek OpenAI 兼容 API 地址 |
| OPENAI_API_MODEL | 是 | DeepSeek 模型名称，例如 deepseek-flash 或 deepseek-v4-pro |
| WEBHOOK_URL | 是 | 接收日报的 Webhook 地址 |

不要把密钥写进代码、README、普通变量或提交记录。

## 可选 GitHub Actions Variables

进入 **Settings → Secrets and variables → Actions → Variables** 添加：

| Variable | 默认值 | 说明 |
|---|---|---|
模型名称和 API Base URL 从 Secrets 读取，不放在普通 Variables 中。
| WEBHOOK_FORMAT | generic | generic / feishu / wecom / slack |
| ARXIV_LOOKBACK_DAYS | 4 | 检索最近几天，缓冲调度延迟 |
| ARXIV_MAX_RESULTS_PER_QUERY | 100 | 每个检索组最多返回数 |
| MAX_LLM_PAPERS | 32 | 每日最多交给模型分析的候选数 |
| LLM_BATCH_SIZE | 8 | 单次模型分析的论文数量 |
| MIN_RELEVANCE_SCORE | 5 | 最低推送分数 |
| REPORT_MAX_PAPERS | 10 | 日报最多展示论文数 |

### Webhook 格式

- generic：POST JSON，字段包括 title、text、count、papers。
- feishu：飞书自定义机器人 text 消息。
- wecom：企业微信群机器人 markdown 消息，正文截断至 3800 字符。
- slack：Slack Incoming Webhook text 消息。

若使用 generic，自建接收端需接受 HTTP POST JSON。

## 启用与手动运行

1. 合并本功能分支的 Pull Request。
2. 按上文设置 Secrets（至少 OPENAI_API_KEY 和 WEBHOOK_URL）。
3. 打开 Actions → Daily CAD AI Research Intelligence → Run workflow，先手动运行一次。
4. 检查 Actions 日志与目标 Webhook 是否收到消息；通过后每日自动运行。

工作流只有合并到默认分支后，定时 schedule 才会生效。

## 本地运行

Python 3.11：

```bash
pip install -r requirements.txt
export OPENAI_API_KEY="..."
export OPENAI_API_BASE_URL="https://api.deepseek.com"
export OPENAI_API_MODEL="deepseek-flash"
export WEBHOOK_URL="..."
python src/daily_digest.py --dry-run
```

dry-run 只检索和分析，不推送，也不更新去重缓存。正式运行请去掉 `--dry-run`。

## 评分原则

- CAD 相关性：0–4 分。
- AI/算法创新性：0–3 分。
- 对 CAD 产品、研发效率或技术路线的潜在影响：0–3 分。
- P0：9–10；P1：7–8；P2：5–6；低于 5 不推送。

分析严格依据 arXiv 标题、摘要、作者和分类，不声称已经阅读全文。代码、数据集、实验指标、工程成熟度必须进一步核验。邻近领域论文必须说明向 CAD 的迁移路径。

## 当前限制

- 当前仅跟踪 arXiv；尚未覆盖 SIGGRAPH、CVPR、NeurIPS、专业期刊和专利。
- 关键词召回可能漏掉摘要中没有 CAD/几何关键词但实际相关的论文。
- LLM 研判受摘要信息量限制，不替代阅读全文、代码复现和工程验证。
- LLM 通过 OpenAI SDK 的兼容接口调用 DeepSeek；Base URL 和模型名由 Secrets 注入。 请求显式设置 `extra_body={"thinking":{"type":"disabled"}}`，关闭 DeepSeek 思考模式。
- GitHub cron 使用 UTC：固定 16:17 UTC 在洛杉矶夏令时期间会比冬令时晚一小时；GitHub 也可能延迟执行。
- 去重状态保存在 Actions Cache；缓存失效时，lookback 窗口内旧论文可能重新分析或再次推送。
