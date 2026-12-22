"use client";

import { FrontendList, ReactFrontend, type Frontend } from "@/lib/max-module-visual/react-frontend";
import { matchesSection } from "./section-search";
import { createContext, useContext, useEffect, useId, useImperativeHandle, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode, type Ref } from "react";
import {
  Maximize2, Minimize2, ArrowLeft, ArrowRight, BarChart3, BatteryFull, Bell, Calculator, CalendarDays, Check, ChevronRight, ClipboardList, CreditCard, FileText,
  Ellipsis, House, MessageCircle, Package, Plus, ShoppingBag, Signal, Coffee, Sparkles, UsersRound, Wifi,
} from "lucide-react";
import {
  legacyThemeAxes, type ModuleAppearanceCatalog, type ModuleCustomColors, type ModuleProjectAppearance, type ModuleInterfaceDesign,
  type InterfaceSection, type ModulePalette, type ModuleTheme, type ModuleTypography,
} from "@/lib/api/max-module-projects";
import { composerRoles, type ComposerRole, type ModuleId, type PresetId, type compileComposition } from "@/lib/max-composer";
import {
  demoCart, demoOrderStatus, demoPresets, formatDemoPrice, previewQuantityLimit,
  type DemoItem, type DemoOrder,
} from "@/lib/max-composer-demo";
import { cafePriority, cafeTaskHome } from "./max-cafe-navigation";
import {
  ActionArt, Artwork, compactDockLabel, directionProps, FeatureHeading, hasVisualHome, orderedHomeBlocks, orderedScreenBlocks,
  type HomeBlock, type ScreenBlock, VisualCards, VisualComponents,
} from "@/lib/max-module-visual/interface-visual";
import {
  LayoutLink, readLayout, renderLayout, type LayoutBindings, type LayoutSpec,
} from "@/lib/max-module-visual/json-layout";
import visual from "@/lib/max-module-visual/interface-visual.module.css";
import { MaxPhoneFrame } from "./MaxPhoneFrame";
import { AddonPreview, useAddonDemo } from "./MaxModuleAddonPreview";
import {
  BookingList, CafeOverview, PreviewReservation, OrderList, Quantity, previewBookingTimes, type PreviewBooking,
} from "./MaxModulePreviewFlows";
import styles from "./max-module-composer.module.css";
import { ModuleSheet, OrderBreakdown } from "./ModuleSheet";
import cover from "./module-sheet.module.css";

const roleLabel = { customer: "Клиент", staff: "Сотрудник", admin: "Администратор" } satisfies Record<ComposerRole, string>;
const roleTitle = { customer: "Главная", staff: "Моя смена", admin: "Сегодня" };
const roleModuleLabel = { customer: "Разделы клиента", staff: "Разделы сотрудника", admin: "Разделы администратора" };
const sectionIcons = {
  catalog: Package, cart: ShoppingBag, orders: ClipboardList, booking: CalendarDays,
  payments: CreditCard, analytics: BarChart3, assistant: MessageCircle,
  forms: ClipboardList, calculator: Calculator, requests: ClipboardList, documents: FileText,
  resources: CalendarDays, ai_tasks: Sparkles, reminders: Bell, team: UsersRound,
} satisfies Record<InterfaceSection, typeof Package>;
const dockLabels: Partial<Record<InterfaceSection, string>> = {
  cart: "Корзина", orders: "Заказы", booking: "Записи", payments: "Оплата", analytics: "Статистика", assistant: "Чат",
};
const customerSectionOrder: readonly ModuleId[] = ["catalog", "booking", "cart", "orders", "payments", "assistant", "analytics"];
const customerSectionLabels: Partial<Record<ModuleId, string>> = {
  orders: "Заказы", booking: "Бронь", analytics: "Активность", assistant: "Помощник",
};
type PreviewPage = InterfaceSection | "home" | "more";
type BookingDraft = { serviceId?: string; guests: number; time: string | null };
type RequestPreviewRole = "staff" | "admin";
type RequestPreviewNavigation = { open: (page: "forms" | "requests") => void };
const teamDestination = {
  id: "team", addon: false, views: { customer: "Команда", staff: "Команда", admin: "Команда и доступы" },
} as const;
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
  appearance?: ModuleProjectAppearance;
  appearanceCatalog?: ModuleAppearanceCatalog;
  appearanceStage?: boolean;
  layout?: "draft" | "project" | "team";
  review?: {
    title: string; role: ComposerRole; onSection?: (section?: InterfaceSection) => void;
    measure?: InterfaceSection | "home";
  };
  phoneDevice?: "iphone-15-pro";
  projectData?: boolean;
  logo?: string;
  intro?: { title?: string; description?: string };
  action?: ReactNode;
  catalog?: PreviewCatalog;
  manageHref?: string;
  catalogHref?: string;
};

const previewFonts = { system: "system-ui, sans-serif", sans: "Arial, sans-serif", serif: "Georgia, serif" };

function previewTheme(theme?: ModuleTheme, palette?: ModulePalette, typography?: ModuleTypography, custom?: ModuleCustomColors | null): CSSProperties {
  const legacy = theme && legacyThemeAxes(theme);
  const legacyColors = custom ?? (legacy?.colors ? theme : undefined);
  const font = theme && legacy?.font ? previewFonts[theme.font] : undefined;
  const colors = palette?.tokens;
  return {
    ...(theme && { "--preview-radius": `${theme.radius}px` }),
    ...(font && { "--preview-heading-font": font, "--sheet-font": font }),
    ...(legacyColors && {
      "--preview-accent": legacyColors.accent,
      "--preview-on-accent": "#fff",
      "--preview-surface": legacyColors.surface,
      "--preview-paper": legacyColors.surface,
      "--preview-tonal": "color-mix(in srgb, var(--preview-accent) 14%, var(--preview-surface))",
      "--preview-on-tonal": "#17201d",
    }),
    ...(colors && {
      "--preview-accent": colors.primary,
      "--preview-on-accent": colors.on_primary,
      "--preview-background": colors.background,
      "--preview-surface": colors.surface,
      "--preview-paper": colors.surface,
      "--preview-ink": colors.text,
      "--preview-brand": colors.text,
      "--preview-muted": colors.muted,
      "--preview-line": colors.border,
      "--preview-banner": colors.banner,
      "--preview-on-banner": colors.on_banner,
      "--preview-tonal": colors.selection,
      "--preview-on-tonal": colors.on_selection,
    }),
    ...((colors || legacyColors) && {
      "--sheet-art-background": "var(--preview-accent)",
      "--sheet-art-color": "var(--preview-on-accent)",
    }),
    ...(typography && {
      "--preview-heading-font": typography.heading_stack,
      "--preview-body-font": typography.body_stack,
      "--preview-heading-scale": typography.heading_scale,
    }),
  } as CSSProperties;
}

function useDemoBusiness() {
  const [quantities, setQuantities] = useState<Record<string, number>>({});
  const [orders, setOrders] = useState<DemoOrder[]>([]);
  const [bookings, setBookings] = useState<PreviewBooking[]>([]);
  const [unavailable, setUnavailable] = useState<string[]>([]);
  const [dayClosed, setDayClosed] = useState(false);
  const [assistantRole, setAssistantRole] = useState("Помощник по заказам и услугам");
  const addons = useAddonDemo();
  return { addons, quantities, setQuantities, orders, setOrders, bookings, setBookings,
    unavailable, setUnavailable, dayClosed, setDayClosed, assistantRole, setAssistantRole };
}

