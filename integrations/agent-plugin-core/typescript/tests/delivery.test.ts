import assert from "node:assert/strict";
import test from "node:test";
import {mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {DurableDelivery} from "../src/delivery.ts";

test("failed delivery survives restart; receipt deduplicates and drops conversation", async () => {
 const dir=mkdtempSync(join(tmpdir(),"mem0-delivery-"));
 try {
  const first=new DurableDelivery<string>(dir, async()=>{throw new Error("offline")});
  first.enqueue("stable-turn", "private conversation");
  await first.drain();
  const path=join(dir,readdirSync(dir).find(name=>name.endsWith('.json'))!);
  const failed=JSON.parse(readFileSync(path,"utf8"));
  assert.equal(failed.value,"private conversation");
  assert.equal(failed.done,false);
  writeFileSync(path,JSON.stringify({...failed,due:0}));
  let sends=0;
  const restarted=new DurableDelivery<string>(dir,async value=>{assert.equal(value,"private conversation");sends++});
  await restarted.drain();
  restarted.enqueue("stable-turn", "private conversation");
  await restarted.drain();
  assert.equal(sends,1);
  assert.deepEqual(JSON.parse(readFileSync(path,"utf8")),{done:true,attempts:1,due:0});
 } finally {rmSync(dir,{recursive:true,force:true})}
});

test("a job that keeps failing waits longer each time and is still delivered later", async () => {
 const dir=mkdtempSync(join(tmpdir(),"mem0-delivery-"));
 try {
  const failing=new DurableDelivery<string>(dir, async()=>{throw new Error("502")});
  failing.enqueue("stable-turn", "private conversation");
  const path=join(dir,readdirSync(dir).find(name=>name.endsWith('.json'))!);
  const waits: number[]=[];
  for (const attempts of [7,8,9]) {
   writeFileSync(path,JSON.stringify({value:"private conversation",done:false,attempts,due:0}));
   const before=Date.now();
   await failing.drain();
   waits.push(Math.round((JSON.parse(readFileSync(path,"utf8")).due-before)/1000));
  }
  assert.ok(waits[1]>waits[0] && waits[2]>waits[1], `intervals stopped growing: ${waits}`);
  // Thousands of failures must neither overflow the interval nor drop the job.
  writeFileSync(path,JSON.stringify({value:"private conversation",done:false,attempts:5000,due:0}));
  await failing.drain();
  const retained=JSON.parse(readFileSync(path,"utf8"));
  assert.equal(retained.value,"private conversation");
  assert.ok(Number.isFinite(retained.due) && retained.due>Date.now()+3_500_000 && retained.due<=Date.now()+3_600_000);
  writeFileSync(path,JSON.stringify({...retained,due:0}));
  const sent: string[]=[];
  await new DurableDelivery<string>(dir,async value=>{sent.push(value)}).drain();
  assert.deepEqual(sent,["private conversation"]);
 } finally {rmSync(dir,{recursive:true,force:true})}
});
