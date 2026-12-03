# 配置、维护与重新构建

## 模型配置

LLM 与 embedding 可以使用不同密钥。`.env.example` 的默认组合是 OpenAI，服务镜像不含模型权重。

使用 OpenAI 兼容服务时，保留对应 provider 为 `openai`，填写该服务的模型名称和密钥：

```dotenv
# LLM 的 OpenAI 兼容根地址；在 .env 中自行添加此字段。
OPENAI_BASE_URL=https://your-model-service.example/v1
# Embedding 使用独立地址，填写完整 API 根地址。
MEM0_DEFAULT_EMBEDDER_BASE_URL=https://your-embedding-service.example/v1
```

`OPENAI_BASE_URL` 由 OpenAI LLM 适配器读取；embedding 地址使用专用变量。若 embedding 同样使用自定义服务，应显式填写其专用 URL。容器内的 `127.0.0.1` 指向容器自身；Docker Desktop 访问主机模型服务可使用 `host.docker.internal`。Linux Engine 需要自行配置可达的主机地址或 Compose `extra_hosts`，不能直接照抄 Desktop 地址。

`MEM0_DEFAULT_EMBEDDER_DIMS` 必须与模型实际输出维度一致。向量集合已经有数据后，不能直接更换 embedding 模型或维度；应使用新集合并明确设计迁移。不要为了启动新模型删除原卷。不是所有 SDK provider 的可选依赖都已装入精简镜像；需要额外 provider 时，先在 Dockerfile 安装所需依赖并重建验证。

修改 `.env` 后执行 `python3 mem0ctl.py up`，Compose 会按配置变化重建容器。若此前通过管理 API 保存过运行配置，应检查其持久化配置是否覆盖环境默认值。

## 端口和项目名

默认 API 仅在本机 `127.0.0.1:8888` 可访问，PostgreSQL 没有映射主机端口。已有 Mem0 或其他服务占用端口时，修改 `MEM0_API_PORT`，然后重新生成 Agent 配置。无需修改 Compose 文件。

`COMPOSE_PROJECT_NAME` 决定命名卷与容器归属。首次使用可自定义；部署已有数据后不要随意改名，否则会创建另一个空库，看起来像记忆丢失。

## 数据位置和备份

| 命名卷 | 数据 |
|---|---|
| `<项目名>_pgdata` | PostgreSQL 应用库、向量库及记忆内容 |
| `<项目名>_history` | SQLite 历史记录与 SDK 本地状态 |

`init-db.sh` 仅在 PostgreSQL 空数据卷的首次初始化中执行，按 `APP_DB_NAME` 创建应用库；向量库由 PostgreSQL 入口创建，pgvector 扩展由 SDK 初始化。已有数据库不会因重启重复初始化。

升级前同时备份 PostgreSQL、history 卷、`.env` 和 Agent 配置。PostgreSQL 可用 `pg_dump`/`pg_dumpall` 做逻辑备份；history 卷应在停止 API 写入后备份。备份会包含自己的密钥和已有记忆，必须与可分发原包分开保存。`down` 默认保留卷，正常启停不需要重建镜像。

## 故障定位

| 现象 | 检查 |
|---|---|
| 镜像找不到 | 先执行 `mem0ctl.py load`，确认 `.env` 的 `MEM0_ARCH` |
| `exec format error` | 导入了错误架构；确认 Docker 守护进程架构 |
| 端口占用 | 修改 `MEM0_API_PORT` 并重生成客户端连接 |
| 数据库不存在 | 查看 PostgreSQL 首次初始化日志、`APP_DB_NAME`；已有卷不会重跑初始化 |
| 初始化脚本权限错误 | 保留压缩包内权限；Linux/macOS 可执行 `chmod 755 init-db.sh` |
| HTTP 401 | 检查当前部署生成的 Key 和旧环境变量/插件 UI 覆盖 |
| 服务健康、检索报错 | `check --exercise` 检查 embedding Key、地址、模型与维度 |
| 自动提取没有结果 | 检查 LLM 服务；`--exercise` 只验证原文写入和 embedding，不验证 LLM |
| 另一 Agent 看不到 | 核对 user、canonical project ID、scope，并重启旧进程 |
| 只见工具、没有自动召回 | 检查安装的是完整插件还是仅 MCP 连接参数 |

启动日志：`python3 mem0ctl.py logs`。需要数据库日志时，在本目录执行 `docker compose --env-file .env logs --tail 100 postgres`。日志和完整 `docker compose config` 可能含本机配置，转发前应检查敏感信息。

## 从包内源码重新构建

只改 Agent 配置不需要重建服务镜像。修改服务端 SDK、路由或 Python 依赖才需要重建 API 镜像。Compose 按架构使用不同标签，因此一个文件同时适用于 arm64 和 amd64。

在包根目录构建某一架构：

```bash
docker buildx build --platform linux/arm64 --load \
  -t mem0-portable:shared-v2-20261016-arm64 .
docker buildx build --platform linux/amd64 --load \
  -t mem0-portable:shared-v2-20261016-amd64 .
```

跨架构构建需要 Buildx 和可用的仿真或原生构建节点。Docker Desktop 的多架构能力见 [Docker 官方说明](https://docs.docker.com/build/building/multi-platform/)。在 amd64 原生 Linux 上通常只需要构建 amd64。

Dockerfile 从固定 digest 的 Python 3.12 基础镜像构建，将包内 SDK 安装为 `mem0ai`，不会复制任何现有运行容器。`.dockerignore` 只允许构建所需源码进入上下文。重新构建需要联网下载 Python 依赖；预构建镜像已经冻结实际安装内容，依赖列表见 `docs/build/`。Dockerfile 中依赖约束不是完整哈希锁，未来重新解析依赖可能得到不同构建结果。

重新导出分发镜像时，每个 tar 同时包含对应 API 与 PostgreSQL：

```bash
docker save -o images/linux-arm64.tar \
  mem0-portable:shared-v2-20261016-arm64 mem0-portable-postgres:pg17-arm64
docker save -o images/linux-amd64.tar \
  mem0-portable:shared-v2-20261016-amd64 mem0-portable-postgres:pg17-amd64
```

修改包内任何受校验文件后，原 `SHA256SUMS` 不再有效。正式重新发行应从干净源码运行仓库中的 `scripts/package_portable_mem0.py`，重新导出镜像、验证和生成校验清单，不能把使用过的 `.env` 或数据卷压入包中。

## 许可证与来源

Mem0 源码采用 Apache-2.0，见根目录 [LICENSE](../LICENSE)。Hermes 适配器保留其 Apache-2.0 与 MIT 第三方声明，见 [插件许可证](../clients/plugins/hermes-plugin-mem0/LICENSE)。PostgreSQL、pgvector、Python 和镜像依赖保留各自上游许可证；其声明随镜像的系统包与 Python distribution 信息提供。

服务与客户端使用本地 shared-v2 定制代码，版本号中的 `local.sharedv2` 用于区分官方云端插件。请保留这些版本标识和来源信息。