export function MaxModulePreview(props: Props) {
  const instanceId = useId();
  const headingId = props.review ? instanceId : "module-preview-title";
  const roleHeadingPrefix = props.review ? instanceId : "preview-role";
  const business = useDemoBusiness();
  const [scene, setScene] = useState<PreviewScene>("app");
  const draft = props.layout === "draft";
  const project = props.layout === "project";
  const team = props.layout === "team";
  const [phone, setPhone] = useState<ComposerRole>(team ? "staff" : "customer");
  const projectData = project || props.projectData;
  const fitted = project || (props.projectData && props.appearanceStage) || Boolean(props.review && props.phoneDevice);
  const preview = useRef<HTMLElement>(null);
  const staffRequests = useRef<RequestPreviewNavigation>(null);
  const adminRequests = useRef<RequestPreviewNavigation>(null);
  const [fullscreen, setFullscreen] = useState<boolean | null>(null);
  const [expandError, setExpandError] = useState(false);
  useEffect(() => {
    if (!project || !document.fullscreenEnabled) return;
    const sync = () => setFullscreen(document.fullscreenElement === preview.current);
    const initial = window.requestAnimationFrame(sync);
    document.addEventListener("fullscreenchange", sync);
    return () => {
      window.cancelAnimationFrame(initial);
      document.removeEventListener("fullscreenchange", sync);
    };
  }, [project]);
  const appearance = props.appearance ?? props.theme;
  const palette = props.appearanceCatalog?.palettes.find(item => item.id === appearance?.palette_id);
  const typography = props.appearanceCatalog?.typography.find(item => item.id === appearance?.typography_id);
  const themeStyle = previewTheme(props.theme, palette, typography, props.appearance?.custom_colors);
  const reviewDefaultColors = props.review && !palette && !props.appearance?.custom_colors &&
    (!props.theme || !legacyThemeAxes(props.theme).colors);
  // Keep each visited phone mounted. Switching roles must not discard an
  // in-progress form, details page or scroll position in the designer.
  const currentRole = props.review?.role;
  const [visited, setVisited] = useState<ComposerRole[]>(() => currentRole ? [currentRole] : []);
  if (currentRole && !visited.includes(currentRole)) setVisited([...visited, currentRole]);
  const roles: readonly ComposerRole[] = currentRole
    ? [currentRole, ...visited.filter(role => role !== currentRole)]
    : draft ? ["customer"] : team ? ["staff", "admin"] : composerRoles;
  const requestDemo = !currentRole && roles.includes("staff") && roles.includes("admin") &&
    props.composition.selectedModules.some(module => module.id === "requests");
  function openRequestPage(role: RequestPreviewRole, page: "forms" | "requests") {
    setPhone(role);
    (role === "staff" ? staffRequests : adminRequests).current?.open(page);
  }
  return <section ref={preview} className={styles.preview} aria-labelledby={headingId} data-preset={props.preset}
    data-project-preview={project} data-preview-layout={props.layout} data-preview-palette={palette?.id}
    data-interface-review={props.review ? "" : undefined} data-review-default-colors={reviewDefaultColors ? "" : undefined}
    data-preview-typography={typography?.id} data-appearance-preview={props.appearanceStage || undefined}
    style={themeStyle}>
    <header className={styles.previewHeader}>
      <div>
        <h2 id={headingId}>{props.review?.title ?? (props.phoneDevice ? "Живое превью" : draft ? "Живой предпросмотр" : "Предпросмотр")}</h2>
        {!props.review && <p>{projectData ? (props.catalog ? "Каталог из проекта. Записи, заказы и оплаты здесь тестовые." : "Действия в предпросмотре тестовые.")
          : draft ? "Тестовые данные" : "Прокручивайте каждый экран отдельно. Данные тестовые."}</p>}
        {project && !props.review && scene === "app" && <p>
          Нажимайте на экраны. {props.composition.selectedModules.some(item => item.id === "cart")
            ? "Оформите тестовый заказ у клиента и проверьте его у сотрудника и администратора."
            : props.composition.selectedModules.some(item => item.id === "booking")
            ? "Создайте запись у клиента и проверьте расписание у сотрудника."
            : "Сравните доступные действия у клиента, сотрудника и администратора."}
          {props.catalogHref && props.composition.selectedModules.some(item => item.id === "catalog") &&
            <> <a className={styles.inlineLink} href={props.catalogHref}>Как наполнить каталог</a></>}
        </p>}
        {project && requestDemo && scene === "app" && <button type="button" className={styles.previewSecondary}
          onClick={() => openRequestPage("staff", "forms")}>
          Создать заявку как сотрудник <ArrowRight aria-hidden="true" />
        </button>}
      </div>
      {props.appearanceStage && !props.phoneDevice && <span className={styles.appearancePreviewBadge}>Экран MAX</span>}
      {project && <div className={styles.sceneOptions} role="group" aria-label="Состояние макета">
        {(Object.keys(previewScenes) as PreviewScene[]).map(id => <button type="button" key={id}
          aria-pressed={scene === id} onClick={() => setScene(id)}>{previewScenes[id]}</button>)}
      </div>}
      {project && fullscreen !== null && <button type="button" className={styles.expandPhones}
        title={fullscreen ? "Свернуть" : "На весь экран"} aria-label={fullscreen ? "Свернуть" : "На весь экран"}
        onClick={async () => {
          setExpandError(false);
          try {
            if (fullscreen) await document.exitFullscreen();
            else await preview.current?.requestFullscreen();
          } catch { setExpandError(true); }
        }}>
        {fullscreen ? <Minimize2 aria-hidden="true" /> : <Maximize2 aria-hidden="true" />}
        <span>{fullscreen ? "Свернуть" : "На весь экран"}</span>
      </button>}
      {expandError && <small role="status">Браузер не разрешил полноэкранный режим.</small>}
      {props.action}
    </header>
    {!draft && !currentRole && <div className={styles.roleTabs} role="group" aria-label="Чей экран показать">
      {roles.map(role => <button key={role} type="button" aria-pressed={phone === role}
        onClick={() => setPhone(role)}>{roleLabel[role]}</button>)}
    </div>}
    <div className={styles.canvas}>
      {roles.map(role => <section key={role} hidden={!!currentRole && currentRole !== role}
        data-current-phone={currentRole ? currentRole === role : draft || phone === role}
        className={styles.rolePreview} aria-labelledby={`${roleHeadingPrefix}-${role}`}>
        {!draft && <div className={styles.roleHeading}>
          <h3 id={`${roleHeadingPrefix}-${role}`}>{roleLabel[role]}</h3>
          {project && <p>{requestDemo && role === "staff" ? "Создание и обработка заявок" : roleDescription[role]}</p>}
        </div>}
        {draft && <h3 id={`${roleHeadingPrefix}-${role}`} className="sr-only">{roleLabel[role]}</h3>}
        <div data-metrics-ignore className={fitted ? styles.deviceSlot : styles.deviceContents}>
          <DemoScreen key={props.review && cafeTaskHome(props.preset, props.design?.roles[role]) ? "menu" : "default"}
            {...props} themeStyle={themeStyle} phoneDevice={fitted ? "iphone-15-pro" : props.phoneDevice}
            role={role} business={business} scene={project ? scene : "app"} restoreScene={() => setScene("app")}
            requestNavigation={role === "staff" ? staffRequests : role === "admin" ? adminRequests : undefined}
            switchRequests={requestDemo && role !== "customer" ? () => openRequestPage(role === "staff" ? "admin" : "staff", "requests") : undefined} />
        </div>
      </section>)}
    </div>
  </section>;
}

function PreviewPhone({ children, device, palette, measure }: {
  children: ReactNode; device: Props["phoneDevice"]; palette?: CSSProperties; measure?: boolean;
}) {
  const screen = <>
    <div className={styles.phoneStatus} aria-hidden="true">
      <span>09:41</span>
      <span className={styles.phoneCamera} />
      <span className={styles.phoneMeters}><Signal /><Wifi /><BatteryFull /></span>
    </div>
    {children}
    <div className={styles.phoneGesture} aria-hidden="true"><span /></div>
  </>;
  // The review browser and editor share the entire screen, including the space
  // reserved for device chrome. Only the outer case and display scale differ.
  const display = <div className={styles.phoneDisplay} style={palette}>
    {device ? <div className={styles.phoneViewport} data-measure-screen={measure ? "" : undefined}>{screen}</div> : screen}
  </div>;
  if (measure) return <div className={styles.measureScreen}>{display}</div>;
  return <MaxPhoneFrame className={styles.previewPhone} device={device}>{display}</MaxPhoneFrame>;
}

// Generated CSS targets the phone, never the studio window. Work on the inert
// render rules only. Installed mini-apps keep native viewport units and source IDs.
function phoneSource(source: Frontend): Frontend {
  const rules = source.compiled.rules.map(rule => ({
    ...rule,
    body: rule.body.replace(/(\d)(?:[sld]?v)(min|max|w|h|i|b)\b/gi, "$1cq$2"),
  }));
  return { ...source, compiled: { ...source.compiled, rules } };
}

type PreviewBindings = {
  frontend?: Frontend | null;
  blocks: Partial<Record<HomeBlock | ScreenBlock, ReactNode>>;
  links: Map<string, () => void>;
};

// Stable component identities keep the focused input and in-progress module
// state mounted when the editor receives new values from the demo business.
const PreviewContext = createContext<PreviewBindings | null>(null);
const previewBindings: LayoutBindings = {
  Slot: function PreviewSlot({ props }) {
    const context = useContext(PreviewContext);
    return <>{context?.blocks[props.name]}</>;
  },
  Link: function PreviewLink({ props, children }) {
    const open = useContext(PreviewContext)?.links.get(props.section);
    return open ? <LayoutLink {...props} onClick={open}>{children}</LayoutLink> : null;
  },
};

function PreviewLayout({ spec, order, blocks, links, frontend }: PreviewBindings & {
  spec: LayoutSpec | null; order: (ScreenBlock | HomeBlock)[];
}) {
  if (frontend) return <ReactFrontend source={phoneSource(frontend)} blocks={blocks} destination={id => links.get(id)} />;
  return <PreviewContext.Provider value={{ blocks, links }}>
    {renderLayout(spec, order, previewBindings)}
  </PreviewContext.Provider>;
}

