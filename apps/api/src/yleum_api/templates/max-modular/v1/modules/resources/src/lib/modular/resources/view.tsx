import { randomUUID } from "node:crypto";
import type { ReactNode } from "react";
import { redirect } from "next/navigation";
import { requireModuleAdmin, resolveModuleActor, type ModuleViewProps } from "@/lib/modular/actor";
import { CountField, Editor } from "@/lib/modular/controls";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import { ActionRow, WorkStatus, WorkflowFilters } from "@/lib/modular/workflow";
import styles from "@/app/module-app.module.css";
import { ResourceForm, ResourceTimeZone } from "./resource-form";
import {
  availableUnits, afterDays, termsVersion, canWork, recordHandover, extendResource, extensionPrice, weeklyCapacity,
  addResource, reviseResource, cancelResourceReservation, listResourceReservations, listResources, loadOwnedReservation,
  MAX_RESERVATION_DAYS, MAX_RESOURCE_QUANTITY, quoteResource, RESERVATIONS_PAGE_SIZE,
  reservationTotalMinor, reserveResource, type ResourceReservation,
} from "./store";
import ui from "./resources.module.css";

const visitorTabs = [["reserve", "Забронировать"], ["mine", "Мои брони"]] as const;
const staffTabs = [["shift","Выдача и возврат"], ["calendar","Календарь"], ...visitorTabs] as const;
const ownerTabs = [...staffTabs, ["manage", "Управление"]] as const;
const feedback: Readonly<Record<string, string>> = {
  assigned: "Сначала дождитесь возврата экземпляров с большими номерами или сохраните прежнее количество.",
  units: "Проверьте номера экземпляров. Нужен отдельный свободный номер для каждой единицы.",
  extended: "Новая дата возврата сохранена.",
  conflict: "На эти даты не хватает свободных единиц. Условия брони сохранены.",
  forbidden: "Для этого действия нужен доступ. Уточните права у администратора.",
  issued: "Выдача подтверждена. Акт доступен клиенту.",
  returned: "Возврат отмечен.",
  restored: "Осмотр завершён. Дни подготовки по-прежнему учитываются.",
  settled: "Расчёт записан. Деньги через приложение не переводились.",
  settlement: "Проверьте сумму и причину удержания. Если расчёт уже записан, он сохранится без изменений.",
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
  return href({ view: view === "mine" ? "mine" : "shift", reservation,
    resources: result === "cancelled" ? "cancelled" : "cancellation" });
}

