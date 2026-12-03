"use client";

import { useRef, useState, type CSSProperties, type ReactNode } from "react";
import {
  ArrowLeft, ArrowRight, BarChart3, BatteryFull, CalendarDays, Check, ChevronRight, ClipboardList, CreditCard,
  Ellipsis, House, MessageCircle, Minus, Package, Plus, ShoppingBag, Signal, Sparkles, Wifi,
} from "lucide-react";
import type { ModuleInterfaceDesign, ModuleTheme } from "@/lib/api/max-module-projects";
import { composerRoles, type ComposerRole, type ModuleId, type PresetId, type compileComposition } from "@/lib/max-composer";
import {
  demoCart, demoOrderStatus, demoPresets, demoTimes, formatDemoPrice, previewQuantityLimit,
  type DemoBooking, type DemoItem, type DemoOrder,
} from "@/lib/max-composer-demo";
import styles from "./max-module-composer.module.css";

const roleLabel = { customer: "Клиент", staff: "Сотрудник", admin: "Администратор" } satisfies Record<ComposerRole, string>;
const roleTitle = { customer: "Главная", staff: "Моя смена", admin: "Сегодня" };
const roleModuleLabel = { customer: "Разделы клиента", staff: "Разделы сотрудника", admin: "Разделы администратора" };
const sectionIcons = {
  catalog: Package, cart: ShoppingBag, orders: ClipboardList, booking: CalendarDays,
  payments: CreditCard, analytics: BarChart3, assistant: MessageCircle,
} satisfies Record<ModuleId, typeof Package>;
const dockLabels = {
  cart: "Корзина", orders: "Заказы", booking: "Записи", payments: "Оплата", analytics: "Статистика", assistant: "Чат",
} satisfies Partial<Record<ModuleId, string>>;
type PreviewPage = ModuleId | "home" | "more";
const previewScenes = { app: "Приложение", loading: "Загрузка", empty: "Пустой экран", error: "Ошибка" } as const;
type PreviewScene = keyof typeof previewScenes;
const roleDescription = {
  customer: "Покупки и запись",
  staff: "Заказы и расписание",
  admin: "Показатели и управление",
};

export type PreviewCatalog = {
  items: DemoItem[];
  pending: boolean;
  failed: boolean;
  retry: () => void;
  more?: () => void;
  loadingMore?: boolean;
};

type Props = {
  preset: PresetId;
  composition: ReturnType<typeof compileComposition>;
  projectName?: string;
  design?: ModuleInterfaceDesign;
  theme?: ModuleTheme;
  layout?: "draft" | "project";
  logo?: string;
  intro?: { title?: string; description?: string };
  action?: ReactNode;
  catalog?: PreviewCatalog;
};

function previewTheme(theme?: ModuleTheme): CSSProperties | undefined {
  if (!theme) return undefined;
  const luminance = [0.2126, 0.7152, 0.0722].reduce((sum, weight, index) => {
    const channel = parseInt(theme.accent.slice(1 + index * 2, 3 + index * 2), 16) / 255;
    return sum + weight * (channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4);
  }, 0);
  return {
    "--preview-accent": theme.accent,
    "--preview-on-accent": luminance > 0.179 ? "#000" : "#fff",
    "--preview-surface": theme.surface,
    "--preview-radius": `${theme.radius}px`,
    "--preview-heading-font": { system: "system-ui, sans-serif", sans: "Arial, sans-serif", serif: "Georgia, serif" }[theme.font],
  } as CSSProperties;
}

function useDemoBusiness() {
  const [quantities, setQuantities] = useState<Record<string, number>>({});
  const [orders, setOrders] = useState<DemoOrder[]>([]);
  const [bookings, setBookings] = useState<DemoBooking[]>([]);
  const [unavailable, setUnavailable] = useState<string[]>([]);
  const [dayClosed, setDayClosed] = useState(false);
  const [assistantRole, setAssistantRole] = useState("Помощник по заказам и услугам");
  return { quantities, setQuantities, orders, setOrders, bookings, setBookings,
    unavailable, setUnavailable, dayClosed, setDayClosed, assistantRole, setAssistantRole };
}