function ScreenContent({ frontend, spec, links, order, children, ...blocks }: {
  frontend?: Frontend | null;
  spec: LayoutSpec | null; links: PreviewBindings["links"];
  order?: ScreenBlock[] | null; children: ReactNode;
} & Record<Exclude<ScreenBlock, "module">, ReactNode>) {
  return <PreviewLayout frontend={frontend} spec={spec} order={orderedScreenBlocks(order)}
    links={links} blocks={{ ...blocks, module: children }} />;
}

function DemoScreen({ preset, composition, projectName, design, logo, intro, layout, phoneDevice, projectData, catalog, manageHref, catalogHref, review, role, business, scene, restoreScene, themeStyle, requestNavigation, switchRequests }: Props & {
  themeStyle: CSSProperties;
  role: ComposerRole;
  business: ReturnType<typeof useDemoBusiness>;
  scene: PreviewScene;
  restoreScene: () => void;
  requestNavigation?: Ref<RequestPreviewNavigation>;
  switchRequests?: () => void;
}) {
  const [selected, setSelected] = useState<PreviewPage>(review?.measure ?? "home");
  const [detailId, setDetailId] = useState<string | null>(null);
  const scrollport = useRef<HTMLDivElement>(null);
  const menuScroll = useRef<number | null>(null);
  const [category, setCategory] = useState("");
  const [focusedOrder, setFocusedOrder] = useState<number | null>(null);
  const [pickup, setPickup] = useState("");
  const [comment, setComment] = useState("");
  const [bookingDraft, setBookingDraft] = useState<BookingDraft>({ guests: 2, time: null });
  const [showMyBookings, setShowMyBookings] = useState(false);
  const [orderFilter, setOrderFilter] = useState("Все");
  const [paymentFilter, setPaymentFilter] = useState("Все");
  const [search, setSearch] = useState("");
  const [notice, setNotice] = useState("");
  const { quantities, setQuantities, orders, setOrders, bookings, setBookings,
    unavailable, setUnavailable, dayClosed, setDayClosed, assistantRole, setAssistantRole } = business;

  const demo = demoPresets[preset];
  const project = layout === "project" || projectData;
  const isCustomer = role === "customer";
  const isAdmin = role === "admin";
  const cafe = preset === "cafe";
  const salon = preset === "beauty";
  const sourceItems = project ? catalog?.items ?? [] : demo.items;
  const held = new Map<string, number>();
  for (const order of orders) {
    if (order.status === "cancelled") continue;
    for (const line of order.lines) held.set(line.id, (held.get(line.id) ?? 0) + line.quantity);
  }
  const items = sourceItems.map(item => item.stock === undefined ? item :
    { ...item, stock: Math.max(0, item.stock - (held.get(item.id) ?? 0)) });
  const isHidden = (item: DemoItem) => unavailable.includes(item.id);
  const menu = (project || cafe) && isCustomer ? items.filter(item => !isHidden(item)) : items;
  const emptyCatalog = preset === "cafe" ? "Меню пока пусто." : "Каталог пока пуст.";
  const showEmptyCatalog = menu.length === 0 && !catalog?.pending && !catalog?.failed && !catalog?.more;
  const has = (id: ModuleId) => composition.selectedModules.some(module => module.id === id);
  const showInventory = !isCustomer && has("catalog");
  const showActivity = has("cart") || has("booking") || has("payments");
  const bookable = (item: DemoItem) => has("booking") &&
    (item.kind ? item.kind === "service" : preset === "beauty" || !!item.bookable);
  const canAdd = (item: DemoItem) => !bookable(item) && !isHidden(item) && previewQuantityLimit(item) > 0;
  const services = has("catalog") ? menu.filter(item => bookable(item) && !isHidden(item)) : [];
  const service = services.find(item => item.id === bookingDraft.serviceId);
  // The salon example uses one specialist; the other examples use separate appointments per service.
  const bookingSchedule = salon ? undefined : service?.id;
  const bookingTime = service?.id === bookingDraft.serviceId ? bookingDraft.time : null;
  const needsService = !cafe && has("catalog") && (preset === "beauty" || services.length > 0 || !!bookingDraft.serviceId);
  const catalogStatus = <>
        {catalog?.pending && <p role="status">Загружаем каталог…</p>}
        {catalog?.failed && <>
          <p role="status">Не удалось загрузить каталог. Если приложение спит, откройте «Управление».</p>
          <button type="button" className={styles.previewSecondary} onClick={catalog.retry}>Обновить каталог</button>
        </>}
        {catalog?.more && !catalog.failed && <button type="button" className={styles.previewSecondary}
          disabled={catalog.loadingMore} onClick={catalog.more}>
          {catalog.loadingMore ? "Загружаем…" : "Показать ещё"}
        </button>}
  </>;
  const installed = composition.selectedModules.filter(module => isCustomer || module.id !== "cart" || !has("orders"));
  const savedDesign = design?.roles[role];
  const directLanding = isCustomer && savedDesign?.home_layout === "direct"
    ? installed.find(module => module.id === savedDesign.primary) : undefined;
  const roleDesign = savedDesign?.home_layout === "direct" && !directLanding
    ? { ...savedDesign, home_layout: "standard" as const } : savedDesign;
  const primaryArt = roleDesign?.primary_art;
  const guided = cafeTaskHome(preset, roleDesign);
  const hasTeam = isAdmin && (review || primaryArt || roleDesign?.frontend || roleDesign?.spec || Object.values(roleDesign?.screens ?? {}).some(entry => entry.spec || entry.frontend) ||
    roleDesign?.screens?.team || roleDesign?.primary === "team" || roleDesign?.navigation?.includes("team") ||
    roleDesign?.home_cards?.some(card => card.section === "team"));
  const visible = hasTeam ? [...installed, teamDestination] : installed;
  const visualHome = hasVisualHome(roleDesign);
  const salonDefault = salon && !roleDesign?.primary && !roleDesign?.primary_label && !roleDesign?.home_title &&
    !roleDesign?.home_description && !visualHome && roleDesign?.home_layout !== "sections-first";
  const salonOverview = salonDefault && isAdmin && has("booking");
  const salonStart = salonDefault && !isAdmin
    ? installed.find(module => module.id === (isCustomer ? "catalog" : "booking"))?.id : undefined;
  const start = directLanding?.id ?? salonStart;
  const landing = start ?? (guided && !isAdmin
    ? isCustomer && has("catalog") ? "catalog"
      : isCustomer && has("booking") ? "booking"
      : !has("cart") && !has("booking") && has("catalog") ? "catalog"
      : !has("cart") && !has("booking") && has("assistant") ? "assistant"
      : !has("cart") && !has("booking") && has("analytics") ? "analytics" : undefined
    : undefined);
  const [sectionQuery, setSectionQuery] = useState("");
  const customLabel = (module: typeof visible[number]) => roleDesign?.screens?.[module.id]?.nav_label;
  function viewLabel(module: typeof visible[number]) {
    const label = customLabel(module);
    if (label) return label;
    if (module.id === "catalog") {
      if (preset === "cafe" && role !== "staff") return "Меню";
      if (salon && !isAdmin) return "Услуги";
    }
    if (salon && isAdmin && module.id === "booking") return "Расписание";
    if (cafe && module.id === "booking") {
      if (!isCustomer) return isAdmin ? "Расписание" : "Брони";
      return service ? "Бронирование" : "Бронь столика";
    }
    if (module.id === "booking" && role === "staff") return "Записи";
    return module.views[role];
  }
  function directLabel(module: typeof visible[number]) {
    return customLabel(module) ?? (module.id === "team" ? undefined : customerSectionLabels[module.id]) ?? viewLabel(module);
  }
  const preferred: ModuleId[] = salonOverview ? ["booking", "catalog", "analytics"] : isCustomer ? ["catalog", "booking", "assistant"] : isAdmin
    ? ["analytics", "orders", "booking"] : ["orders", "cart", "booking"];
  if (primaryArt && role === "staff") preferred.push("catalog");
  const configuredNav = roleDesign?.navigation?.flatMap(id => visible.filter(module => module.id === id));
  const defaultModule = primaryArt && isAdmin ? visible.find(module => module.id === "cart") ?? visible[0] : visible[0];
  const primary = [roleDesign?.primary, ...preferred].map(id => visible.find(module => module.id === id)).find(Boolean)
    ?? configuredNav?.[0] ?? defaultModule;
  const catalogAction = preset === "cafe" ? (primaryArt ? "Посмотреть меню" : "Открыть меню")
    : preset === "beauty" ? "Посмотреть услуги" : "Открыть каталог";
  const defaultAction = isCustomer && primary?.id === "catalog" ? catalogAction
    : isCustomer && primary?.id === "booking" ? "Выбрать время" : primary && viewLabel(primary);
  const primaryLabel = roleDesign?.primary_label ?? defaultAction;
  const nav = [...new Set([...(configuredNav?.length ? configuredNav : [primary]), ...visible])]
    .filter(module => module !== undefined);
  const priority = cafePriority(role, roleDesign).flatMap(id => visible.filter(module => module.id === id));
  const defaultDirectNav = directLanding ? customerSectionOrder.flatMap(id => installed.filter(module => module.id === id)) : [];
  const dock = directLanding ? [...new Set([...(configuredNav ?? []), ...defaultDirectNav, ...visible])]
    .filter(module => module.id !== directLanding.id)
    : start ? nav.filter(module => module.id !== start)
    : guided ? [...new Set([...priority, ...visible])].filter(module => module.id !== landing) : nav;
  const directCount = dock.length <= 4 ? dock.length : 3;
  const customDock = roleDesign?.navigation_frontend;
  const extraNav = customDock ? visible : dock.slice(directCount);
  const showMore = selected === "more" && extraNav.length > 0;
  const explicitSection = visible.find(module => module.id === selected);
  const fromHome = !showMore && !explicitSection && !!landing;
  const active = fromHome ? visible.find(module => module.id === landing) : explicitSection;
  const onSection = review?.role === role ? review.onSection : undefined;
  useLayoutEffect(() => { onSection?.(active?.id); }, [onSection, active?.id]);
  const detail = isCustomer && active?.id === "catalog" ? menu.find(item => item.id === detailId) : undefined;
  const screenDesign = active && roleDesign?.screens?.[active.id];
  const screen = detail ? undefined : screenDesign;
  const screenComposition = screenDesign?.direction?.composition ?? roleDesign?.direction?.composition;
  const matches = sectionQuery.trim()
    ? visible.filter(module => matchesSection(module.id, directLanding ? directLabel(module) : viewLabel(module), sectionQuery))
    : extraNav;
  const homeActive = !active && !showMore;
  const landingActive = homeActive || (landing && active?.id === landing);
  const components = detail ? undefined : [
    ...(landingActive ? roleDesign?.components ?? [] : []), ...(screen?.components ?? []),
  ];
  const bodyComponents = <VisualComponents items={components} slot="body" />;
  const cafeHome = homeActive && isCustomer && preset === "cafe" && (has("catalog") || has("booking"));
  const homeDescription = roleDesign?.home_description ?? (isCustomer ? intro?.description || demo.description : undefined);
  const productSamples = isCustomer && has("catalog") ? menu.filter(item => bookable(item) || canAdd(item)).slice(0, 2) : [];

  const cart = demoCart(items.filter(canAdd), quantities);
  const count = cart.reduce((sum, item) => sum + item.quantity, 0);
  const subtotal = cart.reduce((sum, item) => sum + item.price * item.quantity, 0);
  const receipts = [
    ...(has("cart") ? orders.filter(order => order.status !== "cancelled" && order.total > 0).map(order => ({ ...order, kind: "order" as const })) : []),
    ...(has("booking") ? bookings.filter(booking => !booking.cancelled && booking.total > 0).map(booking => ({ ...booking, kind: "booking" as const })) : []),
  ];
  const revenue = receipts.filter(entry => entry.paid).reduce((sum, entry) => sum + entry.total, 0);
  const openOrders = orders.filter(order => order.status === "accepted" || order.status === "ready");

  const openBookings = bookings.filter(booking => !booking.done && !booking.cancelled)
    .sort((a, b) => a.time.localeCompare(b.time));
  const historyPage = has("orders") ? "orders" : "cart";
  const payOrder = has("payments") && (cafe || !isCustomer)
    ? (order: DemoOrder) => markPaid("order", order.id) : undefined;
  const searchEnabled = menu.length > (isCustomer ? 5 : 0) || !!catalog?.more || !!search;
  const categories = [...new Set(menu.flatMap(item => item.category ? [item.category] : []))];
  const selectedCategory = categories.includes(category) ? category : "";
  const results = menu.filter(item => (!selectedCategory || selectedCategory === item.category) && (!searchEnabled ||
    (item.name + " " + item.detail).toLocaleLowerCase("ru").includes(search.trim().toLocaleLowerCase("ru"))));
  const showBasket = cafe && isCustomer && has("cart") && count > 0 && active?.id !== "cart" && scene === "app";
  const description = (fromHome && !start && (roleDesign?.home_description || intro?.description)) || screen?.description;

  useLayoutEffect(() => {
    if (!detailId && menuScroll.current !== null && scrollport.current) {
      scrollport.current.scrollTop = menuScroll.current;
      menuScroll.current = null;
    }
  }, [detailId]);

  function resetViewport() {
    const body = scrollport.current;
    if (!body) return;
    if (body.contains(document.activeElement)) body.focus({ preventScroll: true });
    body.scrollTop = 0;
  }

  function showItem(id: string | null) {
    if (id) menuScroll.current = scrollport.current?.scrollTop ?? 0;
    setDetailId(id);
    setNotice("");
    resetViewport();
  }

  function navigate(module: PreviewPage) {
    setSectionQuery("");
    menuScroll.current = null;
    setFocusedOrder(null);
    setSelected(module);
    setOrderFilter("Все");
    setPaymentFilter("Все");
    setDetailId(null);
    setNotice("");
    if (scene !== "app") restoreScene();
    if (module !== selected || detail) resetViewport();
  }

  useImperativeHandle(requestNavigation, () => ({ open(page) {
    navigate(page);
    window.requestAnimationFrame(() => scrollport.current?.focus());
  } }));

  function chooseService(serviceId?: string) {
    setBookingDraft(current => current.serviceId === serviceId ? current : { ...current, serviceId, time: null });
  }

  function openBooking(serviceId?: string) {
    navigate("booking");
    chooseService(serviceId);
    setShowMyBookings(false);
  }

  function catalogQuantity(item: DemoItem, addLabel?: ReactNode) {
    if (!isCustomer || !has("cart") || !canAdd(item)) return null;
    const count = Math.min(quantities[item.id] ?? 0, previewQuantityLimit(item));
    return <Quantity item={item} count={count} change={changeQuantity} addLabel={addLabel} />;
  }
  function changeQuantity(item: DemoItem, delta: number) {
    const id = item.id;
    setQuantities(current => ({
      ...current, [id]: Math.max(0, Math.min(previewQuantityLimit(item), (current[id] ?? 0) + delta)),
    }));
  }

  function placeOrder() {
    if (!count) return;
    const name = cart.map(item => item.quantity > 1 ? item.name + " × " + item.quantity : item.name).join(", ");
    const lines = cart.map(({ id, quantity }) => ({ id, quantity }));
    setOrders(current => [{ id: current.length + 1, name, lines, pickup: pickup.trim(), comment: comment.trim(),
      total: subtotal, status: "accepted", paid: false }, ...current]);
    setPickup("");
    setComment("");
    setQuantities({});
    if (cafe) { navigate(historyPage); setFocusedOrder(orders.length + 1); }
    else if (has("payments")) navigate("payments");
    else if (has("orders")) navigate("orders");
    setNotice(cafe ? "" : "Тестовый заказ принят.");
  }

  function advanceOrder(order: DemoOrder) {
    if (isCustomer) return;
    setOrders(current => current.map(entry => {
      if (entry.id !== order.id || entry.status !== order.status) return entry;
      if (entry.status === "accepted") return { ...entry, status: "ready" };
      if (entry.status !== "ready" || (has("payments") && entry.total > 0 && !entry.paid)) return entry;
      return { ...entry, status: "completed" };
    }));
  }

  function cancelOrder(order: DemoOrder) {
    setOrders(current => current.map(entry => entry.id === order.id && !entry.paid &&
      (entry.status === "accepted" || (!isCustomer && entry.status === "ready"))
      ? { ...entry, status: "cancelled" } : entry));
    setNotice("");
  }

  const payBooking = has("payments") ? (id: number) => markPaid("booking", id) : undefined;

  function moveBooking(id: number, slot: string) {
    setBookings(current => {
      const visit = current.find(entry => entry.id === id);
      if (!visit || visit.done || visit.cancelled || visit.paid ||
          !previewBookingTimes(current, dayClosed, visit.schedule).includes(slot)) return current;
      return current.map(entry => entry === visit ? { ...entry, time: slot } : entry);
    });
  }

  function updateBooking(id: number, change: "done" | "cancelled") {
    setBookings(current => current.map(booking => booking.id === id && !booking.done && !booking.cancelled
      && (change === "cancelled" ? !booking.paid : !payBooking || !booking.total || booking.paid)
      ? { ...booking, [change]: true } : booking));
    setNotice("");
  }

  function reserve(slot: string, guests: number) {
    if (needsService && !service) return;
    if (!previewBookingTimes(bookings, dayClosed, bookingSchedule).includes(slot)) return;
    const name = service?.name ?? (cafe ? "Столик · гостей " + guests : "Визит");
    setBookings(current => previewBookingTimes(current, dayClosed, bookingSchedule).includes(slot)
      ? [...current, { id: current.length + 1, time: slot, schedule: bookingSchedule, name, total: service?.price ?? 0, paid: false, done: false }]
      : current);
    setBookingDraft(current => ({ ...current, time: null }));
    setShowMyBookings(true);
    setNotice(cafe ? "" : "Тестовая запись подтверждена.");
  }

  function markPaid(kind: "order" | "booking", id: number) {
    if (kind === "order") setOrders(current => current.map(order => order.id === id ? { ...order, paid: true } : order));
    else setBookings(current => current.map(booking => booking.id === id ? { ...booking, paid: true } : booking));
    setNotice(cafe ? "" : "Демо-платёж отмечен оплаченным.");
  }

  const sheet = isCustomer && !detail && active?.id !== "team" ? active?.id : undefined;
  const screenSpec = readLayout(screen?.spec, "screen");
  const homeSpec = readLayout(roleDesign?.spec, "home");
  const links = new Map<string, () => void>(visible.map(item => [item.id, () => navigate(item.id)]));
  const featureArt = (sheet === "catalog" || sheet === "booking") && screenComposition && !screen?.frontend && !screenSpec && !screen?.screen_blocks?.length
    ? screen?.artwork : undefined;
  const headline = active && <header className={styles.screenHeadline}>
    {detail && <button className={styles.detailBack} type="button" onClick={() => showItem(null)}>
      <ArrowLeft aria-hidden="true" />{cafe ? "Назад в меню" : salon ? "К услугам" : "Назад в каталог"}
    </button>}
    <h4>{detail?.name ?? (fromHome && !start ? roleDesign?.home_title || intro?.title : null) ?? screen?.title ?? viewLabel(active)}</h4>
    {!detail && description && <p>{description}</p>}
  </header>;
  const sectionIntro = active && (sheet && !(salon && (sheet === "catalog" || sheet === "booking"))
    ? <ModuleSheet preview id={sheet}
      title={(fromHome && !start ? roleDesign?.home_title || intro?.title : null) ?? screen?.title}
      description={description} label={viewLabel(active)} /> : headline);
  const filteredOrders = orders.filter(order => {
    if (orderFilter === "В работе") return order.status === "accepted" || order.status === "ready";
    if (orderFilter === "Завершённые") return order.status === "completed";
    if (orderFilter === "Отменённые") return order.status === "cancelled";
    return true;
  });
  const filteredReceipts = receipts.filter(entry => paymentFilter === "Все" || entry.paid === (paymentFilter === "Оплачено"));
  const history = <>
    {focusedOrder === null && <SheetFilters label="Статус заказа" options={["Все", "В работе", "Завершённые", "Отменённые"]}
      value={orderFilter} select={setOrderFilter} />}
    {focusedOrder !== null && <button className={styles.detailBack} type="button" onClick={() => {
      setFocusedOrder(null); setNotice(""); resetViewport();
    }}><ArrowLeft aria-hidden="true" />Все заказы</button>}
    <OrderList orders={focusedOrder === null ? filteredOrders : orders.filter(order => order.id === focusedOrder)}
      advance={isCustomer ? undefined : advanceOrder} pay={payOrder} cancel={cafe ? cancelOrder : undefined} />
  </>;
  const primaryAction = primary ? <button className={primaryArt ? visual.actionControl : styles.previewPrimary} data-visual-primary=""
    type="button" onClick={() => navigate(primary.id)}>
    {primaryArt ? <ActionArt art={primaryArt} label={primaryLabel} /> : <>{primaryLabel}<ArrowRight aria-hidden="true" /></>}
  </button> : <p>Выберите модули для этого приложения.</p>;
  const separateAction = Boolean(roleDesign?.frontend || homeSpec || roleDesign?.home_blocks?.includes("action"));
  const actionInHeader = !separateAction && primary && (primaryArt || roleDesign?.visual_style || roleDesign?.direction);
  const autoBooking = !roleDesign?.frontend && !homeSpec && !roleDesign?.home_cards?.some(card => card.section === "booking");
  const bookingAction = autoBooking && isCustomer && primary?.id !== "booking" && has("booking") &&
    <button className={styles.previewSecondary} type="button" onClick={() => cafe ? openBooking() : navigate("booking")}>
      {cafe ? "Забронировать столик" : "Записаться"}<ChevronRight aria-hidden="true" />
    </button>;
  const homeHeader = <header data-visual-intro="" className={`${styles.screenHeadline} ${cafeHome ? styles.cafeHeadline : layout === "draft" && isCustomer ? styles.previewIntro : ""}`}>
    <h4>{roleDesign?.home_title ?? (isCustomer && intro?.title ? intro.title : isCustomer
      ? (cafeHome && has("catalog") ? "Загляните в меню"
        : primary?.id === "catalog" ? viewLabel(primary) : primary?.id === "booking" ? "Запись онлайн" : roleTitle[role])
      : isAdmin ? "Сводка" : "Моя смена")}</h4>
    {homeDescription && <p>{homeDescription}</p>}
    {actionInHeader && primaryAction}
    {visualHome && bookingAction}
  </header>;
  const externalAction = actionInHeader || separateAction ? null : primaryAction;
  const homeSections = nav.length > 0 && <div className={styles.homeSections}>
    <h5>{isCustomer ? "Разделы приложения" : "Рабочие разделы"}</h5>
    <ul className={styles.moreSections}>{nav.filter(module => !salonOverview || module !== primary).map(module => {
      const Icon = sectionIcons[module.id];
      return <li key={module.id}><button type="button" onClick={() => navigate(module.id)}>
        <Icon aria-hidden="true" /><span>{viewLabel(module)}</span><ChevronRight aria-hidden="true" />
      </button></li>;
    })}</ul>
  </div>;
  const homeCards = (roleDesign?.home_cards ?? []).filter(card => visible.some(module => module.id === card.section));
  const homeBlocks = {
    intro: <>{homeHeader}{externalAction}{bodyComponents}</>,
    action: separateAction && primaryAction,
    artwork: roleDesign?.home_artwork && <Artwork art={roleDesign.home_artwork} />,
    cards: homeCards.length > 0 && <VisualCards cards={homeCards}
      render={({ section }, content) =>
        <button type="button" onClick={() => navigate(section)}>{content}</button>} />,
    sections: homeSections,
  };
  const homeOrder = orderedHomeBlocks(roleDesign?.home_blocks, Boolean(primaryArt && roleDesign?.home_layout === "sections-first"));
  const homeContent: PreviewBindings["blocks"] = {};
  for (const [name, block] of Object.entries(homeBlocks)) {
    if (block) homeContent[name as HomeBlock] = <div data-home-block={name}>{block}</div>;
  }
  const topNavigation = roleDesign?.navigation_position === "top";
  const activeTab = showMore ? "more" : !active || active.id === start || active.id === landing ? "home" : active.id;
  const navigation = visible.length > 0 && <nav data-visual-navigation="" aria-label={roleModuleLabel[role]} className={styles.previewModules}>
      {customDock ? <ReactFrontend source={phoneSource(customDock)} blocks={{}}
        active={customDock.compiled.links.includes(activeTab) ? activeTab : "more"}
        destination={id => id === "home" ? () => navigate(directLanding?.id ?? "home")
          : id === "more" ? () => navigate("more") : links.get(id)} /> : <>
      <DockButton icon={landing ? sectionIcons[landing] : House}
        label={directLanding ? directLabel(directLanding) : salonStart ? salonStart === "catalog" ? "Услуги" : "Записи"
          : landing === "catalog" ? isCustomer ? "Меню" : "Наличие" : landing === "booking" ? "Столики" :
          landing === "assistant" ? "Чат" : landing === "analytics" ? "Статистика" :
          role === "staff" ? "Смена" : guided && isAdmin ? "Обзор" : roleTitle[role]}
        active={!showMore && (homeActive || active?.id === landing && !!landing)} open={() => navigate(directLanding?.id ?? "home")} />
      {dock.slice(0, directCount).map(module => {
        const label = customLabel(module) ?? (directLanding ? directLabel(module) : module.id === "catalog" ? salon && isAdmin ? "Каталог" : viewLabel(module)
          : module.id === "booking" && guided ? isCustomer ? "Столики" : isAdmin ? "Расписание" : "Брони"
          : module.id === "booking" && cafe ? isCustomer ? "Бронь" : isAdmin ? "Расписание" : "Записи"
          : module.id === "cart" && guided && !isCustomer ? "Заказы"
          : module.id === "orders" && role === "staff" ? "Выдача" : dockLabels[module.id] ?? viewLabel(module));
        return <DockButton key={module.id} icon={sectionIcons[module.id]} label={label}
          active={active?.id === module.id} open={() => navigate(module.id)} />;
      })}
      {extraNav.length > 0 && <DockButton icon={Ellipsis} label="Ещё"
        active={showMore || extraNav.some(module => module.id === active?.id)} open={() => navigate("more")} />}
      </>}
    </nav>;
  const direction = directionProps(roleDesign?.direction, screenDesign?.direction, themeStyle);
  const serviceActionInPriceRow = salon || Boolean(direction["data-visual-catalog-action"]);
  const phonePalette = screenComposition ? {
    backgroundColor: direction.style?.backgroundColor, color: direction.style?.color,
  } : undefined;
  const display = <div className={`${styles.miniApp} ${visual.surface}`}
    {...direction} data-dock={roleDesign?.navigation_position}
    data-role={role} data-sheet={sheet} data-salon={salon} data-visual-style={roleDesign?.visual_style ?? undefined}>
    <header className={styles.appBar} data-visual-chrome=""><button type="button" onClick={() => navigate("home")}>
      {logo ? <span className={styles.previewLogo} aria-hidden="true" style={{ backgroundImage: `url("${logo}")` }} />
        : cafe ? <Coffee aria-hidden="true" /> : <Sparkles aria-hidden="true" />}
      <span className={styles.appName}>{projectName || demo.title}</span></button>
      {layout !== "draft" && !isCustomer && <span className={styles.appRole}>{isCustomer ? "MAX" : isAdmin ? "Админ" : "Сотрудник"}</span>}
      {!cafe && isCustomer && has("cart") && (
      <button type="button" aria-label={`Корзина, товаров ${count}`} onClick={() => navigate("cart")}>
        <ShoppingBag aria-hidden="true" />{count > 0 && <span>{count}</span>}
      </button>
    )}</header>
    {topNavigation && navigation}
    {scene !== "app" ? <div className={styles.phoneScene} role="region" aria-label={`Экран · ${roleLabel[role]}`}>
      <h4>{scene === "loading" ? "Загружаем приложение" : scene === "empty" ? "Здесь пока пусто" : "Не удалось загрузить"}</h4>
      <p>{scene === "loading" ? "Готовим экран." : scene === "empty" ? "Данные появятся после первого действия."
        : "Попробуйте открыть приложение ещё раз."}</p>
      {scene === "error" && <button className={styles.previewPrimary} type="button" onClick={restoreScene}>Попробовать ещё раз</button>}
    </div> : <div ref={scrollport} data-visual-content={active?.id ?? (showMore ? "more" : "home")} className={styles.appBody} role="region" aria-label={`Экран · ${roleLabel[role]}`} tabIndex={0}
      data-screen-layout={screen?.layout ?? undefined}
      data-home-layout={directLanding ? active?.id === directLanding.id ? "direct" : undefined
        : homeActive || fromHome ? roleDesign?.home_layout : undefined}>
      <ScreenContent frontend={screen?.frontend} spec={screenSpec} links={links} order={screen?.screen_blocks}
        top={<VisualComponents items={components} slot="top" />}
        bottom={<VisualComponents items={components} slot="bottom" />}
        body={active && bodyComponents}
        artwork={screen?.artwork && !featureArt && <Artwork art={screen.artwork} />}
        intro={showMore ? <>
        <header className={styles.screenHeadline}><h4>{guided ? "Ещё" : "Все разделы"}</h4></header>
        <input type="search" aria-label="Найти раздел" placeholder="Поиск по всем разделам"
          value={sectionQuery} onChange={event => setSectionQuery(event.target.value)} />
        {!matches.length && <p role="status">Такого раздела нет. Попробуйте другое название.</p>}
        <ul className={styles.moreSections}>{matches.map(module => {
          const Icon = sectionIcons[module.id];
          return <li key={module.id}><button type="button" onClick={() => navigate(module.id)}>
            <Icon aria-hidden="true" /><span>{directLanding ? directLabel(module) : viewLabel(module)}</span><ChevronRight aria-hidden="true" />
          </button></li>;
        })}</ul>
      </> : active ? (featureArt ? <FeatureHeading art={featureArt}>{sectionIntro}</FeatureHeading> : sectionIntro) : guided && !isCustomer ? <>
        <header className={cover.desk} data-office={isAdmin ? "house" : "shift"} data-visual-intro="">
          <h4>{roleDesign?.home_title ?? (isAdmin ? "Обзор кафе" : "Моя смена")}</h4>
        </header>
        {roleDesign?.home_description && <p>{roleDesign.home_description}</p>}
        {bodyComponents}
        {!isAdmin && (has("cart") || has("orders") || has("booking")) &&
          <div className={styles.shiftLinks} role="group" aria-label="Быстрый доступ">
            {(has("cart") || has("orders")) && <button type="button" onClick={() => navigate(historyPage)}>
              <ClipboardList aria-hidden="true" />Заказы<ArrowRight aria-hidden="true" />
            </button>}
            {has("booking") && <button type="button" onClick={() => navigate("booking")}>
              <CalendarDays aria-hidden="true" />Расписание<ArrowRight aria-hidden="true" />
            </button>}
          </div>}
        {isAdmin ? <CafeOverview catalog={has("catalog")} empty={showEmptyCatalog}
          booking={has("booking")} payments={has("payments")} orders={has("cart") ? orders : undefined}
          bookings={has("booking") ? bookings : []} revenue={revenue} manageHref={manageHref} catalogHref={catalogHref}
          navigate={page => navigate(page === "cart" ? historyPage : page)} /> : <>
          {has("cart") && openOrders.length > 0 && <>
            <h5>В работе · {openOrders.length}</h5>
            <OrderList orders={openOrders} advance={advanceOrder} pay={payOrder} cancel={cancelOrder} />
          </>}
          {has("booking") && openBookings.length > 0 && <>
            <h5>Брони на сегодня</h5>
            <BookingList bookings={openBookings} pay={payBooking} finish={id => updateBooking(id, "done")} />
          </>}
          {!(has("cart") && openOrders.length) && !(has("booking") && openBookings.length) && <>
            <p>Новых задач пока нет. Заказы и брони появятся здесь.</p>
            {has("catalog") && <button type="button" className={styles.resume} onClick={() => navigate("catalog")}>
              Проверить остатки<ChevronRight aria-hidden="true" />
            </button>}
          </>}
        </>}
      </> : visualHome ? <PreviewLayout frontend={roleDesign?.frontend} spec={homeSpec} order={homeOrder} links={links} blocks={homeContent} /> : <>
        {roleDesign?.home_layout === "sections-first" && nav.length > 0 && <div className={styles.previewShortcuts}
          role="group" aria-label="Разделы на главной">
          {nav.map(module => <ModuleButton key={module.id} label={viewLabel(module)} active={false} open={() => navigate(module.id)} />)}
        </div>}
        {homeHeader}
        {bodyComponents}
        {!cafeHome && primary?.id === "catalog" && productSamples.length > 0 && <MenuSample items={productSamples} />}
        {isCustomer && primary?.id === "catalog" && project && showEmptyCatalog && <p data-visual-empty="">{emptyCatalog}</p>}
        {!isCustomer && <dl className={styles.homeFacts}>
          {has("cart") && <div><dt>{isAdmin ? "Заказы" : "Ждут выдачи"}</dt><dd>
            {isAdmin ? orders.length : openOrders.length}
          </dd></div>}
          {has("booking") && <div><dt>{preset === "cafe" ? "Брони столиков" : "Записи"}</dt>
            <dd>{isAdmin ? bookings.length : bookings.filter(booking => !booking.done).length}</dd></div>}
          {isAdmin && has("payments") && <div><dt>Оплачено</dt><dd data-visual-price="">{formatDemoPrice(revenue)}</dd></div>}
        </dl>}
        {salonOverview && (openBookings.length ? <BookingList bookings={openBookings} pay={payBooking}
          finish={id => updateBooking(id, "done")} /> : <p>Ближайших записей пока нет.</p>)}
        {role === "staff" && has("cart") && (openOrders.length > 0
          ? <OrderList orders={openOrders.slice(0, 1)} advance={advanceOrder} pay={payOrder} cancel={cafe ? cancelOrder : undefined} />
          : <p>Новые заказы появятся здесь.</p>)}
        {externalAction}
        {bookingAction}
        {cafeHome && productSamples.length > 0 && <div className={styles.cafeFeature}>
          <span className={styles.coffeeArt} aria-hidden="true" />
          <MenuSample items={productSamples} />
        </div>}
        {roleDesign?.home_layout !== "sections-first" && homeSections}
      </>}>
      {active?.id === "team" && <p data-visual-card="">Приглашения и роли сотрудников доступны в установленном приложении.</p>}
      {detail ? <div className={styles.productDetail} data-visual-card="" data-visual-detail="">
        {cafe || salon || (screenComposition && detail.photo) ? <ProductPhoto key={detail.photo} url={detail.photo} /> :
          <div className={styles.detailArt} aria-hidden="true"><Package /></div>}
        {detail.detail && <p>{detail.detail}</p>}
        <div className={styles.detailFacts}><strong data-visual-price="">{formatDemoPrice(detail.price)}</strong>
          {has("cart") && !bookable(detail) && <span data-visual-status="" data-available={canAdd(detail)}>{canAdd(detail) ? "В наличии" : "Нет в наличии"}</span>}
        </div>
        {has("cart") && !bookable(detail) && <button type="button" className={styles.previewPrimary} data-visual-primary=""
          disabled={!canAdd(detail) || (quantities[detail.id] ?? 0) >= previewQuantityLimit(detail)}
          onClick={() => { changeQuantity(detail, 1); setNotice("Добавлено в корзину."); }}>
          {cafe && canAdd(detail) ? "Добавить за " + formatDemoPrice(detail.price) : "Добавить в корзину"}<Plus aria-hidden="true" />
        </button>}
        {has("booking") && bookable(detail) && <button type="button" className={styles.previewPrimary} data-visual-primary="" onClick={() => openBooking(detail.id)}>
          Выбрать время<ArrowRight aria-hidden="true" />
        </button>}
      </div> : active?.id === "catalog" && <>
        {salon && isCustomer && openBookings.length > 0 && <button className={styles.resume} type="button"
          onClick={() => { setShowMyBookings(true); navigate("booking"); }}>
          Моя запись · {openBookings[0].time}<ChevronRight aria-hidden="true" />
        </button>}
        {guided && isCustomer && <>
          {has("cart") && openOrders.length > 0 && <button className={styles.resume} type="button" onClick={() => { navigate(historyPage); setFocusedOrder(openOrders[0].id); }}>
            <span>Заказ №{openOrders[0].id} · <span data-visual-status="">{demoOrderStatus[openOrders[0].status]}</span></span>
            <ChevronRight aria-hidden="true" />
          </button>}
          {has("booking") && <button className={styles.reserveTable} data-visual-primary=""
            type="button" onClick={() => {
              if (!openBookings.length) return openBooking();
              setShowMyBookings(true);
              navigate("booking");
            }}>
            {openBookings.length ? "Мои брони · " + openBookings[0].time : "Забронировать столик"}<CalendarDays aria-hidden="true" />
          </button>}
        </>}
        {searchEnabled && <label className={styles.demoSetting}>Поиск в каталоге
          <input type="search" value={search} placeholder="Название или описание" onChange={e => setSearch(e.target.value)} />
        </label>}
        {cafe && categories.length > 0 && <div className={styles.timeOptions} role="group" data-categories="" aria-label="Категории меню">
          {["", ...categories].map(name => <button key={name} type="button" aria-pressed={name === selectedCategory}
            data-category="" data-selected={name === selectedCategory ? "" : undefined} onClick={() => setCategory(name)}>{name || "Все"}</button>)}
        </div>}
        {menu.length > 0 && !results.length && <p data-visual-empty="">Среди загруженных позиций совпадений нет.</p>}
        {results.length > 0 && isCustomer && screen?.item_frontend
          ? <FrontendList source={phoneSource(screen.item_frontend)} columns={screen.direction?.columns} items={results} fields={item => ({
              name: <button type="button" onClick={() => showItem(item.id)}>{item.name}</button>,
              photo: item.photo && <button type="button" aria-label={item.name} onClick={() => showItem(item.id)}>
                <ProductPhoto key={item.photo} url={item.photo} />
              </button>,
              description: item.detail,
              price: <strong>{formatDemoPrice(item.price)}</strong>,
              buy: label => bookable(item) ? <button type="button" onClick={() => openBooking(item.id)}>Выбрать время</button>
                : item.stock === 0 ? <small>Нет в наличии</small>
                : catalogQuantity(item, label) ?? <small>В наличии</small>,
            })} />
          : results.length > 0 ? <ul className={`${styles.demoList} ${styles.catalogDemoList}`} data-visual-list="" data-layout={screen?.layout}>
          {results.map(item => {
            const hidden = isHidden(item);
            const isService = bookable(item);
            const status = hidden ? "Скрыто в предпросмотре" : item.stock === 0 && !isService ? "Нет в наличии" : undefined;
            const serviceAction = isCustomer && isService && <button type="button" data-visual-primary=""
              className={salon ? styles.previewPrimary : undefined} aria-label={salon ? `Выбрать время · ${item.name}` : undefined}
              onClick={() => openBooking(item.id)}>Выбрать время</button>;
            return <li key={item.id} data-visual-product="">
              {(isCustomer || cafe) && <ProductPhoto key={item.photo} url={item.photo} />}
              <span>{isCustomer ? <button type="button" className={styles.productLink} onClick={() => showItem(item.id)}>{item.name}</button>
                : <strong>{item.name}</strong>}
                {(status || item.detail) && <small data-visual-status={status ? "" : undefined}>{status ?? item.detail}</small>}
                {!serviceActionInPriceRow && serviceAction}
              </span>
              <span className={styles.demoActions}><strong data-visual-price="">{formatDemoPrice(item.price)}</strong>
                {serviceActionInPriceRow && serviceAction}
                {!isCustomer && isService && <small data-visual-status="">По записи</small>}
                {!isCustomer && !isService && item.stock !== undefined && <small>Остаток · {item.stock} шт.</small>}
                {isAdmin && <button type="button" onClick={() => setUnavailable(current => current.includes(item.id)
                  ? current.filter(id => id !== item.id) : [...current, item.id])}>{hidden ? "Показать" : "Скрыть"}</button>}
                {catalogQuantity(item)}
              </span>
            </li>;
          })}</ul> : showEmptyCatalog && (guided && isCustomer ?
          <p className={styles.menuNotice} data-visual-empty="">Меню пока пусто. Здесь появятся блюда и цены.</p> :
          <p data-visual-empty="">{emptyCatalog}</p>)}
        {catalogStatus}
      </>}
      {active?.id === "cart" && (isCustomer ? <>
        {cart.length ? <><ul className={styles.demoList}>{cart.map(item => <li key={item.id} data-visual-card="">
          <span><strong>{item.name}</strong><small data-visual-price="">{formatDemoPrice(item.price)}</small></span>
          <Quantity item={item} count={item.quantity} change={changeQuantity} />
        </li>)}</ul>
          <div className={visual.formContents} data-visual-form="">
            {cafe && <>
              <label className={styles.demoSetting}>Когда заберёте
                <input value={pickup} maxLength={64} placeholder="По готовности" onChange={e => setPickup(e.target.value)} />
              </label>
              <p>Укажите пожелание по времени. Дождитесь статуса «Готов к выдаче».</p>
              <label className={styles.demoSetting}>Комментарий
                <input value={comment} maxLength={300} placeholder="Необязательно" onChange={e => setComment(e.target.value)} />
              </label>
            </>}
            <button className={styles.previewPrimary} type="button" data-visual-primary="" data-visual-form-action="" onClick={placeOrder}>
              {cafe ? "Заказать за" : "Оформить заказ"} <strong data-visual-price="">{formatDemoPrice(subtotal)}</strong></button>
          </div></>
          : !(cafe && !has("orders") && orders.length) && <p data-visual-empty="">Корзина пока пуста. Добавьте товар в каталоге.</p>}
        {cafe && <button type="button" className={styles.previewSecondary} onClick={() => navigate(landing === "catalog" ? "home" : "catalog")}>
          <ArrowLeft aria-hidden="true" />Вернуться в меню
        </button>}
        {cafe && !has("orders") && !!orders.length && history}
      </> : <OrderList orders={isAdmin ? orders : openOrders} advance={advanceOrder} pay={payOrder} cancel={cafe ? cancelOrder : undefined} />)}
      {active?.id === "orders" && history}
      {active?.id === "booking" && <>
        {isAdmin && <label className={styles.demoSetting}><input type="checkbox" checked={!dayClosed}
          onChange={event => setDayClosed(!event.target.checked)} /> Принимать записи на сегодня</label>}
        {isCustomer && <PreviewReservation cafe={cafe} mine={showMyBookings}
          setMine={setShowMyBookings} bookings={bookings} closed={dayClosed} service={service}
          schedule={bookingSchedule} sharedSchedule={salon}
          guests={bookingDraft.guests} selectGuests={guests => setBookingDraft(current => ({ ...current, guests }))}
          slot={bookingTime} selectSlot={time => setBookingDraft(current => ({ ...current, serviceId: service?.id, time }))}
          ready={(!needsService || !!service) && !(has("catalog") && !cafe && !service && (catalog?.pending || catalog?.failed))}
          reserve={reserve} pay={payBooking} move={moveBooking} cancel={id => updateBooking(id, "cancelled")}>
          {has("catalog") && <>
            {!!services.length && <div className={styles.serviceChoices} role="group" aria-label="Что забронировать">
              {cafe && <button type="button" aria-pressed={!service} onClick={() => chooseService()}>Столик</button>}
              {services.map(item => <button type="button" key={item.id} aria-pressed={service === item}
                onClick={() => chooseService(item.id)}>{item.name}<strong data-visual-price="">{formatDemoPrice(item.price)}</strong></button>)}
            </div>}
            {needsService && !service && (services.length ? <p>Выберите услугу, чтобы увидеть время.</p> :
              !catalog?.failed && !catalog?.pending && !catalog?.more && <p>Пока нет доступных услуг для записи.</p>)}
            {catalogStatus}
          </>}
        </PreviewReservation>}
        {!isCustomer && bookings.length > 0 && <BookingList bookings={bookings} pay={payBooking}
          cancel={isAdmin ? id => updateBooking(id, "cancelled") : undefined}
          finish={id => updateBooking(id, "done")} />}
        {!isCustomer && !bookings.length && <div className={styles.freeSchedule} data-visual-card="">
          <CalendarDays aria-hidden="true" />
          <strong>Ближайших записей нет</strong>
          <p>Подтвердите запись на экране клиента. Здесь появятся время визита и услуга.</p>
          {has("catalog") && <button type="button" className={styles.previewSecondary} onClick={() => navigate("catalog")}>
            {salon ? "Посмотреть услуги" : "Перейти в каталог"}<ChevronRight aria-hidden="true" />
          </button>}
        </div>}
      </>}
      {active?.id === "payments" && <>
        {isAdmin && <p>{composition.selectedIntegrations.some(integration => integration.id === "yookassa")
          ? "Выбрана ЮKassa. Для реальных платежей нужны настройки магазина." : "Подключение онлайн-оплаты можно выбрать в интеграциях."}</p>}
        <SheetFilters label="Статус оплаты" options={["Все", "К оплате", "Оплачено"]}
          value={paymentFilter} select={setPaymentFilter} />
        {filteredReceipts.length ? <ul className={styles.demoList}>{filteredReceipts.map(entry => <li key={`${entry.kind}:${entry.id}`} data-visual-card="">
          <span><strong>{entry.kind === "order" ? `Заказ №${entry.id}` : entry.name}</strong><small data-visual-status="">{entry.paid ? "Оплачен" : "Ожидает оплаты"}</small></span>
          <span className={styles.demoActions}><strong data-visual-price="">{formatDemoPrice(entry.total)}</strong>{isCustomer && !entry.paid && entry.total > 0
            && <button type="button" data-visual-primary="" onClick={() => markPaid(entry.kind, entry.id)}>Демо-оплата</button>}</span></li>)}</ul>
          : <p>{receipts.length ? "Таких платежей пока нет." : "Платёж появится после тестового заказа или записи."}</p>}
      </>}
      {active?.id === "analytics" && <>
        {showActivity && <dl className={styles.previewStats}>
          {has("cart") && <div data-visual-card=""><dt>{isCustomer ? "Мои заказы" : "Заказы за смену"}</dt><dd>{orders.filter(order => order.status !== "cancelled").length}</dd></div>}
          {has("booking") && <div data-visual-card=""><dt>{isCustomer ? "Мои записи" : "Записи за смену"}</dt><dd>{bookings.filter(booking => !booking.cancelled).length}</dd></div>}
          {has("payments") && <div data-visual-card=""><dt>{isCustomer ? "Мои оплаты" : "Оплачено за смену"}</dt><dd data-visual-price="">{formatDemoPrice(revenue)}</dd></div>}
        </dl>}
        {has("cart") && <OrderBreakdown counts={[
          orders.filter(order => order.status === "accepted").length,
          orders.filter(order => order.status === "ready").length,
          orders.filter(order => order.status === "completed").length,
        ]} />}
        {showInventory && <section className={styles.freeSchedule} data-visual-card="">
          <strong>Каталог сейчас</strong>
          <p>Сводка по остаткам и скрытым позициям доступна в приложении.</p>
          <button className={styles.previewSecondary} type="button" onClick={() => navigate("catalog")}>
            Открыть каталог в превью<ChevronRight aria-hidden="true" />
          </button>
        </section>}
        {!showActivity && !showInventory && <p>Показатели появятся после подключения модулей с заказами, записями или оплатой.</p>}
      </>}
      {active?.id === "assistant" && (isCustomer ? <PreviewChat role={assistantRole} /> : <>
        {isAdmin && <>
          <label className={styles.demoSetting} data-visual-card="">Роль помощника<input value={assistantRole}
            onChange={event => setAssistantRole(event.target.value)} maxLength={180} /></label>
          <p>После установки владелец выбирает провайдера, добавляет ключ и задаёт инструкцию для ответов.</p>
        </>}
        <section className={styles.freeSchedule} data-visual-card="">
          <strong>Вопросы клиентов</strong>
          <p>Ответы доступны в приложении при выданном доступе. Переписка клиентов в превью не показывается.</p>
        </section>
      </>)}
      {active?.addon && <AddonPreview id={active.id} role={role} demo={business.addons}
        has={has} navigate={navigate} screen={screen} switchRequests={switchRequests} />}
      {notice && <p className={styles.demoNotice} role="status" data-visual-status=""><Check aria-hidden="true" />{notice}</p>}
      </ScreenContent>
    </div>}
    <footer>
    {showBasket && <div className={styles.basketBar}><button type="button" className={styles.previewPrimary} data-visual-primary=""
      onClick={() => navigate("cart")}>
      <ShoppingBag aria-hidden="true" />Корзина · {count} шт. <strong data-visual-price="">{formatDemoPrice(subtotal)}</strong>
    </button></div>}
      {!topNavigation && navigation}
    </footer>
  </div>;
  return <PreviewPhone device={phoneDevice} palette={phonePalette} measure={Boolean(review?.measure)}>
    {display}
  </PreviewPhone>;
}

