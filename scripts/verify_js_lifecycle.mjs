/** Exercise configured OpenCode and OpenClaw registered hooks against the local backend. */
import {registerHooks} from 'node:module';
import {pathToFileURL} from 'node:url';
import {readFileSync,readdirSync} from 'node:fs';
import {join} from 'node:path';
const root=process.env.PROBE_ROOT,user=process.env.PROBE_USER,nonce=process.env.PROBE_NONCE;
registerHooks({resolve(specifier,context,next){
 if(specifier==='openclaw/plugin-sdk/plugin-entry') return next(pathToFileURL('/opt/homebrew/lib/node_modules/openclaw/dist/plugin-sdk/plugin-entry.js').href,context);
 return next(specifier,context);
}});
const queryToken=client=>'SaffronLantern'+nonce+client;
const prompt=client=>`The team confirmed the ${queryToken(client)} release checklist requires regression tests before release tagging and documented verification evidence.`;
const answer=client=>`Confirmed reusable convention: ${queryToken(client)} means run regression tests before release tagging, then record the evidence.`;
const backend=process.env.MEM0_API_URL;
async function inventory(){
 const url=new URL('/v1/shared-memory/memories',backend);
 for(const [key,value] of Object.entries({user_id:user,source_client:'codex',scope:'global',top_k:'1000'}))url.searchParams.set(key,value);
 const response=await fetch(url,{headers:{'X-API-Key':process.env.MEM0_API_KEY||''}});
 if(!response.ok)throw new Error('inventory failed '+response.status);
 return (await response.json()).results;
}
async function waitFor(client){
 const until=Date.now()+120000;
 while(Date.now()<until){
  if((await inventory()).some(row=>row.memory.toLowerCase().includes(queryToken(client).toLowerCase())))return;
  await new Promise(resolve=>setTimeout(resolve,500));
 }
 throw new Error(client+' automatic extraction not observed');
}
const {default:plugin}=await import(pathToFileURL(join(root,'integrations/opencode-plugin/dist/index.js')).href);
const info={id:'assistant-complete',role:'assistant',parentID:'user-complete',time:{completed:Date.now()}};
const hooks=await plugin({$:()=>({quiet:async()=>({stdout:Buffer.from('test-branch')})}),client:{app:{log:async()=>{}},session:{messages:async()=>({data:[{info:{id:'user-complete',role:'user'},parts:[{type:'text',text:prompt('opencode')}]},{info,parts:[{type:'text',text:answer('opencode')}]}]})}}});
await hooks.event({event:{type:'session.idle',properties:{sessionID:'opencode-lifecycle'}}});
await waitFor('opencode');
process.env.MEM0_PROJECT_ID='lifecycle-project-b';
await hooks['chat.message']({sessionID:'opencode-read'},{parts:[{type:'text',text:`What is the confirmed ${queryToken('hermes')} release checklist?`}]});
const context={system:[]};await hooks['experimental.chat.system.transform']({sessionID:'opencode-read'},context);
if(!context.system.join('\n').includes(queryToken('hermes')))throw new Error('OpenCode cross-agent automatic recall failed');
console.log(JSON.stringify({client:'opencode',auto_capture:true,infer:true,cross_project_recall:true,cross_agent_recall:true,status:'passed',native_entry:join(root,'integrations/opencode-plugin/dist/index.js')}));
const {default:claw}=await import(pathToFileURL(join(root,'integrations/openclaw/dist/index.js')).href);
const events=new Map();
const noop=()=>{};
const api={pluginConfig:{mode:'self-hosted',baseUrl:backend,userId:user,autoCapture:true,autoRecall:true,topK:5,searchThreshold:0.45,skills:{recall:{mode:'smart',tokenBudget:1500},triage:true,dream:{auto:false}}},
 logger:{info:noop,warn:noop,error:noop,debug:noop},resolvePath:p=>p,registerTool:noop,registerCli:noop,registerCommand:noop,registerService:noop,registerMemoryCapability:noop,
 on:(event,handler)=>events.set(event,[...(events.get(event)||[]),handler])};
claw.register(api);
process.env.MEM0_PROJECT_ID='lifecycle-project-a';
const ctx={sessionKey:'agent:main:mem0-lifecycle-'+nonce,workspaceDir:'/private/tmp/lifecycle-project-a',agentId:'main'};
for(const handler of events.get('agent_end')||[])await handler({success:true,messages:[{role:'user',content:prompt('openclaw')},{role:'assistant',content:answer('openclaw')}]},ctx);
await waitFor('openclaw');
process.env.MEM0_PROJECT_ID='lifecycle-project-b';
const outputs=[];
for(const handler of events.get('before_prompt_build')||[])outputs.push(await handler({prompt:`What is the confirmed ${queryToken('opencode')} release checklist?`},{...ctx,sessionKey:'agent:main:mem0-read-'+nonce,workspaceDir:'/private/tmp/lifecycle-project-b'}));
if(!JSON.stringify(outputs).includes(queryToken('opencode')))throw new Error('OpenClaw cross-agent automatic recall failed');
console.log(JSON.stringify({client:'openclaw',auto_capture:true,infer:true,cross_project_recall:true,cross_agent_recall:true,status:'passed',native_entry:join(root,'integrations/openclaw/dist/index.js')}));
