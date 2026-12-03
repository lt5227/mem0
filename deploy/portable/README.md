# Mem0 本地共享记忆部署包

本包在本机运行 Mem0 REST API 和 PostgreSQL/pgvector，为 Codex、Claude Code、ZCode、Hermes、OpenCode、OpenClaw 提供统一记忆。包含 `linux/arm64` 和 `linux/amd64` 的服务与数据库镜像，首次部署无需构建镜像或克隆仓库。

这是基于 Mem0 开源代码的 **官方核心优先、本地 HTTP 兼容发行包**，不是未经修改的官方发布版本。服务端保留官方 SDK 2.2.1；Codex、Claude Code 使用官方 `agent-plugin-core` 0.3.3 的采集、持久队列、MCP 和技能，增加连接现有 Docker REST 服务及共享范围的必要适配。ZCode 是复用同一核心的本地宿主适配。具体源码快照见 [BUILD-INFO.json](BUILD-INFO.json)。包内不含部署者的密钥、账号、数据库、历史记忆或模型权重。默认启用 API 鉴权，只监听本机地址。

## 1. 准备环境

- macOS：运行 Docker Desktop；Apple Silicon 使用 arm64，Intel 使用 amd64。
- Linux：安装 Docker Engine 和 Docker Compose v2，支持 aarch64/arm64、x86_64/amd64。
- Windows：运行 Docker Desktop 的 Linux 容器，建议在 WSL2 内解压、执行脚本和安装 Agent 插件。
- 主机安装 Python 3.9+；Codex、Claude Code、ZCode 插件需要宿主能找到 Python 3.10+ 和 Git。新核心不再依赖旧插件的 Bash/jq 与 MCP venv 启动脚本。
- Docker 分配至少 4 GB 内存，预留 8 GB 磁盘空间。模型使用接收者自行配置的服务；本包不启动本地大模型。

服务镜像可以离线导入。模型调用需要连接所配置的模型服务；Agent 插件首次安装 Python/Node 依赖可能需要联网。六个 Agent 本体由使用者自行安装。

本包默认启用鉴权，客户端使用接收者自己的 Key；只有服务明确设置 `AUTH_DISABLED=true` 时，兼容传输才允许不带 Key，不能用虚构 Key 代替。

## 2. 首次启动

在解压后的本目录执行：

```bash
python3 mem0ctl.py verify
python3 mem0ctl.py init
```

`init` 自动识别 Docker 守护进程架构，创建权限为 `600` 的 `.env`，并分别生成全新的数据库密码、管理 API Key 和 JWT 密钥。已有 `.env` 时拒绝覆盖。需要指定架构时使用 `python3 mem0ctl.py init --arch amd64` 或 `--arch arm64`。

用编辑器打开 `.env`，填写自己的以下字段：

| 字段 | 用途 |
|---|---|
| `MEM0_DEFAULT_LLM_API_KEY` | 事实提取、去重判断使用的模型密钥 |
| `MEM0_DEFAULT_EMBEDDER_API_KEY` | 生成向量的模型密钥，可与上一项不同 |
| `MEM0_CLIENT_USER_ID` | 六个 Agent 共用的稳定身份，例如 `local-user` |

示例默认使用 OpenAI `gpt-5-mini` 和 `text-embedding-3-small`，向量维度为 1536。使用其他服务时，同步调整 provider、model、base URL 和维度，参见 [配置与维护](docs/OPERATIONS.md)。密钥不能保留 `FILL_...` 占位符。

然后导入当前架构的镜像并启动：

```bash
python3 mem0ctl.py load
python3 mem0ctl.py up
python3 mem0ctl.py check
```

成功时返回 `authenticated_policy: true`、`unauthenticated_rejected: true` 和 `policy: shared-v2`。API 文档地址是 <http://127.0.0.1:8888/docs>；本包不含独立 Web 控制台。

需要验证真实模型连接时执行：

```bash
python3 mem0ctl.py check --exercise
```

此检查调用自己的 embedding 服务，创建、搜索并删除一条临时验证记忆，可能产生少量模型费用；它不验证 LLM 的事实提取质量。

## 3. 接入 Agent

服务通过检查后执行：

```bash
python3 clients/configure.py
```

该脚本把插件复制到 `~/.mem0/portable-shared-v2/`，使用接收者自己的 `.env` 生成连接文件、共享设置和六端配置片段。已有共享设置会备份并保留无关字段；现有 Agent 配置需要按说明合并。

按照 [六个 Agent 安装与配置](docs/AGENTS.md) 完成对应宿主的插件注册，然后重启该 Agent 或新建会话。部署服务和安装客户端是两个步骤；单独运行 Compose 不会让 Agent 自动获得记忆能力。