function PreviewChat({ role }: { role: string }) {
  const [draft, setDraft] = useState("");
  const [messages, setMessages] = useState<string[]>([]);
  return <section className={styles.previewChat} data-visual-card="" aria-label="Пример чата">
    <strong>{role}</strong>
    <small>Демонстрация без обращения к ИИ. Ответы появятся после подключения помощника.</small>
    <div role="log" aria-label="Переписка">{messages.map((message, index) =>
      <p key={index}>{message}</p>)}</div>
    <form onSubmit={event => {
      event.preventDefault();
      if (!draft.trim()) return;
      setMessages(current => [...current, draft.trim()]);
      setDraft("");
    }}>
      <label>Сообщение<textarea rows={2} maxLength={2000} value={draft}
        onChange={event => setDraft(event.target.value)} placeholder="Напишите вопрос" /></label>
      <button className={styles.previewPrimary} type="submit" data-visual-primary="" disabled={!draft.trim()}>Отправить в примере</button>
    </form>
  </section>;
}

function SheetFilters({ label, options, value, select }: {
  label: string; options: string[]; value: string; select: (value: string) => void;
}) {
  return <div className={styles.timeOptions} role="group" aria-label={label}>
    {options.map(option => <button key={option} type="button" aria-pressed={option === value}
      onClick={() => select(option)}>{option}</button>)}
  </div>;
}

