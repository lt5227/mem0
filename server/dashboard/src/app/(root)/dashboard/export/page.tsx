"use client";

import { useMemo, useState } from "react";
import {
  Braces,
  CalendarDays,
  Check,
  Download,
  FileJson,
  FileSpreadsheet,
  Filter,
  PackageOpen,
  RefreshCw,
} from "lucide-react";
import { api } from "@/utils/api";
import { CATEGORY_ENDPOINTS, EXPORT_ENDPOINTS } from "@/utils/api-endpoints";
import { CategoryListResponse, ExportPreview, Memory } from "@/types/api";
import { useApiQuery } from "@/hooks/use-api-query";
import { getErrorMessage } from "@/lib/error-message";
import { toast } from "@/components/ui/use-toast";
import { PageHeading } from "@/components/shared/page-heading";
import { MetricCard } from "@/components/shared/metric-card";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { cn } from "@/lib/utils";

type ExportFormat = "json" | "csv" | "schema";

type ExportFilters = {
  user_id: string;
  agent_id: string;
  run_id: string;
  category: string;
  created_after: string;
  created_before: string;
};

const emptyFilters: ExportFilters = {
  user_id: "",
  agent_id: "",
  run_id: "",
  category: "",
  created_after: "",
  created_before: "",
};

const formats = [
  {
    value: "json" as const,
    label: "JSON",
    description: "Portable backup with metadata",
    icon: FileJson,
    extension: ".json",
  },
  {
    value: "csv" as const,
    label: "CSV",
    description: "Analysis-ready tabular data",
    icon: FileSpreadsheet,
    extension: ".csv",
  },
  {
    value: "schema" as const,
    label: "JSON Schema",
    description: "Machine-readable data contract",
    icon: Braces,
    extension: ".json",
  },
];

const toApiParams = (filters: ExportFilters) => {
  const params: Record<string, string> = {};
  for (const [key, value] of Object.entries(filters)) {
    if (!value) continue;
    params[key] = key.startsWith("created_")
      ? new Date(value).toISOString()
      : value;
  }
  return params;
};

