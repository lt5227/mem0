import { LucideIcon } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { cn } from "@/lib/utils";

interface MetricCardProps {
  label: string;
  value: string | number;
  hint?: string;
  icon: LucideIcon;
  tone?: "purple" | "blue" | "green" | "amber";
}

const tones = {
  purple:
    "bg-violet-50 text-violet-600 dark:bg-violet-950/50 dark:text-violet-300",
  blue: "bg-sky-50 text-sky-600 dark:bg-sky-950/50 dark:text-sky-300",
  green:
    "bg-emerald-50 text-emerald-600 dark:bg-emerald-950/50 dark:text-emerald-300",
  amber: "bg-amber-50 text-amber-600 dark:bg-amber-950/50 dark:text-amber-300",
};

export function MetricCard({
  label,
  value,
  hint,
  icon: Icon,
  tone = "purple",
}: MetricCardProps) {
  return (
    <Card className="overflow-hidden">
      <CardContent className="flex items-start justify-between p-5">
        <div>
          <p className="text-xs font-medium text-onSurface-default-tertiary">
            {label}
          </p>
          <p className="mt-1 text-2xl font-semibold tracking-tight">{value}</p>
          {hint && (
            <p className="mt-1 text-xs text-onSurface-default-tertiary">
              {hint}
            </p>
          )}
        </div>
        <div className={cn("rounded-xl p-2.5", tones[tone])}>
          <Icon className="size-4" />
        </div>
      </CardContent>
    </Card>
  );
}
