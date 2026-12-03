import type { CSSProperties } from "react";
import Link from "next/link";
import {
  ArrowRight, BarChart3, CalendarDays, ChevronRight, ClipboardList, CreditCard,
  Ellipsis, House, MessageCircle, Package, ShoppingBag, Sparkles, UsersRound,
} from "lucide-react";
import { z } from "zod";
import { getYleumServerAppConfig } from "@/lib/omnia/catalog-server";
import { resolveModuleActor, type ModuleViewProps } from "@/lib/modular/actor";
import { arrangeNavigation, readRoleDesign, type RoleDesign } from "@/lib/modular/interface";
import interfaceSource from "@/lib/modular/interface.json";
import { activeSection, appNavigation, sectionHref, type Destination, type Section } from "@/lib/modular/navigation";
import installed from "@/lib/modular/composition.json";
import { ModuleTeam } from "@/lib/modular/team";
import { ModuleViews } from "@/lib/modular/views";
import theme from "@/lib/modular/theme.json";
import styles from "./module-app.module.css";

export const dynamic = "force-dynamic";

const themePrefix = "module-theme:v1:";
const hex = z.string().regex(/^#[0-9a-f]{6}$/i);
const themeFields = z.object({ accent: hex, surface: hex, radius: z.union([z.literal(4), z.literal(8), z.literal(12), z.literal(16), z.literal(20)]), font: z.enum(["system", "sans", "serif"]) }).strict();

function colorStyle(saved: string): CSSProperties {
  let colors = theme;
  if (saved.startsWith(themePrefix)) {
    try {
      const current = themeFields.safeParse(JSON.parse(saved.slice(themePrefix.length)));
      if (current.success) colors = current.data;
    } catch { /* Older settings need no migration. */ }
  }
  return {
    "--module-accent": colors.accent,
    "--module-surface": colors.surface,
    "--module-radius": `${colors.radius}px`,
    "--module-heading": colors.font === "serif" ? "Georgia, serif" : colors.font === "sans" ? "Arial, sans-serif" : "system-ui, sans-serif",
  } as CSSProperties;
}

const roleLabel = { customer: "MAX", staff: "Сотрудник", admin: "Администратор" };

const icons = {
  home: House, catalog: Package, cart: ShoppingBag, orders: ClipboardList, booking: CalendarDays,
  payments: CreditCard, analytics: BarChart3, assistant: MessageCircle, team: UsersRound,
};

function NavigationLink({ entry, active }: { entry: Destination; active: Section }) {
  const Icon = icons[entry.id];
  return <Link href={sectionHref(entry.id)} prefetch={false} aria-current={active === entry.id ? "page" : undefined}>
    <Icon aria-hidden="true" /><span>{entry.label}</span>
  </Link>;
}

function AppNavigation({ entries, active }: { entries: Destination[]; active: Section }) {
  const overflow = entries.slice(3);
  return <>
    <nav className={styles.sideNav} aria-label="Разделы приложения">
      {entries.map(entry => <NavigationLink key={entry.id} entry={entry} active={active} />)}
    </nav>
    <nav className={styles.dock} aria-label="Разделы приложения">
      {entries.slice(0, 3).map(entry => <NavigationLink key={entry.id} entry={entry} active={active} />)}
      {overflow.length > 0 && <details key={active} className={styles.more} data-current={overflow.some(entry => entry.id === active)}>
        <summary><Ellipsis aria-hidden="true" /><span>Ещё</span></summary>
        <div>{overflow.map(entry => <NavigationLink key={entry.id} entry={entry} active={active} />)}</div>
      </details>}
    </nav>
  </>;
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
  const booking = customer && featured !== "booking" && available.some(entry => entry.id === "booking");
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
  const description = design.home_description ?? (booking && cafe && featured === "catalog"
    ? "Посмотрите меню или выберите свободное время для столика."
    : featured === "catalog" && customer && beauty ? "Посмотрите услуги и выберите подходящую." : null);

  const intro = customer ? <header className={styles.hero}>
      <div>
        <h1>{homeTitle}</h1>
        {description && <p>{description}</p>}
        {primary && <div className={styles.heroActions}>
          <Link className={styles.primary} href={sectionHref(primary.id)} prefetch={false}>
            {primaryLabel}<ArrowRight aria-hidden="true" size={16} />
          </Link>
          {booking && <Link className={styles.secondary} href={sectionHref("booking")} prefetch={false}>
            {cafe ? "Забронировать столик" : "Выбрать время"}
          </Link>}
        </div>}
      </div>
      {cafe && featured === "catalog" && <span className={styles.heroCoffee} aria-hidden="true" />}
    </header> : <header className={styles.workIntro}>
      <h1 className={styles.workTitle}>{homeTitle}</h1>
      {description && <p>{description}</p>}
      {design.primary && primary && <Link className={styles.primary} href={sectionHref(primary.id)} prefetch={false}>
        {primaryLabel}
      </Link>}
    </header>;
  const links = shortcuts.length > 0 && <section className={styles.shortcuts} aria-labelledby="shortcuts-title">
      <h2 id="shortcuts-title">{customer ? "Ещё в приложении" : "Рабочие разделы"}</h2>
      <div>{shortcuts.map(entry => {
        const Icon = icons[entry.id];
        return <Link key={entry.id} href={sectionHref(entry.id)} prefetch={false}>
          <Icon aria-hidden="true" /><span>{entry.label}</span><ChevronRight aria-hidden="true" />
        </Link>;
      })}</div>
    </section>;

  return <div className={styles.homeLayout} data-home-layout={design.home_layout}>
    {sectionsFirst && links}
    {intro}
    {!customer && featured && featured !== "team" &&
      <ModuleViews actor={actor} query={query} section={featured} />}
    {!sectionsFirst && links}
  </div>;
}

type Props = { searchParams: Promise<ModuleViewProps["query"]> };

export default async function ModuleAppPage({ searchParams }: Props) {
  const actor = await resolveModuleActor();
  if (!actor) return <main className={styles.main} style={colorStyle("")}><p>Откройте приложение в MAX.</p></main>;

  const [query, { config }] = await Promise.all([searchParams, getYleumServerAppConfig()]);
  const cafe = installed.composition.preset === "cafe";
  const design = readRoleDesign(interfaceSource, actor.role);
  const entries = arrangeNavigation(appNavigation(installed.install_order, actor.role, cafe), design.navigation);
  const section = activeSection(query, entries);
  const entry = entries.find(({ id }) => id === section);
  const screen = design.screens[section];

  return <div className={styles.main} style={colorStyle(config.brand_colors)} data-role={actor.role}>
    <div className={styles.shell}>
      <header className={styles.brand}>
        <Link href="/" prefetch={false}><Sparkles aria-hidden="true" />{config.app_name}</Link>
        <span>{roleLabel[actor.role]}</span>
      </header>
      <AppNavigation entries={entries} active={section} />
      <main className={styles.content} id="module-content" data-screen-layout={screen?.layout ?? undefined}>
        {section === "home" ? <AppHome actor={actor} query={query} entries={entries} name={config.app_name} preset={installed.composition.preset} design={design} />
          : section === "catalog" ? <ModuleViews actor={actor} query={query} section={section} catalogPage={screen ?? {}} />
          : <>
            {screen?.title || screen?.description ? <header className={styles.screenIntro}>
              <h1 className={styles.workTitle}>{screen.title ?? entry?.label}</h1>
              {screen.description && <p>{screen.description}</p>}
            </header> : <h1 className={styles.srOnly}>{entry?.label}</h1>}
            {section === "team" ? <ModuleTeam actor={actor} saved={query.team === "updated"} />
              : <ModuleViews actor={actor} query={query} section={section} />}
          </>}
      </main>
    </div>
  </div>;
}
