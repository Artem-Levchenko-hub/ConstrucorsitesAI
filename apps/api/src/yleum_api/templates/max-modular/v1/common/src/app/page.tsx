import type { ReactNode } from "react";
import { ModuleSheet } from "./ModuleSheet";
import cover from "./module-sheet.module.css";
import { MemberProfile, MoreSections } from "@/lib/modular/controls";
import {
  ArrowRight, BarChart3, Bell, Calculator, CalendarDays, ChevronRight, ClipboardList, CreditCard, FileText,
  Ellipsis, House, MessageCircle, Package, ShoppingBag, Coffee, Sparkles, UsersRound,
} from "lucide-react";
import { getYleumServerAppConfig } from "@/lib/omnia/catalog-server";
import { resolveModuleActor, type ModuleViewProps } from "@/lib/modular/actor";
import { arrangeNavigation, readRoleDesign, type RoleDesign } from "@/lib/modular/interface";
import {
  ActionArt, Artwork, compactDockLabel, directionProps, FeatureHeading, hasVisualHome, orderedHomeBlocks, orderedScreenBlocks,
  type HomeBlock, type ScreenBlock, VisualCards, VisualComponents,
} from "@/lib/modular/interface-visual";
import { FrontendDock } from "@/lib/modular/frontend-dock";
import { ReactFrontend } from "@/lib/modular/react-frontend";
import { LayoutLink, renderLayout, type LayoutBindings } from "@/lib/modular/json-layout";
import visual from "@/lib/modular/interface-visual.module.css";
import { FormDesignProvider } from "@/lib/modular/form-design-context";
import interfaceSource from "@/lib/modular/interface.json";
import { activeSection, appNavigation, sectionHref, type Destination, type Section } from "@/lib/modular/navigation";
import installed from "@/lib/modular/composition.json";
import { CafePlace } from "@/lib/modular/cafe-place";
import { AdminLinkForm, IncomingInvite, JoinForm } from "@/lib/modular/invitations";
import { linkableMaxId, publishedIdentity } from "@/lib/modular/live-management/store";
import { ClientLink, Clients } from "@/lib/modular/clients";
import { ModuleTeam } from "@/lib/modular/team";
import { CafeTasks, ModuleViews } from "@/lib/modular/views";
import { resolveAppearance } from "@/lib/modular/appearance";
import layoutStyles from "@/lib/modular/json-layout.module.css";
import styles from "./module-app.module.css";

export const dynamic = "force-dynamic";

const roleLabel = { customer: "MAX", staff: "Сотрудник", admin: "Администратор" };

const icons = {
  home: House, catalog: Package, cart: ShoppingBag, orders: ClipboardList, booking: CalendarDays,
  payments: CreditCard, analytics: BarChart3, assistant: MessageCircle, team: UsersRound,
  forms: ClipboardList, calculator: Calculator, requests: ClipboardList, documents: FileText,
  resources: CalendarDays, ai_tasks: Sparkles, reminders: Bell,
};

// Use document navigation for section changes. A discarded router response
// in the embedded app can otherwise leave the previous section selected.
function NavigationLink({ entry, active, compact }: { entry: Destination; active: Section; compact?: boolean }) {
  const Icon = entry.id === "home" && entry.label === "Столики" ? CalendarDays : icons[entry.id];
  const label = compact ? compactDockLabel(entry.label) : entry.label;
  return <a href={sectionHref(entry.id)} aria-current={active === entry.id ? "page" : undefined}
    title={label !== entry.label ? entry.label : undefined}>
    <Icon aria-hidden="true" /><span>{label}</span>
  </a>;
}

