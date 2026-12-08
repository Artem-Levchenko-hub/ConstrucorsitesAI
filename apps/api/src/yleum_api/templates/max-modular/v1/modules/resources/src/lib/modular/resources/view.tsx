import { randomUUID } from "node:crypto";
import type { ReactNode } from "react";
import { redirect } from "next/navigation";
import { requireModuleAdmin, resolveModuleActor, type ModuleViewProps } from "@/lib/modular/actor";
import { CountField, Editor } from "@/lib/modular/controls";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import { WorkStatus, WorkflowFilters } from "@/lib/modular/workflow";
import styles from "@/app/module-app.module.css";
import { ResourceForm, ResourceTimeZone } from "./resource-form";
import {
  addResource, reviseResource, cancelResourceReservation, listResourceReservations, listResources, loadOwnedReservation,
  MAX_RESERVATION_DAYS, MAX_RESOURCE_QUANTITY, quoteResource, RESERVATIONS_PAGE_SIZE,
  reservationTotalMinor, reserveResource, type ResourceReservation,
} from "./store";
import ui from "./resources.module.css";

const visitorTabs = [["reserve", "Забронировать"], ["mine", "Мои брони"]] as const;
const ownerTabs = [...visitorTabs, ["manage", "Управление"]] as const;
const feedback: Readonly<Record<string, string>> = {
  added: "Ресурс добавлен.",
  updated: "Новые условия сохранены. Уже оформленные брони не изменились.",
  stale: "Условия уже изменились. Проверьте текущие значения.",
  occupied: "На одну из дат уже забронировано больше. Сохраните количество с учётом действующих броней.",
  invalid: "Проверьте заполнение полей.",
  unavailable: "Наличие изменилось. Проверьте остаток на эти даты.",
  changed: "Стоимость изменилась. Проверьте новый расчёт.",
  cancellation: "Отменить не удалось. Проверьте дату начала и текущий статус.",
  cancelled: "Бронь отменена. Даты снова доступны для бронирования.",
  "actor-changed": "Учётная запись MAX изменилась. Проверьте даты и количество заново.",
};
const dateLabel = new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeZone: "UTC" });

function value(raw: unknown) {
  return typeof raw === "string" && raw.length <= 120 ? raw : "";
}

function href(params?: Record<string, string>) {
  return sectionHref("resources", params, "resources-title");
}

function price(minor: number) {
  return rubles.format(minor / 100);
}

function LocalDate({ date }: { date: string }) {
  return <time dateTime={date}>{dateLabel.format(new Date(date))}</time>;
}

function SaveForm({ action, recoveryHref, children }: {
  action: (form: FormData) => Promise<string>; recoveryHref: string; children: ReactNode;
}) {
  async function fallback(form: FormData) {
    "use server";
    redirect(await action(form));
  }
  return <ResourceForm saveAction={action} fallbackAction={fallback} recoveryHref={recoveryHref}>
    {children}
  </ResourceForm>;
}

async function createResource(form: FormData) {
  "use server";
  const actor = await requireModuleAdmin();
  return href({ view: "manage", resources: await addResource(actor, form) });
}

async function revise(form: FormData) {
  "use server";
  const actor = await requireModuleAdmin();
  return href({ view: "manage", resources: await reviseResource(actor, form) });
}

async function reserve(expectedActor: string, form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) return "/";
  if (actor.id !== expectedActor) return href({ resources: "actor-changed" });
  const result = await reserveResource(actor, form);
  if (result.status === "saved") return href({ view: "mine", reservation: result.id });
  return href({
    resources: result.status, check: "1", resource: value(form.get("resource")),
    start: value(form.get("start")), end: value(form.get("end")), quantity: value(form.get("quantity")),
  });
}

async function cancel(view: "manage" | "mine", form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) return "/";
  const reservation = value(form.get("reservation"));
  const result = await cancelResourceReservation(actor, reservation, view);
  return href({ view, ...(view === "mine" ? { reservation } : {}),
    resources: result === "cancelled" ? "cancelled" : "cancellation" });
}