async function ResourcePicker({ actor, query }: ModuleViewProps) {
  const resources = await listResources();
  const resource = resources.find(item => item.id === query.resource);
  if (!resources.length) return <p>Пока нет ресурсов для брони.</p>;
  if (!resource) return <ul className={`${styles.list} ${ui.catalog}`}>
    {resources.map(item => <li key={item.id}>
      <ActionRow href={href({ view:"reserve", resource: item.id })} title={item.name} action="Выбрать даты">
        <p>Всего {item.quantity} шт. · {item.deposit_minor ? "залог " + price(item.deposit_minor) + " за единицу" : "без залога"}</p>
        <strong data-visual-price="">{price(item.unit_price_minor)} за сутки</strong>
      </ActionRow>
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
    <a className={styles.scheduleLink} href={href({view:"reserve"})}>Все ресурсы</a>
    {quote?.status !== "available" && <section data-visual-card="" className={styles.item} aria-labelledby="resource-picker-title">
      <h3 id="resource-picker-title">{resource.name}</h3>
      <p data-visual-price="">{price(resource.unit_price_minor)} за сутки за единицу</p>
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
        <button data-visual-primary="" type="submit">Проверить наличие</button>
      </form>
    </section>}
    {quote?.status === "invalid" && <p role="alert" className={ui.notice}>
      Дата начала должна быть сегодня или позже. Выберите срок от 1 до {MAX_RESERVATION_DAYS} суток и укажите количество.
    </p>}
    {quote && quote.status !== "invalid" && <section data-visual-card="" className={styles.item} aria-labelledby="resource-quote-title">
      <h3 id="resource-quote-title">{resource.name}</h3>
      <p><LocalDate date={terms.start} /> — <LocalDate date={terms.end} /> · {terms.quantity} шт.</p>
      <dl className={ui.summary}>
        <div><dt>Свободно на весь срок</dt><dd>{quote.remaining} шт.</dd></div>
        <div><dt>Срок</dt><dd>{quote.days} сут.</dd></div>
        <div><dt>Аренда</dt><dd data-visual-price="">{price(quote.totalMinor)}</dd></div>
        <div><dt>Возвратный залог</dt><dd data-visual-price="">{price(quote.depositMinor)}</dd></div>
        <div><dt>С учётом залога</dt><dd data-visual-price="">{price(quote.totalMinor + quote.depositMinor)}</dd></div>
      </dl>
      {quote.status === "available" ? <SaveForm action={reserve.bind(null, actor.id)} recoveryHref={href({ view: "mine" })}>
        {Object.entries(terms).map(([name, raw]) => <input type="hidden" key={name} name={name} value={raw} />)}
        <p>Расчёт при получении. При подтверждении деньги не списываются.</p>
        <input type="hidden" name="depositMinor" value={quote.depositMinor} />
        <input type="hidden" name="totalMinor" value={quote.totalMinor} />
        <input type="hidden" name="requestId" value={randomUUID()} />
        <button data-visual-primary="" type="submit">Подтвердить бронь</button>
      </SaveForm> : <p role="status">Выберите другое количество или даты.</p>}
      {quote.status === "available" && <a className={styles.scheduleLink} href={href(terms)}>Изменить даты или количество</a>}
    </section>}
  </div>;
}

async function changeRental(view: "manage" | "mine" | "shift", form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) return "/";
  const reservation = value(form.get("reservation"));
  const resources = view === "mine" ? await extendResource(actor,form) : await recordHandover(actor,form);
  return href({view,reservation,resources});
}

function Extend({ visit, end }: {visit:ResourceReservation; end:string}) {
  const max = afterDays(visit.starts_on,MAX_RESERVATION_DAYS);
  const min = afterDays(visit.today > visit.ends_on ? visit.today : visit.ends_on,1);
  if (!extensionPrice(visit,max) || min > max) return null;
  const priceChange = extensionPrice(visit,end);
  const back = href({view:"mine",reservation:visit.id});
  return <section className={ui.task}>
    <h4>Продлить аренду</h4>
    <p>Тариф сохраняется. Проверим наличие при подтверждении.</p>
    {priceChange ? <SaveForm action={changeRental.bind(null,"mine")} recoveryHref={back}>
      <input type="hidden" name="reservation" value={visit.id} />
      <input type="hidden" name="previous" value={visit.ends_on} />
      <input type="hidden" name="end" value={end} />
      <input type="hidden" name="extra" value={priceChange.extra} />
      <p>Возврат <LocalDate date={end} /> · ещё {priceChange.days} сут.</p>
      <strong data-visual-price="">Доплата {price(priceChange.extra)} · вся аренда {price(priceChange.total)}</strong>
      <button type="submit">Подтвердить продление</button>
      <a className={styles.scheduleLink} href={back}>Выбрать другую дату</a>
    </SaveForm> : <form className={styles.form} action="/#resources-title" method="get">
      <input type="hidden" name="section" value="resources" />
      <input type="hidden" name="view" value="mine" />
      <input type="hidden" name="reservation" value={visit.id} />
      <label>Новая дата возврата<input type="date" name="extend" min={min} max={max} required defaultValue={min} /></label>
      <button type="submit" className={styles.secondaryAction}>Рассчитать доплату</button>
    </form>}
  </section>;
}

async function Desk({ visit, admin }: {visit:ResourceReservation; admin:boolean}) {
  const action = changeRental.bind(null,"shift");
  const back = href({view:"shift",reservation:visit.id});
  const fields = (operation:string) => <>
    <input type="hidden" name="reservation" value={visit.id} />
    <input type="hidden" name="action" value={operation} />
  </>;
  if (visit.status === "cancelled") return null;
  if (!visit.issued_at) {
    if (visit.today < visit.starts_on) return <p>Выдача откроется в день начала аренды.</p>;
    if (visit.today >= visit.ends_on) return <p>Срок прошёл. Выдачу не отмечали.</p>;
    const free = await availableUnits(visit.resource_id);
    if (free.length < visit.quantity) return <p>Пока не хватает свободных экземпляров. Проверьте возвраты и осмотры в календаре.</p>;
    return <section className={ui.task}><h4>Акт выдачи</h4>
      <SaveForm action={action} recoveryHref={back}>
        {fields("issue")}
        <label>Номера экземпляров · {visit.quantity} шт.
          <input name="units" required defaultValue={free.slice(0,visit.quantity).join(", ")} />
        </label>
        <small>Сверьте с маркировкой. Доступны номера {free.slice(0,30).join(", ")}{free.length > 30 && " и другие"}. Несколько номеров разделите запятыми.</small>
        <label>Комплект и состояние<textarea required name="note" maxLength={600} placeholder="Что передали, следы износа" /></label>
        <input type="hidden" name="received" value={visit.deposit_minor} />
        {visit.deposit_minor > 0 && <p>Подтвердите только после получения залога {price(visit.deposit_minor)}.</p>}
        <button type="submit">{visit.deposit_minor ? "Залог получен, комплект выдан" : "Подтвердить выдачу"}</button>
      </SaveForm>
    </section>;
  }
  if (!visit.returned_at) return <section className={ui.task}><h4>Принять возврат</h4>
    <SaveForm action={action} recoveryHref={back}>
      {fields("return")}
      <label>Повреждения или недостача, если есть<textarea name="note" maxLength={600} placeholder="Оставьте пустым, если всё в порядке" /></label>
      <small>При повреждении весь комплект станет недоступен до проверки администратором.</small>
      <button type="submit">Подтвердить приём</button>
    </SaveForm>
  </section>;
  if (!admin) return null;
  return <>
    {visit.damage && !visit.restored_at && <section className={ui.task}><h4>После осмотра</h4>
      <SaveForm action={action} recoveryHref={back}>
        {fields("restore")}
        <p>Снова откройте комплект для бронирования, когда им можно пользоваться.</p>
        <button type="submit">Комплект исправен</button>
      </SaveForm>
    </section>}
    {visit.deposit_minor > 0 && visit.refunded_minor === null && <section className={ui.task}>
      <h4>Расчёт по залогу</h4>
      <p>Сначала верните деньги клиенту самостоятельно. Здесь только учёт, перевод не выполняется.</p>
      <SaveForm action={action} recoveryHref={back}>
        {fields("settle")}
        <label>Фактически вернули, ₽<input name="refunded" inputMode="decimal" required placeholder={String(visit.deposit_minor/100)} /></label>
        <label>Причина удержания, если вернули не всё<textarea name="note" maxLength={600} /></label>
        <small>Перед сохранением сверьте сумму. Клиент увидит её и пояснение.</small>
        <button type="submit">Зафиксировать расчёт</button>
      </SaveForm>
    </section>}
  </>;
}

function state(visit: ResourceReservation) {
  if (visit.status === "cancelled") return "Бронь отменена";
  if (visit.returned_at) {
    if (visit.damage && !visit.restored_at) return "На осмотре";
    return visit.deposit_minor && visit.refunded_minor === null ? "Остался залог" : "Возвращено";
  }
  if (visit.issued_at) return visit.ends_on < visit.today ? "Возврат просрочен"
    : visit.ends_on === visit.today ? "Вернуть сегодня" : "На руках";
  if (visit.ends_on <= visit.today) return "Срок прошёл";
  return visit.starts_on <= visit.today ? "К выдаче" : "Бронь подтверждена";
}

function Receipt({visit}: {visit:ResourceReservation}) {
  const stamp = (time:Date) => time.toLocaleString("ru-RU",{timeZone:visit.time_zone,dateStyle:"medium",timeStyle:"short"});
  return <>
    {visit.extensions.map(item => <p key={item.previous}>Продлено с <LocalDate date={item.previous} /> до <LocalDate date={item.end} /> · +{price(item.extra)}</p>)}
    {visit.issued_at && <div className={ui.task}><h4>Акт выдачи</h4>
      <small>{stamp(visit.issued_at)} · {visit.time_zone}</small>
      <p>Экземпляры · {visit.units.join(", ")}</p>
      <p>{visit.issue_note}</p>
      {visit.returned_at && <p>Принято обратно · {stamp(visit.returned_at)}</p>}
      {visit.damage && <p>Замечания при возврате · {visit.damage}</p>}
      {visit.restored_at && <small>Осмотр завершён</small>}
    </div>}
    {visit.status !== "cancelled" && visit.deposit_minor > 0 && <div className={ui.task}>
      <h4>Залог · {price(visit.deposit_minor)}</h4>
      {visit.refunded_minor !== null ? <>
        <strong>Возвращено {price(visit.refunded_minor)}</strong>
        {visit.refunded_minor < visit.deposit_minor && <p>Удержано {price(visit.deposit_minor - visit.refunded_minor)}</p>}
        {visit.settlement_note && <p>{visit.settlement_note}</p>}
      </> : <p>{visit.returned_at ? "Ожидаем отметку о расчёте" : visit.issued_at ? "Получен при выдаче" : "Вносится отдельно при получении"}</p>}
    </div>}
  </>;
}

async function Calendar({query}:Pick<ModuleViewProps,"query">) {
  const items = await listResources();
  const resource = items.find(item => item.id === query.resource);
  const link = (start:string) => href({view:"calendar",resource:resource?.id ?? "",start});
  if (!resource) return <div className={ui.picker}><h3>Занятость на неделю</h3>
    {!items.length && <p>Администратор пока не добавил позиции для аренды.</p>}
    {items.map(item => <ActionRow key={item.id} title={item.name} action="Расписание" href={href({view:"calendar",resource:item.id})}>
      <p>{item.quantity} шт. · подготовка {item.prep_days} сут.</p>
    </ActionRow>)}
  </div>;
  const days = await weeklyCapacity(resource,value(query.start));
  return <section className={ui.picker}>
    <a className={styles.scheduleLink} href={href({view:"calendar"})}>Все позиции</a>
    <h3>{resource.name}</h3>
    <small>До выдачи бронь занимает количество. Номера экземпляров закрепляются при выдаче.</small>
    <small>Всего {resource.quantity} шт. · {resource.time_zone}</small>
    <nav className={ui.week} aria-label="Недели">
      {days[0].day > resource.today && <a href={link(afterDays(days[0].day,-7))}>Раньше</a>}
      <a href={link(resource.today)}>Сегодня</a><a href={link(afterDays(days[0].day,7))}>Позже</a>
    </nav>
    {days.map(row => <article key={row.day} className={ui.day}>
      <header><LocalDate date={row.day} /><strong>{row.free < 0 ? "Не хватает " + -row.free : "Свободно " + row.free}</strong></header>
      <meter min={0} max={resource.quantity} value={resource.quantity-Math.max(0,row.free)} aria-label="Занято" />
      {row.entries.map(item => <a key={item.id} href={href({view:"shift",reservation:item.id})}>
        <span>{item.state} · №{item.ref.toUpperCase()}{!!item.units?.length && <small> · Экземпляры {item.units.join(", ")}</small>}</span><strong>{item.quantity} шт.</strong>
      </a>)}
    </article>)}
  </section>;
}

function Reservation({ reservation, ownerView = false, admin = false, writable = false, detail = false, end = "" }: {
  reservation: ResourceReservation; ownerView?:boolean; admin?:boolean; writable?:boolean; detail?:boolean; end?:string;
}) {
  const view = ownerView ? "manage" : "mine";
  const target = href({view:ownerView ? "shift" : "mine",reservation:reservation.id});
  const booked = reservation.status === "booked" && !reservation.returned_at;
  return <article data-visual-card="" className={styles.item}>
    <header className={styles.itemHeader}>
      <div><h3>{reservation.resource_name}</h3><small>Бронь №{reservation.id.slice(0, 8).toUpperCase()}</small></div>
      <WorkStatus tone={booked ? "active" : "neutral"}>{state(reservation)}</WorkStatus>
    </header>
    <dl className={ui.summary}>
      <div><dt>Начало</dt><dd><LocalDate date={reservation.starts_on} /></dd></div>
      <div><dt>Возврат</dt><dd><LocalDate date={reservation.ends_on} /></dd></div>
      <div><dt>Количество</dt><dd>{reservation.quantity} шт.</dd></div>
      <div><dt>Стоимость</dt><dd data-visual-price="">{price(reservationTotalMinor(reservation))}</dd></div>
      {ownerView && <div><dt>Клиент</dt><dd>{reservation.customer_id === "preview" ? "Предпросмотр" : reservation.customer_id}</dd></div>}
    </dl>
    {!detail && <a data-visual-primary="" className={styles.primary} href={target}>Открыть бронь</a>}
    {detail && <Receipt visit={reservation} />}
    {detail && ownerView && writable && <Desk visit={reservation} admin={admin} />}
    {detail && !ownerView && <Extend visit={reservation} end={end} />}
    {detail && reservation.can_cancel && (!ownerView || admin) && <Editor label="Отменить бронь" title="Отменить эту бронь?">
      <SaveForm action={cancel.bind(null, view)} recoveryHref={target}>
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
  const view = ownerView ? "shift" : "mine";
  if (!ownerView && query.reservation) {
    const result = await loadOwnedReservation(actor, query.reservation);
    return <div className={ui.picker}>
      <a className={styles.scheduleLink} href={href({ view })}>Все мои брони</a>
      {result ? <Reservation reservation={result} detail end={value(query.extend)} /> : <p>Бронь недоступна.</p>}
    </div>;
  }

  const rawPage = value(query.page);
  const page = /^[1-9]\d{0,4}$/.test(rawPage) ? Number(rawPage) : 1;
  const focus = value(query.reservation);
  const writable = ownerView && await canWork(actor);
  const records = await listResourceReservations(actor, ownerView ? "all" : "mine", (page - 1) * RESERVATIONS_PAGE_SIZE, focus);
  return <>
    {ownerView && !writable && <p>Только просмотр. Для выдачи обратитесь к администратору.</p>}
    {focus && <a className={styles.scheduleLink} href={href({view})}>Все брони</a>}
    {records.length ? <ul className={styles.list}>
      {records.slice(0, RESERVATIONS_PAGE_SIZE).map(reservation => <li key={reservation.id}>
        <Reservation reservation={reservation} ownerView={ownerView} detail={!!focus} admin={actor.role === "admin"} writable={writable} />
      </li>)}
    </ul> : page > 1 ? <p>На этой странице нет броней.</p> :
      <section data-visual-card="" className={styles.item}>
        <h3>{ownerView ? "Пока нечего выдавать" : "У вас пока нет броней"}</h3>
        <p>{ownerView ? "Когда клиент выберет даты, здесь появятся срок аренды, залог и действия для выдачи." :
          "Выберите, что хотите взять в аренду, и укажите даты. До подтверждения увидите стоимость и залог."}</p>
        <a className={styles.primary} href={href({view:ownerView ? actor.role==="admin" ? "manage" : "calendar" : "reserve"})}>
          {ownerView ? actor.role==="admin" ? "Настроить прокат" : "Посмотреть занятость" : "Выбрать даты"}
        </a>
      </section>}
    {(page > 1 || records.length > RESERVATIONS_PAGE_SIZE) && <nav className={styles.pagination} aria-label="Страницы броней">
      {page > 1 && <a className={styles.scheduleLink} href={href({ view, page: String(page - 1) })}>Назад</a>}
      {records.length > RESERVATIONS_PAGE_SIZE && <a className={styles.scheduleLink} href={href({ view, page: String(page + 1) })}>Далее</a>}
    </nav>}
  </>;
}

function DepositFields({deposit=0,prep=0}:{deposit?:number;prep?:number}) {
  return <>
    <div className={ui.fields}>
      <label>Залог за единицу, ₽<input name="deposit" inputMode="decimal" defaultValue={(deposit/100).toFixed(2)} required /></label>
      <label>Подготовка, суток<input type="number" min={0} max={365} name="prep" defaultValue={prep} required /></label>
    </div>
    <small>При нуле следующая аренда возможна в день возврата. При одном дне — на следующий день.</small>
  </>;
}

async function ManageResources() {
  const resources = await listResources();
  return <div className={ui.management}>
    <section data-visual-card="" className={styles.item} aria-labelledby="resource-add-title">
      <h3 id="resource-add-title">Новый ресурс</h3>
      <SaveForm action={createResource} recoveryHref={href({ view: "manage" })}>
        <input type="hidden" name="id" value={randomUUID()} />
        <ResourceTimeZone />
        <label>Название<input name="name" required maxLength={120} placeholder="Например, проектор" /></label>
        <div className={ui.fields}>
          <CountField name="quantity" label="Количество" initial={1} max={MAX_RESOURCE_QUANTITY} />
          <label>Цена за сутки, ₽<input name="price" required inputMode="decimal" defaultValue="0" maxLength={11} /></label>
        </div>
        <DepositFields />
        <button data-visual-primary="" type="submit">Добавить ресурс</button>
      </SaveForm>
    </section>
    {resources.length > 0 && <section aria-labelledby="resource-list-title">
      <h3 id="resource-list-title">Ресурсы</h3>
      <ul className={`${styles.list} ${ui.catalog}`}>
        {resources.map(resource => <li data-visual-card="" key={resource.id} className={styles.item}>
          <h4>{resource.name}</h4>
          <SaveForm action={revise} recoveryHref={href({ view: "manage" })}>
            <input type="hidden" name="id" value={resource.id} />
            <input type="hidden" name="previous" value={termsVersion(resource)} />
            <label>Всего единиц<input name="quantity" type="number" min={1} max={MAX_RESOURCE_QUANTITY}
              inputMode="numeric" required defaultValue={resource.quantity} /></label>
            <label>Цена за сутки, ₽<input name="price" inputMode="decimal" required
              defaultValue={(resource.unit_price_minor / 100).toFixed(2)} /></label>
            <DepositFields deposit={resource.deposit_minor} prep={resource.prep_days} />
            <small>Новая цена действует только для будущих заказов.</small>
            <button type="submit" className={styles.secondary}>Сохранить условия</button>
          </SaveForm>
        </li>)}
      </ul>
    </section>}
  </div>;
}

export async function ResourcesSection({ actor, query }: ModuleViewProps) {
  const admin = actor.role === "admin";
  const tabs = admin ? ownerTabs : actor.role === "staff" ? staffTabs : visitorTabs;
  const requested = query.view || (query.resource ? "reserve" : "");
  const view = tabs.find(([key]) => key === requested)?.[0] ?? tabs[0][0];
  const message = value(query.resources);
  return <section id="resources-title" className={styles.section} aria-labelledby="resources-heading">
    <h2 id="resources-heading" className={ui.title}>Бронь ресурсов</h2>
    <WorkflowFilters section="resources" parameter="view" current={view} options={tabs} label="Бронь ресурсов" />
    {Object.hasOwn(feedback, message) && <p role={["added", "updated", "saved", "cancelled", "extended", "issued", "returned", "restored", "settled"].includes(message) ? "status" : "alert"} className={ui.notice}>{feedback[message]}</p>}
    {view === "manage" ? <ManageResources /> :
      view === "shift" ? <Reservations actor={actor} query={query} ownerView /> :
      view === "calendar" ? <Calendar query={query} /> :
      view === "mine" ? <Reservations actor={actor} query={query} /> : <ResourcePicker actor={actor} query={query} />}
  </section>;
}
