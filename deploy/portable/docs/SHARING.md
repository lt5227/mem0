# 共享规则与技术方案

## 请求链路

```mermaid
flowchart LR
    A[Codex / Claude Code / ZCode] -->|stdio MCP 搜索| B[官方 Python core + 本地 HTTP 传输]
    A -->|生命周期钩子| B
    C[OpenCode / OpenClaw / Hermes] -->|原生插件| D[HTTP 适配器]
    B -->|X-API-Key + HTTP| E[Mem0 REST API]
    D -->|X-API-Key + HTTP| E
    E --> F[shared-v2 范围过滤]
    F --> G[PostgreSQL / pgvector]
    E --> H[接收者配置的 LLM / embedding]
```

服务容器对外提供 REST API。MCP 是部分 Agent 与本机适配器之间的协议，适配器再调用 HTTP API。本包没有要求所有 Agent 连接同一个远程 MCP 服务。OpenCode、OpenClaw、Hermes 使用各自原生插件，最终也访问同一个 Mem0 HTTP 服务。

Codex、Claude Code 以官方 `agent-plugin-core` 0.3.3 为主体，保留采集、脱敏、本地证据库、批量提交、重试恢复、MCP 和技能。ZCode 复用同一核心，只增加宿主事件与 manifest 适配。必要的本地边界负责把 Platform 协议转换为现有 Docker 服务的 REST 契约，并维持同用户共享与旧记录兼容。官方原版插件不能只换 URL 就直接访问这个 REST 服务；本包也不再使用旧的独立 Python/Shell 脚本分支作为运行主体。

LLM 根据对话提取、更新、去重事实；embedding 模型把文本转为向量。向量、原文、元数据保存在本机 PostgreSQL，历史变更保存在独立 history 卷。如果模型配置指向云服务，相关文本仍会发送给该模型服务；需要全本地运行时，自行准备本地模型端点并配置兼容接口。

## 身份与范围

1. 六端统一使用接收者自己选定的 `user_id`。
2. 每条调用带来源客户端；项目 ID 来自显式 `MEM0_PROJECT_ID`、公共 `project_map.json` 或 Git remote。没有项目时不使用插件安装目录作为兜底。
3. 默认检索该 user 名下全部项目、个人共享和旧版未分类长期记录，跨 Agent 生效。当前项目用于追溯和小幅排序优先，需要限定项目时显式选择 `scope=project`。私有桶、会话桶需要相应 scope 与身份。
4. 长期记录不按 `run_id` 切碎；来源 session 作为元数据追溯。临时摘要归会话桶，最长七天过期。
5. 数据库在向量搜索前施加范围过滤，不是先取若干相似结果再在客户端丢弃。

`auto` 与 `global` 都能跨项目发现共享记录；`legacy` 可只看未分类历史。读取扩大不扩大更新或删除的范围，`auto` 修改仍限制在当前写入项目，无项目时限个人。全新部署没有历史数据迁移步骤。

`scope` 表示本次操作选择的范围，`project_id` 表示当前项目。默认 `auto` 读取时，携带当前 `project_id` 仍会搜索全部共享项目；明确使用 `scope=project` 才限制到该项目。Python 插件的默认状态栏因此同时显示 `scope=global | project=<项目 ID>`。这里的 `global` 始终限于当前 `user_id`，也不包含需要显式访问的私有桶和临时会话桶。

公共 `~/.mem0/settings.json` 保留 `default_scope: auto` 作为共享约定及旧配置兼容，不需要改成 `global` 来开启共享。接口中的 `auto` 读取当前用户名下的共享记录，写入当前项目或个人；`global` 只供读取。新 Python 核心分别指定读取和保存的范围，不再把一个设置值直接用于所有请求。`shared-v2` 读取也不使用旧的 `global_search` 开关决定是否跨项目。

官方 Python 核心的 MCP 搜索参数与 REST 参数名称有所不同：

| Python `search_memories.scope` | 本地 REST 范围 | 用途 |
|---|---|---|
| `global` | `global` | 默认同用户跨 Agent、跨项目共享读取 |
| `repo` | `project` | 显式限制当前项目 |
| `dir` | `project` 加目录元数据 | 显式限制当前项目与目录 |
| `mine` | `personal` | 读取个人共享桶 |

Python 插件的 `search_scope` 选项留空时，本地后端默认 `global`，Platform 默认 `repo`。它只控制搜索，不等同于公共 `default_scope` 读写设置。其他原生插件保留各自工具参数，由 HTTP 适配层转换；不要求六端有完全相同的工具名。

Python 搜索工具还支持本地可选 `project_id`：明确填写任意项目 ID 时，直接按该项目硬筛选；省略时仍默认 global。它与 REST 的“`auto` 携带项目上下文仍跨项目”不同，是工具层的显式筛选参数。Platform 模式收到该本地参数会拒绝，不伪装为通用云端能力。

项目别名示例：

```json
{
  "/workspace/project-a": "team-project-a",
  "/another/clone/project-a": "team-project-a"
}
```

在每台机器的 `~/.mem0/project_map.json` 中维护各自路径，canonical ID 保持相同。多人各自在本机部署时，数据库彼此独立，不会因 ID 相同就通过网络同步。

## API 契约

共享接口位于 `/v1/shared-memory`。调用携带 `X-API-Key`，公共字段包括 `user_id`、`source_client`、`project_id`、`owner_agent`、`session_id`、`scope`。