export function MaxModulePreview(props: Props) {
  const business = useDemoBusiness();
  const [scene, setScene] = useState<PreviewScene>("app");
  const draft = props.layout === "draft";
  const project = props.layout === "project";
  const roles = draft ? (["customer"] as const) : composerRoles;
  return <section className={styles.preview} aria-labelledby="module-preview-title" data-preset={props.preset}
    data-project-preview={project} data-preview-layout={props.layout} style={previewTheme(props.theme)}>
    <header className={styles.previewHeader}>
      <div>
        <h2 id="module-preview-title">{draft ? "Живой предпросмотр" : "Предпросмотр"}</h2>
        <p>{project ? (props.catalog ? "Каталог проекта. Действия в предпросмотре тестовые." : "Действия в предпросмотре тестовые.")
          : draft ? "Тестовые данные" : "Прокручивайте каждый экран отдельно. Данные тестовые."}</p>
      </div>
      {project && <div className={styles.sceneOptions} role="group" aria-label="Состояние макета">
        {(Object.keys(previewScenes) as PreviewScene[]).map(id => <button type="button" key={id}
          aria-pressed={scene === id} onClick={() => setScene(id)}>{previewScenes[id]}</button>)}
      </div>}
      {props.action}
    </header>
    <div className={styles.canvas}>
      {roles.map(role => <section key={role} className={styles.rolePreview} aria-labelledby={`preview-role-${role}`}>
        {!draft && <div className={styles.roleHeading}>
          <h3 id={`preview-role-${role}`}>{roleLabel[role]}</h3>
          {project && <p>{roleDescription[role]}</p>}
        </div>}
        {draft && <h3 id="preview-role-customer" className="sr-only">Клиент</h3>}
        <DemoScreen {...props} role={role} business={business} scene={project ? scene : "app"} restoreScene={() => setScene("app")} />
      </section>)}
    </div>
  </section>;
}

function PreviewPhone({ children }: { children: ReactNode }) {
  return <div className={styles.previewPhone}>
    <div className={styles.phoneDisplay}>
      <div className={styles.phoneStatus} aria-hidden="true">
        <span>09:41</span>
        <span className={styles.phoneCamera} />
        <span className={styles.phoneMeters}><Signal /><Wifi /><BatteryFull /></span>
      </div>
      {children}
      <div className={styles.phoneGesture} aria-hidden="true"><span /></div>
    </div>
  </div>;
}

