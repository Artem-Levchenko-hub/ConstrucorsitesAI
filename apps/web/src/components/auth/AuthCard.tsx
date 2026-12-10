import { ProductMetricsScreen } from "@/components/marketing/ProductMetrics";
import type { MetricRoute } from "@/lib/product-metrics";
import { BrandMark } from "@/components/marketing/BrandMark";
import "@/components/max/max-studio.css";
import "@/components/marketing/max-public.css";

/**
 * Оболочка страниц входа, регистрации и восстановления пароля.
 *
 * Здесь намеренно нет рекламной колонки и объяснений: человек, открывший форму
 * входа, уже знает, что такое вход. Подзаголовок необязателен и уместен только
 * там, где сообщает то, чего не угадать, — срок жизни ссылки или последствие
 * смены пароля.
 */
export function AuthCard({
  title,
  subtitle, metricRoute,
  children,
  footer,
}: {
  title: string;
  subtitle?: string;
  metricRoute?: MetricRoute;
  children: React.ReactNode;
  footer: React.ReactNode;
}) {
  return (
    <main data-max-studio className="max-auth-shell">
      {metricRoute && <ProductMetricsScreen route={metricRoute} />}
      <header>
        <BrandMark />
      </header>
      <section className="max-auth-layout">
        <div className="max-auth-card">
          <h1>{title}</h1>
          {subtitle && <p>{subtitle}</p>}
          <div className="space-y-6">{children}</div>
        </div>
        {footer && <div className="max-auth-footer">{footer}</div>}
      </section>
    </main>
  );
}
