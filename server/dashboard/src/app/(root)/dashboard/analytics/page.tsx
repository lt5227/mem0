"use client";

import { useState } from "react";
import {
  Activity,
  ChartNoAxesCombined,
  CircleAlert,
  Gauge,
  RefreshCw,
  Timer,
} from "lucide-react";
import { format } from "date-fns";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "@/utils/api";
import { ANALYTICS_ENDPOINTS } from "@/utils/api-endpoints";
import { AnalyticsOperation, AnalyticsResponse } from "@/types/api";
import { useApiQuery } from "@/hooks/use-api-query";
import { PageHeading } from "@/components/shared/page-heading";
import { MetricCard } from "@/components/shared/metric-card";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { DataTable } from "@/components/shared/data-table";
import { TableSkeleton } from "@/components/shared/table-skeleton";
import { EmptyState } from "@/components/self-hosted/empty-state";

type RangeKey = "24h" | "7d" | "30d";

const rangeLabels: Record<RangeKey, string> = {
  "24h": "Last 24 hours",
  "7d": "Last 7 days",
  "30d": "Last 30 days",
};

const methodClassName = (method: string) => {
  switch (method) {
    case "POST":
      return "border-sky-200 bg-sky-50 text-sky-700 dark:border-sky-900/40 dark:bg-sky-950/40 dark:text-sky-300";
    case "PUT":
    case "PATCH":
      return "border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-900/40 dark:bg-amber-950/40 dark:text-amber-300";
    case "DELETE":
      return "border-rose-200 bg-rose-50 text-rose-700 dark:border-rose-900/40 dark:bg-rose-950/40 dark:text-rose-300";
    default:
      return "";
  }
};

