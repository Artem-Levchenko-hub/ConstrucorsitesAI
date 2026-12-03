import { ArrowLeft, ChevronRight, Package, Plus } from "lucide-react";
import Link from "next/link";
import { redirect } from "next/navigation";
import type { ComponentType } from "react";
import { requireModuleAdmin, type ModuleViewProps } from "@/lib/modular/actor";
import type { ScreenDesign } from "@/lib/modular/interface";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import { WorkStatus } from "@/lib/modular/workflow";
import { catalogPageSize, getVisibleCatalogItem, listCatalog, saveCatalogItem, type CatalogItem } from "./store";
import styles from "@/app/module-app.module.css";
async function updateCatalog(form: FormData) {
  "use server";
  await requireModuleAdmin();
  const result = await saveCatalogItem(form);
  redirect(sectionHref("catalog", { catalog: result }, "catalog-title"));
}

function EditCatalogItem({ item }: { item?: CatalogItem }) {
  return <form className={styles.form} action={updateCatalog}>
    {item && <>
      <input type="hidden" name="id" value={item.id} />
      <input type="hidden" name="revision" value={item.revision} />
    </>}
    <label>Название<input name="name" maxLength={120} required defaultValue={item?.name} /></label>
    <label>Описание<textarea name="description" maxLength={1200} defaultValue={item?.description} /></label>
    <div className={styles.row}>
      <label>Цена, ₽<input name="price" inputMode="decimal" required
        defaultValue={item ? (item.price_minor / 100).toFixed(2) : undefined} /></label>
      <label>Остаток<input name="stock" type="number" min="0" max="1000000" required
        defaultValue={item?.in_stock ?? 0} /></label>
    </div>
    <label className={styles.check}><input name="visible" type="checkbox" defaultChecked={item?.visible ?? true} /> Видно клиентам</label>
    <button type="submit">{item ? "Сохранить" : "Добавить товар"}</button>
  </form>;
}

const feedback: Record<string, string> = {
  saved: "Товар сохранён.",
  invalid: "Проверьте название, цену и остаток.",
  conflict: "Товар изменился. Откройте свежую версию и повторите правку.",
};

type CartControl = ComponentType<{ item: CatalogItem }>;
type BookingTime = { dateTime: string; label: string };
type BookingTimes = Map<string, BookingTime | null>;
type Props = {
  items: CatalogItem[];
  role: ModuleViewProps["actor"]["role"];
  status?: string;
  search: string;
  visibility: "all" | "visible" | "hidden";
  customerTitle: string;
  page?: ScreenDesign;
  CartButton?: CartControl;
  bookingTimes?: BookingTimes;
  detailQuery: Record<string, string>;
};

function CustomerAvailability({ service, quantity, time }: { service: string; quantity: number; time?: BookingTime | null }) {
  if (time) return <small>
    <Link className={styles.scheduleLink} href={sectionHref("booking", { service }, "booking-title")} prefetch={false}>
      Свободно <time dateTime={time.dateTime}>{time.label}</time>
    </Link>
  </small>;
  if (time === null) return <small>Свободного времени пока нет.</small>;
  return quantity === 0 ? <small>Нет в наличии</small> : null;
}

function CatalogView({ items, role, status, search, visibility, customerTitle, page, CartButton, bookingTimes, detailQuery }: Props) {
  const edit = role === "admin";
  const defaultTitle = edit ? "Товары и услуги" : role === "staff" ? "Остатки каталога" : customerTitle;
  const Heading = page ? "h1" : "h2";
  return <section aria-labelledby="catalog-title" className={styles.section}>
    <Heading id="catalog-title">{page?.title ?? defaultTitle}</Heading>
    {page?.description && <p>{page.description}</p>}
    {edit && status && Object.hasOwn(feedback, status) && <p role="status">{feedback[status]}</p>}
    <form className={`${styles.form} ${styles.filterForm}`} action="/" method="get" role="search" aria-label="Поиск по каталогу">
      <input type="hidden" name="section" value="catalog" />
      <label>Найти в каталоге<input name="q" type="search" maxLength={100} defaultValue={search}
        placeholder="Название или описание" /></label>
      {role !== "customer" && <label>Видимость<select name="visibility" defaultValue={visibility}>
        <option value="all">Все позиции</option><option value="visible">В каталоге</option><option value="hidden">Скрытые</option>
      </select></label>}
      <button type="submit">Найти</button>
      {(search || visibility !== "all") && <Link className={styles.secondary} href={sectionHref("catalog")} prefetch={false}>Сбросить</Link>}
    </form>
    {edit && <details className={styles.catalogEditor}>
      <summary className={styles.primary}><Plus aria-hidden="true" size={16} />Добавить товар</summary>
      <EditCatalogItem />
    </details>}
    {items.length === 0 && <div className={styles.empty}>
      <Package aria-hidden="true" />
      <strong>{search || visibility !== "all" ? "Ничего не найдено" : customerTitle === "Меню" && role === "customer" ? "Меню пока пусто" : "Каталог пока пуст"}</strong>
      {(edit || search || visibility !== "all") && <p>{search || visibility !== "all" ? "Измените поиск или сбросьте фильтр."
        : "Добавьте первую позицию. Клиенты увидят её после сохранения с включённой видимостью."}</p>}
    </div>}
    <ul className={`${styles.list} ${styles.catalogList}`}>{items.map(item => <li className={`${styles.item} ${styles.catalogItem}`} key={item.id}>
      {edit ? <details><summary className={styles.itemHeader}>
        <span>{item.name}<small>{rubles.format(item.price_minor / 100)}</small></span>
        <WorkStatus tone={item.visible ? "active" : "neutral"}>{item.visible ? "В каталоге" : "Скрыт"}</WorkStatus>
      </summary><EditCatalogItem item={item} /></details> : <>
        <div><h3>{role === "customer" ? <Link className={styles.productLink}
          href={sectionHref("catalog", { ...detailQuery, item: item.id })} prefetch={false}>
          <span>{item.name}</span><ChevronRight aria-hidden="true" size={16} />
        </Link> : item.name}</h3>{item.description && <p>{item.description}</p>}</div>
        <div className={styles.values}>
          <strong>{rubles.format(item.price_minor / 100)}</strong>
          {role === "staff" && <WorkStatus tone={item.visible && item.in_stock > 0 ? "done" : "neutral"}>{item.visible ? `${item.in_stock} шт.` : "Скрыт"}</WorkStatus>}
          {role === "customer" && <CustomerAvailability service={item.name} quantity={item.in_stock} time={bookingTimes?.get(item.id)} />}
          {role === "customer" && item.in_stock > 0 && CartButton && <CartButton item={item} />}
        </div>
      </>}
    </li>)}</ul>
  </section>;
}