export default function ExportPage() {
  const [filters, setFilters] = useState<ExportFilters>(emptyFilters);
  const [format, setFormat] = useState<ExportFormat>("json");
  const [isDownloading, setIsDownloading] = useState(false);

  const {
    data: preview,
    isLoading,
    refetch,
  } = useApiQuery<ExportPreview>(
    async () => {
      const response = await api.get<ExportPreview>(EXPORT_ENDPOINTS.PREVIEW, {
        params: toApiParams(filters),
      });
      return response.data;
    },
    {
      errorToast: "Failed to preview export",
      initialData: { total: 0, sample: [], limit: 10000, truncated: false },
    },
  );

  const { data: categoryData } = useApiQuery<CategoryListResponse>(
    async () => {
      const response = await api.get<CategoryListResponse>(
        CATEGORY_ENDPOINTS.BASE,
      );
      return response.data;
    },
    {
      initialData: {
        items: [],
        total: 0,
        assigned_memories: 0,
        uncategorized_memories: 0,
        scanned_memories: 0,
      },
    },
  );

  const activeFilterCount = useMemo(
    () => Object.values(filters).filter(Boolean).length,
    [filters],
  );

  const downloadExport = async () => {
    setIsDownloading(true);
    try {
      const response = await api.get(EXPORT_ENDPOINTS.DOWNLOAD, {
        params: { ...toApiParams(filters), format },
        responseType: "blob",
      });
      const selected = formats.find((item) => item.value === format)!;
      const url = URL.createObjectURL(response.data);
      const link = document.createElement("a");
      link.href = url;
      link.download = `mem0-export-${new Date()
        .toISOString()
        .replace(/[:.]/g, "-")}${selected.extension}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      toast({
        title: "Export downloaded",
        description:
          format === "schema"
            ? "The memory data contract is ready."
            : `${preview?.total ?? 0} memories exported.`,
        variant: "success",
      });
    } catch (error) {
      toast({
        title: "Export failed",
        description: getErrorMessage(error),
        variant: "destructive",
      });
    } finally {
      setIsDownloading(false);
    }
  };

  const updateFilter = (key: keyof ExportFilters, value: string) => {
    setFilters((current) => ({ ...current, [key]: value }));
  };

  return (
    <div className="space-y-6">
      <PageHeading
        eyebrow="Data portability"
        title="Export memories"
        description="Create a local, filterable snapshot of your memory store. Data is generated on this instance and never uploaded elsewhere."
        actions={
          <Button
            onClick={downloadExport}
            disabled={
              isDownloading || (preview?.total === 0 && format !== "schema")
            }
          >
            <Download className="mr-2 size-4" />
            {isDownloading ? "Preparing…" : "Download export"}
          </Button>
        }
      />

      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <MetricCard
          label="Matching memories"
          value={preview?.total ?? 0}
          hint={
            preview?.truncated
              ? `Limited to ${preview.limit}`
              : "Ready to export"
          }
          icon={PackageOpen}
        />
        <MetricCard
          label="Active filters"
          value={activeFilterCount}
          hint="Entity, category, and time"
          icon={Filter}
          tone="blue"
        />
        <MetricCard
          label="Selected format"
          value={formats.find((item) => item.value === format)?.label ?? "JSON"}
          hint="Change below before download"
          icon={Check}
          tone="green"
        />
      </div>

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-[minmax(340px,0.8fr)_minmax(0,1.4fr)]">
        <div className="space-y-5">
          <Card>
            <CardContent className="space-y-4 p-5">
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="font-semibold">Filters</h2>
                  <p className="text-xs text-onSurface-default-tertiary">
                    Empty fields include every value.
                  </p>
                </div>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setFilters(emptyFilters);
                    setTimeout(() => void refetch(), 0);
                  }}
                >
                  Clear
                </Button>
              </div>
              <div className="space-y-2">
                <Label htmlFor="export-user">User ID</Label>
                <Input
                  id="export-user"
                  value={filters.user_id}
                  onChange={(event) =>
                    updateFilter("user_id", event.target.value)
                  }
                  placeholder="alice"
                />
              </div>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-1 2xl:grid-cols-2">
                <div className="space-y-2">
                  <Label htmlFor="export-agent">Agent ID</Label>
                  <Input
                    id="export-agent"
                    value={filters.agent_id}
                    onChange={(event) =>
                      updateFilter("agent_id", event.target.value)
                    }
                    placeholder="coding-agent"
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="export-run">Run ID</Label>
                  <Input
                    id="export-run"
                    value={filters.run_id}
                    onChange={(event) =>
                      updateFilter("run_id", event.target.value)
                    }
                    placeholder="session-42"
                  />
                </div>
              </div>
              <div className="space-y-2">
                <Label>Category</Label>
                <Select
                  value={filters.category || "__all__"}
                  onValueChange={(value) =>
                    updateFilter("category", value === "__all__" ? "" : value)
                  }
                >
                  <SelectTrigger variant="dropdown" className="w-full">
                    <SelectValue placeholder="All categories" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__all__">All categories</SelectItem>
                    {(categoryData?.items ?? []).map((category) => (
                      <SelectItem key={category.id} value={category.slug}>
                        {category.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-1 2xl:grid-cols-2">
                <div className="space-y-2">
                  <Label htmlFor="export-after">Created after</Label>
                  <Input
                    id="export-after"
                    type="datetime-local"
                    value={filters.created_after}
                    onChange={(event) =>
                      updateFilter("created_after", event.target.value)
                    }
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="export-before">Created before</Label>
                  <Input
                    id="export-before"
                    type="datetime-local"
                    value={filters.created_before}
                    onChange={(event) =>
                      updateFilter("created_before", event.target.value)
                    }
                  />
                </div>
              </div>
              <Button
                variant="outline"
                className="w-full"
                onClick={() => void refetch()}
                disabled={isLoading}
              >
                <RefreshCw className="mr-2 size-4" />
                {isLoading ? "Refreshing…" : "Refresh preview"}
              </Button>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="space-y-3 p-5">
              <div>
                <h2 className="font-semibold">Format</h2>
                <p className="text-xs text-onSurface-default-tertiary">
                  Choose the artifact that fits your workflow.
                </p>
              </div>
              {formats.map((item) => {
                const Icon = item.icon;
                const selected = format === item.value;
                return (
                  <button
                    type="button"
                    key={item.value}
                    onClick={() => setFormat(item.value)}
                    className={cn(
                      "flex w-full items-center gap-3 rounded-xl border p-3 text-left transition-all",
                      selected
                        ? "border-violet-400 bg-violet-50/70 ring-1 ring-violet-200 dark:border-violet-700 dark:bg-violet-950/30 dark:ring-violet-900"
                        : "border-memBorder-primary hover:bg-surface-default-secondary",
                    )}
                  >
                    <div
                      className={cn(
                        "rounded-lg p-2",
                        selected
                          ? "bg-violet-600 text-white"
                          : "bg-surface-default-secondary",
                      )}
                    >
                      <Icon className="size-4" />
                    </div>
                    <div className="flex-1">
                      <p className="text-sm font-medium">{item.label}</p>
                      <p className="text-xs text-onSurface-default-tertiary">
                        {item.description}
                      </p>
                    </div>
                    {selected && <Check className="size-4 text-violet-600" />}
                  </button>
                );
              })}
            </CardContent>
          </Card>
        </div>

        <Card className="overflow-hidden">
          <div className="flex items-center justify-between border-b border-memBorder-primary px-5 py-4">
            <div>
              <h2 className="font-semibold">Data preview</h2>
              <p className="text-xs text-onSurface-default-tertiary">
                First five matching memories
              </p>
            </div>
            <Badge variant="outline">{preview?.total ?? 0} total</Badge>
          </div>
          <CardContent className="p-0">
            {isLoading ? (
              <div className="space-y-3 p-5">
                {[1, 2, 3].map((item) => (
                  <div
                    key={item}
                    className="h-28 animate-pulse rounded-xl bg-surface-default-secondary"
                  />
                ))}
              </div>
            ) : !preview?.sample.length ? (
              <div className="flex min-h-96 flex-col items-center justify-center px-6 text-center">
                <div className="rounded-2xl bg-surface-default-secondary p-4">
                  <PackageOpen className="size-6 text-onSurface-default-tertiary" />
                </div>
                <p className="mt-4 font-medium">No matching memories</p>
                <p className="mt-1 max-w-sm text-sm text-onSurface-default-tertiary">
                  Adjust the filters or add memories before creating an export.
                </p>
              </div>
            ) : (
              <div className="divide-y divide-memBorder-primary">
                {preview.sample.map((memory: Memory) => (
                  <div key={memory.id} className="space-y-3 p-5">
                    <div className="flex items-start justify-between gap-4">
                      <p className="text-sm leading-6">{memory.memory}</p>
                      <code className="shrink-0 text-[10px] text-onSurface-default-tertiary">
                        {memory.id.slice(0, 8)}
                      </code>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      {memory.user_id && (
                        <Badge variant="outline">user:{memory.user_id}</Badge>
                      )}
                      {memory.agent_id && (
                        <Badge variant="outline">agent:{memory.agent_id}</Badge>
                      )}
                      {(memory.categories ?? []).map((category) => (
                        <Badge key={category} variant="secondary">
                          {category}
                        </Badge>
                      ))}
                      {memory.created_at && (
                        <span className="ml-auto flex items-center gap-1 text-xs text-onSurface-default-tertiary">
                          <CalendarDays className="size-3" />
                          {new Date(memory.created_at).toLocaleDateString()}
                        </span>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
