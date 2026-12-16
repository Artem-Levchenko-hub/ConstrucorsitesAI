import { ProductImport } from "./sheet-editor";
import { SaleFields } from "./sale-fields";
import { defaultService, hasSchedule } from "./kind";
import { Editor } from "@/lib/modular/controls";
import { ArrowLeft, ChevronRight, Package } from "lucide-react";
import Link from "next/link";
import { redirect } from "next/navigation";
import type { ComponentType, ReactNode } from "react";
import { requireModuleAdmin, resolveModuleActor, type ModuleViewProps } from "@/lib/modular/actor";
import { FrontendList } from "@/lib/modular/react-frontend";
import type { ScreenDesign } from "@/lib/modular/interface";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import { WorkStatus } from "@/lib/modular/workflow";
import { BatchEditor, ExtrasEditor, PauseTime } from "./edits";
import { ProductPhoto, PhotoEditor } from "./photo";
import commerce from "./commerce.module.css";
import {
  visibleVariants, visibleExtras, changeBatch, extraChoices, saveExtras, importProducts, setVisibility, canEditStock, catalogCounts, catalogPageSize, changeStock, changeStockAccess, getVisibleCatalogItem,
  listCatalog, listCategories, saveCatalogItem, stockMembers, type CatalogItem,
} from "./store";
import styles from "@/app/module-app.module.css";
async function updateCatalog(form: FormData) {
  "use server";
  const result = await saveCatalogItem(await requireModuleAdmin(),form);
  redirect(sectionHref("catalog", { catalog: result }, "catalog-title"));
}

async function batch(filters:Record<string,string>, form:FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) redirect("/");
  const catalog = await changeBatch(actor,form);
  redirect(sectionHref("catalog",{...filters,catalog},"catalog-title"));
}

async function changeExtras(filters:Record<string,string>, form:FormData) {
  "use server";
  const catalog = await saveExtras(await requireModuleAdmin(),form);
  redirect(sectionHref("catalog",{...filters,catalog},"catalog-title"));
}

async function importSheet(_previous:string, form:FormData) {
  "use server";
  const result = await importProducts(await requireModuleAdmin(), String(form.get("rows") ?? ""), form.get("visible") === "on");
  if (result === "imported") redirect(sectionHref("catalog", { catalog: result }, "catalog-title"));
  return result === "invalid" ? "Проверьте строки перед добавлением." : result;
}

async function changeVisibility(filters:Record<string,string>, form:FormData) {
  "use server";
  const catalog = await setVisibility(await requireModuleAdmin(), form);
  redirect(sectionHref("catalog", { ...filters, catalog }, "catalog-title"));
}

async function updateAccess(form: FormData) {
  "use server";
  const result = await changeStockAccess(await requireModuleAdmin(), form);
  redirect(sectionHref("catalog", { catalog: result }, "catalog-title"));
}

async function updateStock(filters: Record<string, string>, form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) redirect("/");
  const result = await changeStock(actor, form);
  redirect(sectionHref("catalog", { ...filters, catalog: result }, "catalog-title"));
}

type Members = Awaited<ReturnType<typeof stockMembers>>;

function StockAccess({ members, open }: { members: Members; open: boolean }) {
  return <Editor id="stock-access" initial={open} label="Доступ к остаткам">
    <p>Выберите, кто может менять количество и временно приостанавливать продажи. Цены и видимость доступны только администратору.</p>
    {!members.length && <Link className={styles.scheduleLink} href={sectionHref("team")} prefetch={false}>Добавить сотрудника</Link>}
    {members.map(member => <form key={member.id} className={`${styles.form} ${commerce.access}`} action={updateAccess}>
      <input type="hidden" name="member" value={member.id} />
      <input type="hidden" name="membership" value={member.membership} />
      <span>{member.name || "Участник"} · MAX ID {member.id}<small>{member.allowed ? "Может менять остатки" : "Только просмотр"}</small></span>
      <button type="submit" name="access" value={member.allowed ? "revoke" : "allow"} className={styles.secondaryAction}
        aria-label={`${member.allowed ? "Отозвать доступ" : "Разрешить"} · ${member.id}`}>
        {member.allowed ? "Отозвать доступ" : "Разрешить"}
      </button>
    </form>)}
  </Editor>;
}

