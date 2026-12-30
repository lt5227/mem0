"use client";

import { ReactNode, useEffect, useState } from "react";
import { DreamConfig } from "@/types/api";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";

export type ConfigChanges = Partial<Omit<DreamConfig, "synthesis">> & {
  synthesis?: Partial<DreamConfig["synthesis"]>;
};

interface SettingsPanelProps {
  config: DreamConfig;
  onSave: (changes: ConfigChanges) => Promise<void>;
}

function Row({
  title,
  description,
  children,
}: {
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <div className="flex items-center justify-between gap-6 py-4">
      <div className="min-w-0 max-w-xl">
        <p className="text-sm font-medium">{title}</p>
        <p className="mt-0.5 text-sm text-onSurface-default-secondary">
          {description}
        </p>
      </div>
      <div className="shrink-0">{children}</div>
    </div>
  );
}

function NumberInput({
  label,
  value,
  min,
  max,
  unit,
  onSave,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  unit: string;
  onSave: (value: number) => Promise<void>;
}) {
  const [draft, setDraft] = useState(String(value));
  useEffect(() => setDraft(String(value)), [value]);

  const save = () => {
    const next = Number(draft);
    if (!draft || next < min || next > max) setDraft(String(value));
    else if (next !== value) void onSave(next);
  };

  return (
    <div className="flex items-center gap-2">
      <Input
        type="number"
        aria-label={label}
        className="w-24"
        min={min}
        max={max}
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={save}
        onKeyDown={(event) => {
          if (event.key === "Enter") event.currentTarget.blur();
        }}
      />
      <span className="w-14 text-sm text-onSurface-default-tertiary">
        {unit}
      </span>
    </div>
  );
}

const ACTIONS: Array<{
  key: "supersede" | "merge" | "correct" | "expire" | "second_look";
  title: string;
  description: string;
}> = [
  {
    key: "supersede",
    title: "Replace outdated memories",
    description:
      "When a fact changed, search returns the new memory in place of the old one.",
  },
  {
    key: "merge",
    title: "Merge duplicates",
    description:
      "When two memories state the same fact, only the fuller one is returned.",
  },
  {
    key: "correct",
    title: "Correct partly outdated memories",
    description:
      "When only one statement is outdated, the memory stays and shows what changed.",
  },
  {
    key: "expire",
    title: "Expire passing states",
    description:
      "One-off counts, running jobs and other short-lived notes lapse by themselves.",
  },
  {
    key: "second_look",
    title: "Check every proposal twice",
    description:
      "A second model call reviews each proposal alone. More accurate, a little slower.",
  },
];

export function SettingsPanel({ config, onSave }: SettingsPanelProps) {
  return (
    <Card>
      <CardContent className="divide-y divide-memBorder-primary px-5 py-1">
        {ACTIONS.map(({ key, title, description }) => (
          <Row key={key} title={title} description={description}>
            <Switch
              aria-label={title}
              checked={config[key]}
              onCheckedChange={(checked) => onSave({ [key]: checked })}
            />
          </Row>
        ))}
        <Row
          title="Confidence needed in automatic mode"
          description="Less certain proposals wait for review."
        >
          <NumberInput
            label="Confidence needed in automatic mode"
            value={Math.round(config.min_confidence * 100)}
            min={0}
            max={100}
            unit="%"
            onSave={(value) => onSave({ min_confidence: value / 100 })}
          />
        </Row>
        <Row
          title="Passing states expire after"
          description="Counted from the day the memory was stored."
        >
          <NumberInput
            label="Passing states expire after"
            value={config.volatile_days}
            min={1}
            max={365}
            unit="days"
            onSave={(value) => onSave({ volatile_days: value })}
          />
        </Row>
        <Row
          title="Look for missed memories every"
          description="New memories are judged at once. This catches the ones that failed."
        >
          <NumberInput
            label="Look for missed memories every"
            value={config.sweep_minutes}
            min={5}
            max={10080}
            unit="minutes"
            onSave={(value) => onSave({ sweep_minutes: value })}
          />
        </Row>
        <Row
          title="Find patterns"
          description={`Once every ${config.synthesis.interval_days} days, write what at least ${config.synthesis.min_memories} new memories of a project say together. The sources stay unchanged.`}
        >
          <Switch
            aria-label="Find patterns"
            checked={config.synthesis.enabled}
            onCheckedChange={(enabled) => onSave({ synthesis: { enabled } })}
          />
        </Row>
      </CardContent>
    </Card>
  );
}
