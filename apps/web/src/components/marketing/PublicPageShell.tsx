import { ProductMetricsScreen } from "@/components/marketing/ProductMetrics";
import type { MetricRoute } from "@/lib/product-metrics";
import type { LucideIcon } from "lucide-react";
import { ArrowRight } from "lucide-react";
import Link from "next/link";

import { CompanyDetails, DocumentLinks } from "@/components/legal/PublicDocuments";
import { BrandMark } from "./BrandMark";
import "@/components/max/max-studio.css";
import "./max-public.css";

export function PublicPageShell({
  eyebrow, metricRoute,
  title,
  lead,
  children,
}: {
  eyebrow: string;
  metricRoute?: MetricRoute;
  title: string;
  lead: string;
  children: React.ReactNode;
}) {
  return (
    <div data-max-studio className="max-public">
      {metricRoute && <ProductMetricsScreen route={metricRoute} />}
      <header className="max-public-header">
        <div className="max-public-header__inner">
          <div className="max-public-header__brand"><BrandMark /></div>
          <div className="max-public-header__actions">
            <Link data-product-action="open_signup" href="/max/register" className="max-public-button max-public-button--primary">Создать приложение</Link>
          </div>
        </div>
      </header>
      <main>
        <section className="max-public-hero">
          <div className="max-public-wrap">
            <span className="max-public-kicker">{eyebrow}</span>
            <h1>{title}</h1>
            <p>{lead}</p>
          </div>
        </section>
        <div className="max-public-content">{children}</div>
      </main>
      <footer className="max-public-footer">
        <div>
          <div className="grid gap-3">
            <span>© {new Date().getFullYear()} Yleum</span>
            <CompanyDetails />
          </div>
          <nav aria-label="Документы и сведения о компании">
            <Link href="/requisites">Реквизиты</Link>
            <DocumentLinks />
            <Link href="/security">Безопасность</Link>
          </nav>
        </div>
      </footer>
    </div>
  );
}

export function InfoGrid({
  items,
}: {
  items: Array<{ Icon: LucideIcon; title: string; text: string; href?: string }>;
}) {
  return (
    <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
      {items.map(({ Icon, title, text, href }) => {
        const body = (
          <>
            <span className="grid size-11 place-items-center rounded-[8px] bg-surface-3 text-accent"><Icon className="size-5" /></span>
            <h2 className="mt-8 text-lg font-semibold">{title}</h2>
            <p className="mt-2 text-sm leading-6 text-fg-secondary">{text}</p>
            {href && <span className="mt-6 inline-flex items-center gap-2 text-xs font-semibold text-accent-secondary">Подробнее <ArrowRight className="size-4" /></span>}
          </>
        );
        const className = "rounded-[12px] border border-border-default bg-surface p-7 transition-colors hover:border-border-strong";
        return href ? <Link key={title} href={href} className={className}>{body}</Link> : <article key={title} className={className}>{body}</article>;
      })}
    </div>
  );
}