function ProductDetail({ item, back, cafe, CartButton, bookingTimes }: {
  item: CatalogItem | null; back: string; cafe: boolean; CartButton?: CartControl; bookingTimes?: BookingTimes;
}) {
  return <section className={styles.productDetail} aria-labelledby="product-title">
    <Link className={styles.secondary} href={back} prefetch={false}><ArrowLeft aria-hidden="true" size={16} />К списку</Link>
    <h1 id="product-title">{item?.name ?? "Позиция недоступна"}</h1>
    {item && <>
      {cafe && <div className={styles.productArt} aria-hidden="true" />}
      {item.description && <p>{item.description}</p>}
      <div className={styles.summaryLine}>
        <strong>{rubles.format(item.price_minor / 100)}</strong>
        {item.in_stock > 0 && CartButton && <WorkStatus tone="done">В наличии</WorkStatus>}
        <CustomerAvailability service={item.name} quantity={item.in_stock} time={bookingTimes?.get(item.id)} />
      </div>
      {item.in_stock > 0 && CartButton && <CartButton item={item} />}
    </>}
  </section>;
}

export async function CatalogSection({ actor, query, customerTitle = "Каталог", page, CartButton, SourceControl, loadBookingTimes }: ModuleViewProps & {
  customerTitle?: string;
  page?: ScreenDesign;
  CartButton?: CartControl; SourceControl?: ComponentType<{ actor: string }>;
  loadBookingTimes?: (itemIds: string[]) => Promise<BookingTimes>;
}) {
  const after = typeof query.after === "string" ? query.after : "";
  const search = typeof query.q === "string" ? query.q.trim().slice(0, 100) : "";
  const visibility = actor.role !== "customer" && (query.visibility === "visible" || query.visibility === "hidden") ? query.visibility : "all";
  const status = typeof query.catalog === "string" ? query.catalog : undefined;
  const filters = { ...(search ? { q: search } : {}), ...(visibility !== "all" ? { visibility } : {}) };
  const detailQuery = { ...filters, ...(after ? { after } : {}) };
  if (actor.role === "customer" && typeof query.item === "string") {
    const item = await getVisibleCatalogItem(query.item);
    const bookingTimes = item && loadBookingTimes ? await loadBookingTimes([item.id]) : undefined;
    return <ProductDetail item={item} back={sectionHref("catalog", detailQuery)} cafe={customerTitle === "Меню"}
      CartButton={CartButton} bookingTimes={bookingTimes} />;
  }
  const items = await listCatalog(actor.role !== "customer", after, search, visibility);
  const visible = items.slice(0, catalogPageSize);
  const next = items.length > catalogPageSize ? visible.at(-1)?.id : undefined;
  const bookingTimes = actor.role === "customer" && loadBookingTimes
    ? await loadBookingTimes(visible.map(item => item.id)) : undefined;
  return <>
    {actor.role === "admin" && SourceControl && <SourceControl actor={actor.id} />}
    <CatalogView role={actor.role} items={visible} status={status} customerTitle={customerTitle} page={page} search={search} visibility={visibility}
      CartButton={CartButton} bookingTimes={bookingTimes} detailQuery={detailQuery} />
    {(after || next) && <nav className={styles.pagination} aria-label="Страницы каталога">
      {after && <Link href={sectionHref("catalog", filters)} prefetch={false}>Начало списка</Link>}
      {next && <Link href={sectionHref("catalog", { ...filters, after: next })} prefetch={false}>Дальше</Link>}
    </nav>}
  </>;
}
