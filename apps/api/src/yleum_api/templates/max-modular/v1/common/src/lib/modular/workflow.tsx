import { ChevronRight } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";
import { sectionHref, type ModuleSection } from "./navigation";
import styles from "@/app/module-app.module.css";

export function WorkflowFilters<T extends string>({ section, parameter, current, options, label, params }: {
  section: ModuleSection;
  params?: Record<string,string>;
  parameter: string;
  current: T;
  options: ReadonlyArray<readonly [T, string]>;
  label: string;
}) {
  return <nav className={styles.filters} aria-label={label}>{options.map(([value, name]) =>
    <Link key={value} href={sectionHref(section, { ...params, [parameter]: value })} prefetch={false}
      aria-current={current === value ? "true" : undefined}>{name}</Link>
  )}</nav>;
}

export function ActionRow({ href, title, action, children }: {
  href: string; title: string; action: string; children?: ReactNode;
}) {
  return <a className={`${styles.item} ${styles.actionRow}`} href={href}>
    <h3>{title}</h3>
    {children}
    <span className={styles.rowAction}>{action}<ChevronRight aria-hidden="true" size={18} /></span>
  </a>;
}

export function WorkStatus({ children, tone = "neutral" }: { children: ReactNode; tone?: "neutral" | "active" | "done" }) {
  return <span className={styles.workStatus} data-tone={tone}>{children}</span>;
}
