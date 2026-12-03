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