function DemoScreen({ preset, composition, projectName, design, logo, intro, layout, catalog, role, business, scene, restoreScene }: Props & {
  role: ComposerRole;
  business: ReturnType<typeof useDemoBusiness>;
  scene: PreviewScene;
  restoreScene: () => void;
}) {
  const [selected, setSelected] = useState<PreviewPage>("home");
  const [detailId, setDetailId] = useState<string | null>(null);
  const scrollport = useRef<HTMLDivElement>(null);
  const [time, setTime] = useState<string | null>(null);
  const [answer, setAnswer] = useState(false);
  const [notice, setNotice] = useState("");
  const { quantities, setQuantities, orders, setOrders, bookings, setBookings,
    unavailable, setUnavailable, dayClosed, setDayClosed, assistantRole, setAssistantRole } = business;

  const demo = demoPresets[preset];
  const project = layout === "project";
  const roleDesign = design?.roles[role];
  const isCustomer = role === "customer";
  const isAdmin = role === "admin";
  const items = project ? catalog?.items ?? [] : demo.items;
  const isHidden = (item: DemoItem) => unavailable.includes(item.id);
  const canAdd = (item: DemoItem) => !isHidden(item) && previewQuantityLimit(item) > 0;
  const menu = project && isCustomer ? items.filter(item => !isHidden(item)) : items;
  const emptyCatalog = preset === "cafe" ? "Меню пока пусто." : "Каталог пока пуст.";
  const showEmptyCatalog = menu.length === 0 && !catalog?.pending && !catalog?.failed && !catalog?.more;
  const has = (id: ModuleId) => composition.selectedModules.some(module => module.id === id);
  const visible = composition.selectedModules.filter(module => isCustomer || module.id !== "cart" || !has("orders"));
  const active = visible.find(module => module.id === selected);
  const detail = isCustomer && active?.id === "catalog" ? menu.find(item => item.id === detailId) : undefined;
  const moreOpen = selected === "more";
  const screen = active && roleDesign?.screens?.[active.id];
  function viewLabel(module: typeof visible[number]) {
    if (module.id === "catalog") {
      if (preset === "cafe" && role !== "staff") return "Меню";
      if (preset === "beauty" && isCustomer) return "Услуги";
    }
    if (module.id === "booking" && role === "staff") return preset === "cafe" ? "Брони столиков" : "Записи";
    return module.views[role];
  }
  const preferred: ModuleId[] = isCustomer ? ["catalog", "booking", "assistant"] : isAdmin
    ? ["analytics", "orders", "booking"] : ["orders", "cart", "booking"];
  const configuredNav = roleDesign?.navigation?.flatMap(id => visible.filter(module => module.id === id));
  const primary = [roleDesign?.primary, ...preferred].map(id => visible.find(module => module.id === id)).find(Boolean)
    ?? configuredNav?.[0] ?? visible[0];
  const catalogAction = preset === "cafe" ? "Открыть меню"
    : preset === "beauty" ? "Посмотреть услуги" : "Открыть каталог";
  const defaultAction = isCustomer && primary?.id === "catalog" ? catalogAction
    : isCustomer && primary?.id === "booking" ? "Выбрать время" : primary && viewLabel(primary);
  const primaryLabel = roleDesign?.primary_label ?? defaultAction;
  const nav = [...new Set([...(configuredNav?.length ? configuredNav : [primary]), ...visible])]
    .filter(module => module !== undefined);
  const extraNav = nav.slice(2);
  const showMore = moreOpen && extraNav.length > 0;
  const homeActive = !active && !showMore;
  const cafeHome = homeActive && isCustomer && preset === "cafe" && (has("catalog") || has("booking"));
  const homeDescription = roleDesign?.home_description ?? (isCustomer ? intro?.description || demo.description : undefined);
  const productSamples = isCustomer && has("catalog") ? menu.filter(canAdd).slice(0, 2) : [];

  const cart = demoCart(items.filter(canAdd), quantities);
  const count = cart.reduce((sum, item) => sum + item.quantity, 0);
  const subtotal = cart.reduce((sum, item) => sum + item.price * item.quantity, 0);
  const receipts = [
    ...(has("cart") ? orders.map(order => ({ ...order, kind: "order" as const })) : []),
    ...(has("booking") ? bookings.map(booking => ({ ...booking, kind: "booking" as const })) : []),
  ];
  const revenue = receipts.filter(entry => entry.paid).reduce((sum, entry) => sum + entry.total, 0);
  const openOrders = orders.filter(order => order.status !== "completed");

  function resetViewport() {
    const body = scrollport.current;
    if (!body) return;
    if (body.contains(document.activeElement)) body.focus({ preventScroll: true });
    body.scrollTop = 0;
  }

  function showItem(id: string | null) {
    setDetailId(id);
    setNotice("");
    resetViewport();
  }

  function navigate(module: PreviewPage) {
    setSelected(module);
    setDetailId(null);
    setNotice("");
    if (scene !== "app") restoreScene();
    if (module !== selected || detail) resetViewport();
  }

  function changeQuantity(item: DemoItem, delta: number) {
    const id = item.id;
    setQuantities(current => ({
      ...current, [id]: Math.max(0, Math.min(previewQuantityLimit(item), (current[id] ?? 0) + delta)),
    }));
  }

  function placeOrder() {
    if (!count) return;
    setOrders(current => [...current, { id: current.length + 1, name: cart.map(item => item.name).join(", "), total: subtotal, status: "accepted", paid: false }]);
    setQuantities({});
    if (has("payments")) navigate("payments");
    else if (has("orders")) navigate("orders");
    setNotice("Тестовый заказ принят.");
  }

  function advanceOrder(order: DemoOrder) {
    setOrders(current => current.map(entry => entry.id === order.id ? { ...entry,
      status: entry.status === "accepted" ? "ready" : "completed" } : entry));
  }

  function reserve() {
    if (!time || dayClosed || bookings.some(booking => booking.time === time)) return;
    setBookings(current => [...current, { id: current.length + 1, time, name: demo.bookingName,
      total: preset === "beauty" && !project ? demo.items[0].price : 0, paid: false, done: false }]);
    setTime(null);
    setNotice("Тестовая запись подтверждена.");
  }

  function markPaid(kind: "order" | "booking", id: number) {
    if (kind === "order") setOrders(current => current.map(order => order.id === id ? { ...order, paid: true } : order));
    else setBookings(current => current.map(booking => booking.id === id ? { ...booking, paid: true } : booking));
    setNotice("Демо-платёж отмечен оплаченным.");
  }

  return <PreviewPhone><div className={styles.miniApp} data-role={role}>
    <header className={styles.appBar}><button type="button" onClick={() => navigate("home")}>
      {logo ? <span className={styles.previewLogo} aria-hidden="true" style={{ backgroundImage: `url("${logo}")` }} />
        : <Sparkles aria-hidden="true" />}
      <span className={styles.appName}>{projectName || demo.title}</span></button>
      {layout !== "draft" && <span className={styles.appRole}>{isCustomer ? "MAX" : isAdmin ? "Админ" : "Сотрудник"}</span>}
      {isCustomer && has("cart") && (
      <button type="button" aria-label={`Корзина, товаров ${count}`} onClick={() => navigate("cart")}>
        <ShoppingBag aria-hidden="true" />{count > 0 && <span>{count}</span>}
      </button>
    )}</header>
    {scene !== "app" ? <div className={styles.phoneScene} role="region" aria-label={`Экран · ${roleLabel[role]}`}>
      <h4>{scene === "loading" ? "Загружаем приложение" : scene === "empty" ? "Здесь пока пусто" : "Не удалось загрузить"}</h4>
      <p>{scene === "loading" ? "Готовим экран." : scene === "empty" ? "Данные появятся после первого действия."
        : "Попробуйте открыть приложение ещё раз."}</p>
      {scene === "error" && <button className={styles.previewPrimary} type="button" onClick={restoreScene}>Попробовать ещё раз</button>}
    </div> : <div ref={scrollport} className={styles.appBody} role="region" aria-label={`Экран · ${roleLabel[role]}`} tabIndex={0}
      data-home-layout={homeActive ? roleDesign?.home_layout : undefined}>
      {showMore ? <>
        <header className={styles.screenHeadline}><h4>Все разделы</h4></header>
        <ul className={styles.moreSections}>{extraNav.map(module => {
          const Icon = sectionIcons[module.id];
          return <li key={module.id}><button type="button" onClick={() => navigate(module.id)}>
            <Icon aria-hidden="true" /><span>{viewLabel(module)}</span><ChevronRight aria-hidden="true" />
          </button></li>;
        })}</ul>
      </> : active ? <header className={styles.screenHeadline}>
        {detail && <button className={styles.detailBack} type="button" onClick={() => showItem(null)}>
          <ArrowLeft aria-hidden="true" />{preset === "cafe" ? "Назад в меню" : "Назад в каталог"}
        </button>}
        <h4>{detail?.name ?? screen?.title ?? viewLabel(active)}</h4>
        {!detail && screen?.description && <p>{screen.description}</p>}
      </header> : <>
        {roleDesign?.home_layout === "sections-first" && nav.length > 0 && <div className={styles.previewShortcuts}
          role="group" aria-label="Разделы на главной">
          {nav.map(module => <ModuleButton key={module.id} label={viewLabel(module)} active={false} open={() => navigate(module.id)} />)}
        </div>}
        <header className={`${styles.screenHeadline} ${cafeHome ? styles.cafeHeadline : layout === "draft" && isCustomer ? styles.previewIntro : ""}`}>
          <h4>{roleDesign?.home_title ?? (isCustomer && intro?.title ? intro.title : isCustomer
            ? (cafeHome && has("catalog") ? "Загляните в меню"
              : primary?.id === "catalog" ? viewLabel(primary) : primary?.id === "booking" ? "Запись онлайн" : roleTitle[role])
            : isAdmin ? "Сводка" : "Моя смена")}</h4>
          {homeDescription && <p>{homeDescription}</p>}
        </header>
        {!cafeHome && primary?.id === "catalog" && productSamples.length > 0 && <MenuSample items={productSamples} />}
        {isCustomer && primary?.id === "catalog" && project && showEmptyCatalog && <p>{emptyCatalog}</p>}
        {!isCustomer && <dl className={styles.homeFacts}>
          {has("cart") && <div><dt>{isAdmin ? "Заказы" : "Ждут выдачи"}</dt><dd>
            {isAdmin ? orders.length : openOrders.length}
          </dd></div>}
          {has("booking") && <div><dt>{preset === "cafe" ? "Брони столиков" : "Записи"}</dt>
            <dd>{isAdmin ? bookings.length : bookings.filter(booking => !booking.done).length}</dd></div>}
          {isAdmin && has("payments") && <div><dt>Оплачено</dt><dd>{formatDemoPrice(revenue)}</dd></div>}
        </dl>}
        {role === "staff" && has("cart") && (openOrders.length > 0
          ? <OrderList orders={openOrders.slice(0, 1)} advance={advanceOrder} />
          : <p>Новые заказы появятся здесь.</p>)}
        {primary ? <button className={styles.previewPrimary} type="button" onClick={() => navigate(primary.id)}>
          {primaryLabel}
          <ArrowRight aria-hidden="true" />
        </button> : <p>Выберите модули для этого приложения.</p>}
        {isCustomer && primary?.id !== "booking" && has("booking") &&
          <button className={styles.previewSecondary} type="button" onClick={() => navigate("booking")}>
            {preset === "cafe" ? "Забронировать столик" : "Записаться"}<ChevronRight aria-hidden="true" />
          </button>}
        {cafeHome && productSamples.length > 0 && <div className={styles.cafeFeature}>
          <span className={styles.coffeeArt} aria-hidden="true" />
          <MenuSample items={productSamples} />
        </div>}
        {roleDesign?.home_layout !== "sections-first" && nav.length > 0 && <div className={styles.homeSections}>
          <h5>{isCustomer ? "Разделы приложения" : "Рабочие разделы"}</h5>
          <ul className={styles.moreSections}>{nav.map(module => {
            const Icon = sectionIcons[module.id];
            return <li key={module.id}><button type="button" onClick={() => navigate(module.id)}>
              <Icon aria-hidden="true" /><span>{viewLabel(module)}</span><ChevronRight aria-hidden="true" />
            </button></li>;
          })}</ul>
        </div>}
      </>}
      {detail ? <div className={styles.productDetail}>
        <div className={styles.detailArt} aria-hidden="true"><Package /></div>
        {detail.detail && <p>{detail.detail}</p>}
        <div className={styles.detailFacts}><strong>{formatDemoPrice(detail.price)}</strong>
          {has("cart") && <span data-available={canAdd(detail)}>{canAdd(detail) ? "В наличии" : "Нет в наличии"}</span>}
        </div>
        {has("cart") && <button type="button" className={styles.previewPrimary}
          disabled={!canAdd(detail) || (quantities[detail.id] ?? 0) >= previewQuantityLimit(detail)}
          onClick={() => { changeQuantity(detail, 1); setNotice("Добавлено в корзину."); }}>
          Добавить в корзину<Plus aria-hidden="true" />
        </button>}
        {has("booking") && !has("cart") && <button type="button" className={styles.previewPrimary} onClick={() => navigate("booking")}>
          Выбрать время<ArrowRight aria-hidden="true" />
        </button>}
      </div> : active?.id === "catalog" && <>
        {menu.length > 0 ? <ul className={`${styles.demoList} ${styles.catalogDemoList}`} data-layout={screen?.layout}>
          {menu.map(item => <li key={item.id}>
          <span>{isCustomer ? <button type="button" className={styles.productLink} onClick={() => showItem(item.id)}>{item.name}</button>
            : <strong>{item.name}</strong>}{(isHidden(item) || item.stock === 0 || item.detail) &&
            <small>{isHidden(item) ? "Скрыто в предпросмотре" : item.stock === 0 ? "Нет в наличии" : item.detail}</small>}</span>
          <span className={styles.demoActions}><strong>{formatDemoPrice(item.price)}</strong>
            {isAdmin && <button type="button" onClick={() => setUnavailable(current => current.includes(item.id)
              ? current.filter(id => id !== item.id) : [...current, item.id])}>{isHidden(item) ? "Показать" : "Скрыть"}</button>}
            {isCustomer && has("cart") && canAdd(item) && <button type="button" className={styles.demoIcon}
              disabled={(quantities[item.id] ?? 0) >= previewQuantityLimit(item)}
              aria-label={`Добавить «${item.name}»`} onClick={() => changeQuantity(item, 1)}><Plus aria-hidden="true" /></button>}
          </span>
        </li>)}</ul> : showEmptyCatalog && <p>{emptyCatalog}</p>}
        {catalog?.pending && <p role="status">Загружаем каталог…</p>}
        {catalog?.failed && <>
          <p role="status">Не удалось загрузить каталог. Если приложение спит, откройте «Управление».</p>
          <button type="button" className={styles.previewSecondary} onClick={catalog.retry}>Обновить каталог</button>
        </>}
        {catalog?.more && !catalog.failed && <button type="button" className={styles.previewSecondary}
          disabled={catalog.loadingMore} onClick={catalog.more}>
          {catalog.loadingMore ? "Загружаем…" : "Показать ещё"}
        </button>}
      </>}
      {active?.id === "cart" && (isCustomer ? <>
        {cart.length ? <><ul className={styles.demoList}>{cart.map(item => <li key={item.id}>
          <span><strong>{item.name}</strong><small>{formatDemoPrice(item.price)}</small></span>
          <span className={styles.demoActions}><button type="button" className={styles.demoIcon} aria-label={`Убрать «${item.name}»`}
            onClick={() => changeQuantity(item, -1)}><Minus aria-hidden="true" /></button><strong>{item.quantity}</strong>
            <button type="button" className={styles.demoIcon} aria-label={`Добавить «${item.name}»`}
              disabled={item.quantity >= previewQuantityLimit(item)}
              onClick={() => changeQuantity(item, 1)}><Plus aria-hidden="true" /></button></span>
        </li>)}</ul><button className={styles.previewPrimary} type="button" onClick={placeOrder}>
          Оформить заказ <strong>{formatDemoPrice(subtotal)}</strong></button></>
          : <p>Корзина пока пуста. Добавьте товар в каталоге.</p>}
      </> : <OrderList orders={isAdmin ? orders : openOrders} advance={advanceOrder} />)}
      {active?.id === "orders" && <OrderList orders={orders} advance={isCustomer ? undefined : advanceOrder} />}
      {active?.id === "booking" && <>
        {isAdmin && <label className={styles.demoSetting}><input type="checkbox" checked={!dayClosed}
          onChange={event => setDayClosed(!event.target.checked)} /> Принимать записи на сегодня</label>}
        {isCustomer && <><p className={styles.bookingLine}><CalendarDays aria-hidden="true" />{demo.bookingName}</p>
          <div className={styles.timeOptions}>{demoTimes.map(slot => <button type="button" key={slot} aria-pressed={time === slot}
            disabled={dayClosed || bookings.some(booking => booking.time === slot)} onClick={() => setTime(slot)}>{slot}</button>)}</div>
          <button type="button" className={styles.previewPrimary} disabled={!time || dayClosed} onClick={reserve}>Подтвердить запись <ArrowRight aria-hidden="true" /></button></>}
        {bookings.length > 0 && <ul className={styles.demoList}>{bookings.map(booking => <li key={booking.id}>
          <span><strong>{booking.name}</strong><small>{booking.time} · {booking.done ? "Завершена" : "Подтверждена"}</small></span>
          {!isCustomer && !booking.done && <button type="button" onClick={() => setBookings(current => current.map(entry =>
            entry.id === booking.id ? { ...entry, done: true } : entry))}>Завершить</button>}</li>)}</ul>}
        {!isCustomer && !bookings.length && <p>Записи появятся здесь после подтверждения клиентом.</p>}
      </>}
      {active?.id === "payments" && <>
        {isAdmin && <p>{composition.selectedIntegrations.some(integration => integration.id === "yookassa")
          ? "Выбрана ЮKassa. Для реальных платежей нужны настройки магазина." : "Подключение онлайн-оплаты можно выбрать в интеграциях."}</p>}
        {receipts.length ? <ul className={styles.demoList}>{receipts.map(entry => <li key={`${entry.kind}:${entry.id}`}>
          <span><strong>{entry.kind === "order" ? `Заказ №${entry.id}` : entry.name}</strong><small>{entry.paid ? "Оплачен" : "Ожидает оплаты"}</small></span>
          <span className={styles.demoActions}><strong>{formatDemoPrice(entry.total)}</strong>{isCustomer && !entry.paid && entry.total > 0
            && <button type="button" onClick={() => markPaid(entry.kind, entry.id)}>Демо-оплата</button>}</span></li>)}</ul>
          : <p>Платёж появится после тестового заказа или записи.</p>}
      </>}
      {active?.id === "analytics" && (has("cart") || has("booking") || has("payments") ? <dl className={styles.previewStats}>
        {has("cart") && <div><dt>{isCustomer ? "Мои заказы" : "Заказы за смену"}</dt><dd>{orders.length}</dd></div>}
        {has("booking") && <div><dt>{isCustomer ? "Мои записи" : "Записи за смену"}</dt><dd>{bookings.length}</dd></div>}
        {has("payments") && <div><dt>{isCustomer ? "Мои оплаты" : "Оплачено за смену"}</dt><dd>{formatDemoPrice(revenue)}</dd></div>}
      </dl> : <p>Показатели появятся после подключения модулей с заказами, записями или оплатой.</p>)}
      {active?.id === "assistant" && (isAdmin ? <>
        <label className={styles.demoSetting}>Роль помощника<input value={assistantRole}
          onChange={event => setAssistantRole(event.target.value)} maxLength={180} /></label>
        <p>После установки владелец выбирает провайдера, добавляет ключ и задаёт инструкцию для ответов.</p>
      </> : <>
        <p>{isCustomer ? assistantRole : "Откройте пример диалога, чтобы проверить формулировку."}</p>
        <button type="button" className={styles.previewPrimary} onClick={() => setAnswer(true)}>Показать пример диалога <ChevronRight aria-hidden="true" /></button>
        {answer && <p className={styles.demoMessage}>Выберите раздел в меню. Если вы ещё не оформили заказ или запись, начать можно с каталога.</p>}
      </>)}
      {notice && <p className={styles.demoNotice} role="status"><Check aria-hidden="true" />{notice}</p>}
    </div>}
    {visible.length > 0 && <nav aria-label={roleModuleLabel[role]} className={styles.previewModules}>
      <DockButton icon={House} label={role === "staff" ? "Смена" : roleTitle[role]}
        active={homeActive} open={() => navigate("home")} />
      {nav.slice(0, 2).map(module => {
        const label = module.id === "catalog" ? viewLabel(module)
          : module.id === "orders" && role === "staff" ? "Выдача" : dockLabels[module.id];
        return <DockButton key={module.id} icon={sectionIcons[module.id]} label={label}
          active={active?.id === module.id} open={() => navigate(module.id)} />;
      })}
      {extraNav.length > 0 && <DockButton icon={Ellipsis} label="Ещё"
        active={showMore || extraNav.some(module => module.id === active?.id)} open={() => navigate("more")} />}
    </nav>}
  </div></PreviewPhone>;
}

