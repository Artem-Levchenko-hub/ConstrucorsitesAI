import Link from "next/link";
import type { ReactNode } from "react";
import { sectionHref, type ModuleSection } from "./navigation";
import styles from "@/app/module-app.module.css";

export function WorkflowFilters<T extends string>({ section, parameter, current, options, label }: {
  section: ModuleSection;
  parameter: string;
  current: T;
  options: ReadonlyArray<readonly [T, string]>;
  label: string;
}) {
  return <nav className={styles.filters} aria-label={label}>{options.map(([value, name]) =>
    <Link key={value} href={sectionHref(section, { [parameter]: value })} prefetch={false}
      aria-current={current === value ? "true" : undefined}>{name}</Link>
  )}</nav>;
}

export function WorkStatus({ children, tone = "neutral" }: { children: ReactNode; tone?: "neutral" | "active" | "done" }) {
  return <span className={styles.workStatus} data-tone={tone}>{children}</span>;
}
