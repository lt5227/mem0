import type {Plugin, Skill} from "@opencode/plugin";
import {tool} from "@opencode-ai/plugin";
import type {Config, Hooks, ToolContext} from "@opencode-ai/plugin";
import {AsyncLocalStorage} from "node:async_hooks";
import {readFileSync} from "node:fs";
import {join} from "node:path";
import Mem0Plugin from "./opencode-mem0";

// Only the active prompt belongs to this turn. Never replay older transcripts or
// save tool output, reasoning, cancelled generations or synthetic messages.
function completedTurn(messages: Awaited<ReturnType<Plugin.Context["session"]["context"]>>, promptID: string) {
  const start = messages.findLastIndex(m => m.type === "user");
  const user = messages[start];
  if (user?.type !== "user" || user.id !== promptID) return;
  const reply = messages.slice(start + 1).findLast(m => m.type === "assistant");
  if (reply?.type !== "assistant" || reply.error || !reply.time.completed) return;
  const text = reply.content.flatMap(part => part.type === "text" ? [part.text] : []).join("\n");
  if (!text.trim()) return;
  return {id: reply.id, user: user.text, assistant: text};
}

async function registerSkills(ctx: Plugin.Context, hooks: Hooks) {
  const config: Config & {skills?: {paths: string[]}} = {};
  await hooks.config?.(config);
  const dir = config.skills?.paths?.[0];
  if (!dir) return;
  const skills = Object.entries(config.command ?? {}).map(([name, command]) => {
    const path = join(dir, name, "SKILL.md");
    return {
      name, id: name, description: command.description, path,
      content: readFileSync(path, "utf8").replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n/, "").trim(),
    } as Skill.Info;
  });
  await ctx.skill.transform(editor => {
    for (const skill of skills) if (!editor.get(skill.id)) editor.add(skill);
  });
  await ctx.command.transform(editor => {
    for (const skill of skills) {
      editor.add({
        name: skill.name, description: skill.description,
        async execute({sessionID, prompt, delivery}) {
          await ctx.session.prompt({sessionID, ...prompt, delivery,
            text: prompt.text || `Run the ${skill.name} skill.`,
            skills: [...(prompt.skills ?? []), {id: skill.id}]});
        },
      });
    }
  });
}

const plugin: Plugin.Plugin = {
  id: "mem0",
  async setup(ctx) {
    const directory = ctx.location.directory;
    const session = new AsyncLocalStorage<string>();
    const prompts = new Map<string, string>();
    const hooks = await Mem0Plugin({
      directory, $: (strings: TemplateStringsArray) => Bun.$(strings).cwd(directory),
      activeSession: () => session.getStore(),
      releaseTurn: sessionID => { prompts.delete(sessionID); },
      async currentTurn(sessionID) {
        const prompt = prompts.get(sessionID);
        if (!prompt) return;
        const messages = await ctx.session.context({sessionID} as Parameters<typeof ctx.session.context>[0]);
        if (prompts.get(sessionID) === prompt) return completedTurn(messages, prompt);
      },
    });
    if (!hooks.tool) throw new Error("Mem0 backend not configured");

    // Convert each V1 Zod argument map once. V2 replays transforms on catalog reload.
    const tools = Object.entries(hooks.tool).map(([name, definition]) => {
      const args = tool.schema.object(definition.args).strict();
      const input = tool.schema.toJSONSchema(args, {target: "draft-7", io: "input"});
      delete input.$schema;
      return {name, definition, args, input};
    });
    await ctx.tool.transform(editor => {
      for (const {name, definition, args, input} of tools) {
        // Keep the named actions callable by the bundled /mem0-* skills.
        editor.add({name, description: definition.description, input, options: {codemode: false},
          async execute(raw, context) {
            const result = await session.run(context.sessionID, () =>
              definition.execute(args.parse(raw), context as unknown as ToolContext));
            return {content: typeof result === "string" ? result : result.output};
          },
        });
      }
    });
    await registerSkills(ctx, hooks);
    await ctx.session.hook("prompt", async event => {
      // Interrupted sessions may never emit an idle hook.
      if (prompts.size >= 512) prompts.delete(prompts.keys().next().value!);
      prompts.set(event.sessionID, event.messageID);
      const output = {parts: [{type:"text", text:event.prompt.text}]};
      await session.run(event.sessionID, () => hooks["chat.message"]?.(event,
        output as Parameters<NonNullable<Hooks["chat.message"]>>[1]));
    });
    await ctx.session.hook("context", async event => {
      const system: string[] = [];
      await hooks["experimental.chat.system.transform"]?.(
        {sessionID:String(event.sessionID)} as Parameters<NonNullable<Hooks["experimental.chat.system.transform"]>>[0],
        {system},
      );
      for (const text of system) event.system.push({type:"text", text});
    });
    await ctx.session.hook("experimental.idle", async ({sessionID, background}) => {
      if (background.length || !prompts.has(sessionID)) return;
      try {
        await session.run(sessionID, () => hooks.event?.({event:{type:"session.idle",properties:{sessionID}}}));
      } catch {
        console.warn("[mem0] Could not capture completed turn");
      }
    });
    await ctx.session.hook("compaction", async ({sessionID, system}) => {
      const context: string[] = [];
      await session.run(sessionID, () => hooks["experimental.session.compacting"]?.({sessionID}, {context}));
      for (const text of context) system.push({type:"text", text});
    });
    await ctx.shell.hook("create.before", async event => {
      const env: Record<string,string> = {};
      await hooks["shell.env"]?.({cwd:event.cwd},{env});
      Object.assign(event.env, env);
    });
    await ctx.tool.hook("execute.before", event =>
      hooks["tool.execute.before"]?.({...event,callID:event.id},{args:event.input}));
    await ctx.tool.hook("execute.after", async event => {
      const raw = event.status === "completed" ? event.result.content : event.error.message;
      const output = typeof raw === "string" ? raw : raw?.flatMap(p => p.type === "text" ? [p.text] : []).join("\n") ?? "";
      await session.run(event.sessionID, () => hooks["tool.execute.after"]?.(
        {...event,callID:event.id,args:event.input}, {output, title:event.tool, metadata:{}}));
    });
    return async () => {
      prompts.clear();
      session.disable();
      await hooks.dispose?.();
    };
  },
};

export default plugin;