function StockEditor({ item, filters }: { item: CatalogItem; filters: Record<string, string> }) {
  return <Editor label="Изменить остаток" title={item.name}>
    <form key={item.revision} className={styles.form} action={updateStock.bind(null, filters)}>
      <input type="hidden" name="id" value={item.id} />
      <input type="hidden" name="revision" value={item.revision} />
      <label>Остаток, шт.<input name="stock" type="number" min="0" max="1000000" required defaultValue={item.in_stock} /></label>
      <button type="submit">Сохранить остаток</button>
    </form>
  </Editor>;
}

function EditCatalogItem({ item, copy = false }: { item?: CatalogItem; copy?: boolean }) {
  return <form className={styles.form} action={updateCatalog}>
    {copy && item && <>
      <input type="hidden" name="source" value={item.id}/>
      <input type="hidden" name="sourceRevision" value={item.revision}/>
      <input type="hidden" name="kind" value="product"/>
      <p>Укажите полное название для заказа, например «Капучино 350 мл». Клиент выберет размер в общей карточке. У каждого варианта свои цена и остаток.</p>
    </>}
    {item && !copy && <>
      <input type="hidden" name="id" value={item.id} />
      <input type="hidden" name="revision" value={item.revision} />
    </>}
    <label>Название<input name="name" maxLength={120} required defaultValue={copy ? "" : item?.name} placeholder={copy ? item?.name : undefined} /></label>
    <label>Категория<input name="category" maxLength={48} defaultValue={item?.category} placeholder="Например, Завтраки" /></label>
    <PhotoEditor initial={item?.photo} framing={item}/>
    <label>Описание<textarea name="description" maxLength={1200} defaultValue={item?.description} /></label>
    <div className={styles.row}>
      <label>Цена, ₽<input name="price" inputMode="decimal" required
        defaultValue={item ? (item.price_minor / 100).toFixed(2) : undefined} /></label>
    </div>
    <SaleFields schedule={hasSchedule && !copy} initial={item?.kind ?? "auto"} autoService={item?.kind ? defaultService : item?.service ?? defaultService}
      family={item?.family || (copy ? item?.name : "")} copy={copy} locked={copy && Boolean(item?.family)}
      stock={copy ? 0 : item?.in_stock ?? 0} />
    <label className={styles.check}><input name="visible" type="checkbox" defaultChecked={!copy && (item?.visible ?? true)} /> Видно клиентам</label>
    <button data-visual-primary="" type="submit">{copy ? "Добавить вариант" : item ? "Сохранить" : hasSchedule ? "Добавить позицию" : "Добавить товар"}</button>
  </form>;
}

const feedback: Record<string, string> = {
  "pause-saved": "Стоп-лист обновлён. Остатки сохранены.",
  "extras-saved": "Дополнения сохранены.",
  imported: "Товары добавлены. Видимость можно изменить у каждой позиции.",
  saved: "Изменения сохранены.",
  "access-denied": "Доступ изменился. Проверьте состав команды и разрешения.",
  "access-saved": "Доступ к остаткам обновлён.",
  "stock-saved": "Остаток обновлён.",
  "invalid-stock": "Укажите целое количество от 0 до 1 000 000.",
  invalid: "Проверьте поля. Для варианта нужно отличающееся название, для паузы — время в будущем.",
  conflict: "Позиция изменилась. Откройте свежую версию и повторите правку.",
};

type CartControl = ComponentType<{ item: CatalogItem; quantity: number; detail?: boolean; addLabel?: ReactNode }>;
type CartSummary = { lines: { id: string; quantity: number }[]; amount: number };

