# ZCode host adapter

This local adapter uses Mem0's official `agent-plugin-core` capture, evidence
store, persistent handoff queue, worker, redaction, MCP server and skill
templates. It is a ZCode compatibility target, not an upstream-published ZCode
plugin. `core/` and `skills/` are generated; do not edit them directly.

The installed ZCode runtime supplies session, prompt, successful/failed tool and
stop events. Its manifest uses `ZCODE_PLUGIN_ROOT`. It emits neither `PreCompact`
nor `SessionEnd`, so each Stop records the supplied final response through the
official core and immediately schedules a durable background checkpoint. Its
temporary single-message transcript is not a Claude transcript branch. No
Sidekick or speculative lifecycle events are registered.

For the local HTTP service, set `mode: self-hosted`, `api_url` and `user_id` in
`~/.mem0/settings.json`; keep credentials in the environment or private local
settings. The same-user default read scope is `global`, and the current project
remains the attribution for new project memories. An explicit repository search
narrows recall; it does not change the user's shared identity.

Use the shared connection/settings files or inherited `MEM0_*` environment for
both MCP and hooks. ZCode does not inject plugin `userConfig` values into hook
environments, so this manifest intentionally exposes no separate connection UI
that could point manual searches and automatic capture at different services.

Successful native Markdown writes under
`~/.zcode/cli/memories/projects/<key>/memory/` may be mirrored to the service.
This optional compatibility feature shares the official handoff/recovery
mechanism. Failed replacements keep the previous mirror. A mirror is keyed by
user, project, client source and relative file; repeated writes of identical
content do not add records. Disable it with `native_memory_sync: false`.

Build and validate from the repository root:

```bash
python integrations/agent-plugin-core/build/build.py zcode --kind native --sync
python integrations/agent-plugin-core/build/build.py zcode --kind native --check
python -m pytest integrations/zcode-plugin/tests
```