async function ResourcePicker({ actor, query }: ModuleViewProps) {
  const resources = await listResources();
  const resource = resources.find(item => item.id === query.resource);
  if (!resources.length) return <p>Пока нет ресурсов для брони.</p>;
  if (!resource) return <ul className={`${styles.list} ${ui.catalog}`}>
    {resources.map(item => <li key={item.id}>
      <a className={`${styles.item} ${ui.resource}`} href={href({ resource: item.id })}>
        <h3>{item.name}</h3>
        <p>Всего {item.quantity} шт.</p>
        <strong>{price(item.unit_price_minor)} за сутки</strong>
      </a>
    </li>)}
  </ul>;

  const terms = {
    resource: resource.id,
    start: value(query.start),
    end: value(query.end),
    quantity: value(query.quantity),
  };
  const quote = query.check === "1" ? await quoteResource(terms) : null;
  const count = /^\d{1,3}$/.test(terms.quantity) ? Number(terms.quantity) : 1;

  return <div className={ui.picker}>
    <a className={styles.scheduleLink} href={href()}>Все ресурсы</a>
    {quote?.status !== "available" && <section className={styles.item} aria-labelledby="resource-picker-title">
      <h3 id="resource-picker-title">{resource.name}</h3>
      <p>{price(resource.unit_price_minor)} за сутки за единицу</p>
      <form className={styles.form} action="/#resources-title" method="get">
        <input type="hidden" name="section" value="resources" />
        <input type="hidden" name="check" value="1" />
        <input type="hidden" name="resource" value={resource.id} />
        <div className={ui.fields}>
          <label>Дата начала<input type="date" name="start" required min={resource.today} defaultValue={terms.start || resource.today} /></label>
          <label>Дата возврата<input type="date" name="end" required min={resource.today} defaultValue={terms.end} /></label>
        </div>
        <small>Последний оплачиваемый день — накануне возврата. Часовой пояс {resource.time_zone}.</small>
        <CountField name="quantity" label="Количество" max={resource.quantity} initial={Math.max(1, Math.min(count, resource.quantity))} />
        <button type="submit">Проверить наличие</button>
      </form>
    </section>}
    {quote?.status === "invalid" && <p role="alert" className={ui.notice}>
      Дата начала должна быть сегодня или позже. Выберите срок от 1 до {MAX_RESERVATION_DAYS} суток и укажите количество.
    </p>}
    {quote && quote.status !== "invalid" && <section className={styles.item} aria-labelledby="resource-quote-title">
      <h3 id="resource-quote-title">{resource.name}</h3>
      <p><LocalDate date={terms.start} /> — <LocalDate date={terms.end} /> · {terms.quantity} шт.</p>
      <dl className={ui.summary}>
        <div><dt>Свободно на весь срок</dt><dd>{quote.remaining} шт.</dd></div>
        <div><dt>Срок</dt><dd>{quote.days} сут.</dd></div>
        <div><dt>Итого</dt><dd>{price(quote.totalMinor)}</dd></div>
      </dl>
      {quote.status === "available" ? <SaveForm action={reserve.bind(null, actor.id)} recoveryHref={href({ view: "mine" })}>
        {Object.entries(terms).map(([name, raw]) => <input type="hidden" key={name} name={name} value={raw} />)}
        <input type="hidden" name="totalMinor" value={quote.totalMinor} />
        <input type="hidden" name="requestId" value={randomUUID()} />
        <button type="submit">Подтвердить бронь</button>
      </SaveForm> : <p role="status">Выберите другое количество или даты.</p>}
      {quote.status === "available" && <a className={styles.scheduleLink} href={href(terms)}>Изменить даты или количество</a>}
    </section>}
  </div>;
}

function Reservation({ reservation, ownerView = false }: { reservation: ResourceReservation; ownerView?: boolean }) {
  const booked = reservation.status === "booked";
  const view = ownerView ? "manage" : "mine";
  return <article className={styles.item}>
    <header className={styles.itemHeader}>
      <div><h3>{reservation.resource_name}</h3><small>Бронь №{reservation.id.slice(0, 8).toUpperCase()}</small></div>
      <WorkStatus tone={booked ? "active" : "neutral"}>{booked ? "Бронь подтверждена" : "Бронь отменена"}</WorkStatus>
    </header>
    <dl className={ui.summary}>
      <div><dt>Начало</dt><dd><LocalDate date={reservation.starts_on} /></dd></div>
      <div><dt>Возврат</dt><dd><LocalDate date={reservation.ends_on} /></dd></div>
      <div><dt>Количество</dt><dd>{reservation.quantity} шт.</dd></div>
      <div><dt>Стоимость</dt><dd>{price(reservationTotalMinor(reservation))}</dd></div>
      {ownerView && <div><dt>Клиент</dt><dd>{reservation.customer_id === "preview" ? "Предпросмотр" : reservation.customer_id}</dd></div>}
    </dl>
    {reservation.can_cancel && <Editor label="Отменить бронь" title="Отменить эту бронь?">
      <SaveForm action={cancel.bind(null, view)} recoveryHref={href({ view, reservation: reservation.id })}>
        <p><strong>{reservation.resource_name}</strong> · {reservation.quantity} шт.</p>
        <p><LocalDate date={reservation.starts_on} /> — <LocalDate date={reservation.ends_on} /></p>
        <p>Освободим эти даты. Запись об отмене останется в истории{ownerView ? " клиента" : ""}.</p>
        <input type="hidden" name="reservation" value={reservation.id} />
        <button className={styles.secondaryAction} type="submit">Да, отменить</button>
      </SaveForm>
    </Editor>}
  </article>;
}

