import { ReactNode } from "react";

interface PageHeadingProps {
  title: string;
  description: string;
  eyebrow?: string;
  actions?: ReactNode;
}

export function PageHeading({
  title,
  description,
  eyebrow,
  actions,
}: PageHeadingProps) {
  return (
    <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
      <div className="max-w-2xl space-y-1.5">
        {eyebrow && (
          <p className="text-xs font-semibold uppercase tracking-[0.16em] text-memPurple-600 dark:text-memPurple-300">
            {eyebrow}
          </p>
        )}
        <h1 className="font-fustat text-2xl font-semibold tracking-tight">
          {title}
        </h1>
        <p className="text-sm leading-6 text-onSurface-default-secondary">
          {description}
        </p>
      </div>
      {actions && (
        <div className="flex shrink-0 flex-wrap gap-2">{actions}</div>
      )}
    </div>
  );
}
