# Agent 安装与配置

先完成主目录 [README](../README.md) 中的服务启动和 `python3 clients/configure.py`。以下命令均在接收者自己的机器执行。配置生成器不会安装或升级 Agent 本体。

## 公共设置

| 文件 | 内容 |
|---|---|
| `~/.mem0/connection.json` | 本机 API URL、接收者生成的 API Key、共同 `user_id`，权限 600 |
| `~/.mem0/settings.json` | `self-hosted` 模式、`shared-v2` 规则、自动召回/提取开关 |
| `~/.mem0/portable-shared-v2/generated/` | 各 Agent 的配置片段 |
| `~/.mem0/portable-shared-v2/plugins/` | 安装到本机的插件资产 |

Python 适配器和 OpenCode 包装入口读取连接文件；OpenClaw 与 Hermes 使用其配置片段中的接收者密钥。**不要把生成目录发给别人**。若修改 `.env` 的 API Key、端口或用户身份，重新执行配置生成器，并把更新后的 OpenClaw/Hermes 片段合并到实际宿主配置。

本包默认开启服务鉴权，因此正常部署需要接收者生成的 API Key。只有服务明确设置 `AUTH_DISABLED=true` 时，本地客户端才可不带 Key；不要为无鉴权服务填写虚构 Key。连接现有本地服务不要求升级模型或 Agent 本体，宿主满足插件接口要求即可。

旧的环境变量和插件 UI 中显式填写的值可能优先于共享设置。切换部署前，检查 `MEM0_API_KEY`、`MEM0_API_URL`、`MEM0_USER_ID`、`MEM0_MODE`、`MEM0_CODE_SEARCH_SCOPE`，以及 Claude 的插件选项，避免旧密钥、云端模式或显式 `repo` 覆盖新默认。Claude 插件的 mode、URL、user、key、search_scope 选项留空时继承公共连接和后端默认；ZCode 刻意不提供独立连接 UI，MCP 与钩子共读公共配置。连接文件路径可通过 `MEM0_CONNECTION_FILE` 指定。

Codex、Claude Code 使用官方 `agent-plugin-core` 0.3.3，ZCode 复用同一核心并适配宿主事件。它们使用 Python 3.10+ 和 Git，运行入口为 `core/mcp_server.py` 及各宿主 hook adapter，不再创建旧版 MCP venv，也不再依赖 Bash/jq 启动脚本。宿主必须能找到正确的 `python3`；macOS 自带的 Python 3.9 不满足要求。

这些插件以官方运行核心为主，增加必要的本地 HTTP、共享范围及历史兼容边界。官方原版主要使用 Platform 协议，不能只把 URL 改成本地地址。安装同一插件的官方云端包和本包并同时启用，会导致重复钩子；只保留当前需要的入口。

## Codex

本包提供基于官方 Codex 插件 0.3.3、连接本地服务的 marketplace。安装：

```bash
codex plugin marketplace add "$HOME/.mem0/portable-shared-v2/codex-marketplace"
codex plugin add mem0@mem0-local-codex
```

桌面版在插件页面确认启用该本地插件，然后重启 Codex 并新建会话。已有其他来源的 `mem0` 插件时，禁用旧来源，避免两套自动提取钩子并行执行。不要卸载或覆盖无关插件。