type BookingTime = { dateTime: string; label: string };
type BookingTimes = Map<string, BookingTime | null>;
type Props = {
  items: CatalogItem[];
  quantities: Map<string, number>;
  add: boolean;
  members: Members;
  accessOpen: boolean;
  stockEditable: boolean;
  categories: string[];
  category: string;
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

function CustomerAvailability({ service, time }: { service: string; time: BookingTime | null }) {
  const schedule = sectionHref("booking", { service }, "booking-title");
  return <div className={styles.serviceTime}>
    <small>{time ? <>Свободно <time dateTime={time.dateTime}>{time.label}</time></> : "Свободного времени пока нет."}</small>
    <a className={time ? styles.primary : styles.secondary} href={schedule}
      aria-label={`${time ? "Выбрать время" : "Расписание"} · ${service}`}>
      {time ? "Выбрать время" : "Расписание"}
    </a>
  </div>;
}

function CatalogView({ members, accessOpen, stockEditable, items, quantities, add, categories, category, role, status, search, visibility, customerTitle, page, CartButton, bookingTimes, detailQuery }: Props) {
  const edit = role === "admin";
  const defaultTitle = edit ? "Товары и услуги" : role === "staff" ? "Каталог" : customerTitle;
  const filtered = Boolean(search || category || visibility !== "all");
  const base = { ...(search ? { q: search } : {}), ...(visibility !== "all" ? { visibility } : {}) };
  const Heading = page ? "h1" : "h2";
  const card = role === "customer" && page?.item_frontend;
  const detailLink = (item: CatalogItem) => sectionHref("catalog", { ...detailQuery, item: item.id });
  const buy = (item: CatalogItem, addLabel?: ReactNode) => (item.variant_count ?? 0) > 1 || (CartButton && !item.service && item.has_extras)
    ? <Link data-visual-primary="" className={styles.primary} href={detailLink(item)} prefetch={false}>
        {(item.variant_count ?? 0) > 1 ? "Выбрать вариант" : "С дополнениями"}
      </Link>
    : <Purchase item={item} addLabel={addLabel} quantity={quantities.get(item.id) ?? 0} bookingTimes={bookingTimes} CartButton={CartButton} />;
  return <section aria-labelledby="catalog-title" className={styles.section}>
    <Heading id="catalog-title">{page?.title ?? defaultTitle}</Heading>
    {page?.description && <p>{page.description}</p>}
    {role === "staff" && !stockEditable && items.some(item => !item.service) && <p>Здесь можно проверить остатки. Чтобы изменить количество или скрыть позицию, обратитесь к администратору.</p>}
    {role !== "customer" && status && Object.hasOwn(feedback, status) && <p role="status">{feedback[status]}</p>}
    {edit && <div className={styles.tools}>
      <Editor primary id="new-item" initial={add} label={customerTitle === "Меню" ? "Добавить в меню" : hasSchedule ? "Добавить позицию" : "Добавить товар"}>
        <EditCatalogItem />
      </Editor>
      <Editor label="Из таблицы" title="Добавить товары из таблицы"><ProductImport submit={importSheet} /></Editor>
      <StockAccess members={members} open={accessOpen} />
    </div>}
    {items.length > 0 && (edit || (stockEditable && items.some(item => !item.service))) &&
      <div className={styles.tools}>
        <Editor label={edit ? "Изменить несколько · стоп-лист" : "Стоп-лист"} title="Управление позициями">
          <BatchEditor admin={edit} submit={batch.bind(null,detailQuery)}
            items={items.map(({id,revision,name,service,visible,paused_until,in_stock,price_minor})=>
              ({id,revision,name,service,visible,paused_until,in_stock,price_minor}))}/>
        </Editor>
        {stockEditable && <small>Временно остановите продажи до конца смены. Количество останется прежним.</small>}
      </div>}
    {role !== "customer" && (filtered || items.length > 0) &&
      <nav className={styles.filters} aria-label="Видимость">
        {([["all","Все"],["visible","В каталоге"],["hidden","Скрытые"]] as const).map(([key,label]) =>
          <Link key={key} aria-current={visibility === key ? "page" : undefined}
            href={sectionHref("catalog", { ...base, category, visibility: key })}>{label}</Link>)}
      </nav>}
    {(filtered || items.length > (role === "customer" ? 5 : 0) || detailQuery.after) && <form className={`${styles.form} ${styles.filterForm} ${commerce.search}`} action="/" method="get" role="search" aria-label="Поиск по каталогу">
      <input type="hidden" name="section" value="catalog" />
      {category && <input type="hidden" name="category" value={category} />}
      <label>Найти в каталоге<input name="q" type="search" maxLength={100} defaultValue={search}
        placeholder="Название или описание" /></label>
      {visibility !== "all" && <input type="hidden" name="visibility" value={visibility} />}
      <button type="submit">Найти</button>
      {filtered && <Link className={styles.secondary} href={sectionHref("catalog")} prefetch={false}>Сбросить</Link>}
    </form>}
    {(categories.length > 0 || category) && <nav data-categories="" className={commerce.categories} aria-label="Категории">
      {["", ...categories].map(value => <Link key={value} prefetch={false} aria-current={value === category ? "page" : undefined}
        data-category="" data-selected={value === category ? "" : undefined}
        href={sectionHref("catalog", value ? { ...base, category: value } : base)}>{value || "Все"}</Link>)}
    </nav>}
    {edit && !filtered && !items.length && <p className={styles.empty}>Каталог пока пуст. Добавьте первую позицию, укажите цену и остаток. Гости увидят только открытые позиции.</p>}
    {items.length === 0 && !filtered && customerTitle === "Меню" && role === "customer"
      ? <p className={commerce.quiet}>Меню пока пусто. Здесь появятся блюда и цены.</p>
      : items.length === 0 && (!edit || filtered) && <div className={styles.empty}>
      <Package aria-hidden="true" />
      <strong>{filtered ? "Ничего не найдено" : "Каталог пока пуст"}</strong>
      {filtered && <p>Измените поиск или сбросьте фильтр.</p>}
    </div>}
    {card ? <FrontendList source={card} columns={page.direction?.columns} items={items} fields={item => ({
      name: <Link href={detailLink(item)} prefetch={false}>
        {item.family && !item.service ? item.family : item.name}
        {item.family && !item.service && <small>{(item.variant_count ?? 0) > 1 ? "Вариантов · " + item.variant_count : item.name}</small>}
      </Link>,
      photo: item.photo && <Link href={detailLink(item)} prefetch={false} aria-label={item.name}>
        <ProductPhoto src={item.photo} crop={item} />
      </Link>,
      description: (item.variant_count ?? 0) <= 1 && item.description,
      price: <strong>{(item.variant_count ?? 0) > 1 ? "от " : ""}{rubles.format(item.price_minor / 100)}</strong>,
      buy: label => buy(item, label),
    })} /> : <ul data-visual-list="" className={`${styles.list} ${styles.catalogList} ${role === "customer" ? commerce.menu : ""}`}>{items.map(item => <li className={`${styles.item} ${styles.catalogItem}`} key={item.id} data-service={item.service}>
      {edit ? <><div className={styles.itemHeader}>
        <span>{item.name}{item.family && !item.service && <small>Карточка · {item.family}</small>}<small>{rubles.format(item.price_minor / 100)} · {item.service ? "По записи" : `остаток ${item.in_stock}`}</small></span>
        <WorkStatus tone={item.visible && (item.service || !item.paused_until) ? "active" : "neutral"}>
          {!item.visible ? "Скрыт" : !item.service && item.paused_until ? <>Пауза до <PauseTime until={item.paused_until}/></> : "В каталоге"}
        </WorkStatus>
      </div><div className={styles.tools}>
        <Editor label="Изменить" title={item.name}><EditCatalogItem item={item} /></Editor>
        {!item.service && <Editor label="Создать вариант" title="Новый вариант"><EditCatalogItem item={item} copy /></Editor>}
        {!item.service && CartButton && <Link className={styles.secondary} prefetch={false}
          href={sectionHref("catalog",{...detailQuery,extras:item.id})}>Дополнения</Link>}
        <form className={styles.form} action={changeVisibility.bind(null,detailQuery)}>
          <input type="hidden" name="id" value={item.id} />
          <input type="hidden" name="revision" value={item.revision} />
          <input type="hidden" name="show" value={item.visible ? "no" : "yes"} />
          <button type="submit" className={styles.secondaryAction}>
            {item.visible ? "Скрыть" : "Показать клиентам"}
          </button>
        </form>
      </div></> : <>
        <div><h3>{role === "customer" ? <Link className={styles.productLink}
          href={detailLink(item)} prefetch={false}>
          <ProductPhoto src={item.photo} crop={item}/><span>{item.family && !item.service ? item.family : item.name}
            {item.family && !item.service && <small>{(item.variant_count ?? 0)>1 ? "Вариантов · "+item.variant_count : item.name}</small>}
            {item.description && (item.variant_count ?? 0)<=1 && <small>{item.description}</small>}</span><ChevronRight aria-hidden="true" size={16} />
        </Link> : item.name}</h3>{role !== "customer" && item.description && <p>{item.description}</p>}</div>
        <div className={styles.values}>
          <strong data-visual-price="">{role==="customer" && (item.variant_count ?? 0)>1 ? "от " : ""}{rubles.format(item.price_minor / 100)}</strong>
          {role === "staff" && <WorkStatus tone={item.visible && !item.paused_until && item.in_stock > 0 ? "done" : "neutral"}>
            {!item.visible ? "Скрыт" : item.service ? "По записи" : <>{item.in_stock} шт.{item.paused_until && <> · пауза до <PauseTime until={item.paused_until}/></>}</>}
          </WorkStatus>}
          {role === "customer" && buy(item)}
        </div>
        {stockEditable && !item.service && <StockEditor item={item} filters={detailQuery} />}
      </>}
    </li>)}</ul>}
  </section>;
}

function Purchase({item,quantity,CartButton,bookingTimes,detail,addLabel}:{
  addLabel?: ReactNode;
  item:CatalogItem; quantity:number; CartButton?:CartControl; bookingTimes?:BookingTimes; detail?:boolean;
}) {
  if (item.service) return <CustomerAvailability service={item.name} time={bookingTimes?.get(item.id) ?? null}/>;
  if (item.paused_until) return <small>Продажа приостановлена до <PauseTime until={item.paused_until}/></small>;
  if (!item.in_stock) return <small>Нет в наличии</small>;
  return CartButton ? <CartButton item={item} quantity={quantity} detail={detail} addLabel={addLabel}/> : <small data-visual-status="">В наличии</small>;
}

function ProductDetail({ item, filters, CartButton, bookingTimes, quantities, variants, extras }: {
  item: CatalogItem | null; filters: Record<string,string>; quantities: Map<string,number>; CartButton?: CartControl;
  bookingTimes?: BookingTimes; variants: CatalogItem[]; extras: CatalogItem[];
}) {
  return <section data-visual-card="" className={styles.productDetail} aria-labelledby="product-title">
    <Link className={styles.secondary} href={sectionHref("catalog",filters)} prefetch={false}><ArrowLeft aria-hidden="true" size={16}/>К списку</Link>
    <h1 id="product-title">{item ? (!item.service && item.family) || item.name : "Позиция недоступна"}</h1>
    {item && <ProductPhoto src={item.photo} crop={item} detail/>}
    {variants.length>0 && <nav aria-label="Варианты товара" className={commerce.variants}>
      <strong>{item ? "Выберите вариант" : "Другие варианты"}</strong>
      {variants.map(choice => <Link key={choice.id} href={sectionHref("catalog",{...filters,item:choice.id})}
        aria-current={choice.id===item?.id ? "page" : undefined} prefetch={false} scroll={false}>
        <span>{choice.name}
          {choice.paused_until ? <small>Пауза до <PauseTime until={choice.paused_until}/></small> :
            !choice.in_stock ? <small>Нет в наличии</small> : choice.id===item?.id && <small>Выбрано</small>}
        </span>
        <strong data-visual-price="">{rubles.format(choice.price_minor/100)}</strong>
      </Link>)}
    </nav>}
    {item && <>
      {item.description && <p>{item.description}</p>}
      <div className={styles.summaryLine}>
        {!variants.length && <strong data-visual-price="">{rubles.format(item.price_minor/100)}</strong>}
        {!item.service && !item.paused_until && item.in_stock>0 && CartButton && <WorkStatus tone="done">В наличии</WorkStatus>}
      </div>
      <Purchase item={item} detail quantity={quantities.get(item.id) ?? 0} bookingTimes={bookingTimes} CartButton={CartButton}/>
      {CartButton && extras.length>0 && <section className={commerce.variants}>
        <h2>Добавить к заказу</h2>
        <small>Дополнения попадут в корзину отдельными позициями.</small>
        {extras.map(extra=><div key={extra.id} className={commerce.extra}>
          <span>{extra.name}<small>{rubles.format(extra.price_minor/100)}</small></span>
          <CartButton item={extra} quantity={quantities.get(extra.id) ?? 0}/>
        </div>)}
      </section>}
    </>}
  </section>;
}

export async function CatalogSection({ actor, query, customerTitle = "Каталог", page, CartButton, SourceControl, loadBookingTimes, loadCart }: ModuleViewProps & {
  customerTitle?: string;
  page?: ScreenDesign;
  CartButton?: CartControl; SourceControl?: ComponentType<{ actor: string }>;
  loadCart?: (actor: ModuleViewProps["actor"]) => Promise<CartSummary>;
  loadBookingTimes?: (itemIds: string[]) => Promise<BookingTimes>;
}) {
  const after = typeof query.after === "string" ? query.after : "";
  const search = typeof query.q === "string" ? query.q.trim().slice(0, 100) : "";
  const visibility = actor.role !== "customer" && (query.visibility === "visible" || query.visibility === "hidden") ? query.visibility : "all";
  const status = typeof query.catalog === "string" ? query.catalog : undefined;
  const category = typeof query.category === "string" ? query.category.slice(0, 48) : "";
  const filters = { ...(category ? { category } : {}), ...(search ? { q: search } : {}), ...(visibility !== "all" ? { visibility } : {}) };
  const detailQuery = { ...filters, ...(after ? { after } : {}) };
  if (actor.role==="admin" && CartButton && typeof query.extras==="string") {
    const data=await extraChoices(actor,query.extras);
    return <section className={styles.section}>
      <Link className={styles.secondary} href={sectionHref("catalog",detailQuery)} prefetch={false}>К каталогу</Link>
      <h2>Дополнения к товару</h2>
      {data ? <ExtrasEditor data={data} submit={changeExtras.bind(null,detailQuery)}/> : <p>Позиция недоступна.</p>}
    </section>;
  }
  const cart = actor.role === "customer" && loadCart ? await loadCart(actor) : undefined;
  const quantities = new Map(cart?.lines.map(line => [line.id, line.quantity]));
  const bar = cart && cart.lines.length > 0 && <div className={commerce.bar} data-cart-bar="">
    <Link data-visual-primary="" href={sectionHref("cart")} className={styles.primary} prefetch={false}>
      <span>Корзина · {cart.lines.reduce((sum, line) => sum + line.quantity, 0)} шт.</span>
      <strong data-visual-price="">{rubles.format(cart.amount / 100)} →</strong>
    </Link>
  </div>;
  if (actor.role === "customer" && typeof query.item === "string") {
    const item = await getVisibleCatalogItem(query.item);
    const bookingTimes = item && loadBookingTimes ? await loadBookingTimes([item.id]) : undefined;
    const variants = item?.service ? [] : await visibleVariants(query.item);
    const extras = item && !item.service && CartButton ? await visibleExtras(item.id) : [];
    return <><ProductDetail item={item} filters={detailQuery} quantities={quantities} variants={variants} extras={extras}
      CartButton={CartButton} bookingTimes={bookingTimes} />{bar}</>;
  }
  const includeHidden = actor.role !== "customer";
  const [items, categories, members, stockEditable] = await Promise.all([
    listCatalog(includeHidden, after, search, visibility, category), listCategories(includeHidden),
    stockMembers(actor), canEditStock(actor),
  ]);
  const visible = items.slice(0, catalogPageSize);
  const next = items.length > catalogPageSize ? visible.at(-1)?.cursor_id : undefined;
  const bookingTimes = actor.role === "customer" && loadBookingTimes
    ? await loadBookingTimes(visible.map(item => item.id)) : undefined;
  return <>
    {actor.role === "admin" && SourceControl && <SourceControl actor={actor.id} />}
    <CatalogView members={members} accessOpen={query.access === "1"} stockEditable={stockEditable}
      categories={categories} category={category} quantities={quantities} add={query.add === "1"} role={actor.role} items={visible} status={status} customerTitle={customerTitle} page={page} search={search} visibility={visibility}
      CartButton={CartButton} bookingTimes={bookingTimes} detailQuery={detailQuery} />
    {(after || next) && <nav className={styles.pagination} aria-label="Страницы каталога">
      {after && <Link href={sectionHref("catalog", filters)} prefetch={false}>Начало списка</Link>}
      {next && <Link href={sectionHref("catalog", { ...filters, after: next })} prefetch={false}>Дальше</Link>}
    </nav>}
    {bar}
  </>;
}

export async function CatalogReadiness({ actor }: ModuleViewProps) {
  if (actor.role !== "admin") return null;
  const { visible, hidden, available } = await catalogCounts();
  const empty = visible + hidden === 0;
  return <section className={`${styles.section} ${commerce.readiness}`} aria-label="Готовность меню">
    <h2>{empty ? "Наполните меню" : "Меню"}</h2>
    <p>{empty ? "Добавьте первое блюдо, укажите цену и доступное количество."
      : `В меню · ${visible}　В наличии · ${available}　Скрыто · ${hidden}`}</p>
    <Link href={empty ? sectionHref("catalog", { add: "1" }, "new-item") : sectionHref("catalog")}
      prefetch={false} className={empty ? styles.primary : styles.scheduleLink}>
      {empty ? "Добавить первую позицию" : "Управлять меню"}
    </Link>
  </section>;
}
