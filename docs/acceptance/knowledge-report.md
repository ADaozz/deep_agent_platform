# 个人资料问答增量验收 · 2026-12-12

基线 `65dffdb`，实现 `14873d5`。Gate 4 仍为 PARTIAL。仅临时 PostgreSQL 17 执行了 `alembic upgrade head` 从 0012 到 0013。复用文件库、S3、工作空间授权、pgvector、ModalHost 和 LibraryPickerModal。新增 Docling Slim 解析 Markdown。未修改 Core、CLI 或 Skill。

## 实测

首次 `pytest tests/integration/test_knowledge.py` 三个样例均因 POST /api/v1/knowledge/ask 返回 404 失败。接入后真实上传、自建测试租户、S3 读回、解析和数据库检索得到以下原文。

| 问题 | 原文结果 | 定位 |
|---|---|---|
| 杭州住宿费上限是多少？ | 每人每晚 480 元 | travel.docx 段落 2 |
| 松林传感器的数量是多少？ | 数量 317 | delivery.xlsx 采购计划!A2:C2 |
| 星河项目验收日期是哪一天？ | 2027 年 4 月 16 日 | launch.md 星河计划 · 块 2 |

最初北京问题误引杭州标准。增加词项覆盖检查后，北京与白鹭项目问题均无引用。不同标准同时出现时并列原文。损坏文档列为未检索。中文文件名下载首次响应头编码失败，改用 UTF-8 filename* 后下载字节一致。

Chromium 连接本地 Next.js 生产构建和 FastAPI。完成多文件上传、提问、引用下载、创建私人知识库、专用上传、切换范围、移除、重新从文件库多选和检索。专用上传保留在文件管理列表中，默认问答范围不包含该文件。移除只解除关联。文件删除后检索不返回旧证据。API 测试覆盖不同租户及同组织其他成员。

[桌面表格引用](knowledge-excel.png) · [窄屏专用上传](knowledge-private.png) · [多选后引用](knowledge-reused.png)

| 命令 | 结果 |
|---|---|
| uv run ruff check packages apps tests | 通过 |
| uv run pytest -q tests/unit tests/contract | 48 通过 |
| uv run pytest -q tests/integration | 18 通过 |
| uv run pytest -q tests/integration/test_knowledge.py | 增补同组织访问检查后 6 通过 |
| apps/web 下 npm test、npm run typecheck、npm run build | 23 通过、类型检查通过、构建通过 |
| git diff --check 与 git diff --cached --check | 通过 |

## 限制与下一步

当前采用 384 维词项哈希向量筛选 60 条候选，返回至多 5 条最高分原文。没有训练语义向量、生成式回答或标准集指标。措辞变化可能漏召回。首次查询按需索引，单文件最多 8 MiB、2000 块，12 秒后停止启动新解析。解析子进程设有资源限制，生产不可信文档隔离仍需验证。PDF 和 PPTX 尚未进行本轮浏览器实测。

下一步将索引移至独立 Worker，增加对话显式选库与授权工具，评测检索和拒答。项目、组织共享、对话索引和长期记忆待接入。

## 混合检索与生成 · 161c707

配置 `DAP_KNOWLEDGE_MODEL_ID` 且当前用户有权访问时，使用 Qwen3-Embedding-0.6B、pgvector 1024 维独立版本、SQL BM25、RRF 和 Qwen3-Reranker-0.6B。中文双字和英文编号参与 BM25。两路各取 60，融合至 40，精排取 10。生成和核验分别调用同一 OpenCode Go 模型。来源编号和引文子串由代码检查，适用范围和结论依赖模型审核。未配置的用户保留原文检索。

真实回归命令为 `python -m scripts.evaluate_knowledge --port 38000`，仅用于隔离开发库，会上传样本并调用外部模型。首次完整运行 8/9 通过，覆盖杭州三晚 1440 元、北京无依据、采购 317 个、验收日期、设备单价、错误年份拒答、跨文件差价 120 元和西安适用全国规则。上海题答对 15 天但漏引全国条款。加强例外条款引用后只重跑该题，两份原文均返回。样例不足以证明大库召回率。首次完整运行单题 6.55 至 20.88 秒。

`uv run pytest -q tests/unit tests/contract` 51 通过，`uv run pytest -q tests/integration` 19 通过。前端 npm test 23 通过，typecheck、build、Ruff 和 diff 检查通过。浏览器实测 [桌面](rag-desktop.png) 和 [窄屏](rag-mobile.png)。普通对话 Agent 工具与父子分块仍待接入。
