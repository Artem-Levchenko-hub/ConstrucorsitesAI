import Link from "next/link";
import { redirect } from "next/navigation";
import type { ComponentType } from "react";
import { requireModuleAdmin, type ModuleViewProps } from "@/lib/modular/actor";
import type { ScreenDesign } from "@/lib/modular/interface";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import { listCatalog, saveCatalogItem, type CatalogItem } from "./store";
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
  customerTitle: string;
  page?: ScreenDesign;
  CartButton?: CartControl;
  bookingTimes?: BookingTimes;
};

function CustomerAvailability({ quantity, time }: { quantity: number; time?: BookingTime | null }) {
  if (time) return <small>
    <Link className={styles.scheduleLink} href={sectionHref("booking", undefined, "booking-title")} prefetch={false}>
      Свободно <time dateTime={time.dateTime}>{time.label}</time>
    </Link>
  </small>;
  if (time === null) return <small>Свободного времени пока нет.</small>;
  return quantity === 0 ? <small>Нет в наличии</small> : null;
}

function CatalogView({ items, role, status, customerTitle, page, CartButton, bookingTimes }: Props) {
  const edit = role === "admin";
  const defaultTitle = edit ? "Товары и услуги" : role === "staff" ? "Остатки каталога" : customerTitle;
  const Heading = page ? "h1" : "h2";
  return <section aria-labelledby="catalog-title" className={styles.section}>
    <Heading id="catalog-title">{page?.title ?? defaultTitle}</Heading>
    {page?.description && <p>{page.description}</p>}
    {edit && status && Object.hasOwn(feedback, status) && <p role="status">{feedback[status]}</p>}
    {edit && <details className={styles.item}><summary>Добавить товар</summary><EditCatalogItem /></details>}
    {items.length === 0 && <p>Каталог пока пуст.</p>}
    <ul className={styles.list}>{items.map(item => <li className={styles.item} key={item.id}>
      {edit ? <details><summary>{item.name}</summary><EditCatalogItem item={item} /></details> : <>
        <div><h3>{item.name}</h3>{item.description && <p>{item.description}</p>}</div>
        <div className={styles.values}>
          <strong>{rubles.format(item.price_minor / 100)}</strong>
          {role === "staff" && <small>{item.in_stock} шт. · {item.visible ? "В каталоге" : "Скрыт"}</small>}
          {role === "customer" && <CustomerAvailability quantity={item.in_stock} time={bookingTimes?.get(item.id)} />}
          {role === "customer" && item.in_stock > 0 && CartButton && <CartButton item={item} />}
        </div>
      </>}
    </li>)}</ul>
  </section>;
}

export async function CatalogSection({ actor, query, customerTitle = "Каталог", page, CartButton, SourceControl, loadBookingTimes }: ModuleViewProps & {
  customerTitle?: string;
  page?: ScreenDesign;
  CartButton?: CartControl; SourceControl?: ComponentType<{ actor: string }>;
  loadBookingTimes?: (itemIds: string[]) => Promise<BookingTimes>;
}) {
  const after = typeof query.after === "string" ? query.after : null;
  const status = typeof query.catalog === "string" ? query.catalog : undefined;
  const pageSize = 30;
  const items = await listCatalog(actor.role !== "customer", after);
  const visible = items.slice(0, pageSize);
  const next = items.length > pageSize ? visible.at(-1)?.id : undefined;
  const bookingTimes = actor.role === "customer" && loadBookingTimes
    ? await loadBookingTimes(visible.map(item => item.id)) : undefined;
  return <>
    {actor.role === "admin" && SourceControl && <SourceControl actor={actor.id} />}
    <CatalogView role={actor.role} items={visible} status={status} customerTitle={customerTitle} page={page}
      CartButton={CartButton} bookingTimes={bookingTimes} />
    {(after || next) && <nav className={styles.pagination} aria-label="Страницы каталога">
      {after && <Link href={sectionHref("catalog")} prefetch={false}>Начало каталога</Link>}
      {next && <Link href={sectionHref("catalog", { after: next })} prefetch={false}>Следующая страница</Link>}
    </nav>}
  </>;
}