async function Reservations({ actor, query, ownerView = false }: ModuleViewProps & { ownerView?: boolean }) {
  const view = ownerView ? "manage" : "mine";
  if (!ownerView && query.reservation) {
    const result = await loadOwnedReservation(actor, query.reservation);
    return <div className={ui.picker}>
      <a className={styles.scheduleLink} href={href({ view })}>Все мои брони</a>
      {result ? <Reservation reservation={result} /> : <p>Бронь недоступна.</p>}
    </div>;
  }

  const rawPage = value(query.page);
  const page = /^[1-9]\d{0,4}$/.test(rawPage) ? Number(rawPage) : 1;
  const records = await listResourceReservations(actor, ownerView ? "all" : "mine", (page - 1) * RESERVATIONS_PAGE_SIZE);
  return <>
    {records.length ? <ul className={styles.list}>
      {records.slice(0, RESERVATIONS_PAGE_SIZE).map(reservation => <li key={reservation.id}>
        <Reservation reservation={reservation} ownerView={ownerView} />
      </li>)}
    </ul> : <p>{page > 1 ? "На этой странице нет броней." : "Броней пока нет."}</p>}
    {(page > 1 || records.length > RESERVATIONS_PAGE_SIZE) && <nav className={styles.pagination} aria-label="Страницы броней">
      {page > 1 && <a className={styles.scheduleLink} href={href({ view, page: String(page - 1) })}>Новые брони</a>}
      {records.length > RESERVATIONS_PAGE_SIZE && <a className={styles.scheduleLink} href={href({ view, page: String(page + 1) })}>Более ранние</a>}
    </nav>}
  </>;
}

async function ManageResources({ actor, query }: ModuleViewProps) {
  const resources = await listResources();
  return <div className={ui.management}>
    <section className={styles.item} aria-labelledby="resource-add-title">
      <h3 id="resource-add-title">Новый ресурс</h3>
      <SaveForm action={createResource} recoveryHref={href({ view: "manage" })}>
        <input type="hidden" name="id" value={randomUUID()} />
        <ResourceTimeZone />
        <label>Название<input name="name" required maxLength={120} placeholder="Например, проектор" /></label>
        <div className={ui.fields}>
          <CountField name="quantity" label="Количество" initial={1} max={MAX_RESOURCE_QUANTITY} />
          <label>Цена за сутки, ₽<input name="price" required inputMode="decimal" defaultValue="0" maxLength={11} /></label>
        </div>
        <button type="submit">Добавить ресурс</button>
      </SaveForm>
    </section>
    {resources.length > 0 && <section aria-labelledby="resource-list-title">
      <h3 id="resource-list-title">Ресурсы</h3>
      <ul className={`${styles.list} ${ui.catalog}`}>
        {resources.map(resource => <li key={resource.id} className={styles.item}>
          <h4>{resource.name}</h4>
          <SaveForm action={revise} recoveryHref={href({ view: "manage" })}>
            <input type="hidden" name="id" value={resource.id} />
            <input type="hidden" name="previous" value={`${resource.quantity}:${resource.unit_price_minor}`} />
            <label>Всего единиц<input name="quantity" type="number" min={1} max={MAX_RESOURCE_QUANTITY}
              inputMode="numeric" required defaultValue={resource.quantity} /></label>
            <label>Цена за сутки, ₽<input name="price" inputMode="decimal" required
              defaultValue={(resource.unit_price_minor / 100).toFixed(2)} /></label>
            <small>Новая цена действует только для будущих заказов.</small>
            <button type="submit" className={styles.secondary}>Сохранить условия</button>
          </SaveForm>
        </li>)}
      </ul>
    </section>}
    <section aria-labelledby="resource-reservations-title">
      <h3 id="resource-reservations-title">Все брони</h3>
      <Reservations actor={actor} query={query} ownerView />
    </section>
  </div>;
}

export async function ResourcesSection({ actor, query }: ModuleViewProps) {
  const admin = actor.role === "admin";
  const view = query.view === "manage" && admin ? "manage" : query.view === "mine" ? "mine" : "reserve";
  const message = value(query.resources);
  return <section id="resources-title" className={styles.section} aria-labelledby="resources-heading">
    <h2 id="resources-heading" className={ui.title}>Бронь ресурсов</h2>
    <WorkflowFilters section="resources" parameter="view" current={view} options={admin ? ownerTabs : visitorTabs} label="Бронь ресурсов" />
    {Object.hasOwn(feedback, message) && <p role={["added", "updated", "saved", "cancelled"].includes(message) ? "status" : "alert"} className={ui.notice}>{feedback[message]}</p>}
    {view === "manage" ? <ManageResources actor={actor} query={query} /> :
      view === "mine" ? <Reservations actor={actor} query={query} /> : <ResourcePicker actor={actor} query={query} />}
  </section>;
}