function AppNavigation({ entries, active, source, start }: {
  entries: Destination[]; active: Section; source?: RoleDesign["navigation_frontend"]; start?: Section;
}) {
  const visible = entries.length <= 5 ? entries.length : 4;
  const overflow = entries.slice(visible);
  return <>
    <nav className={styles.sideNav} data-visual-navigation="" aria-label="Разделы приложения">
      {entries.map(entry => <NavigationLink key={entry.id} entry={entry} active={active} />)}
    </nav>
    <nav className={styles.dock} data-visual-navigation="" aria-label="Разделы приложения">
      {source ? <FrontendDock source={source} active={active === start ? "home" : active}
        home={sectionHref("home")} entries={entries.filter(entry => entry.id !== "home").map(entry => ({
          id: entry.id, label: entry.label, href: sectionHref(entry.id),
        }))} /> : <>
      {entries.slice(0, visible).map(entry => <NavigationLink key={entry.id} entry={entry} active={active} compact />)}
      {overflow.length > 0 && <div key={active} className={styles.more} data-current={overflow.some(entry => entry.id === active)}>
        <MoreSections icon={<Ellipsis aria-hidden="true" />} items={entries.map((entry, index) => ({
          ...entry, pinned: index < visible, link: <NavigationLink entry={entry} active={active} />,
        }))} />
      </div>}
      </>}
    </nav>
  </>;
}

// Merge the landing tab only in navigation. Existing bookmarks and action
// redirects still resolve against the full set of installed routes.
type Landing = "catalog" | "booking" | undefined;

function cafeLanding(entries: Destination[]): Landing {
  if (entries.some(entry => entry.id === "catalog")) return "catalog";
  return entries.some(entry => entry.id === "booking") ? "booking" : undefined;
}

function cafeNavigation(entries: Destination[], role: ModuleViewProps["actor"]["role"], landing: Landing) {
  const home = { customer: "Главная", staff: "Смена", admin: "Обзор" };
  const landingLabels = { catalog: "Меню", booking: "Столики" };
  return entries.filter(entry => entry.id !== landing).map(entry => {
    if (entry.id === "home") return { ...entry, label: landing ? landingLabels[landing] : home[role] };
    if (entry.id === "orders" && role === "staff") return { ...entry, label: "Выдача" };
    if (entry.id === "booking" && role !== "admin") return { ...entry, label: role === "staff" ? "Брони" : "Столики" };
    return entry;
  });
}

function catalogPresentation(screen: RoleDesign["screens"][string] | undefined) {
  return { item_frontend: screen?.item_frontend, direction: screen?.direction };
}

function CafeHome({ actor, query, entries, design, components }: ModuleViewProps & {
  entries: Destination[]; design: RoleDesign; components?: RoleDesign["components"];
}) {
  const has = (id: Section) => entries.some(entry => entry.id === id);
  const customer = actor.role === "customer";
  const admin = actor.role === "admin";
  const menu = customer && has("catalog");
  const compact = { compact: "home" };
  const booking = has("booking") && <ModuleViews actor={actor} section="booking" query={customer && !menu ? query : compact} />;
  const title = design.home_title ?? (customer ? null : admin ? "Обзор кафе" : "Моя смена");
  const fallback = !has("catalog") && !has("booking") && !has("orders") && !has("cart");
  return <div className={styles.cafeHome} data-home-layout={design.home_layout}>
    {title && (customer ? <h1 className={styles.workTitle}>{title}</h1> :
      <header className={cover.desk} data-office={admin ? "house" : "shift"} data-visual-intro="">
        <h1>{title}</h1>
      </header>)}
    {design.home_description && <p>{design.home_description}</p>}
    <VisualComponents items={components} slot="body" />
    <CafeTasks actor={actor} query={query} />
    {admin && <CafePlace edit status={query.place} />}
    {booking}
    {admin && has("analytics") && <ModuleViews actor={actor} query={compact} section="analytics" />}
    {menu && <ModuleViews actor={actor} query={query} section="catalog" catalogPage={catalogPresentation(design.screens.catalog)} />}
    {admin && <a href={sectionHref("team")} className={styles.teamLink}>
      <UsersRound aria-hidden="true" size={20} />Команда и доступы<ChevronRight aria-hidden="true" size={18} />
    </a>}
    {fallback && has("assistant") && <ModuleViews actor={actor} query={query} section="assistant" />}
    {fallback && !admin && !has("assistant") && has("analytics") && <ModuleViews actor={actor} query={query} section="analytics" />}
    {!customer && !admin && has("catalog") && !has("orders") && !has("cart") && !booking &&
      <ModuleViews actor={actor} query={query} section="catalog" catalogPage={catalogPresentation(design.screens.catalog)} />}
  </div>;
}