| 方法与路径 | 用途 |
|---|---|
| `GET /policy` | 检查 `shared-v2` 版本 |
| `POST /memories` | 写入，支持 `infer: false` 原文保存及本次提取用的可选 `prompt` |
| `POST /search` | 向量搜索，可用 `origin_session_id` 限定已知来源会话 |
| `GET /memories` | 按范围列举 |
| `GET /memories/{id}` | 读取并验证范围 |
| `PUT /memories/{id}` | 更新 |
| `DELETE /memories/{id}` | 删除 |
| `GET /memories/{id}/history` | 历史记录 |

表中路径省略统一前缀。源码见包内 `source/server/scope_policy.py` 与 `source/server/routers/shared_memory.py`。原有 `/memories`、`/search` 路由仍保留，但旧客户端不自动获得 shared-v2 规则，因此应使用本包适配器。

`Create.prompt` 最长 30,000 字符，传给原有 OSS SDK 作为当前写入的事实提取提示，不改变身份、范围或模型配置。`Search.origin_session_id` 是最长 512 字符、不含通配符或控制字符的已知来源会话 ID；服务兼容带客户端前缀的来源及旧 `session_id`、`run_id` 元数据，仅在原有用户和共享范围内缩小搜索。它不是当前请求的会话身份，也不会把长期记录改为临时记录。Python 搜索工具的可选 `run_id` 由传输层映射到该字段。

元数据逻辑支持 `AND`/`OR`/`NOT` 及 `$and`/`$or`/`$not` 写法。服务先规范化调用方条件，再与用户和共享桶条件取交集；调用方的 OR 不会覆盖授权桶的 OR，来源会话条件也只能继续缩小结果。逻辑结构不合法或尝试在元数据中覆盖身份字段时直接拒绝。

本地写入同步完成，不伪造 Platform 的后台事件或成功状态。OpenCode 的事件查询工具明确报告本地后端不支持；可按写入结果中的记忆 ID 读取验证。其列表分页在小于 10,000 条的窗口内由客户端完成，并返回 `has_more`；并发写入期间不提供跨页快照。

scope 用于在可信的本机 Agent 之间减少错误召回，不能代替独立租户鉴权。此包只面向接收者自己的本地部署；多人远程共享需要另外设计账号授权与网络入口。

## 避免无关记忆干扰

自动钩子发送 `automatic: true`，先按 user 和共享桶范围查询，候选至少 24 条。最低相似度 0.45，且达到最佳候选的 80%；通过门槛后，当前项目仅加 0.02 排序分。过滤会话摘要、临时证据，按原文去重，最多 5 条；单条正文最多 900 字符，总正文含来源最多 4000 字符。短查询不注入，不为凑数补通用记忆。

每条结果注明项目、来源、日期、ID，标记为历史参考。当前用户指令、现有源码与验证结果优先。阈值是此发行版的保守起点，不保证任何模型和任务下完全没有误召回；有冲突或影响较大的结论仍应核对。手动查询不受自动注入门槛限制，可以指定项目或降低 threshold 检查历史。

## 自动读取与保存

Codex、Claude Code、ZCode 沿用官方核心的首条提问自动召回：默认首条提问至少 20 字符才搜索，后续由显式搜索或技能按需补查。SessionStart 显示连接和范围状态，不代表已经按具体问题召回。它们不再沿用旧分支“每条提问都检索、每次 Stop 直接发 HTTP”的行为。

采集钩子先把脱敏后的提问、回答和有限工具证据存入本机 SQLite。Codex/Claude 的后台 worker 默认每完成五轮对话提交一批，大输入可提前提交；空闲五分钟、压缩上下文或结束会话时提交剩余内容。ZCode 宿主没有 PreCompact/SessionEnd，其薄适配器每轮 Stop 安排同一持久后台机制提交，不假设缺失事件可用。队列与交付状态可持久恢复，下次 SessionStart 会恢复待办；因此“本轮已经采集”与“服务端已经保存”是两个状态。强制终止或网络故障可能推迟交付，不能仅凭 Stop 已触发就认定写入成功。

本地传输把这些批次交给现有 OSS 提取器，限定长期事实和已接受的决定，并保留当前项目及来源会话。本地后端使用合并的提取规则，不模拟 Platform 的项目、个人双提取通道；自动批次中的偏好也可能归当前项目，但可通过 global 从其他项目发现。明确的个人共享记录仍可通过支持写入的原生工具或 REST 接口保存到 `personal`。

Claude/ZCode 原生 Markdown 镜像是可选功能，设 `native_memory_sync: false` 可关闭。成功的文件写入进入同一交付机制，使用 `infer=false`，按用户、项目、客户端来源、相对文件和内容哈希幂等同步；新分块确认完整后才替换旧镜像，失败时保留旧副本。原生文件仍是该镜像的来源；Codex 原生记忆不由此功能接管。

OpenCode 保留其官方周期采集；Hermes 保留 prefetch、sync_turn 和宿主线程处理，guarded patch 仅把自动 prefetch 标记为 `automatic=true`，从而应用服务端的相关性门槛与注入预算。OpenClaw 保留原生生命周期，本地 REST 模式在成功的交互回合提取，已使用记忆写工具的回合跳过重复提取。

OpenClaw 本地保留的 Dream 默认只供手动触发；只有显式设置 `skills.dream.auto=true` 才启用自动整理。年龄本身不是删除长期历史记录的依据，类别默认保留期也不为已有记录补设过期时间。共享读取不要求运行 Dream，更不需要定期删除已有记忆。

跨 Agent 共享来自访问同一数据库，不需要各 Agent 之间再复制记忆。以上采集规则保存可复用事实，不是逐字聊天归档。


新的有效共享决策可通过 `metadata.supersedes: [旧ID]` 明确替代旧规则。旧记录保留原文和 ID、仍可手动查询，只退出自动召回。过期、私有、临时或其他用户的记录不能压制该用户的共享历史。
