import { createHash, randomUUID } from "node:crypto";
import { mkdirSync, readFileSync, readdirSync, renameSync, writeFileSync, rmSync, statSync, utimesSync, linkSync } from "node:fs";
import { join } from "node:path";

// A rejected write can cost model calls on every retry; an outage is caught up within this wait.
const MAX_RETRY_MS = 3_600_000;

/** Double the wait after every failure up to the cap; a job is never given up. */
const retryDelay = (attempts: number): number => Math.min(MAX_RETRY_MS, 1000 * 2 ** attempts);

/** Persist before HTTP. Receipts survive restart; a failed send is never discarded. */
export class DurableDelivery<T> {
  private active?: Promise<void>;
  private timer?: ReturnType<typeof setTimeout>;
  readonly directory: string;
  private readonly send: (value: T) => Promise<unknown>;
  constructor(directory: string, send: (value: T) => Promise<unknown>) {
    this.directory = directory;
    this.send = send;
    mkdirSync(directory, { recursive: true, mode: 0o700 });
  }
  enqueue(key: string, value: T): void {
    const path = join(this.directory, createHash("sha256").update(key).digest("hex") + ".json");
    const temporary = path + "." + randomUUID() + ".tmp";
    // Exclusive creation also deduplicates concurrent host events.
    try {
      writeFileSync(temporary, JSON.stringify({ value, done: false, attempts: 0, due: 0 }), { flag: "wx", mode: 0o600 });
      linkSync(temporary, path);
    }
    catch (error) { if ((error as NodeJS.ErrnoException).code !== "EEXIST") throw error; }
    finally { rmSync(temporary, { force: true }); }
  }
  drain(): Promise<void> {
    if (this.active) return this.active;
    this.active = this.deliver().finally(() => { this.active = undefined; });
    return this.active;
  }
  private async deliver(): Promise<void> {
    const lock = join(this.directory, "writer.lock");
    const owner = randomUUID();
    try { mkdirSync(lock); }
    catch (error) {
      if ((error as NodeJS.ErrnoException).code !== "EEXIST") throw error;
      // A killed process leaves only a lease. HTTP calls have a shorter timeout.
      if (Date.now() - statSync(lock).mtimeMs > 600_000) rmSync(lock, { recursive: true, force: true });
      this.retry();
      return;
    }
    const ownerFile = join(lock, "owner");
    writeFileSync(ownerFile, owner, {mode: 0o600});
    try {
      for (const file of readdirSync(this.directory).filter((name) => name.endsWith(".json"))) {
        if (readFileSync(ownerFile, "utf8") !== owner) return;
        utimesSync(lock, new Date(), new Date());
        const path = join(this.directory, file);
        let job;
        try { job = JSON.parse(readFileSync(path, "utf8")); }
        catch { this.retry(); continue; }
        if (job.done) continue;
        if (job.due > Date.now()) { this.retry(); continue; }
        try {
          await this.send(job.value);
          job.done = true;
          // Successful receipts keep the key but no conversation text.
          delete job.value;
        } catch {
          job.attempts++;
          job.due = Date.now() + retryDelay(job.attempts);
          this.retry();
        }
        const temporary = path + "." + randomUUID() + ".tmp";
        writeFileSync(temporary, JSON.stringify(job), { mode: 0o600 });
        renameSync(temporary, path);
      }
    } finally {
      try { if (readFileSync(ownerFile, "utf8") === owner) rmSync(lock, { recursive: true, force: true }); }
      catch { /* A successor owns the lease; leave it alone. */ }
    }
  }
  private retry(): void {
    if (this.timer) return;
    this.timer = setTimeout(() => { this.timer = undefined; void this.drain().catch(() => this.retry()); }, 2000);
    this.timer.unref?.();
  }
}