function destinationsFor(entries: Destination[]) {
  return (section: string) => {
    const target = entries.find(entry => entry.id !== "home" && entry.id === section);
    return target ? sectionHref(target.id) : undefined;
  };
}

function layoutBindings(
  entries: Destination[], blocks: Partial<Record<HomeBlock | ScreenBlock, ReactNode>>,
): LayoutBindings {
  return {
    Slot: ({ props }) => <>{blocks[props.name]}</>,
    Link: ({ props, children }) => {
      const href = destinationsFor(entries)(props.section);
      return href ? <LayoutLink {...props} href={href}>{children}</LayoutLink> : null;
    },
  };
}

function AppHome({ actor, query, entries, name, preset, design }: ModuleViewProps & {
  entries: Destination[]; name: string; preset: typeof installed.composition.preset; design: RoleDesign;
}) {
  const customer = actor.role === "customer";
  const cafe = preset === "cafe";
  const beauty = preset === "beauty";
  const available = entries.slice(1);
  const priorities: Section[] = customer ? ["catalog", "booking", "assistant"] : actor.role === "staff"
    ? ["orders", "cart", "booking", "catalog"] : ["analytics", "orders", "booking"];
  const primary = [design.primary, ...priorities]
    .map(id => available.find(entry => entry.id === id)).find(Boolean) ?? available[0];
  const featured = primary?.id;
  const autoBooking = !design.frontend && !design.spec && !design.home_cards?.some(card => card.section === "booking");
  const booking = autoBooking && customer && featured !== "booking" && available.some(entry => entry.id === "booking");
  const sectionsFirst = design.home_layout === "sections-first";
  const shortcuts = customer && sectionsFirst ? available
    : available.filter(entry => entry.id !== featured && (!booking || entry.id !== "booking"));
  const catalogTitle = cafe ? "Загляните в меню" : beauty ? "Услуги" : "Каталог";
  const customerTitle = featured === "catalog" ? catalogTitle
    : featured === "booking" ? "Запись онлайн" : name;
  const homeTitle = design.home_title ?? (customer ? customerTitle : entries[0].label);
  const catalogAction = cafe ? "Посмотреть меню" : beauty ? "Посмотреть услуги" : "Открыть каталог";
  const defaultAction = customer && featured === "catalog" ? catalogAction
    : customer && featured === "booking" ? "Выбрать время" : primary?.label;
  const primaryLabel = design.primary_label ?? defaultAction;
  const primaryArt = design.primary_art;
  const separateAction = Boolean(design.frontend || design.spec || design.home_blocks?.includes("action"));
  const primaryAction = primary && (customer || design.primary || primaryArt || separateAction) &&
    <a className={primaryArt ? visual.actionControl : styles.primary} href={sectionHref(primary.id)} data-visual-primary="">
      {primaryArt ? <ActionArt art={primaryArt} label={primaryLabel} />
        : <>{primaryLabel}{customer && <ArrowRight aria-hidden="true" size={16} />}</>}
    </a>;
  const embeddedAction = !separateAction && primaryAction;
  const bookingAction = primaryAction && booking && <a className={styles.secondary} href={sectionHref("booking")}>
    {cafe ? "Забронировать столик" : "Выбрать время"}
  </a>;
  const description = design.home_description ?? (booking && cafe && featured === "catalog"
    ? "Посмотрите меню или выберите свободное время для столика."
    : featured === "catalog" && customer && beauty ? "Посмотрите услуги и выберите подходящую." : null);

  const intro = customer ? <header key="intro" className={styles.hero} data-visual-intro="" data-home-block="intro">
      <div>
        <h1>{homeTitle}</h1>
        {description && <p>{description}</p>}
        {(embeddedAction || bookingAction) && <div className={styles.heroActions}>
          {embeddedAction}
          {bookingAction}
        </div>}
      </div>
      {cafe && !design.frontend && !design.spec && featured === "catalog" && !primaryArt && <span className={styles.heroCoffee} aria-hidden="true" />}
    </header> : <header key="intro" className={styles.workIntro} data-visual-intro="" data-home-block="intro">
      <h1 className={styles.workTitle}>{homeTitle}</h1>
      {description && <p>{description}</p>}
      {embeddedAction}
    </header>;
  const links = shortcuts.length > 0 && <section className={styles.shortcuts} aria-labelledby="shortcuts-title">
      <h2 id="shortcuts-title">{customer ? "Ещё в приложении" : "Рабочие разделы"}</h2>
      <div>{shortcuts.map(entry => {
        const Icon = icons[entry.id];
        return <a key={entry.id} href={sectionHref(entry.id)}>
          <Icon aria-hidden="true" /><span>{entry.label}</span><ChevronRight aria-hidden="true" />
        </a>;
      })}</div>
    </section>;

  const lead = design.components?.some(item => item.slot === "body") ? <div key="intro" data-home-block="intro">
    {intro}
    <VisualComponents items={design.components} slot="body" />
  </div> : intro;
  if (hasVisualHome(design)) {
    const cards = (design.home_cards ?? []).filter(card => available.some(entry => entry.id === card.section));
    const blocks = {
      action: primaryAction,
      artwork: design.home_artwork && <Artwork art={design.home_artwork} />,
      cards: cards.length > 0 && <VisualCards cards={cards}
        render={(card, content) => <a href={sectionHref(card.section)}>{content}</a>} />,
      sections: links,
    };
    const content: Partial<Record<HomeBlock, ReactNode>> = { intro: lead };
    for (const [name, block] of Object.entries(blocks)) {
      if (block) content[name as HomeBlock] = <div data-home-block={name}>{block}</div>;
    }
    const order = orderedHomeBlocks(design.home_blocks, Boolean(primaryArt && sectionsFirst));
    return <div className={styles.homeLayout} data-home-layout={design.home_layout}>
      {design.frontend
        ? <ReactFrontend source={design.frontend} blocks={content} destination={destinationsFor(entries)} />
        : renderLayout(design.spec ?? null, order, layoutBindings(entries, content))}
      {!customer && featured && featured !== "team" &&
        <ModuleViews actor={actor} query={query} section={featured} />}
    </div>;
  }

  return <div className={styles.homeLayout} data-home-layout={design.home_layout}>
    {sectionsFirst && links}
    {lead}
    {!customer && featured && featured !== "team" &&
      <ModuleViews actor={actor} query={query} section={featured} />}
    {!sectionsFirst && links}
  </div>;
}