function DockButton({ icon: Icon, label, active, open }: {
  icon: typeof Package; label: string; active: boolean; open: () => void;
}) {
  return <button type="button" title={label} aria-pressed={active} onClick={open}>
    <Icon aria-hidden="true" /><span>{compactDockLabel(label)}</span>
  </button>;
}

function ModuleButton({ label, active, open }: { label: string; active: boolean; open: () => void }) {
  return <button type="button" aria-pressed={active} onClick={open}>{label}</button>;
}

function MenuSample({ items }: { items: DemoItem[] }) {
  return <ul className={styles.menuSample}>{items.map(item =>
    <li key={item.id}><strong>{item.name}</strong><span data-visual-price="">{formatDemoPrice(item.price)}</span></li>
  )}</ul>;
}

function ProductPhoto({ url }: { url?: string }) {
  const [failed, setFailed] = useState(false);
  if (!url || failed) return null;
  try {
    const image = new URL(url);
    if (image.protocol !== "https:" || image.username || image.password) return null;
  } catch {
    return null;
  }
  // External merchant photos have arbitrary hosts. Fetch directly without forwarding the studio URL.
  // eslint-disable-next-line @next/next/no-img-element
  return <img className={styles.productPhoto} src={url} alt="" loading="lazy" referrerPolicy="no-referrer"
    onError={() => setFailed(true)} />;
}
