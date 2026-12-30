"use client";

import { useEffect, useState } from "react";
import { api } from "@/utils/api";
import { DREAM_ENDPOINTS } from "@/utils/api-endpoints";
import { DreamMemory, MemoryLifecycle } from "@/types/api";

function Entry({ label, memory }: { label: string; memory: DreamMemory }) {
  return (
    <li className="space-y-1">
      <p className="text-xs text-onSurface-default-tertiary">
        {label}
        {memory.created_at && ` · ${memory.created_at.slice(0, 10)}`}
      </p>
      <p className="line-clamp-3 text-sm text-onSurface-default-secondary">
        {memory.memory ?? "This memory was deleted."}
      </p>
    </li>
  );
}

/** Shows which memories replaced this one, and which ones it replaced. */
export function MemoryLifecyclePanel({ memoryId }: { memoryId: string }) {
  const [lifecycle, setLifecycle] = useState<MemoryLifecycle | null>(null);

  useEffect(() => {
    let current = true;
    setLifecycle(null);
    api
      .get<MemoryLifecycle>(DREAM_ENDPOINTS.LIFECYCLE(memoryId))
      .then((response) => {
        if (current) setLifecycle(response.data);
      })
      // The dialog stays useful without the history of versions.
      .catch(() => undefined);
    return () => {
      current = false;
    };
  }, [memoryId]);

  if (!lifecycle) return null;
  const { memory, current_version, older_versions, sources } = lifecycle;
  const corrections = memory.corrections ?? [];
  if (
    !current_version &&
    !older_versions.length &&
    !sources.length &&
    !corrections.length
  ) {
    return null;
  }

  return (
    <section className="mt-6 space-y-3 border-t border-memBorder-primary pt-5">
      <p className="text-[11px] font-semibold uppercase tracking-[0.1em] text-onSurface-default-tertiary">
        Versions
      </p>
      <ul className="space-y-3">
        {corrections.map((correction) => (
          <li key={correction.id} className="space-y-1">
            <p className="text-xs text-onSurface-default-tertiary">
              Corrected by a newer memory · {correction.date}
            </p>
            <p className="text-sm">{correction.note}</p>
          </li>
        ))}
        {current_version && (
          <Entry
            label={
              memory.lifecycle_state === "merged"
                ? "Merged into"
                : "Replaced by the current version"
            }
            memory={current_version}
          />
        )}
        {older_versions.map((older) => (
          <Entry
            key={older.id}
            label={
              older.lifecycle_state === "merged"
                ? "Merged into this memory"
                : "Replaced by this memory"
            }
            memory={older}
          />
        ))}
        {sources.map((source) => (
          <Entry key={source.id} label="Evidence" memory={source} />
        ))}
      </ul>
    </section>
  );
}