type Props = { searchParams: Promise<ModuleViewProps["query"]> };

export default async function ModuleAppPage({ searchParams }: Props) {
  const actor = await resolveModuleActor();
  if (!actor) return <main className={styles.main} style={resolveAppearance("").style}><p>Откройте приложение в MAX.</p></main>;

  const [query, { config }] = await Promise.all([searchParams, getYleumServerAppConfig()]);
  const cafe = installed.composition.preset === "cafe";
  const salon = installed.composition.preset === "beauty";
  const destinations = appNavigation(installed.install_order, actor.role, cafe);
  const savedDesign = readRoleDesign(interfaceSource, actor.role);
  const directLanding = actor.role === "customer" && savedDesign.home_layout === "direct"
    ? destinations.find(entry => entry.id !== "home" && entry.id === savedDesign.primary) : undefined;
  const design = savedDesign.home_layout === "direct" && !directLanding
    ? { ...savedDesign, home_layout: "standard" as const } : savedDesign;
  // Explicit owner layouts keep their chosen landing action and section order.
  const taskHome = cafe && !design.primary && !hasVisualHome(design) && design.home_layout !== "sections-first";

  const preferred: RoleDesign["navigation"] = actor.role === "customer" ? ["booking", "cart", "orders"] : ["orders", "booking", "catalog"];
  const entries = arrangeNavigation(destinations,
    taskHome ? [...design.navigation, ...preferred] : design.navigation).map(entry => {
      const label = entry.id === "home" ? null : design.screens[entry.id]?.nav_label;
      return label ? { ...entry, label } : entry;
    });
  const landing = taskHome && actor.role === "customer" ? cafeLanding(entries) : undefined;
  const salonDefault = salon && !design.primary && !design.primary_label && !design.home_title &&
    !design.home_description && !hasVisualHome(design) && design.home_layout !== "sections-first";
  const salonStart = salonDefault && actor.role !== "admin"
    ? entries.find(item => item.id === (actor.role === "customer" ? "catalog" : "booking")) : undefined;
  const start = directLanding ?? salonStart;
  const tabs = start ? [start, ...entries.filter(item => item.id !== start.id && item.id !== "home")]
    .map(item => salon && item.id === "catalog" ? { ...item, label: "Услуги" } : item)
    : taskHome ? cafeNavigation(entries, actor.role, landing) : entries;
  const salonOverview = salonDefault && actor.role === "admin" && entries.some(item => item.id === "booking");
  const requested = activeSection(query, entries);
  const section = requested === "home" && start ? start.id : requested;
  const entry = entries.find(({ id }) => id === section);
  const has = (id: Section) => entries.some(item => item.id === id);
  const inlineSection = taskHome && actor.role !== "admin" && !landing && !has("cart") && !has("booking")
    ? has("catalog") ? "catalog" : has("assistant") ? "assistant" : has("analytics") ? "analytics" : undefined
    : undefined;
  const firstSection = landing ?? inlineSection ?? start?.id;
  const screenId = section === "home" && firstSection ? firstSection : section;
  const productDetail = actor.role === "customer" && screenId === "catalog" && typeof query.item === "string";
  const screenDesign = design.screens[screenId];
  const screen = productDetail ? undefined : screenDesign;
  const sheet = actor.role === "customer" && !productDetail && screenId !== "home" && screenId !== "team"
    ? screenId : undefined;
  const appearance = resolveAppearance(config.brand_colors, Boolean(sheet));
  const direction = directionProps(design.direction, screenDesign?.direction, appearance.style);
  const landingActive = section === "home" || section === firstSection;
  const components = productDetail ? undefined : [
    ...(landingActive ? design.components ?? [] : []), ...(screen?.components ?? []),
  ];
  const screenPlan = screen?.frontend || screen?.spec || screen?.screen_blocks?.length;
  const top = <VisualComponents items={components} slot="top" />;
  const body = <VisualComponents items={components} slot="body" />;
  const bottom = <VisualComponents items={components} slot="bottom" />;
  const featureArt = (sheet === "catalog" || sheet === "booking") && !screenPlan &&
    (screen?.direction?.composition ?? design.direction?.composition) ? screen?.artwork : undefined;
  const artwork = screen?.artwork && !featureArt && <Artwork art={screen.artwork} />;
  // Both a table selection and a catalog service use the service query parameter.
  const bookingLabel = typeof query.service === "string" && query.service.trim() ? "Бронирование" : "Бронь столика";
  const heading = salon && (sheet === "catalog" || sheet === "booking") ? <div className={styles.serviceHeading} data-visual-intro="">
    <h1>{screen?.title || (sheet === "catalog" ? "Услуги" : "Запись")}</h1>
    {screen?.description && <p>{screen.description}</p>}
  </div> : sheet ? <ModuleSheet id={sheet} title={screen?.title} description={screen?.description}
    label={cafe && sheet === "catalog" ? "Меню" : cafe && sheet === "booking" ? bookingLabel : entry?.label} />
    : section === "home" || section === "catalog" ? null
    : screen?.title || screen?.description ? <header className={styles.screenIntro}>
      <h1 className={styles.workTitle}>{screen.title ?? entry?.label}</h1>
      {screen.description && <p>{screen.description}</p>}
    </header> : <h1 className={styles.srOnly}>{entry?.label}</h1>;
  const intro = featureArt ? <FeatureHeading art={featureArt}>{heading}</FeatureHeading> : heading;
  const place = <>
    {cafe && actor.role === "customer" && <CafePlace edit={false} />}
    {cafe && actor.role === "admin" && !taskHome && section === "home" && <CafePlace edit status={query.place} />}
  </>;
  const formOrder = actor.role === "customer" && (section === "forms" || section === "calculator")
    ? { blocks: screen?.form_blocks, fields: screen?.field_order } : null;
  const work = section === "home" && salonOverview ? <div className={styles.homeLayout}>
    <div className={styles.serviceHeading} data-visual-intro=""><h1>Сегодня</h1></div>
    {body}
    <ModuleViews actor={actor} section="booking" query={{ compact: "home" }} />
    {entries.some(item => item.id === "analytics") && <ModuleViews actor={actor} section="analytics" query={{ compact: "home" }} />}
  </div> : section === "home" && taskHome ? <CafeHome actor={actor} query={query} entries={entries} design={design}
    components={sheet || screenPlan ? undefined : components} />
    : section === "home" ? <AppHome actor={actor} query={query} entries={entries} name={config.app_name} preset={installed.composition.preset} design={design} />
    : section === "catalog" ? <ModuleViews actor={actor} query={query} section={section} catalogPage={sheet ? catalogPresentation(screen) : screen ?? {}} />
    : section === "team" ? query.clients === "1" ? <Clients actor={actor} query={query} /> : <>
      {actor.role === "admin" && <ClientLink />}
      <ModuleTeam actor={actor} status={query.team} page={query.page} />
    </> : <FormDesignProvider steps={screen?.form_steps ?? null} order={formOrder}>
      <ModuleViews actor={actor} query={query} section={section} />
    </FormDesignProvider>;
  const blocks: Record<ScreenBlock, ReactNode> = { top, intro, body, artwork, module: <>{place}{work}</>, bottom };
  const order = orderedScreenBlocks(screen?.screen_blocks);
  if (!screenPlan) {
    // Preserve the original placement of the cafe address and the dashboard's own header.
    blocks.intro = <>{sheet && intro}{(sheet || section === "catalog") && body}</>;
    blocks.body = null;
    blocks.module = <>{place}{!sheet && section !== "home" && section !== "catalog" && <>{intro}{body}</>}{work}</>;
  }
  return <div className={`${styles.main} ${visual.surface} ${layoutStyles.shell}`} data-sheet={sheet} data-salon={salon}
    data-dock={design.navigation_position}
    {...direction}
    data-visual-style={design.visual_style ?? undefined}
    data-custom-colors={appearance.customColors} data-custom-font={appearance.customFont}
    data-module-palette={appearance.paletteId} data-module-typography={appearance.typographyId}
    style={{ ...appearance.style, ...direction.style }} data-role={actor.role} data-cafe={cafe}>
    {appearance.stylesheet && <link rel="stylesheet" href={appearance.stylesheet} />}
    <div className={styles.shell}>
      <header className={styles.brand} data-visual-chrome="">
        <a href="/">{cafe ? <Coffee aria-hidden="true" /> : <Sparkles aria-hidden="true" />}{config.app_name}</a>
        {actor.id === "preview" ? <span>{roleLabel[actor.role]}</span> :
          <MemberProfile id={actor.id} role={actor.role === "customer" ? "Клиент" : roleLabel[actor.role]}
            {...{ desktop: "desktop" in actor && actor.desktop === true,
              canPair: actor.role === "admin" && linkableMaxId(actor.id) && publishedIdentity() !== null }}>
            {linkableMaxId(actor.id) && publishedIdentity() !== null && !("desktop" in actor && actor.desktop) && <AdminLinkForm/>}
            {actor.role === "customer" && <JoinForm/>}
          </MemberProfile>}
      </header>
      <AppNavigation entries={tabs} active={section === landing ? "home" : section}
        start={start?.id} source={design.navigation_frontend} />
      <main className={styles.content} id="module-content" data-visual-content={screenId}
        data-home-layout={directLanding?.id === screenId ? "direct" : undefined}
        data-visual-detail={productDetail ? "" : undefined}
        data-visual-work-section={salon && actor.role === "staff" && section === "booking" &&
          !screen?.title && !screen?.description ? "" : undefined}
        data-screen-layout={screen?.layout ?? undefined}>
        {query.admission === "closed" && <p role="status">Приём новых заказов и записей временно закрыт. Уже оформленные остаются в приложении.</p>}
        {query.admission === "unavailable" && <p role="status">Сейчас не удалось подтвердить оформление. Попробуйте ещё раз. Данные не изменились.</p>}
        {actor.role === "customer" && <IncomingInvite/>}
        {screen?.frontend
          ? <ReactFrontend source={screen.frontend} blocks={blocks} destination={destinationsFor(entries)} />
          : renderLayout(screen?.spec ?? null, order, layoutBindings(entries, blocks))}
      </main>
    </div>
  </div>;
}
