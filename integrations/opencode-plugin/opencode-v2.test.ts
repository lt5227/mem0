import {expect, test} from "bun:test";
import {mkdtempSync, mkdirSync, writeFileSync, rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import plugin from "./opencode-v2";

test("V2: register tools and skills, recall per session, capture only a complete current turn once", async () => {
  const home = mkdtempSync(join(tmpdir(), "mem0-opencode-v2-"));
  const env = {HOME: home, MEM0_MODE:"self-hosted", MEM0_OUTBOX_DIR: join(home, "outbox"),
    MEM0_API_URL:"http://127.0.0.1:18888", MEM0_SCOPE_POLICY:"shared-v2", MEM0_USER_ID:"test-user",
    MEM0_API_KEY:"", MEM0_PROJECT_ID:"test-project", MEM0_TELEMETRY:"false", DO_NOT_TRACK:"1"};
  const previous = new Map(Object.keys(env).map(key => [key, process.env[key]]));
  const previousFetch = globalThis.fetch;
  const requests: any[] = [];
  const maps: Record<string, any> = {tool:{}, skill:{}, command:{}};
  const hooks: Record<string, any> = {};
  const domain = (key: string) => ({
    hook: async (name: string, callback: any) => { hooks[name] = callback; },
    transform: async (edit: any) => edit({
      add: (item: any) => { maps[key][item.name] = item; },
      get: (id: string) => maps[key][id],
      list: () => Object.values(maps[key]),
    }),
  });
  const messages: any[] = [
    {type:"user", id:"msg_old", text:"Older private prompt"},
    {type:"assistant", id:"msg_prior", time:{completed:100}, content:[{type:"text",text:"Prior answer"}]},
    {type:"user", id:"msg_new", text:"Confirm project plan. password=example-secret"},
    {type:"assistant", id:"msg_reply", time:{}, content:[
      {type:"reasoning",text:"not a public reply"}, {type:"text",text:"Confirmed plan."}]},
  ];
  try {
    Object.assign(process.env,env);
    mkdirSync(join(home,".mem0"));
    const settings = join(home,".mem0","settings.json");
    writeFileSync(settings,JSON.stringify({auto_search:true,auto_save:true}));
    globalThis.fetch = (async (url: string, init: RequestInit) => {
      const body = JSON.parse(String(init.body));
      requests.push({url:String(url),body});
      return Response.json({results:[{id:"r1", memory:"sample project fact"}]});
    }) as any;
    const dispose = await plugin.setup({
      location:{directory:home}, session:{...domain("session"),context:async()=>messages},
      tool:domain("tool"), shell:domain("shell"), skill:domain("skill"), command:domain("command"),
    } as any);
    expect(Object.keys(maps.tool)).toHaveLength(10);
    expect(maps.skill["mem0-search"]).toBeDefined();
    expect(maps.command["mem0-search"]).toBeDefined();
    const tool = maps.tool.search_memories;
    expect(tool.input.required).toEqual(["query"]);
    await expect(tool.execute({},{})).rejects.toThrow();
    const response = await tool.execute({query:"project plan"},{sessionID:"s1"});
    expect(JSON.parse(response.content).results[0].id).toBe("r1");
    const prompt = {sessionID:"s1",messageID:"msg_new",prompt:{text:messages[2].text}};
    await hooks.prompt(prompt);
    const context = {sessionID:"s1", system:[] as any[]};
    await hooks.context(context);
    expect(context.system[0].text).toContain("sample project fact");
    const other = {sessionID:"s2",system:[]};
    await hooks.context(other);
    expect(other.system).toHaveLength(0);
    expect(requests.some(r=>r.body.automatic===true && r.body.top_k===5)).toBe(true);
    const idle = () => hooks["experimental.idle"]({sessionID:"s1",background:[]});
    const saves = () => requests.filter(r => r.url.endsWith("/memories"));
    await idle();
    expect(saves()).toHaveLength(0);
    messages[3].time.completed = 150;
    await idle();
    await idle();
    expect(saves()).toHaveLength(1);
    expect(saves()[0].body).toMatchObject({project_id:"test-project",session_id:"s1",source_client:"opencode",infer:true});
    expect(saves()[0].body.messages).toEqual([{role:"user",content:"Confirm project plan. password=[REDACTED]"},{role:"assistant",content:"Confirmed plan."}]);
    expect(JSON.stringify(requests)).not.toContain("example-secret");
    writeFileSync(settings,JSON.stringify({auto_search:false,auto_save:false}));
    await hooks.prompt({...prompt,messageID:"msg_off"});
    const clean = {sessionID:"s1", system:[]};
    await hooks.context(clean);
    expect(clean.system).toHaveLength(0);
    await idle();
    expect(saves()).toHaveLength(1);
    await dispose?.();
  } finally {
    globalThis.fetch = previousFetch;
    for (const [k,v] of previous) if (v===undefined) delete process.env[k]; else process.env[k]=v;
    rmSync(home,{recursive:true,force:true});
  }
});
