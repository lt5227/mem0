"use client";

import { api } from "@/utils/api";
import { DREAM_ENDPOINTS } from "@/utils/api-endpoints";
import { DreamPattern } from "@/types/api";
import { useApiQuery } from "@/hooks/use-api-query";
import { Card, CardContent } from "@/components/ui/card";
import { TableSkeleton } from "@/components/shared/table-skeleton";
import { EmptyState } from "@/components/self-hosted/empty-state";

export function PatternsPanel({ enabled }: { enabled: boolean }) {
  const { data, isLoading } = useApiQuery<DreamPattern[]>(
    async () => (await api.get(DREAM_ENDPOINTS.PATTERNS)).data.items,
    { errorToast: "Failed to load patterns" },
  );

  if (isLoading) return <TableSkeleton rows={3} columns={2} />;
  if (!data?.length) {
    return (
      <EmptyState
        title="No patterns yet"
        description={
          enabled
            ? "Patterns are written when one project has gathered enough new memories."
            : "Turn on pattern synthesis under Settings to find what many memories say together."
        }
      />
    );
  }
  return (
    <div className="space-y-4">
      {data.map((pattern) => (
        <Card key={pattern.id}>
          <CardContent className="space-y-3 p-5">
            <p className="text-xs text-onSurface-default-tertiary">
              {pattern.bucket || "No agent"} ·{" "}
              {pattern.created_at?.slice(0, 10)}
            </p>
            <p className="text-sm leading-6">{pattern.memory}</p>
            <details className="text-sm text-onSurface-default-secondary">
              <summary className="cursor-pointer text-xs font-medium">
                {pattern.sources.length} memories as evidence
              </summary>
              <ul className="mt-3 list-disc space-y-2 pl-5">
                {pattern.sources.map((source) => (
                  <li key={source.id}>
                    {source.memory ?? "This memory was deleted."}
                  </li>
                ))}
              </ul>
            </details>
          </CardContent>
        </Card>
      ))}
    </div>
  );
}
