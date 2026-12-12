import { OrderBreakdown } from "@/app/ModuleSheet";
import Link from "next/link";
import installed from "@/lib/modular/composition.json";
import { ChevronRight } from "lucide-react";
import { sectionHref } from "@/lib/modular/navigation";
import type { ModuleViewProps } from "@/lib/modular/actor";
import { rubles } from "@/lib/modular/money";
import { WorkflowFilters } from "@/lib/modular/workflow";
import report from "./report.module.css";
import { Choices, Editor } from "@/lib/modular/controls";
import { periodsFor, teamFilter, collectModuleMetrics, type AnalyticsSources } from "./store";
import styles from "@/app/module-app.module.css";

type Props = ModuleViewProps & AnalyticsSources;
const count = new Intl.NumberFormat("ru-RU");
const heading = { customer: "Моя активность", staff: "Итоги работы", admin: "Показатели бизнеса" };
const periods = [
  ["7", "7 дней"],
  ["30", "30 дней"],
  ["90", "90 дней"],
] as const;

function AnalyticsGroup({ title, items, href }: { title: string; items: [string, string][]; href?: string }) {
  return (
    <section data-visual-card="" className={styles.reportGroup}>
      <h3>
        {href ? (
          <Link className={styles.metricLink} href={href} prefetch={false}>
            {title}
            <ChevronRight aria-hidden="true" size={18} />
          </Link>
        ) : (
          title
        )}
      </h3>
      <dl>
        {items.map(([label, amount]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd data-visual-price={amount.includes("₽") ? "" : undefined}>{amount}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
const quantity = (amount: string) => count.format(Number(amount));
const amount = (minor: string) => rubles.format(Number(minor) / 100);

export async function AnalyticsSection({
  actor,
  query,
  loadInventory,
  hasOrders,
  hasBookings,
  hasPayments,
}: Props) {
  const period = periods.find(([value]) => value === query.period)?.[0] ?? "30";
  const days = period === "7" ? 7 : period === "90" ? 90 : 30;
  const { current, previous, custom } = periodsFor(days, query.from, query.to);
  const compact = actor.role === "admin" && query.compact === "home";
  const team = !compact && actor.role === "admin" && (hasBookings || hasOrders) ? await teamFilter() : [];
  const member = team.find((person) => person.id === query.member)?.id;
  const sources = { hasOrders, hasBookings, hasPayments };
  const [now, before] = await Promise.all([
    collectModuleMetrics(actor, { ...sources, loadInventory }, { ...current, member }),
    compact ? null : collectModuleMetrics(actor, sources, { ...previous, member }),
  ]);
  const { inventory, orders, bookings, payments } = now;
  if (compact) {
    const totals: [string, string][] = [];
    if (orders) totals.push(["В работе", quantity(orders.active)], ["Выдано", quantity(orders.collected)]);
    if (bookings) totals.push(["Визитов", quantity(bookings.completed)]);
    if (payments) totals.push(["Получено оплат", amount(payments.received)]);
    const activity = [
      orders?.active,
      orders?.collected,
      orders?.cancelled,
      bookings?.confirmed,
      bookings?.completed,
      bookings?.cancelled,
      payments?.count,
    ].some((value) => Number(value) > 0);
    return (
      <Link className={styles.reportLink} href={sectionHref("analytics", { period })} prefetch={false}>
        {activity ? <AnalyticsGroup title="За 30 дней" items={totals} /> : null}
        <span>
          Открыть статистику <ChevronRight aria-hidden="true" size={17} />
        </span>
      </Link>
    );
  }
  return (
    <section className={styles.section} aria-labelledby="analytics-title">
      <h2 id="analytics-title">{heading[actor.role]}</h2>
      {(orders || bookings || payments) && (
        <WorkflowFilters
          section="analytics"
          parameter="period"
          current={custom ? "" : period}
          options={periods}
          label="Период отчёта"
        />
      )}
      {(orders || bookings || payments) && (
        <>
          <Editor
            label={
              member
                ? "Фильтр · " + team.find((person) => person.id === member)?.name
                : team.length
                  ? "Другие даты и сотрудник"
                  : "Другие даты"
            }
            title="Настроить отчёт"
          >
            <form className={styles.form} method="get" action="/">
              <input type="hidden" name="section" value="analytics" />
              <label>
                С<input type="date" name="from" required defaultValue={current.from} />
              </label>
              <label>
                По включительно
                <input type="date" name="to" required defaultValue={current.to} />
              </label>
              {!!team.length && (
                <Choices
                  name="member"
                  label="Ответственный за заказ или запись"
                  initial={member ?? "all"}
                  options={[
                    ["all", "Вся команда"],
                    ...team.map(({ id, name }): [string, string] => [id, name]),
                  ]}
                />
              )}
              <button data-visual-primary="" type="submit">Показать отчёт</button>
            </form>
          </Editor>
          {!custom && (query.from || query.to) && (
            <p role="status">Выберите даты по порядку в пределах 366 дней. Показан обычный период.</p>
          )}

          {before && (
            <Comparison
              current={current}
              previous={previous}
              now={now}
              before={before}
              exportable={actor.role === "admin"}
            />
          )}
        </>
      )}
      <div className={styles.reports}>
        {payments && (
          <Link
            className={styles.teamLink}
            href={sectionHref("payments", { filter: "paid" })}
            prefetch={false}
          >
            История оплат <ChevronRight size={18} aria-hidden="true" />
          </Link>
        )}
        {orders && (
          <AnalyticsGroup
            title="Заказы"
            href={sectionHref(installed.install_order.includes("orders") ? "orders" : "cart")}
            items={[
              ["В работе", quantity(orders.active)],
              ["Выдано", quantity(orders.collected)],
              ["Отменено", quantity(orders.cancelled)],
              ["Стоимость выданных заказов", amount(orders.collected_amount)],
            ]}
          />
        )}
        {bookings && (
          <AnalyticsGroup
            title="Записи"
            href={sectionHref("booking", { filter: actor.role === "customer" ? "mine" : "schedule" })}
            items={[
              ["Подтверждено", quantity(bookings.confirmed)],
              ["Завершено", quantity(bookings.completed)],
              ["Отменено", quantity(bookings.cancelled)],
            ]}
          />
        )}
        {inventory && (
          <AnalyticsGroup
            title="Каталог сейчас"
            href={sectionHref("catalog")}
            items={[
              ["Товары в наличии", quantity(inventory.available)],
              ["Товары закончились", quantity(inventory.sold_out)],
              ["Услуги на витрине", quantity(inventory.services)],
              ["Скрыты", quantity(inventory.hidden)],
            ]}
          />
        )}
      </div>
      {orders && (
        <OrderBreakdown
          counts={[
            Number(orders.active) - Number(orders.ready),
            Number(orders.ready),
            Number(orders.collected),
          ]}
        />
      )}
      {!inventory && !orders && !bookings && !payments && (
        <p className={styles.empty}>Показатели появятся с заказами или записями.</p>
      )}
    </section>
  );
}

type Metrics = Awaited<ReturnType<typeof collectModuleMetrics>>;
type Dates = { from: string; to: string };
const label = (range: Dates) =>
  [range.from, range.to].map((value) => value.split("-").reverse().join(".")).join(" – ");
function totals(data: Metrics): [string, number][] {
  const result: [string, number][] = [];
  if (data.orders)
    result.push(["Заказано", Number(data.orders.ordered)], ["Выдано", Number(data.orders.collected)]);
  if (data.bookings) result.push(["Завершено визитов", Number(data.bookings.completed)]);
  if (data.payments) {
    const gross = Number(data.payments.received),
      refunds = Number(data.payments.returned);
    result.push(
      ["Получено, ₽", gross / 100],
      ["Возвраты, ₽", refunds / 100],
      ["Итого, ₽", (gross - refunds) / 100],
    );
  }
  return result;
}
function Comparison({
  current,
  previous,
  now,
  before,
  exportable,
}: {
  current: Dates;
  previous: Dates;
  now: Metrics;
  before: Metrics;
  exportable: boolean;
}) {
  const prior = new Map(totals(before));
  const rows = totals(now).map(([name, value]) => ({ name, value, old: prior.get(name) ?? 0 }));
  // CSV contains only fixed labels, normalized dates and numeric values.
  const csv = [
    ["Показатель", label(current), label(previous)],
    ...rows.map(({ name, value, old }) => [
      name,
      String(value).replace(".", ","),
      String(old).replace(".", ","),
    ]),
  ]
    .map((row) => row.join(";"))
    .join("\r\n");
  if (!rows.length) return null;
  const featured = now.payments ? rows[rows.length - 1] : rows[0];
  const format = (name: string, value: number) =>
    name.includes("₽") ? rubles.format(value) : quantity(String(value));
  const delta = featured.value - featured.old;
  return (
    <section data-visual-card="" className={report.panel} aria-label="Сравнение периодов">
      <div className={report.head}>
        <span>
          {now.payments ? "После возвратов" : featured.name} · {label(current)}
        </span>
        <strong data-visual-price={featured.name.includes("₽") ? "" : undefined}>{format(featured.name, featured.value)}</strong>
        <small>
          {delta === 0 ? "Без изменений" : (delta > 0 ? "+" : "−") + format(featured.name, Math.abs(delta))} к
          прошлому периоду
        </small>
      </div>
      <div className={report.body}>
        <table>
          <thead>
            <tr>
              <th scope="col">Показатель</th>
              <th scope="col">Сейчас</th>
              <th scope="col">Ранее</th>
            </tr>
          </thead>
          <tbody>
            {rows
              .filter((row) => row !== featured)
              .map(({ name, value, old }) => (
                <tr key={name}>
                  <th scope="row">{name}</th>
                  <td data-visual-price={name.includes("₽") ? "" : undefined}>{count.format(value)}</td>
                  <td data-visual-price={name.includes("₽") ? "" : undefined}>{count.format(old)}</td>
                </tr>
              ))}
          </tbody>
        </table>
        <small>Прошлый период · {label(previous)}</small>
        <small>
          Даты по Москве. Обращения считаем по дате создания
          {now.payments ? ", деньги по дате операции. Учтены сверенные возвраты, комиссии не вычтены" : ""}.
        </small>
        {exportable && (
          <a
            className={report.download}
            download={`report-${current.from}-${current.to}.csv`}
            href={"data:text/csv;charset=utf-8," + encodeURIComponent("\uFEFF" + csv)}
          >
            Скачать отчёт CSV ↓
          </a>
        )}
      </div>
    </section>
  );
}