function DockButton({ icon: Icon, label, active, open }: {
  icon: typeof Package; label: string; active: boolean; open: () => void;
}) {
  return <button type="button" aria-pressed={active} onClick={open}>
    <Icon aria-hidden="true" /><span>{label}</span>
  </button>;
}

function ModuleButton({ label, active, open }: { label: string; active: boolean; open: () => void }) {
  return <button type="button" aria-pressed={active} onClick={open}>{label}</button>;
}

function MenuSample({ items }: { items: DemoItem[] }) {
  return <ul className={styles.menuSample}>{items.map(item =>
    <li key={item.id}><strong>{item.name}</strong><span>{formatDemoPrice(item.price)}</span></li>
  )}</ul>;
}

function OrderList({ orders, advance }: { orders: DemoOrder[]; advance?: (order: DemoOrder) => void }) {
  return orders.length ? <ul className={styles.demoList}>{orders.map(order => <li key={order.id}>
    <span><strong>Заказ №{order.id} · {demoOrderStatus[order.status]}</strong><small>{order.name} · {formatDemoPrice(order.total)}</small></span>
    {advance && order.status !== "completed" && <button type="button" onClick={() => advance(order)}>
      {order.status === "accepted" ? "Готов к выдаче" : "Выдать"}</button>}
  </li>)}</ul> : <p>Тестовых заказов пока нет.</p>;
}