安装后，在 Codex CLI 新会话中执行 `/hooks`，逐项核对本包 Mem0 hook 的来源和命令，对已审查的 Mem0 项选择 **Trust** 并确认处于 Active 状态。安装或启用插件不会自动信任其中的 hook；未信任的新定义会被跳过。信任绑定当前定义的 hash，更新后出现新增或变更项时需要重新审查。按 [官方 hook 审查与信任说明](https://learn.chatgpt.com/docs/hooks#review-and-trust-hooks) 和 [插件生命周期 hook 说明](https://developers.openai.com/plugins/build/plugins#bundled-mcp-servers-and-lifecycle-hooks) 完成这个步骤。

完成信任后重新打开会话，再验证首次提问召回、本地采集及后台交付。MCP 显示 Connected 或 `search_memories` 可用，只能证明工具链路连通，不能证明自动读取和保存的 hook 已运行。

如果当前 Codex 版本没有 `plugin` 子命令，先检查 `codex --help`；可在支持本地 marketplace 的桌面版注册上述目录，或按 Codex 的 MCP 配置格式使用 `generated/codex-mcp.json` 中的 server 参数。该 JSON 是连接参数参考，不能整份覆盖 `config.toml`。仅注册 MCP 时提供 `search_memories`，不包含插件的自动采集、批量保存和首条提问召回。

命令格式依据 [OpenAI 插件构建说明](https://developers.openai.com/plugins/build/plugins)。较旧宿主缺少插件支持时才需要升级 Codex；单纯更换 Mem0 后端不要求升级模型或 Agent。

## Claude Code

在终端执行：

```bash
claude plugin marketplace add "$HOME/.mem0/portable-shared-v2/claude-code-marketplace"
claude plugin install mem0@mem0-local-claude-code
```

在 Claude Code 的插件管理中启用 `mem0@mem0-local-claude-code`。此包使用官方 Claude Code 0.3.3 运行核心和本地 HTTP 传输；若已有官方云端或其他来源的 Mem0，禁用旧来源的同类自动钩子。插件的 mode、URL、user、key、search_scope 选项留空，以继承本包生成的公共设置及同用户 global 读取。退出并重新启动 Claude Code，打开目标项目的新会话。

无插件管理能力的宿主可合并 `generated/claude-code-mcp.json` 中的 `mcpServers.mem0`，但这条路径只提供 MCP 搜索。完整自动召回、持久采集、后台保存和可选原生记忆镜像需要 marketplace 插件。加载后运行 `/mem0:status` 检查采集状态、待提交任务和连接，不能仅凭工具出现就判断自动保存已生效。

## Cursor（复用已安装的 Claude Code 插件）

Cursor 支持自动导入本机已启用的 Claude Code 插件。完成上面的 Claude Code 安装后，在部署包根目录执行：

```bash
python3 clients/install_cursor_capture.py \
  --plugin-id mem0@mem0-local-claude-code \
  --python /absolute/path/to/python3
```

这里的 Python 必须是本机可用的 Python 3.10+。安装器会备份原文件，补充 Cursor 事件兼容入口，并在 `~/.cursor/hooks.json` 中增加 `afterAgentResponse` 采集。MCP 仍复用已导入的入口，连接同一个本地服务和用户；已有的其他钩子会保留。若 Cursor 未启用 Claude 插件导入，本方式不适用；不要同时启用独立的完整 Cursor Mem0 插件，避免重复采集。

回复内容由 Cursor 原生事件采集，每轮 `Stop` 将内容交给 `~/.mem0/cursor-plugin` 下的持久后台队列，然后由服务提取长期记忆。保存不依赖窗口关闭时的 `sessionEnd`，也不等于每条消息都会成为长期记忆。跨 Agent、跨项目检索继续使用同用户的 global 默认范围。

Cursor 通常会自动重载用户钩子；新建聊天验证保存和检索，未加载时执行 **Developer: Reload Window**。升级已导入的 Claude 插件后，重新执行本安装器以刷新路径。验证应区分安装、连接、进入本地队列和服务端真正入库四个状态。

## ZCode

在 ZCode 的本地插件或 marketplace 管理入口导入：

```text
~/.mem0/portable-shared-v2/zcode-marketplace
```

选择并启用其中的 Mem0，使用公共共享设置，不单独填写插件连接选项。本包的 ZCode 版本为 `0.3.3+local.1`，是官方核心的薄宿主适配，并非官方单独发布的 ZCode 插件。宿主需要识别 `.zcode-plugin/plugin.json`、`hooks/hooks.json` 和 stdio MCP；适配器映射 ZCode 实际提供的会话、提问、成功/失败工具及 Stop 事件。宿主没有 PreCompact/SessionEnd，因此每轮 Stop 记录最终回答并交给同一持久后台机制提交；不等待宿主不会发出的事件。ZCode 不同发行版的菜单、CLI 能力不同，本包不假设存在统一的安装子命令。

若没有本地插件入口，但支持自定义 MCP，合并 `generated/zcode-mcp.json`。其中所有路径已经展开为接收者本机的绝对路径。此方式只提供记忆工具，不能代替完整插件的自动钩子。重启 ZCode 后检查 Mem0 工具是否出现。

## OpenCode

本包包含预构建的 `0.4.3-local.sharedv2.20261022` 插件，入口自动读取公共连接文件。将 `generated/opencode.json` 的 `plugin` 数组项追加到 OpenCode 实际使用的配置中，常见位置为 `~/.config/opencode/opencode.json`，也可以按项目配置。保留已有的其他插件。

本地后端写入同步完成，`get_event_status` 明确不支持 Platform 异步事件；按返回的记忆 ID 读回验证。`get_memories` 使用有界客户端分页，返回 `has_more`，不虚构总数；大于列表窗口的请求需缩小项目范围。

生成片段的形式为：

```json
{
  "plugin": ["/接收者目录/.mem0/portable-shared-v2/plugins/opencode-plugin"]
}
```

使用生成文件中的实际路径，不要照抄占位目录。插件运行环境需要 Bun，包内已包含运行用 JS，无需重新编译。删除配置中同功能的旧 Mem0 插件路径，重启 OpenCode 并新建会话。可观察到 Mem0 工具与自动召回事件后，再进行跨 Agent 验证。

## OpenClaw

本包插件版本 `1.2.3-local.sharedv2.20261022`，manifest 声明宿主 API 最低 `2026.4.24`。更旧宿主需先升级到兼容版本，符合要求的宿主不因本次 Mem0 配置而必须升级。

先安装该插件的生产依赖：

```bash
cd "$HOME/.mem0/portable-shared-v2/plugins/openclaw"
pnpm install --prod --ignore-scripts
```

将 `generated/openclaw.json` 合并到实际的 `openclaw.json`：追加 `plugins.allow`、追加 `plugins.load.paths`，把 `plugins.slots.memory` 设为 `openclaw-mem0`，合并 `plugins.entries.openclaw-mem0`。保留其他 allow 项、entries 和加载路径；不要用片段替换整个配置文件。该片段已填写接收者的 URL、Key、user ID，模式为 `self-hosted`。

然后执行宿主提供的 Gateway 重启命令；支持该命令的版本可执行：

```bash
openclaw gateway restart
openclaw plugins list
```

确认 `openclaw-mem0` 已加载，再开新对话。若宿主另行启用了 memory-core 的 Dreaming 协作能力，按宿主配置保留；不能仅因它同时加载就判断冲突。

本包保留官方插件主体和连接现有 HTTP 服务所需的 `self-hosted` provider。官方 `open-source` 模式在插件进程内使用 SDK，不等同于连接这套 Docker REST 服务。保留的本地 Dream 默认手动运行，自动触发必须显式配置 `skills.dream.auto=true`；普通自动读取和保存无需开启它，也不会仅凭记忆年龄清理长期历史。

## Hermes

Hermes 存在两条加载路径，必须按宿主实际加载的 provider 选择。两条都使用本机 Mem0 的 HTTP API。

### 仍内置 Mem0 的 Hermes

先通过 Hermes 安装目录和插件列表找到实际加载的 `plugins/memory/mem0`，例如某些安装方式位于 `~/.hermes/hermes-agent/plugins/memory/mem0`。暂停正在运行的 Hermes 会话，执行：

```bash
python3 clients/configure.py --hermes-plugin-root "/实际加载的/plugins/memory/mem0"
```

补丁器复用包内 `clients/patch_hermes_shared_scope.py`，在写入前检查 bundled/standalone 的实际自动召回调用结构，备份后植入共享 shim。自动 prefetch 标记为 `automatic=true`，手动工具查询不继承该标记；保留官方 provider、工具和 HTTP 路由选择；本地 HTTP 自动保存增加持久队列，替换原先等待 5 秒后可能放弃下一轮的投递方式。遇到未知源码结构会拒绝修改，不能强行套用。备份位于该 provider 下的 `shared-v2-backup-*`；Hermes 更新可能覆盖补丁，需要重新检查。

### 已迁移到独立 provider 的 Hermes

需要宿主已经支持独立 memory provider 和本地路径安装。先检查 `hermes plugins install --help`，按该版本支持的本地安装方式安装 `~/.mem0/portable-shared-v2/plugins/hermes-plugin-mem0`，再启用 `mem0`。插件需要 Python 3.11+、`mem0ai>=2.0.10,<3`、`httpx>=0.27,<1`，宿主安装器未自动处理依赖时，在 **Hermes 自己的 Python 环境** 中按插件 `pyproject.toml` 安装。

宿主仍内置 provider 时通常优先加载内置实现，额外安装独立包不会自动替换；不要仅凭“安装成功”判断共享规则已经生效。

### 两条路径的公共配置

备份现有 profile 的 `mem0.json`，把 `generated/hermes-mem0.json` 的字段合并进去；默认 profile 目录通常是 `~/.hermes`，多 profile 应各自处理。Hermes 主配置选择 `memory.provider: mem0`，或通过交互式 `hermes memory setup mem0` 选择。

生成配置中 `mode: platform` 配合非空 `host: http://127.0.0.1:8888` 表示 HTTP 自托管后端，这是官方 provider 的路由约定；`mode: oss` 则选择进程内 SDK。连接现有服务不需要升级 Hermes 本体，也不应为了包名更新而强行替换宿主内置 provider。结束旧会话并重新启动 CLI/Desktop/Gateway，执行 `hermes memory status` 确认可连接，再确认自动 prefetch 的共享规则已生效。

## 统一项目身份与验收

在同一项目中启动各 Agent 时设置相同的 `MEM0_PROJECT_ID`，例如：

```bash
export MEM0_PROJECT_ID=team-demo
```

GUI 宿主未继承终端环境时，可以在各自 MCP/运行配置注入该变量，或者编辑公共 `~/.mem0/project_map.json`，用绝对工作目录映射同一个 ID：

```json
{
  "/本机/项目目录": "team-demo"
}
```

也支持 Git remote 自动生成项目 ID。不同 clone/SSH/HTTPS remote 想合并为同一项目时，显式映射最稳妥。没有项目上下文时仍默认检索该用户名下共享与旧版记忆；新增长期知识归个人共享，不把插件安装目录当项目。

官方 Python MCP 只提供 `search_memories`。其 `scope=global` 是默认同用户共享读取，`scope=repo` 显式限定当前项目，`dir` 增加目录约束，`mine` 查询个人共享桶。本地还可显式传 `project_id` 查询任意指定项目，传入即按该项目硬筛；省略仍默认 global，Platform 模式不支持这个本地参数。REST 的 `scope=project` 对应 Python 的项目筛选。旧插件 `add_memory` 等工具不再由这个 MCP 分支提供，保存依靠采集钩子、后台 worker 和 `/mem0:remember` 提交技能。

验收时先使用隔离身份和合成约定，在一个 Agent 完成可提取对话并确认交付成功，再让另一个 Agent 在同项目和不同项目搜索；默认均应发现相关共享记录，显式项目范围才缩小搜索。可再用支持写入的原生工具或 REST 保存 `personal` 偏好，验证其他 Agent 默认可读。完成后按准确 ID 清理测试记录。仅看到工具列表不代表自动召回已运行；要分别确认手动搜索、自动钩子、服务端保存和新会话行为。

六端的安装入口受宿主版本影响。交付验证覆盖双架构服务与适配器/配置生成；接收者机器的所有 GUI 宿主仍需按上述步骤做实际验收，详见 [验证记录](VALIDATION.md)。

## 自动行为与重载

Codex、Claude Code、ZCode：首条提问默认达到 20 字符时自动召回，后续通过显式搜索补查。Codex/Claude 的钩子先持久采集，默认五轮完成对话或大输入触发后台批次；空闲五分钟、PreCompact、SessionEnd 提交剩余内容。ZCode 只使用宿主确实提供的事件，每轮 Stop 安排持久后台提交，不依赖缺失的 PreCompact/SessionEnd。`MEM0_CODE_IDLE_FLUSH_SECONDS` 可调整空闲等待，`MEM0_CODE_AUTO_FLUSH=false` 关闭自动提交；关闭后仍需显式提交已采集内容。待交付任务可在后续 SessionStart 恢复，网络故障或强制退出可能延迟保存。采集记录、待办状态和服务端记忆是不同状态。

Claude/ZCode 成功的原生 Markdown 写入另有可选镜像路径，复用持久交付机制；设置 `native_memory_sync: false` 可关闭。镜像校验新分块完整后才替换旧记录；Codex 原生记忆目录不由此镜像器接管。只安装 MCP 服务不会触发以上生命周期事件。

OpenCode：chat.message 触发召回，每三条符合条件的用户消息自动提取一次，工具仍可主动保存。Hermes：prefetch 自动召回、sync_turn 后台提取，超时或后端繁忙时可能跳过，手动工具可补查；必须确认实际 provider 已打 guarded patch，不能只验证另一份独立包。OpenClaw：交互式 before_prompt_build 召回，成功的 agent_end 自动提取；shared 模式的 skills 模式也启用此捕获，已经调用记忆写工具的回合跳过重复提取。自动 Dream 默认关闭，自动化触发、子 Agent 等按各宿主既有规则跳过。

升级插件后，新启动的进程读取新代码。正在运行的 MCP 进程、Hermes/OpenCode 会话需要重载或新建，OpenClaw Gateway 需要重启；单独重建服务容器不能刷新客户端进程。无需仅为 shared-v2 升级 Agent 本体，只需使用符合插件最低版本要求的宿主。


## 2026-10-22 自动读写修复

同一 `user_id` 默认跨 Agent、跨项目读取相关共享和历史记忆，`project_id` 仅在显式筛选时缩小范围。自动注入受服务端相关度、条数和长度限制；当前指令、代码与实测结果优先于历史记忆。`private` 和 `session` 仍需明确选择，global 不代表所有用户。

| 客户端 | 自动读取时机 | 自动保存时机和故障恢复 |
|---|---|---|
| Codex / Claude Code | 会话启动召回工作偏好与相关约定；首个有意义的问题再次召回。过短或失败的问题不消耗首次召回机会 | 官方采集和提炼流程；会话结束、压缩、周期或空闲边界投递。单一后台写入进程按确认批次续传，失败退避重试，不再因五次失败或七天过期丢弃输入 |
| Cursor | `sessionStart` 使用原生 `additional_context`；问题召回缓存到下一次 `postToolUse` 或失败工具事件返回 | `afterAgentResponse` 记录回答，每轮 Stop 交给独立持久队列；不依赖关闭窗口时执行结束钩子 |
| ZCode | 启动和首次有效提问召回 | 每轮 Stop 持久提交，不等待宿主缺少的 SessionEnd |
| OpenCode | 每次有效问题召回，并通过 `experimental.chat.system.transform` 注入当前会话；不沿用其他会话的上下文 | 官方 `session.idle` 读取已完成的用户与最终回答；按原生消息 ID 去重，先写本地 outbox 再调用官方提炼。启动恢复未完成投递 |
| Hermes | 官方 provider 的每轮 prefetch，保留自动相关度门槛 | 完整问答先写 outbox，后台串行提炼；上一轮缓慢不会丢弃下一轮。正常退出时由独立工作进程继续，重启 provider 也能恢复 |
| OpenClaw | 官方 `before_prompt_build` 相关召回；保留非交互任务、初始化等过滤 | 官方 `agent_end` 筛选完整问答后持久排队；失败退避重试，Gateway 重启恢复。普通自动保存不依赖 Dream |

Cursor 的 `beforeSubmitPrompt` 没有官方支持的上下文注入字段。因此没有工具调用的首轮，主要依靠启动召回；精准问题召回在下一工具边界注入，必要时由记忆搜索工具补充。不能宣称它与支持 UserPromptSubmit 上下文的宿主完全相同。

本地队列默认位于各 Python 插件的数据目录；Cursor 单独位于 `~/.mem0/cursor-plugin`。OpenCode、OpenClaw、Hermes 的持久 outbox 位于 `~/.mem0/outbox/<client>/<backend-user-hash>`，可通过 `MEM0_OUTBOX_DIR` 调整父目录。失败输入保留在本机；完成后的 Node/Hermes 回执不保留原始对话。磁盘、服务及上游模型恢复可用后才能完成补存；服务端已提交但响应丢失时仍可能重投，不承诺严格一次交付。

升级后新建会话。OpenCode 和 Hermes 应退出旧进程再启动，OpenClaw 应重启 Gateway。Cursor 如未重载钩子，执行 Developer: Reload Window。Codex/Claude 需要重载插件或新建会话；仅新增或变更 hook 定义时按宿主要求重新信任。本次没有更换服务镜像或要求升级 Agent 本体。