export default function AnalyticsPage() {
  const [range, setRange] = useState<RangeKey>("7d");

  const { data, isLoading, refetch } = useApiQuery<AnalyticsResponse>(
    async () => {
      const response = await api.get<AnalyticsResponse>(
        ANALYTICS_ENDPOINTS.BASE,
        { params: { range } },
      );
      return response.data;
    },
    { errorToast: "Failed to load analytics" },
  );

  const operations = data?.operations ?? [];
  const trend = (data?.trend ?? []).map((point) => ({
    ...point,
    label:
      range === "24h"
        ? format(new Date(point.timestamp), "HH:mm")
        : format(new Date(point.timestamp), "MMM d"),
  }));

  const operationColumns = [
    {
      key: "method" as keyof AnalyticsOperation,
      label: "Method",
      width: 90,
      render: (value: string) => (
        <Badge variant="outline" className={methodClassName(value)}>
          {value}
        </Badge>
      ),
    },
    {
      key: "path" as keyof AnalyticsOperation,
      label: "Operation",
      width: 360,
      render: (value: string) => (
        <code className="text-xs text-onSurface-default-primary">{value}</code>
      ),
    },
    {
      key: "count" as keyof AnalyticsOperation,
      label: "Requests",
      width: 110,
    },
    {
      key: "avg_latency_ms" as keyof AnalyticsOperation,
      label: "Avg latency",
      width: 120,
      render: (value: number) => `${value} ms`,
    },
    {
      key: "error_rate" as keyof AnalyticsOperation,
      label: "Error rate",
      width: 110,
      render: (value: number) => (
        <span
          className={value > 5 ? "text-onSurface-danger-primary" : undefined}
        >
          {value}%
        </span>
      ),
    },
  ];

  return (
    <div className="space-y-6">
      <PageHeading
        eyebrow="Operational visibility"
        title="Analytics"
        description="Understand traffic, reliability, and latency across your self-hosted memory API without sending telemetry elsewhere."
        actions={
          <>
            <Select
              value={range}
              onValueChange={(value) => setRange(value as RangeKey)}
            >
              <SelectTrigger variant="dropdown" className="w-44">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {Object.entries(rangeLabels).map(([value, label]) => (
                  <SelectItem key={value} value={value}>
                    {label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Button
              variant="outline"
              size="icon"
              onClick={() => void refetch()}
              disabled={isLoading}
            >
              <RefreshCw className="size-4" />
            </Button>
          </>
        }
      />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <MetricCard
          label="Total requests"
          value={data?.total_requests ?? 0}
          hint={rangeLabels[range]}
          icon={Activity}
        />
        <MetricCard
          label="Success rate"
          value={data ? `${data.success_rate}%` : "—"}
          hint={`${data?.error_count ?? 0} errors`}
          icon={Gauge}
          tone="green"
        />
        <MetricCard
          label="Average latency"
          value={data ? `${data.avg_latency_ms} ms` : "—"}
          hint="Across all operations"
          icon={Timer}
          tone="blue"
        />
        <MetricCard
          label="P95 latency"
          value={data ? `${data.p95_latency_ms} ms` : "—"}
          hint="Slowest five percent"
          icon={ChartNoAxesCombined}
          tone="amber"
        />
      </div>

      {data?.truncated && (
        <Card className="border-amber-200 bg-amber-50/70 dark:border-amber-900/40 dark:bg-amber-950/30">
          <CardContent className="flex items-center gap-3 p-4 text-sm text-amber-800 dark:text-amber-300">
            <CircleAlert className="size-4" />
            This range contains more than 100,000 requests. Charts show the most
            recent 100,000 records.
          </CardContent>
        </Card>
      )}

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,2fr)_minmax(320px,1fr)]">
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Requests over time</CardTitle>
          </CardHeader>
          <CardContent className="h-80 p-4 pt-2">
            {isLoading ? (
              <div className="h-full animate-pulse rounded-xl bg-surface-default-secondary" />
            ) : trend.length === 0 ? (
              <div className="flex h-full items-center justify-center text-sm text-onSurface-default-tertiary">
                No traffic in this time range.
              </div>
            ) : (
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={trend}>
                  <defs>
                    <linearGradient
                      id="requestFill"
                      x1="0"
                      y1="0"
                      x2="0"
                      y2="1"
                    >
                      <stop
                        offset="5%"
                        stopColor="#7C3AED"
                        stopOpacity={0.28}
                      />
                      <stop offset="95%" stopColor="#7C3AED" stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid
                    strokeDasharray="3 3"
                    vertical={false}
                    opacity={0.25}
                  />
                  <XAxis
                    dataKey="label"
                    tickLine={false}
                    axisLine={false}
                    fontSize={11}
                  />
                  <YAxis
                    tickLine={false}
                    axisLine={false}
                    allowDecimals={false}
                    fontSize={11}
                  />
                  <Tooltip
                    contentStyle={{
                      borderRadius: 12,
                      borderColor: "rgba(128,128,128,.2)",
                      fontSize: 12,
                    }}
                  />
                  <Area
                    type="monotone"
                    dataKey="requests"
                    stroke="#7C3AED"
                    strokeWidth={2}
                    fill="url(#requestFill)"
                  />
                  <Area
                    type="monotone"
                    dataKey="errors"
                    stroke="#F43F5E"
                    strokeWidth={1.5}
                    fill="transparent"
                  />
                </AreaChart>
              </ResponsiveContainer>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">Status distribution</CardTitle>
          </CardHeader>
          <CardContent className="h-80 p-4 pt-2">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={data?.status_codes ?? []}>
                <CartesianGrid
                  strokeDasharray="3 3"
                  vertical={false}
                  opacity={0.25}
                />
                <XAxis
                  dataKey="name"
                  tickLine={false}
                  axisLine={false}
                  fontSize={11}
                />
                <YAxis
                  tickLine={false}
                  axisLine={false}
                  allowDecimals={false}
                  fontSize={11}
                />
                <Tooltip
                  contentStyle={{
                    borderRadius: 12,
                    borderColor: "rgba(128,128,128,.2)",
                    fontSize: 12,
                  }}
                />
                <Bar dataKey="value" fill="#38BDF8" radius={[6, 6, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>
      </div>

      <div className="space-y-3">
        <div>
          <h2 className="font-semibold">Top operations</h2>
          <p className="text-sm text-onSurface-default-secondary">
            The busiest API paths in the selected time range.
          </p>
        </div>
        {isLoading ? (
          <TableSkeleton rows={6} columns={5} />
        ) : operations.length === 0 ? (
          <EmptyState
            title="No request data"
            description="Call the Mem0 API and operational metrics will appear here."
            image="requests"
          />
        ) : (
          <Card className="overflow-hidden">
            <DataTable
              data={operations}
              columns={operationColumns}
              getRowKey={(row) => `${row.method}:${row.path}`}
            />
          </Card>
        )}
      </div>
    </div>
  );
}