Codex、Claude Code、ZCode 的旧独立脚本分支不再作为运行主体。新官方核心的 MCP 提供搜索，自动保存由完整插件钩子和后台 worker 完成。默认在首条提问满足长度要求时自动召回；采集先进入本机持久证据库：Codex/Claude 默认按五轮、空闲或会话结束提交；ZCode 因宿主没有结束/压缩事件，每轮 Stop 提交持久后台任务。仅注册 MCP 不具备这些自动行为。

## 4. 共享规则

同一 `user_id` 默认跨 Agent、跨项目检索相关长期记忆，也兼容旧版未分类记录。项目是可选筛选，写入仍保留项目归属。不同项目通过 canonical project ID 区分；六端访问同一项目时应使用一致的 ID。

| scope | 作用 |
|---|---|
| `personal` | 跨项目、跨 Agent 的个人偏好与通用约定 |
| `project` | 保存项目知识；显式按此范围读取时仅查询指定项目 |
| `private` | 当前 Agent 的私有记忆 |
| `session` | 当前会话的临时上下文，最长保留七天 |
| `auto` | 读取该用户名下各项目与个人共享、旧版记录；长期写入当前项目，无项目时归个人 |
| `global` | 与 auto 相同的跨项目只读检索 |
| `legacy` | 仅查询旧版未分类记录；默认 auto 已包括这些记录 |

状态栏同时显示 `scope=global` 和 `project=<项目 ID>`：前者表示默认读取范围，后者表示当前工作项目与写入归属。`project=default` 是一个项目 ID，不表示全部项目。只有明确选择 `scope=project`，才按项目缩小查询范围。

公共设置保留 `default_scope: auto`，用于共享约定与旧配置兼容。REST 接口的 `auto` 读取等同于当前用户的 `global`，保存时自动归入当前项目或个人；`global` 仅供读取。新 Python 核心分别决定读写范围：搜索默认 global，采集批次保存当前项目。Python 的 `search_scope` 留空继承这个默认值，显式 `repo` 才按项目筛选。无需修改公共设置来开启跨项目共享。启用 `shared-v2` 后，旧的 `global_search` 开关也不再决定共享查询范围。状态栏数量来自共享范围统计和账号总量，不是某次语义搜索返回的条数；过期记录是否计入以括号标注为准。

自动召回先按相似度筛选，再去重并限制最多 5 条、正文含来源最多 4000 字符。当前项目只小幅排序优先；临时摘要不自动注入。历史记忆作为参考，当前指令、源码和验证结果优先。手动搜索可降低门槛查看历史，已有数据不会因召回规则而被清理。

Claude/ZCode 原生 Markdown 镜像可选，关闭 `native_memory_sync` 不影响对话批次采集。OpenClaw 的自动 Dream 默认关闭，普通自动读取和保存不依赖整理或删除历史；需要自动整理时必须显式设置 `skills.dream.auto=true`。Hermes 保留宿主官方 provider，通过有结构检查和备份的共享 shim 连接；OpenClaw 官方进程内 OSS 模式与访问本包 HTTP 服务是不同方案，后者仍需要本包的 REST 适配。

详细契约和接入链路见 [共享规则与技术方案](docs/SHARING.md)。scope 是本地客户端协作规则，不是多租户安全边界；持有管理 API Key 的程序具有管理能力。

## 5. 日常命令

```bash
python3 mem0ctl.py status
python3 mem0ctl.py logs
python3 mem0ctl.py down
python3 mem0ctl.py up
```

`down` 保留数据库和历史卷。不要执行带 `--volumes` 的删除命令，除非明确要清空该部署的全部数据。更换目录时保持 `COMPOSE_PROJECT_NAME` 不变，才能继续使用原有命名卷。

## 文件目录

```text
docker-compose.yml       API + PostgreSQL/pgvector，两种架构共用
init-db.sh               首次空库创建独立应用数据库
.env.example             可分发的无密钥模板
mem0ctl.py               初始化、校验、导入、启停和读写检查
images/linux-arm64.tar   arm64 的 API 与 PostgreSQL 镜像
images/linux-amd64.tar   amd64 的 API 与 PostgreSQL 镜像
clients/configure.py     接收者自己的插件与配置生成器
clients/patch_hermes_shared_scope.py  检查宿主结构并备份的 Hermes 适配安装器
clients/plugins/         官方核心插件、本地宿主适配及预构建 JS
source/                  与服务镜像对应的 SDK、服务端源码
docs/                    安装说明、共享规则、维护和验证记录
Dockerfile               从干净 Python 基础镜像重新构建 API
SHA256SUMS               交付文件校验清单
LICENSE                  Apache-2.0
```

转交别人时发送原始压缩包和外部 `.sha256` 文件。运行 `init` 或 `configure` 后会产生自己的密钥，不能直接把已使用目录重新压缩转发；应保留原包或从干净源码重新制作发行包。
