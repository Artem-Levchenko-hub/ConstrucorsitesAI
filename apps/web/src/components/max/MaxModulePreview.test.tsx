import { act, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { expect, it } from "vitest";
import type { ModuleInterfaceDesign } from "@/lib/api/max-module-projects";
import { compileComposition, modules, type ModuleId } from "@/lib/max-composer";
import { formatDemoPrice } from "@/lib/max-composer-demo";
import { Artwork, formPages, readableGradient } from "@/lib/max-module-visual/interface-visual";
import type { Frontend } from "@/lib/max-module-visual/react-frontend";
import { readLayout } from "@/lib/max-module-visual/json-layout";
import { AddonPreview, useAddonDemo } from "./MaxModuleAddonPreview";
import { MaxModulePreview } from "./MaxModulePreview";
import { keepCafeMenuLanding } from "./max-cafe-navigation";

const composition = compileComposition({
  preset: "cafe", modules: ["catalog", "cart", "orders", "booking", "payments", "analytics"], integrations: [],
});

async function preview(node: ReactNode, check: (screens: {
  customer: HTMLElement; staff: HTMLElement; admin: HTMLElement; host: HTMLElement;
}) => Promise<void>) {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const role = (name: string) => host.querySelector<HTMLElement>('[aria-labelledby="preview-role-' + name + '"]')!;
  try {
    await act(async () => root.render(node));
    await check({ customer: role("customer"), staff: role("staff"), admin: role("admin"), host });
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
}

async function press(screen: HTMLElement, label: string) {
  const button = Array.from(screen.querySelectorAll("button")).find(item =>
    (item.getAttribute("aria-label") ?? item.textContent?.trim()) === label);
  if (!button || button.disabled) throw new Error("Missing preview action " + label + " in " + screen.textContent);
  await act(async () => button.click());
}

it("renders the same json-render slots through navigation, product details and checkout", async () => {
  const design: ModuleInterfaceDesign = { roles: { customer: {
    primary: "catalog", primary_label: "Наше меню",
    spec: { root: "page", elements: {
      page: { type: "Stack", props: {}, children: ["quick", "start"] },
      quick: { type: "Grid", props: {}, children: ["header", "browse"] },
      header: { type: "Text", props: { value: "Доброе утро", variant: "heading" } },
      browse: { type: "Link", props: { section: "catalog", label: "К завтраку" } },
      start: { type: "Slot", props: { name: "action" } },
    } },
    screens: { catalog: { spec: { root: "menu", elements: {
      menu: { type: "Stack", props: { gap: "tight" }, children: ["hint", "items"] },
      hint: { type: "Text", props: { value: "Можно взять с собой" } },
      items: { type: "Slot", props: { name: "module" } },
    } } } },
  } } };
  await preview(<MaxModulePreview preset="cafe" composition={composition} design={design} />, async ({ customer, staff }) => {
    expect(customer.querySelector('[data-json-layout="grid"] h2')?.textContent).toBe("Доброе утро");
    expect(staff.textContent).not.toContain("Доброе утро");
    expect(customer.textContent).toContain("Наше меню");
    await press(customer, "К завтраку→");
    expect(customer.textContent).toContain("Можно взять с собой");
    await press(customer, "Капучино");
    expect(customer.textContent).not.toContain("Можно взять с собой");
    await press(customer, "Назад в меню");
    await press(customer, "Добавить «Капучино»");
    await press(customer, "Корзина · 1 шт. 250 ₽");
    await press(customer, "Заказать за 250 ₽");
    expect(customer.textContent).toContain("Заказ №1");
    expect(staff.textContent).toContain("Капучино");
  });
});

it("renders asymmetric groups with independent lettering and colors without a preset", async () => {
  const design: ModuleInterfaceDesign = { roles: { customer: {
    primary: "catalog", home_layout: "direct", screens: { catalog: {
      direction: { columns: 2 },
      spec: { root: "page", elements: {
        page: { type: "Stack", props: {}, children: ["row", "items"] },
        row: { type: "Grid", props: { split: 65, style: { gap: 12 } }, children: ["group", "seat"] },
        group: { type: "Stack", props: { style: { fill: "#102037", padding: 12, corners: [3, 18, 3, 18] } },
          children: ["title", "subtitle"] },
        title: { type: "Text", props: { value: "Утро", style: { font: "serif", weight: 630, size: 26 } } },
        subtitle: { type: "Text", props: { value: "Кофе с собой", style: { size: 13 } } },
        seat: { type: "Link", props: { section: "booking", label: "Столик", style: { fill: "#d4ee82" } } },
        items: { type: "Slot", props: { name: "module" } },
      } },
    } },
  } } };
  await preview(<MaxModulePreview preset="cafe" composition={composition} design={design} />, async ({ customer }) => {
    const row = customer.querySelector<HTMLElement>('[data-json-layout="grid"]')!;
    expect(row.closest("[data-composition]")).toBeNull();
    expect(row.closest('[data-visual-columns="2"]')).toBeTruthy();
    expect(row.style.getPropertyValue("--tracks")).toContain("65fr");
    expect(row.style.gap).toBe("12px");
    expect(row.querySelector<HTMLElement>('[data-json-layout="stack"]')!.style.borderRadius).toBe("3px 18px 3px 18px");
    expect([...row.querySelectorAll("p")].map(text => text.style.fontSize)).toEqual(["26px", "13px"]);
    expect(row.querySelector("button")!.style.backgroundColor).toContain("212, 238, 130");
    await press(customer, "Добавить «Капучино»");
    await press(customer, "Корзина · 1 шт. 250 ₽");
    expect(customer.textContent).toContain("Заказать за 250 ₽");
  });
});

it("makes the authored composition itself clickable without injecting old home controls", async () => {
  const design: ModuleInterfaceDesign = { roles: { customer: {
    primary: "catalog", primary_label: "Старая кнопка",
    direction: { parts: {
      header: { stroke: 0, weight: 710 },
      navigation: { fill: "#101010", ink: "#101010", corners: [24, 24, 0, 0] },
      selected: { fill: "#efff40", ink: "#101010" },
    } },
    spec: { root: "page", elements: {
      page: { type: "Stack", props: {}, children: ["intro", "entry", "seat"] },
      intro: { type: "Slot", props: { name: "intro" } },
      entry: { type: "Link", props: { section: "catalog", label: "Завтраки",
        style: { fill: "#dbffab", corners: [24, 8, 24, 8], padding: 14 } }, children: ["row"] },
      row: { type: "Grid", props: { split: 70 }, children: ["header", "icon"] },
      header: { type: "Text", props: { value: "Утро в городе", style: { size: 24 } } },
      icon: { type: "Icon", props: { d: "M4 12H20L13 5", size: 36 } },
      seat: { type: "Link", props: { label: "Выбрать столик", section: "booking", tone: "bare" } },
    } },
  } } };
  await preview(<MaxModulePreview preset="cafe" composition={composition} design={design} />, async ({ customer }) => {
    const target = customer.querySelector<HTMLButtonElement>('button[aria-label="Завтраки"]')!;
    const shell = customer.querySelector<HTMLElement>("[data-visual-parts]")!;
    expect(shell.style.getPropertyValue("--part-header-weight")).toBe("710");
    expect(shell.style.getPropertyValue("--part-navigation-ink")).toBe("#ffffff");
    expect(shell.style.getPropertyValue("--part-selected-fill")).toBe("#efff40");
    expect(target.textContent).toBe("Утро в городе");
    expect(target.querySelector("svg path")?.getAttribute("d")).toBe("M4 12H20L13 5");
    expect(target.style.borderRadius).toBe("24px 8px 24px 8px");
    expect(customer.querySelector('[data-tone="bare"]')?.textContent).toBe("Выбрать столик");
    expect(customer.textContent).not.toContain("Забронировать столик");
    expect(customer.textContent).not.toContain("Старая кнопка");
    await press(customer, "Завтраки");
    await press(customer, "Добавить «Капучино»");
    await press(customer, "Корзина · 1 шт. 250 ₽");
    expect(customer.textContent).toContain("Заказать за 250 ₽");
  });
});

it("routes a canvas and the live primary action, retaining booking and the active chat context across roles", async () => {
  const design: ModuleInterfaceDesign = { roles: { customer: {
    primary: "catalog", primary_label: "К завтракам", navigation_position: "top",
    navigation: ["booking", "catalog"],
    spec: { root: "root", elements: {
      root: { type: "Stack", props: {}, children: ["banner"] },
      banner: { type: "Canvas", children: ["booking", "launch"], props: {
        cells: [[2, 1, 5, 2], [7, 2, 6, 2]], row_height: 36,
        style: { fill: "#EEDDFE", fade: "#FDEF88", art: [{ kind: "path", color: "#321123", d: "M0 0H30V35Z" }] },
      } },
      booking: { type: "Link", props: { label: "За столик", section: "booking",
        style: { fill: "#310026", pill: true, height: 38, shadow: { x: 3, y: 3, blur: 1, color: "#131313" } } } },
      launch: { type: "Slot", props: { name: "action" } },
    } },
  } } };
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const sections: (string | undefined)[] = [];
  const onSection = (section?: string) => { sections.push(section); };
  const show = (role: "customer" | "staff") => act(async () => root.render(
    <MaxModulePreview preset="cafe" layout="draft" composition={composition}
      review={{ role, title: "Макет", onSection }} design={design} />,
  ));
  try {
    await show("customer");
    const customer = host.querySelector<HTMLElement>('[data-role="customer"]')!;
    const nav = customer.querySelector("nav")!;
    expect(nav.nextElementSibling?.getAttribute("data-visual-content")).toBe("home");
    const canvas = customer.querySelector<HTMLElement>('[data-json-layout="canvas"]')!;
    expect(canvas.querySelector("svg path")?.getAttribute("d")).toBe("M0 0H30V35Z");
    expect(canvas.querySelector("button")?.style.minHeight).toBe("44px");
    await press(canvas, "За столик→");
    expect(nav.querySelector('[aria-pressed="true"]')?.textContent).toBe("Бронь");
    const body = customer.querySelector<HTMLElement>('[data-visual-content="booking"]')!;
    body.scrollTop = 83;
    await show("staff");
    expect(customer.closest("[hidden]")).toBeTruthy();
    expect(sections.at(-1)).not.toBe("booking");
    await show("customer");
    expect(customer.closest("[hidden]")).toBeNull();
    expect(body.isConnected).toBe(true);
    expect(body.scrollTop).toBe(83);
    expect(sections.at(-1)).toBe("booking");
    await press(nav, "Главная");
    await press(customer, "К завтракам");
    expect(sections.at(-1)).toBe("catalog");
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
});

it("uses linear light for opposing hues and falls back to solid fill if contrast crosses the text", () => {
  for (const [from, to] of [["#ff0000", "#008f00"], ["#f91984", "#23d713"]]) {
    expect(readableGradient(from, to, "#000000")).toContain("in srgb-linear");
  }
  expect(readableGradient("#ffffff", "#000000", "#767676")).toBeUndefined();
  expect(readableGradient("#eeddfe", "#220033", "#220033")).toBeUndefined();
});

it("rejects overflowing, overlapping and nested canvases and unsafe decoration before rendering", () => {
  const read = (cells: number[][], style = {}, inner: unknown = { type: "Text", props: { value: "Сад" } }) =>
    readLayout({ root: "page", elements: {
      page: { type: "Stack", props: {}, children: ["scene"] },
      scene: { type: "Canvas", props: { cells, style }, children: ["label", "link"] },
      label: inner, link: { type: "Link", props: { label: "Меню", section: "catalog" } },
    } }, "home");
  const valid = [[1, 1, 6, 2], [7, 1, 6, 2]];
  expect(read(valid)).not.toBeNull();
  for (const cells of [valid.slice(0, 1), [[2, 2, 6, 3], valid[1]], [[1, 12, 6, 2], valid[1]]]) {
    expect(read(cells)).toBeNull();
  }
  expect(read(valid, { art: [{ kind: "path", d: "M0 0<script>", color: "#123456" }] })).toBeNull();
  expect(read(valid, { fade: "url(/image)" })).toBeNull();
  expect(read(valid, {}, { type: "Slot", props: { name: "sections" } })).toBeNull();
  const outer = { type: "Canvas", props: { cells: [[1, 1, 12, 1]] }, children: ["nested"] };
  expect(readLayout({ root: "page", elements: {
    page: { type: "Stack", props: {}, children: ["outer"] }, outer,
    nested: { ...outer, children: ["menu"] }, menu: { type: "Link", props: { label: "Меню", section: "catalog" } },
  } }, "home")).toBeNull();
});

it("rejects interactive descendants, executable icon data and links replacing a working module", () => {
  const page = { type: "Stack", props: {}, children: ["entry"] };
  const entry = { type: "Link", props: { label: "Меню", section: "catalog" }, children: ["nested"] };
  const copy = { type: "Text", props: { value: "Выбрать кофе" } };
  const read = (nested: unknown) => readLayout({ root: "page", elements: { page, entry, nested } }, "home");
  expect(read(copy)).not.toBeNull();
  expect(read({ type: "Icon", props: { d: "M0 0L3 3<script>" } })).toBeNull();
  expect(read({ type: "Link", props: entry.props })).toBeNull();
  expect(read({ type: "Slot", props: { name: "action" } })).toBeNull();
  expect(readLayout({ root: "page", elements: { page, entry, nested: copy } }, "screen")).toBeNull();
});

it("rejects styles outside the design vocabulary and nested narrow working modules", () => {
  const page = { type: "Stack", props: {}, children: ["title", "work"] };
  const title = { type: "Text", props: { value: "Добро пожаловать" } };
  const work = { type: "Slot", props: { name: "module" } };
  for (const style of [{ position: "fixed" }, { size: "23px" }, { fill: "url(/foo)" }, { stroke: 999 }]) {
    expect(readLayout({ root: "page", elements: {
      page: { ...page, props: { style } }, title, work,
    } }, "screen")).toBeNull();
  }
  expect(readLayout({ root: "page", elements: {
    page: { ...page, children: ["columns"] }, title, work,
    columns: { type: "Grid", props: {}, children: ["title", "group"] },
    group: { type: "Stack", props: {}, children: ["work"] },
  } }, "screen")).toBeNull();
});

it("falls back to the original module for an invalid layout", async () => {
  const design: ModuleInterfaceDesign = { roles: { customer: {
    primary: "catalog", home_layout: "direct", screens: { catalog: { spec: {
      root: "loop", elements: { loop: { type: "Stack", props: {}, children: ["loop"] } },
    } } },
  } } };
  await preview(<MaxModulePreview preset="cafe" composition={composition} design={design} />, async ({ customer }) => {
    expect(customer.querySelector("[data-json-layout]")).toBeNull();
    await press(customer, "Добавить «Капучино»");
    expect(customer.textContent).toContain("250 ₽");
  });
});

it("keeps a menu-first cafe open on the redesigned catalog", async () => {
  const proposal: ModuleInterfaceDesign = { roles: { customer: {
    primary: "catalog", screens: { catalog: { spec: {
      root: "page", elements: {
        page: { type: "Stack", props: {}, children: ["title", "items"] },
        title: { type: "Text", props: { value: "Сегодня в меню" } },
        items: { type: "Slot", props: { name: "module" } },
      },
    } } },
  } } };
  const menu = keepCafeMenuLanding("cafe", { roles: {} }, proposal);
  await preview(<MaxModulePreview preset="cafe" composition={composition} design={menu} />, async ({ customer }) => {
    expect(customer.textContent).toContain("Сегодня в меню");
    expect(customer.textContent).toContain("Капучино");
  });
});

async function fillTextarea(screen: HTMLElement, value: string) {
  const input = screen.querySelector("textarea")!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

it("starts at the menu, restores the dish scroll position and runs one paid pickup across all roles", async () => {
  await preview(<MaxModulePreview preset="cafe" composition={composition} />, async ({ customer, staff, admin, host }) => {
    expect([customer, staff, admin].map(x => x.querySelector("h3")?.textContent)).toEqual(["Клиент", "Сотрудник", "Администратор"]);
    const customerBody = customer.querySelector<HTMLElement>('[aria-label="Экран · Клиент"]')!;
    const staffBody = staff.querySelector<HTMLElement>('[aria-label="Экран · Сотрудник"]')!;
    expect(customerBody.tabIndex).toBe(0);
    expect(customerBody.querySelector("header h4")?.textContent).toBe("Меню");
    expect(customerBody.querySelector("header svg")).toBeTruthy();
    expect(customerBody.textContent).toContain("Гранола с ягодами");
    expect(customerBody.textContent).not.toContain("Открыть меню");
    customerBody.scrollTop = 90;
    staffBody.scrollTop = 60;
    await press(customer, "Капучино");
    expect(customerBody.scrollTop).toBe(0);
    await press(customer, "Назад в меню");
    expect(customerBody.scrollTop).toBe(90);
    expect(staffBody.scrollTop).toBe(60);
    await press(customer, "Добавить «Капучино»");
    await press(customer, "Добавить «Капучино»");
    await press(customer, "Убрать «Капучино»");
    await press(customer, "Корзина · 1 шт. 250 ₽");
    await press(customer, "Заказать за 250 ₽");
    expect(customerBody.textContent).toContain("Заказ №1");
    await press(host, "Сотрудник");
    expect(staff.dataset.currentPhone).toBe("true");
    expect(staff.textContent).toContain("Капучино");
    await press(staff, "Готов к выдаче");
    expect(customer.textContent).toContain("Готов к выдаче");
    expect(staff.textContent).not.toContain("Выдать заказ");
    await press(customer, "Демо-оплата · 250 ₽");
    const handover = Array.from(staff.querySelectorAll("button")).find(item => item.textContent === "Выдать заказ")!;
    handover.focus();
    await press(staff, "Выдать заказ");
    expect(document.activeElement).toBe(handover);
    expect(customer.textContent).toContain("Готов к выдаче");
    await press(staff, "Назад");
    expect(document.activeElement).toBe(handover);
    expect(staff.textContent).not.toContain("Подтвердить выдачу");
    await press(staff, "Выдать заказ");
    await press(staff, "Подтвердить выдачу");
    expect(customer.textContent).toContain("Выдан");
    expect(staff.textContent).toContain("Новых задач пока нет");
    expect(admin.textContent).toContain("Оплачено250 ₽");
    await press(customer, "Меню");
    await press(customer, "Добавить «Капучино»");
    await press(customer, "Корзина · 1 шт. 250 ₽");
    await press(customer, "Заказать за 250 ₽");
    expect(customerBody.textContent).not.toContain("Заказ №1");
    await press(customer, "Отменить заказ");
    await press(customer, "Оставить заказ");
    await press(customer, "Отменить заказ");
    await press(customer, "Подтвердить отмену");
    expect(customerBody.querySelector("[data-visual-status]")?.textContent).toBe("Отменён");
    expect(staff.textContent).not.toContain("Заказ №2");
    await press(customer, "Все заказы");
    await press(customer, "Отменённые");
    expect(customerBody.textContent).toContain("Заказ №2");
    expect(customerBody.textContent).not.toContain("Заказ №1");
    await press(customer, "Завершённые");
    expect(customerBody.textContent).toContain("Заказ №1");
    expect(customerBody.textContent).not.toContain("Заказ №2");
  });
});

it("keeps an empty project empty, routes its owner to setup and lets guests review, cancel and rebook a sample table", async () => {
  await preview(<MaxModulePreview preset="cafe" composition={composition} layout="project" manageHref="/manage"
    catalog={{ items: [], pending: false, failed: false, retry() {} }} />, async ({ customer, staff, admin }) => {
    expect(customer.textContent).not.toContain("Капучино");
    expect(customer.textContent).toContain("Меню пока пусто.");
    expect(staff.querySelector('[data-office="shift"]')?.textContent).toBe("Моя смена");
    expect(admin.querySelector('[data-office="house"]')?.textContent).toBe("Обзор кафе");
    expect(customer.querySelector("[data-office]")).toBeNull();
    expect(staff.querySelector('[aria-label="Быстрый доступ"]')?.textContent).toContain("Расписание");
    expect(admin.querySelector('nav button[title="Расписание"]')?.textContent).toBe("График");
    expect(admin.querySelector("a")?.getAttribute("href")).toBe("/manage");
    await press(customer, "Забронировать столик");
    expect(customer.querySelector('[data-sheet="booking"] header h4')?.textContent).toBe("Бронь столика");
    await press(customer, "3 гостя");
    await press(customer, "10:30");
    expect(customer.textContent).toContain("Проверьте бронь");
    expect(staff.textContent).not.toContain("10:30");
    await press(customer, "Забронировать");
    expect(staff.textContent).toContain("гостей 3");
    expect(admin.textContent).toContain("Брони1");
    await press(customer, "Отменить бронь");
    expect(staff.textContent).toContain("10:30");
    await press(customer, "Да, отменить");
    expect(staff.textContent).not.toContain("10:30");
    await press(customer, "Выбрать время");
    await press(customer, "10:30");
    await press(customer, "Забронировать");
    await press(staff, "Завершить визит");
    expect(customer.textContent).toContain("Завершена");
    expect(staff.textContent).toContain("Выдача");
    await press(staff, "Ещё");
    expect(staff.textContent).toContain("Статус");
  });
});

it("restores the selected party and time on return to booking in the same preview", async () => {
  const design: ModuleInterfaceDesign = { roles: { customer: {
    home_layout: "direct", primary: "booking",
    direction: { paper: "#eef8ff", parts: { selected: { fill: "#d3e9fc" } } },
  } } };
  await preview(<MaxModulePreview preset="cafe" projectName="Пробное кафе" composition={composition} design={design} />,
    async ({ customer, staff, host }) => {
      await press(customer, "4 гостя");
      await press(customer, "14:00");
      await press(customer, "Корзина");
      const roles = host.querySelector<HTMLElement>('[aria-label="Чей экран показать"]')!;
      await press(roles, "Сотрудник");
      expect(staff.textContent).not.toContain("14:00");
      await press(roles, "Клиент");
      await press(customer, "Бронь");
      const guests = customer.querySelector('[aria-label="Сколько гостей"] [aria-pressed="true"]');
      expect(guests?.textContent).toBe("4 гостя");
      expect(guests?.querySelector('[aria-hidden="true"] svg.lucide-check')).not.toBeNull();
      expect(customer.querySelector('[aria-label="Сколько гостей"] [aria-pressed="false"] svg')).toBeNull();
      const slot = customer.querySelector('button[aria-label="14:00"]');
      expect(slot?.getAttribute("aria-pressed")).toBe("true");
      expect(slot?.querySelector('[aria-hidden="true"] svg.lucide-check')).not.toBeNull();
      expect(customer.textContent).toContain("сегодня в 14:00 · гостей 4");
      await press(customer, "Забронировать");
      expect(staff.textContent).toContain("гостей 4");
      await press(customer, "Выбрать время");
      expect(customer.textContent).not.toContain("Проверьте бронь");
    });

  await preview(<MaxModulePreview preset="cafe" projectName="Другое кафе" composition={composition} design={design} />,
    async ({ customer }) => {
      expect(customer.querySelector('[aria-label="Сколько гостей"] [aria-pressed="true"]')?.textContent).toBe("2 гостя");
      expect(customer.textContent).not.toContain("Проверьте бронь");
    });
});

it("keeps the chosen service through navigation and clears time when the booking changes", async () => {
  const service = { id: "tasting", name: "Дегустация", detail: "", price: 800, kind: "service" as const };
  const catalog = { items: [service], pending: false, failed: false, retry() {} };
  await preview(<MaxModulePreview preset="cafe" composition={composition} layout="project" catalog={catalog} />,
    async ({ customer }) => {
      await press(customer, "Забронировать столик");
      await press(customer, "4 гостя");
      await press(customer, "14:00");
      await press(customer, service.name + formatDemoPrice(service.price));
      expect(customer.textContent).not.toContain("Проверьте бронь");
      await press(customer, "12:30");
      await press(customer, "Корзина");
      await press(customer, "Столики");
      expect(customer.textContent).toContain("Дегустация · сегодня в 12:30");
      await press(customer, "Меню");
      await press(customer, "Забронировать столик");
      expect(customer.querySelector('[aria-label="Сколько гостей"] [aria-pressed="true"]')?.textContent).toBe("4 гостя");
      expect(customer.querySelector('[aria-label="Доступное время"] [aria-pressed="true"]')).toBeNull();
      expect(customer.textContent).not.toContain("Проверьте бронь");
    });
});

it.each([null, "right"] as const)("positions the catalog booking action with layout %s", async catalogAction => {
  const service = { id: "tasting", name: "Дегустация", detail: "", price: 800, kind: "service" as const };
  const catalog = { items: [service], pending: false, failed: false, retry() {} };
  const design: ModuleInterfaceDesign = { roles: { customer: {
    home_layout: "direct", primary: "catalog", screens: { catalog: { direction: { catalog_action: catalogAction } } },
  } } };
  await preview(<MaxModulePreview preset="cafe" composition={composition} layout="project" design={design} catalog={catalog} />,
    async ({ customer }) => {
      const product = customer.querySelector<HTMLElement>("[data-visual-product]")!;
      const action = product.querySelector("button[data-visual-primary]")!;
      expect(action.textContent).toBe("Выбрать время");
      expect(action.hasAttribute("aria-label")).toBe(false);
      expect(Boolean(action.parentElement?.querySelector("[data-visual-price]"))).toBe(catalogAction === "right");
      await press(product, "Выбрать время");
      expect(customer.querySelector('[data-visual-content="booking"]')?.textContent).toContain(service.name);
    });
});

it.each(["cafe", "beauty"] as const)("keeps booking time in its example schedule for %s", async preset => {
  const plan = compileComposition({ preset, modules: ["catalog", "booking"], integrations: [] });
  const design: ModuleInterfaceDesign = { roles: { customer: { home_layout: "direct", primary: "booking" } } };
  const first = { id: "first", name: "Первая услуга", detail: "", price: 400, kind: "service" as const };
  const second = { id: "second", name: "Вторая услуга", detail: "", price: 500, kind: "service" as const };
  const catalog = { items: [first, second], pending: false, failed: false, retry() {} };
  await preview(<MaxModulePreview preset={preset} composition={plan} layout="project" design={design} catalog={catalog} />,
    async ({ customer }) => {
      const confirm = preset === "cafe" ? "Забронировать" : "Подтвердить запись";
      await press(customer, first.name + formatDemoPrice(first.price));
      await press(customer, "10:30");
      await press(customer, confirm);
      await press(customer, "Выбрать время");
      expect(customer.querySelector('button[aria-label="10:30"]')).toBeNull();
      await press(customer, second.name + formatDemoPrice(second.price));
      expect(!!customer.querySelector('button[aria-label="10:30"]')).toBe(preset === "cafe");
      await press(customer, "12:30");
      await press(customer, confirm);
      const latest = Array.from(customer.querySelectorAll<HTMLElement>("li")).find(row => row.textContent?.includes(second.name))!;
      await press(latest, "Перенести");
      const times = Array.from(latest.querySelectorAll("button"), button => button.textContent?.trim());
      expect(times.includes("10:30")).toBe(preset === "cafe");
      if (preset === "cafe") {
        await press(latest, "10:30");
        await press(latest, "Перенести на 10:30");
        expect(latest.querySelector("strong")?.textContent).toBe("10:30");
      }
    });
});

it("shows a catalog-only analytics entry without estimating inventory from the preview list", async () => {
  const plan = compileComposition({ preset: "retail", modules: ["catalog", "analytics"], integrations: [] });
  const catalog = { items: [{ id: "item", name: "Кружка", detail: "", price: 300, stock: 123 }],
    pending: false, failed: false, retry() {} };
  await preview(<MaxModulePreview preset="retail" composition={plan} layout="project" catalog={catalog} />,
    async ({ staff, admin }) => {
      for (const member of [staff, admin]) {
        await press(member, "Итоги");
        const screen = member.querySelector<HTMLElement>('[data-visual-content="analytics"]')!;
        expect(screen.textContent).toContain("Каталог сейчас");
        expect(screen.textContent).toContain("Сводка по остаткам и скрытым позициям доступна в приложении");
        expect(screen.textContent).not.toContain("123");
        expect(screen.textContent).not.toContain("Показатели появятся после подключения");
        await press(screen, "Открыть каталог в превью");
        expect(member.querySelector('[data-visual-content="catalog"]')?.textContent).toContain("Кружка");
      }
    });
});

it("describes team operations for resources and the assistant without imitating permissions", async () => {
  const plan = compileComposition({ preset: "retail", modules: ["assistant", "resources"], integrations: [] });
  await preview(<MaxModulePreview preset="retail" composition={plan} layout="project" />, async ({ staff }) => {
    await press(staff, "Чат");
    const assistant = staff.querySelector('[data-visual-content="assistant"]')!;
    expect(assistant.textContent).toContain("Вопросы клиентов");
    expect(assistant.textContent).toContain("Ответы доступны в приложении при выданном доступе");
    expect(assistant.querySelector("textarea")).toBeNull();
    await press(staff, "Ресурсы");
    const resources = staff.querySelector('[data-visual-content="resources"]')!;
    expect(resources.textContent).toContain("Смена и календарь");
    expect(resources.textContent).toContain("выдачу и возврат ресурсов");
    expect(resources.textContent).not.toContain("Личные брони сотрудника");
    expect(resources.querySelector("button")).toBeNull();
  });
});

it("keeps the top mobile navigation compact and opens the full schedule", async () => {
  const design: ModuleInterfaceDesign = { roles: { admin: { navigation_position: "top" } } };
  await preview(<MaxModulePreview preset="cafe" composition={composition} design={design} />, async ({ admin }) => {
    const nav = admin.querySelector<HTMLElement>("nav[data-visual-navigation]")!;
    expect(nav.nextElementSibling?.hasAttribute("data-visual-content")).toBe(true);
    expect(nav.querySelector('[title="Расписание"]')?.textContent).toBe("График");
    await press(nav, "График");
    expect(admin.querySelector('[data-visual-content="booking"]')).not.toBeNull();
  });
});

it("keeps the cafe menu first when a poster repeats the catalog action, but honors a custom cover", async () => {
  const design = {
    primary: "catalog" as const, visual_style: "poster" as const,
    screens: { catalog: { artwork: { background: "#eef4ff", shapes: [
      { kind: "circle" as const, x: 120, y: 80, radius: 32, color: "#244e9a" },
    ] } } },
  };
  const poster = { roles: { customer: design } };
  const menu = keepCafeMenuLanding("cafe", { roles: {} }, poster);
  await preview(<MaxModulePreview preset="cafe" composition={composition} design={menu} />, async ({ customer }) => {
    const body = customer.querySelector('[aria-label="Экран · Клиент"]')!;
    const art = () => body.querySelector('svg[viewBox="0 0 320 160"]');
    expect(art()).toBeTruthy();
    expect(body.textContent).not.toContain("Открыть меню");
    await press(customer, "Капучино");
    expect(art()).toBeNull();
    await press(customer, "Назад в меню");
    expect(art()).toBeTruthy();
  });
  const cover = { roles: { customer: { ...design, primary_label: "К завтракам" } } };
  expect(keepCafeMenuLanding("cafe", { roles: { customer: { primary: "catalog" } } }, poster)).toBe(poster);
  expect(keepCafeMenuLanding("retail", { roles: {} }, poster)).toBe(poster);
  await preview(<MaxModulePreview preset="cafe" composition={composition}
    design={keepCafeMenuLanding("cafe", { roles: {} }, cover)} />, async ({ customer }) => {
    await press(customer, "К завтракам");
    expect(customer.textContent).toContain("Капучино");
  });
});

it("filters project categories, omits unsafe photos and removes failed images without losing the product", async () => {
  const items = [
    { id: "a", name: "Чай", detail: "", price: 90, category: "Напитки", photo: "https://example.test/tea.jpg" },
    { id: "b", name: "Торт", detail: "", price: 250, category: "Десерты", photo: "http://example.test/cake.jpg" },
  ];
  await preview(<MaxModulePreview preset="cafe" composition={composition} layout="project"
    catalog={{ items, pending: false, failed: false, retry() {} }} />, async ({ customer }) => {
    expect(customer.querySelectorAll("img")).toHaveLength(1);
    const image = customer.querySelector("img")!;
    expect(image.getAttribute("referrerpolicy")).toBe("no-referrer");
    await act(async () => { image.dispatchEvent(new Event("error")); });
    expect(customer.querySelector("img")).toBeNull();
    expect(customer.textContent).toContain("Чай");
    expect(customer.querySelector("[data-categories] [data-category][data-selected]")?.textContent).toBe("Все");
    await press(customer, "Десерты");
    expect(customer.querySelector("[data-categories] [data-category][data-selected]")?.textContent).toBe("Десерты");
    expect(customer.textContent).not.toContain("Чай");
    expect(customer.textContent).toContain("Торт");
  });
});

it("keeps zero-stock bookable services distinct from sold-out goods and preserves the visit until a move is confirmed", async () => {
  const items = [{ id: "window", name: "Стол у окна", detail: "", price: 200, stock: 0, bookable: true }];
  await preview(<MaxModulePreview preset="cafe" composition={composition} layout="project"
    catalog={{ items, pending: false, failed: false, retry() {} }} />, async ({ customer, staff }) => {
    expect(customer.textContent).not.toContain("Нет в наличии");
    await press(customer, "Стол у окна");
    expect(customer.textContent).not.toContain("Нет в наличии");
    await press(customer, "Выбрать время");
    await press(customer, "10:30");
    await press(customer, "Забронировать");
    expect(staff.textContent).toContain("Стол у окна");
    await press(customer, "Перенести");
    await press(customer, "12:30");
    expect(staff.textContent).toContain("10:30");
    await press(customer, "Перенести на 12:30");
    expect(staff.textContent).toContain("12:30");
    expect(staff.textContent).not.toContain("Завершить визит");
    await press(staff, "Принять оплату · 200 ₽");
    await press(staff, "Завершить визит");
    expect(customer.textContent).toContain("Завершена");
  });
});

it("keeps retail handover blocked until the order is paid", async () => {
  const plan = compileComposition({ preset: "retail", modules: ["catalog", "cart", "orders", "payments"], integrations: [] });
  const catalog = { items: [{ id: "mug", name: "Кружка", detail: "300 мл", price: 700, stock: 2 }],
    pending: false, failed: false, retry() {} };
  await preview(<MaxModulePreview preset="retail" composition={plan} layout="project" catalog={catalog}
    design={{ roles: { customer: { home_layout: "direct", primary: "catalog" }, staff: { primary: "orders" } } }} />,
    async ({ customer, staff }) => {
      await press(customer, "Добавить «Кружка»");
      await press(customer, "Корзина");
      await press(customer, "Оформить заказ 700 ₽");
      await press(staff, "Готов к выдаче");
      expect(staff.textContent).not.toContain("Выдать заказ");
      await press(customer, "Демо-оплата");
      await press(staff, "Выдать заказ");
      await press(staff, "Подтвердить выдачу");
      expect(staff.textContent).not.toContain("Подтвердить выдачу");
    });
});

it("keeps the payment step on a custom staff home", async () => {
  await preview(<MaxModulePreview preset="cafe" composition={composition}
    design={{ roles: { staff: { primary: "orders" } } }} />, async ({ customer, staff }) => {
    await press(customer, "Добавить «Капучино»");
    await press(customer, "Корзина · 1 шт. 250 ₽");
    await press(customer, "Заказать за 250 ₽");
    await press(staff, "Готов к выдаче");
    expect(staff.textContent).not.toContain("Выдать заказ");
    await press(staff, "Принять оплату");
    await press(staff, "Выдать заказ");
    await press(staff, "Подтвердить выдачу");
    expect(customer.textContent).toContain("Выдан");
  });
});

it("keeps salon services out of pickup and shares the selected real service with staff", async () => {
  const plan = compileComposition({ preset: "beauty", modules: ["catalog", "booking", "cart", "orders"], integrations: [] });
  const items = [
    { id: "cut", name: "Спортивная", detail: "", price: 1100, stock: 5 },
    { id: "gel", name: "Гель", detail: "", price: 300, stock: 3, kind: "product" as const },
  ];
  await preview(<MaxModulePreview preset="beauty" composition={plan} layout="project"
    catalog={{ items, pending: false, failed: false, retry() {} }} />, async ({ customer, staff }) => {
    expect(customer.querySelector("h4")?.textContent).toBe("Услуги");
    expect(customer.querySelector('nav [aria-pressed="true"]')?.textContent).toBe("Услуги");
    expect(staff.querySelector('nav [aria-pressed="true"]')?.textContent).toBe("Записи");
    expect(customer.querySelector('[aria-label="Добавить «Спортивная»"]')).toBeNull();
    expect(customer.querySelector('[aria-label="Добавить «Гель»"]')).not.toBeNull();
    await press(customer, "Спортивная");
    expect(customer.textContent).not.toContain("Добавить в корзину");
    await press(customer, "Выбрать время");
    expect(customer.textContent).not.toContain("Стрижка и укладка");
    await press(customer, "10:30");
    await press(customer, "Подтвердить запись");
    await press(staff, "Записи");
    expect(staff.textContent).toContain("Спортивная");
    expect(staff.textContent).toContain("10:30");
  });
});

it("never substitutes a sample service for an empty saved salon", async () => {
  const plan = compileComposition({ preset: "beauty", modules: ["catalog", "booking"], integrations: [] });
  await preview(<MaxModulePreview preset="beauty" composition={plan} layout="project"
    catalog={{ items: [], pending: false, failed: false, retry() {} }} />, async ({ customer }) => {
    await press(customer, "Записи");
    expect(customer.textContent).toContain("Пока нет доступных услуг");
    expect(customer.textContent).not.toContain("10:30");
    expect(customer.textContent).not.toContain("Стрижка и укладка");
  });
});

it("keeps the selected state across fullscreen changes and browser exit", async () => {
  const original = Object.getOwnPropertyDescriptor(document, "fullscreenEnabled");
  const current = Object.getOwnPropertyDescriptor(document, "fullscreenElement");
  let active: Element | null = null;
  Object.defineProperty(document, "fullscreenEnabled", { configurable: true, value: true });
  Object.defineProperty(document, "fullscreenElement", { configurable: true, get: () => active });
  try {
    await preview(<MaxModulePreview preset="cafe" composition={composition} layout="project" />, async ({ host }) => {
      const panel = host.querySelector<HTMLElement>('[data-preview-layout="project"]')!;
      panel.requestFullscreen = async () => {
        active = panel;
        document.dispatchEvent(new Event("fullscreenchange"));
      };
      await act(async () => { await new Promise<void>(resolve => requestAnimationFrame(() => resolve())); });
      await press(host, "Загрузка");
      await press(host, "На весь экран");
      expect(host.querySelector('[aria-label="Свернуть"]')).toBeTruthy();
      await act(async () => {
        active = null;
        document.dispatchEvent(new Event("fullscreenchange"));
      });
      expect(host.querySelector('[aria-label="На весь экран"]')).toBeTruthy();
      expect(host.querySelector('[aria-label="Состояние макета"] [aria-pressed="true"]')?.textContent).toBe("Загрузка");
    });
  } finally {
    if (original) Object.defineProperty(document, "fullscreenEnabled", original);
    else Reflect.deleteProperty(document, "fullscreenEnabled");
    if (current) Object.defineProperty(document, "fullscreenElement", current);
    else Reflect.deleteProperty(document, "fullscreenElement");
  }
});

it("opens a service directly, keeps the team on schedule and preserves a custom home", async () => {
  const plan = compileComposition({ preset: "beauty", modules: ["catalog", "booking"], integrations: [] });
  const catalog = { items: [{ id: "cut", name: "Стрижка", detail: "", price: 1100, stock: 0, kind: "service" as const }],
    pending: false, failed: false, retry() {} };
  await preview(<MaxModulePreview preset="beauty" composition={plan} layout="project" catalog={catalog} />,
    async ({ customer, admin, staff }) => {
      expect(admin.textContent).toContain("Расписание");
      await press(customer, "Выбрать время · Стрижка");
      await press(customer, "10:30");
      await press(customer, "Подтвердить запись");
      expect(staff.textContent).toContain("10:30");
      expect(admin.textContent).toContain("Стрижка");
    });
  await preview(<MaxModulePreview preset="beauty" composition={plan} layout="project" catalog={catalog}
    design={{ roles: { customer: { home_title: "Добро пожаловать", primary: "booking" } } }} />,
    async ({ customer }) => {
      expect(customer.querySelector("h4")?.textContent).toBe("Добро пожаловать");
    });
});

function AddonRoles() {
  const demo = useAddonDemo();
  return <>{(["customer", "staff", "admin"] as const).map(role =>
    <section key={role} aria-labelledby={`preview-role-${role}`}>
      {(["forms", "requests", "documents", "resources", "calculator"] as const).map(id =>
        <AddonPreview key={id} id={id} role={role} demo={demo} has={() => true} navigate={() => {}} />)}
    </section>)}</>;
}

it("keeps the proposed theme on the home screen and the form opened from it", async () => {
  const plan = compileComposition({ preset: "retail", modules: ["forms", "requests"], integrations: [] });
  await preview(<MaxModulePreview preset="retail" composition={plan} layout="draft" appearanceStage
    theme={{ accent: "#6b21a8", surface: "#f5e8fa", radius: 20, font: "serif", legacy: "both" }}
    design={{ roles: { customer: { primary: "forms", primary_label: "Отправить заявку" } } }} />,
  async ({ customer, host }) => {
    const panel = host.querySelector<HTMLElement>('[data-appearance-preview="true"]')!;
    expect(panel.style.getPropertyValue("--preview-paper")).toBe("#f5e8fa");
    expect(panel.style.getPropertyValue("--preview-radius")).toBe("20px");
    expect(panel.style.getPropertyValue("--preview-heading-font")).toBe("Georgia, serif");
    expect(panel.style.getPropertyValue("--sheet-art-background")).toBe("var(--preview-accent)");
    await press(customer, "Отправить заявку");
    const form = panel.querySelector('[data-sheet="forms"]');
    expect(form?.querySelector("header span:has(svg)")).toBeTruthy();
    expect(form?.querySelector("textarea")).toBeTruthy();
    expect(form?.textContent).toContain("Сохранить ответы");
  });
});

it("inherits art direction across a calculation and a form without moving actions or leaking content to staff", async () => {
  const plan = compileComposition({ preset: "retail", modules: ["forms", "calculator", "requests", "documents"], integrations: [] });
  const design: ModuleInterfaceDesign = { roles: {
    customer: {
      primary: "calculator", primary_label: "Рассчитать съёмку",
      direction: { ink: "#191919", paper: "#ffffff", accent: "#fcff32", stroke: 3, uppercase: true, press: "push" },
      components: [{ slot: "body", title: "Свет и оптика", tilt: 3 }],
      screens: {
        calculator: {
          direction: { accent: "#191919", stroke: 0, uppercase: false, paper: null },
          components: [{ slot: "bottom", title: "О расчёте" }],
        },
        forms: { components: [{ slot: "top", title: "Перед съёмкой" }] },
      },
    },
    admin: { direction: { paper: "#000000", ink: "#111111" } },
  } };
  await preview(<MaxModulePreview preset="retail" composition={plan} design={design} />, async ({ customer, admin, staff }) => {
    const screen = customer.querySelector<HTMLElement>("[data-visual-direction]")!;
    expect(screen.style.getPropertyValue("--direction-on-accent")).toBe("#000000");
    expect(customer.querySelectorAll('[data-visual-slot="body"]')).toHaveLength(1);
    expect(staff.querySelector("[data-visual-direction]")).toBeNull();
    expect(admin.querySelector<HTMLElement>("[data-visual-direction]")?.style.getPropertyValue("--ink")).toBe("#ffffff");
    await press(customer, "Рассчитать съёмку");
    expect(screen.textContent).not.toContain("Свет и оптика");
    expect(screen.querySelector('[data-visual-slot="bottom"]')?.textContent).toBe("О расчёте");
    expect(screen.style.getPropertyValue("--direction-stroke")).toBe("0px");
    expect(screen.style.getPropertyValue("--direction-case")).toBe("none");
    expect(screen.style.getPropertyValue("--paper")).toBe("#ffffff");
    await press(customer, "Больше");
    expect(screen.textContent).toContain("Итого 1000 ₽");
    await press(customer, "К анкете");
    expect(screen.querySelector('[data-visual-slot="top"]')?.textContent).toBe("Перед съёмкой");
    expect(screen.textContent).not.toContain("О расчёте");
    expect(screen.style.getPropertyValue("--direction-stroke")).toBe("3px");
    expect(screen.style.getPropertyValue("--direction-accent")).toBe("#fcff32");
    expect(screen.textContent).toContain("Сохранить ответы · 1000 ₽");
    expect(staff.textContent).not.toContain("Перед съёмкой");
  });
});

it("inherits individual price properties on a real quote and keeps local styles inside that section", async () => {
  const plan = compileComposition({ preset: "retail", modules: ["forms", "calculator"], integrations: [] });
  const design: ModuleInterfaceDesign = { roles: { customer: {
    primary: "calculator", primary_label: "К смете",
    direction: { parts: { action: { ink: "#202020" }, price: { fill: "#111111", corners: [12, 0, 12, 0] } } },
    screens: { calculator: { direction: {
      accent: "#202020", texture: "grid", parts: { price: { fill: "#ffffff", ink: "#eeeeee" }, action: { stroke: 0 } },
    } } },
  } } };
  await preview(<MaxModulePreview preset="retail" composition={plan} design={design} />, async ({ customer, staff }) => {
    const root = customer.querySelector<HTMLElement>("[data-visual-parts]")!;
    expect(root.hasAttribute("data-visual-direction")).toBe(false);
    expect(staff.querySelector("[data-visual-parts]")).toBeNull();
    await press(customer, "К смете");
    expect(root.dataset.visualTexture).toBe("grid");
    expect(root.style.getPropertyValue("--part-price-radius")).toBe("12px 0px 12px 0px");
    expect(root.style.getPropertyValue("--part-price-ink")).toBe("#000000");
    expect(root.style.getPropertyValue("--part-action-border")).toBe("0px solid currentColor");
    expect(root.style.getPropertyValue("--direction-accent")).toBe("#202020");
    expect(root.style.getPropertyValue("--part-action-fill")).toBe("");
    expect(root.style.getPropertyValue("--part-action-ink")).toBe("#ffffff");
    await press(customer, "Больше");
    expect(root.querySelector("[data-visual-price]")?.textContent).toContain("1000");
    await press(customer, "К анкете");
    expect(root.dataset.visualTexture).toBeUndefined();
    expect(root.dataset.visualParts).toBe("action-ink price-fill price-ink price-radius");
    expect(root.style.getPropertyValue("--part-action-ink")).toBe("#202020");
    expect(root.style.getPropertyValue("--part-price-fill")).toBe("#111111");
    expect(root.style.getPropertyValue("--part-price-ink")).toBe("#ffffff");
  });
});

it.each([undefined, "atelier", "journal", "studio"] as const)(
  "keeps all customer modules functional and exposes the design hooks on their real elements (%s)", async visualComposition => {
  const plan = compileComposition({
    preset: "retail", modules: modules.map(module => module.id), integrations: ["max-notifications"],
  });
  const screens = Object.fromEntries(modules.map(({ id }) => [id, {
    direction: { accent: "#fcff32" }, components: [{ slot: "bottom", title: "Блок " + id }],
  }]));
  const amount = formatDemoPrice(1290);
  const marked = (body: HTMLElement, kind: "card" | "primary" | "price" | "status") =>
    Array.from(body.querySelectorAll(`[data-visual-${kind}]`), element => element.textContent?.trim());
  const checkModule: Record<ModuleId, (body: HTMLElement) => void | Promise<void>> = {
    async catalog(body) {
      const product = body.querySelector<HTMLElement>("ul[data-visual-list] > li")!;
      expect(marked(product, "price")).toEqual([amount]);
      expect(product.querySelector('button[aria-label="Добавить «Термокружка»"][data-visual-primary]')).toBeTruthy();
      await press(product, "Добавить «Термокружка»");
      expect(marked(product, "primary")).toEqual([]);
      await press(product, "Термокружка");
      expect(marked(body, "status")).toContain("В наличии");
      expect(marked(body, "primary")).toEqual(["Добавить в корзину"]);
    },
    async cart(body) {
      expect(body.querySelector('li[data-visual-card]')?.textContent).toContain("Термокружка");
      expect(marked(body, "price")).toEqual([amount, amount]);
      expect(marked(body, "primary")).toEqual([`Оформить заказ ${amount}`]);
      await press(body, `Оформить заказ ${amount}`);
    },
    orders(body) {
      expect(body.querySelector('li[data-visual-card] [data-visual-status]')?.textContent).toBe("Принят");
      expect(marked(body, "price")).toEqual([amount]);
    },
    async booking(body) {
      expect(body.querySelector('[data-visual-card] button[aria-label="10:30"]')).toBeTruthy();
      await press(body, "10:30");
      expect(marked(body, "primary")).toEqual(["Подтвердить запись"]);
      await press(body, "Подтвердить запись");
      expect(marked(body, "status")).toContain("Подтверждена");
      expect(body.querySelector("[data-visual-card] button[data-visual-primary]")).toBeNull();
    },
    async payments(body) {
      expect(marked(body, "status")).toContain("Ожидает оплаты");
      expect(marked(body, "price")).toEqual([amount]);
      expect(marked(body, "primary")).toEqual(["Демо-оплата"]);
      await press(body, "Демо-оплата");
      expect(marked(body, "status")).toContain("Оплачен");
    },
    analytics(body) {
      expect(body.querySelector('[aria-label="Заказы по статусу"][data-visual-card]')).toBeTruthy();
      expect(marked(body, "price")).toEqual([amount]);
      expect(body.querySelectorAll("dl dd:not([data-visual-price])")).toHaveLength(2);
    },
    async assistant(body) {
      expect(body.querySelector('[aria-label="Пример чата"][data-visual-card]')).toBeTruthy();
      expect(marked(body, "primary")).toEqual(["Отправить в примере"]);
      await fillTextarea(body, "Проверка ассистента");
      await press(body, "Отправить в примере");
      expect(body.querySelector('[role="log"]')?.textContent).toContain("Проверка ассистента");
    },
    async forms(body) {
      expect(body.querySelector("[data-visual-card] textarea")).toBeTruthy();
      expect(marked(body, "primary")).toEqual(["Сохранить ответы · 500 ₽"]);
      await fillTextarea(body, "Нужна доставка");
      await press(body, "Сохранить ответы · 500 ₽");
      expect(marked(body, "status")).toEqual(["Анкета №1 сохранена в примере."]);
    },
    async calculator(body) {
      expect(marked(body, "primary")).toEqual(["К анкете"]);
      expect(marked(body, "price")).toEqual(["Итого 500 ₽"]);
      await press(body, "Больше");
      expect(marked(body, "price")).toEqual(["Итого 1000 ₽"]);
    },
    async requests(body) {
      expect(body.querySelector('article[data-visual-card]')?.textContent).toContain("Нужна доставка");
      expect(marked(body, "status")).toEqual(["Черновик"]);
      expect(marked(body, "price")).toEqual(["500 ₽"]);
      expect(marked(body, "primary")).toEqual(["Отправить заявку"]);
      await press(body, "Отправить заявку");
      expect(marked(body, "status")).toEqual(["Новая"]);
      expect(marked(body, "primary")).toEqual([]);
    },
    documents(body) {
      expect(body.querySelector('article[data-visual-card]')?.textContent).toContain("Образец документа №1");
      expect(marked(body, "price")).toEqual(["Итого 500 ₽"]);
    },
    async resources(body) {
      expect(marked(body, "price")).toEqual(["1 сут. × 1500 ₽ = 1500 ₽"]);
      expect(marked(body, "primary")).toEqual(["Забронировать"]);
      await press(body, "Забронировать");
      expect(body.querySelector('article[data-visual-card] [data-visual-status]')?.textContent).toBe("Подтверждена");
      expect(marked(body, "price")).toEqual(["1500 ₽"]);
      expect(body.querySelector('[role="status"]')?.hasAttribute("data-visual-status")).toBe(false);
    },
    async ai_tasks(body) {
      expect(marked(body, "primary")).toEqual(["Показать пример"]);
      await press(body, "Показать пример");
      expect(marked(body, "card")[0]).toContain("Задача клиента — Нужна доставка.");
    },
    async reminders(body) {
      expect(marked(body, "status")).toEqual(["Владелец пока не включил отправку."]);
      expect(marked(body, "primary")).toEqual(["Получать напоминания в MAX"]);
      await press(body, "Получать напоминания в MAX");
      expect(marked(body, "primary")).toEqual([]);
    },
  };
  await preview(<MaxModulePreview preset="retail" composition={plan} layout="draft"
    theme={{ surface: "#e1ecfd", accent: "#262439", radius: 8, font: "system", legacy: "both" }}
    design={{ roles: { customer: { direction: visualComposition ? { composition: visualComposition } : undefined,
      home_blocks: ["intro", "sections"], screens } } }} />,
  async ({ customer }) => {
    for (const { id, views } of modules) {
      const home = customer.querySelector<HTMLElement>('[data-home-block="sections"]')!;
      await press(home, views.customer);
      const screen = customer.querySelector<HTMLElement>("[data-visual-direction]")!;
      const body = screen.querySelector<HTMLElement>(`[data-visual-content="${id}"]`)!;
      expect(body).toBeTruthy();
      expect(screen.dataset.composition).toBe(visualComposition);
      expect(screen.querySelector("[data-visual-slot]")?.textContent).toBe("Блок " + id);
      expect(screen.closest<HTMLElement>("[data-preset]")?.style.getPropertyValue("--preview-paper")).toBe("#e1ecfd");
      const paper = screen.style.getPropertyValue("--preview-paper");
      if (visualComposition) {
        expect(paper).toMatch(/^#[0-9a-f]{6}$/i);
        expect(screen.style.colorScheme).toMatch(/^(light|dark)$/);
        expect(screen.style.getPropertyValue("--wash")).toBe(paper);
      } else {
        expect(paper).toBe("");
        expect(screen.style.colorScheme).toBe("");
        expect(screen.style.getPropertyValue("--wash")).toBe("");
      }
      expect(screen.style.getPropertyValue("--direction-accent")).toBe("#fcff32");
      await checkModule[id](body);
      expect(body.querySelector("[data-visual-card] [data-visual-card]")).toBeNull();
      for (const list of body.querySelectorAll("[data-visual-list]")) {
        expect(list.matches("ul, ol")).toBe(true);
        expect(Array.from(list.children).every(child => child.matches("li"))).toBe(true);
      }
      await press(customer, "Главная");
    }
  });
});

it("respects the list layout and explicit illustration position when the catalog gets a new composition", async () => {
  const design: ModuleInterfaceDesign = { roles: { customer: {
    home_layout: "direct", primary: "catalog", direction: { composition: "atelier" },
    screens: { catalog: {
      layout: "list",
      artwork: { background: "#12334b", shapes: [{ kind: "circle", x: 45, y: 55, radius: 10, color: "#ffffff" }] },
      screen_blocks: ["artwork", "module", "intro"],
    } },
  } } };
  await preview(<MaxModulePreview preset="cafe" composition={composition} design={design} />, async ({ customer }) => {
    const body = customer.querySelector('[data-visual-content="catalog"]')!;
    expect(body.getAttribute("data-screen-layout")).toBe("list");
    expect(body.querySelector("[data-visual-feature]")).toBeNull();
    const art = body.querySelector('svg[viewBox="0 0 320 160"]')!;
    const list = body.querySelector("[data-visual-list]")!;
    expect(art.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(list.compareDocumentPosition(body.querySelector("h4")!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

it("starts at the installed catalog and keeps a single catalog tab, its details and the remaining customer sections", async () => {
  const plan = compileComposition({ preset: "retail", modules: ["catalog", "booking", "orders", "payments", "analytics"], integrations: [] });
  const artwork = { background: "#12334b", shapes: [{ kind: "circle" as const, x: 45, y: 55, radius: 10, color: "#ffffff" }] };
  const design: ModuleInterfaceDesign = { roles: { customer: {
    home_layout: "direct", primary: "catalog", navigation: ["cart", "catalog", "booking"], direction: { composition: "atelier" },
    screens: { catalog: { title: "Летняя коллекция", artwork },
      booking: { title: "Запланировать визит", artwork, direction: { composition: "studio" } } },
  } } };
  const photo = "https://example.test/product.webp";
  const catalog = { items: [{ id: "mug", name: "Кружка Дым", detail: "300 мл", price: 700, stock: 2, photo }],
    pending: false, failed: false, retry() {} };
  await preview(<MaxModulePreview preset="retail" design={design} composition={plan} layout="project" catalog={catalog} />,
    async ({ customer, staff, admin }) => {
      const body = customer.querySelector<HTMLElement>("[data-visual-content]")!;
      const nav = customer.querySelector<HTMLElement>("[data-visual-navigation]")!;
      expect(body.dataset.visualContent).toBe("catalog");
      expect(body.dataset.homeLayout).toBe("direct");
      expect(Array.from(nav.querySelectorAll("button"), button => button.textContent)).toEqual(["Каталог", "Корзина", "Бронь", "Заказы", "Ещё"]);
      expect(nav.querySelector('[aria-pressed="true"]')?.textContent).toBe("Каталог");
      expect(body.querySelector("[data-visual-feature]")?.textContent).toContain("Летняя коллекция");
      expect(body.querySelectorAll('circle[cx="45"]')).toHaveLength(1);
      expect(body.querySelector("[data-visual-product] [data-visual-quantity] button")).toBeTruthy();

      await press(body, "Кружка Дым");
      expect(body.querySelector("h4")?.textContent).toBe("Кружка Дым");
      expect(body.querySelector("[data-visual-detail] img")?.getAttribute("src")).toBe(photo);
      expect(body.querySelector("[data-visual-feature]")).toBeNull();
      expect(body.querySelector('circle[cx="45"]')).toBeNull();
      await press(body, "Назад в каталог");
      expect(body.querySelector("[data-visual-feature]")).toBeTruthy();

      await press(nav, "Корзина");
      expect(body.dataset.visualContent).toBe("cart");
      expect(body.querySelector("[data-visual-empty]")?.textContent).toContain("Корзина пока пуста");
      await press(nav, "Бронь");
      expect(body.dataset.visualContent).toBe("booking");
      expect(body.closest<HTMLElement>("[data-composition]")?.dataset.composition).toBe("studio");
      expect(body.querySelector("[data-visual-feature]")?.textContent).toContain("Запланировать визит");
      await press(nav, "Ещё");
      await press(body, "Оплата");
      expect(body.dataset.visualContent).toBe("payments");
      await press(nav, "Каталог");
      expect(body.dataset.visualContent).toBe("catalog");
      expect(staff.querySelector('[data-visual-content="home"]')).toBeTruthy();
      expect(admin.querySelector('[data-visual-content="home"]')).toBeTruthy();
    });
});

it("opens a direct add-on and falls back when the target or role is incompatible", async () => {
  const plan = compileComposition({ preset: "retail", modules: ["catalog", "calculator"], integrations: [] });
  const catalog = { items: [], pending: false, failed: false, retry() {} };
  await preview(<MaxModulePreview preset="retail" composition={plan} layout="project" catalog={catalog} design={{ roles: {
    customer: { home_layout: "direct", primary: "calculator" }, staff: { home_layout: "direct", primary: "calculator" },
  } }} />, async ({ customer, staff }) => {
    const nav = customer.querySelector<HTMLElement>("[data-visual-navigation]")!;
    expect(nav.querySelector('[aria-pressed="true"][title="Расчёт цены"]')?.textContent).toBe("Расчёт");
    expect(customer.querySelector('[data-visual-content="calculator"] button[data-visual-primary]')).toBeTruthy();
    expect(staff.querySelector('[data-visual-content="home"]')).toBeTruthy();
    expect(staff.querySelector('[data-home-layout="direct"]')).toBeNull();
    await press(nav, "Каталог");
    expect(customer.querySelector('[data-visual-content="catalog"] [data-visual-empty]')?.textContent).toContain("Каталог пока пуст");
  });
  await preview(<MaxModulePreview preset="retail" composition={plan} design={{ roles: {
    customer: { home_layout: "direct", primary: "documents" },
  } }} />, async ({ customer }) => {
    expect(customer.querySelector('[data-visual-content="home"]')).toBeTruthy();
    expect(customer.querySelector('[data-home-layout="direct"]')).toBeNull();
    expect(customer.querySelector('[data-visual-navigation]')?.textContent).toContain("Главная");
  });
});

it("preserves an explicit direct cafe menu proposal", () => {
  const proposal: ModuleInterfaceDesign = { roles: { customer: {
    home_layout: "direct", primary: "catalog", direction: { composition: "journal" },
  } } };
  expect(keepCafeMenuLanding("cafe", { roles: {} }, proposal)).toBe(proposal);
});

it("keeps an AI restyle on the cafe menu and exposes the configured team screen only for the admin", async () => {
  const result = keepCafeMenuLanding("cafe", { roles: {} }, { roles: {
    customer: { primary: "catalog", direction: { heading_font: "mono", accent: "#fcff32" } },
    admin: { screens: { team: { direction: { stroke: 4 } } } },
  } });
  expect(result.roles.customer?.primary).toBeNull();
  const plan = compileComposition({ preset: "cafe", modules: ["catalog"], integrations: [] });
  await preview(<MaxModulePreview preset="cafe" composition={plan} design={result} />, async ({ customer, admin, staff }) => {
    expect(customer.querySelector("[data-visual-content=catalog]")).toBeTruthy();
    const menu = customer.querySelector<HTMLElement>("[data-visual-accent]")!;
    expect(menu.style.getPropertyValue("--direction-on-accent")).toBe("#000000");
    expect(menu.hasAttribute("data-visual-colors")).toBe(false);
    expect(menu.style.backgroundColor).toBe("");
    expect(customer.textContent).not.toContain("Команда и доступы");
    expect(staff.textContent).not.toContain("Команда и доступы");
    await press(admin, "Команда и доступы");
    expect(admin.querySelector<HTMLElement>("[data-visual-direction]")?.style.getPropertyValue("--direction-stroke")).toBe("4px");
    expect(admin.querySelector('[data-visual-content="team"] [data-visual-card]')?.textContent).toContain("Приглашения и роли сотрудников");
  });
});

it("keeps menu-first landings and all component slots on the same installed section", async () => {
  for (const preset of ["cafe", "beauty"] as const) {
    const plan = compileComposition({ preset, modules: ["catalog", "booking"], integrations: [] });
    await preview(<MaxModulePreview preset={preset} composition={plan} design={{ roles: { customer: {
      direction: { heading_font: "serif", columns: 2 },
      components: [{ title: "Главный экран", slot: "top" }],
      screens: { catalog: { direction: { heading_size: 30 }, components: [
        { title: "В каталоге", slot: "body" }, { title: "В конце", slot: "bottom" },
      ] } },
    } } }} />, async ({ customer }) => {
      const first = customer.querySelector('[data-visual-content="catalog"]')!;
      expect(Array.from(first.querySelectorAll("[data-visual-slot]"), node => node.textContent))
        .toEqual(["Главный экран", "В каталоге", "В конце"]);
      expect(first.querySelector("[data-visual-list]")).toBeTruthy();
      expect(first.querySelector("[data-home-block]")).toBeNull();
    });
  }
});

it("moves the graphic and action cards around the same installed form", async () => {
  const plan = compileComposition({ preset: "retail", modules: ["forms", "calculator", "requests"], integrations: [] });
  await preview(<MaxModulePreview preset="retail" composition={plan} layout="draft" design={{ roles: { customer: {
    home_blocks: ["artwork", "cards", "intro"], home_title: "Доставка",
    home_artwork: { background: "#12334b", shapes: [{ kind: "circle", x: 45, y: 55, radius: 10, color: "#ffffff" }] },
    home_cards: [{ section: "forms", title: "Заполнить маршрут" }],
    screens: { forms: { form_steps: [{ title: "Адреса", fields: 1 }, { title: "Детали", fields: 2 }] } },
  } } }} />, async ({ customer }) => {
    expect(Array.from(customer.querySelectorAll("[data-home-block]"), node => node.getAttribute("data-home-block")))
      .toEqual(["artwork", "cards", "intro", "sections"]);
    expect(customer.querySelector("[data-home-block=artwork] circle")?.getAttribute("cx")).toBe("45");
    await press(customer, "Заполнить маршрут");
    expect(customer.textContent).toContain("Адреса");
    expect(customer.querySelector("textarea")).toBeTruthy();
    expect(customer.textContent).not.toContain("Детали задачи");
  });
});

it("moves only the main cafe action and keeps booking in the intro", async () => {
  await preview(<MaxModulePreview preset="cafe" composition={composition} design={{ roles: { customer: {
    primary: "catalog", primary_label: "Смотреть блюда", home_blocks: ["action", "artwork", "intro"],
  } } }} />, async ({ customer }) => {
    expect(customer.querySelector("[data-home-block=action]")?.textContent).toBe("Смотреть блюда");
    expect(customer.querySelector("[data-home-block=intro]")?.textContent).toContain("Забронировать столик");
    await press(customer, "Забронировать столик");
    expect(customer.textContent).toContain("Бронь столика");
  });
});

it.each([
  { field_order: ["Телефон", "Адрес"], first: "Телефон" },
  { field_order: [5, 2], first: "Поле 5" },
])("shows a proposed order beyond the four sample questions ($first)", async ({ field_order, first }) => {
  const plan = compileComposition({ preset: "retail", modules: ["forms"], integrations: [] });
  await preview(<MaxModulePreview preset="retail" composition={plan} design={{ roles: { customer: {
    home_blocks: ["intro"], primary: "forms", primary_label: "Заполнить",
    screens: { forms: { field_order, form_steps: [{ title: "Доставка", fields: 5 }] } },
  } } }} />, async ({ customer }) => {
    await press(customer, "Заполнить");
    expect(customer.querySelector("textarea")?.closest("label")?.textContent).toBe(first);
    expect(customer.textContent).toContain("Порядок меняется внутри шага");
  });
});

it("moves the working action, questions and total without changing answer keys or request handling", async () => {
  const plan = compileComposition({ preset: "retail", modules: ["forms", "calculator", "requests"], integrations: [] });
  const design: ModuleInterfaceDesign = { roles: { customer: {
    home_blocks: ["action", "intro"], primary: "forms", primary_label: "Оформить доставку",
    screens: { forms: {
      title: "Анкета для доставки", screen_blocks: ["module", "intro"],
      form_blocks: ["actions", "total", "fields"], field_order: [2, 1],
      form_steps: [{ title: "Перевозка", fields: 2 }],
    } },
  } } };
  await preview(<MaxModulePreview preset="retail" composition={plan} design={design} />,
    async ({ customer, admin }) => {
      const home = [...customer.querySelectorAll("[data-home-block]")];
      expect(home[0].getAttribute("data-home-block")).toBe("action");
      expect(home[0].textContent).toBe("Оформить доставку");
      expect(home[1].textContent).not.toContain("Оформить доставку");
      await press(customer, "Оформить доставку");
      const inputs = [...customer.querySelectorAll("textarea")];
      expect(inputs.map(input => input.closest("label")?.textContent))
        .toEqual(["Детали задачи", "Что вам нужно?", "Удобное время", "Как с вами связаться?"]);
      const action = customer.querySelector<HTMLButtonElement>("button[data-visual-primary]")!;
      expect(action.disabled).toBe(true);
      expect(customer.textContent!.indexOf("Сохранить ответы")).toBeLessThan(customer.textContent!.indexOf("Итого 500 ₽"));
      expect(customer.textContent!.indexOf("Итого 500 ₽")).toBeLessThan(customer.textContent!.indexOf("Детали задачи"));
      expect(customer.textContent!.indexOf("Детали задачи")).toBeLessThan(customer.textContent!.indexOf("Анкета для доставки"));
      for (const [index, answer] of ["Хрупкое", "Коробка", "Утро", "Чат"].entries()) {
        await fillTextarea(inputs[index].closest("label")!, answer);
      }
      await press(customer, "Сохранить ответы · 500 ₽");
      await press(customer, "Перейти к заявке");
      await press(customer, "Отправить заявку");
      await press(admin, "Управление заявками");
      expect(admin.textContent).toContain("Коробка · Хрупкое · Утро · Чат");
      expect(admin.textContent).toContain("500 ₽");
    });
});

it("keeps the drawn action on the authored cafe home and opens the existing sections for each role", async () => {
  const hat = { kind: "path", d: "M25 120 Q65 101 97 102 L115 37 Q160 21 205 37 L223 102 Q255 101 295 120 Q160 151 25 120Z", color: "#573b88" } as const;
  const design: ModuleInterfaceDesign = { roles: {
    customer: {
      visual_style: "poster",
      primary_art: { shapes: [hat], motion: { rotate: -18, rise: 12, scale: 1.08, duration_ms: 560 } },
    },
    staff: {
      primary: "booking", primary_label: "К броням", home_layout: "sections-first",
      primary_art: { shapes: [hat], motion: null },
    },
  } };
  await preview(<MaxModulePreview preset="cafe" composition={composition} design={design} />, async ({ customer, staff, admin }) => {
    expect(Array.from(customer.querySelectorAll("[data-home-block]"), node => node.getAttribute("data-home-block")))
      .toEqual(["intro", "sections"]);
    expect(Array.from(staff.querySelectorAll("[data-home-block]"), node => node.getAttribute("data-home-block")))
      .toEqual(["sections", "intro"]);
    const action = customer.querySelector<HTMLButtonElement>("button[data-visual-primary]")!;
    const art = action.querySelector<HTMLElement>("[data-action-art]")!;
    const drawing = art.querySelector("svg")!;
    expect(action.type).toBe("button");
    expect(action.textContent).toBe("Посмотреть меню");
    expect(action.querySelector("a, button, [tabindex]")).toBeNull();
    expect(drawing.getAttribute("viewBox")).toBe("0 0 320 160");
    expect(drawing.getAttribute("aria-hidden")).toBe("true");
    expect(drawing.getAttribute("focusable")).toBe("false");
    expect(drawing.querySelector("path")?.getAttribute("d")).toBe(hat.d);
    expect(drawing.querySelector("path")?.getAttribute("fill")).toBe(hat.color);
    expect(art.style.getPropertyValue("--action-turn")).toBe("-18deg");
    expect(art.style.getPropertyValue("--action-duration")).toBe("560ms");
    expect(staff.querySelector("[data-action-art]")?.hasAttribute("data-motion")).toBe(false);
    expect(admin.querySelector("[data-action-art]")).toBeNull();
    await press(customer, "Посмотреть меню");
    expect(customer.querySelector("[data-action-art]")).toBeNull();
    expect(customer.textContent).toContain("Гранола с ягодами");
    await press(staff, "К броням");
    expect(staff.querySelector("[data-action-art]")).toBeNull();
    expect(staff.querySelector("[data-visual-content] header h4")?.textContent).toBe("Брони");
  });
});

const imageFolder = "https://yleum.ru/minio/omnia-images/12345678-1234-1234-1234-123456789abc";
const imageUrl = (symbol: string) => `${imageFolder}/${symbol.repeat(32)}.png`;
const imageArtwork = { background: "#122334", shapes: [{ kind: "circle" as const, x: 45, y: 55, radius: 10, color: "#ffffff" }] };

it("renders assets in every art slot and keeps the animated main action usable after an image error", async () => {
  const design: ModuleInterfaceDesign = { roles: { customer: {
    primary: "catalog", primary_label: "Открыть меню",
    home_artwork: { ...imageArtwork, image: { url: imageUrl("a"), kind: "photo" } },
    primary_art: { shapes: imageArtwork.shapes, image: { url: imageUrl("b"), kind: "cutout" },
      motion: { rotate: -18, rise: 12, scale: 1.08, duration_ms: 560 } },
    components: [{ slot: "body", title: "О выпечке", art_position: "right",
      artwork: { ...imageArtwork, image: { url: imageUrl("c"), kind: "illustration" } } }],
    screens: { catalog: { artwork: { ...imageArtwork, image: { url: imageUrl("d"), kind: "photo" } } } },
  } } };
  await preview(<MaxModulePreview preset="cafe" composition={composition} design={design} />, async ({ customer }) => {
    const hero = customer.querySelector('[data-home-block="artwork"] [data-visual-image="photo"]')!;
    const photo = hero.querySelector("img")!;
    expect(photo.getAttribute("src")).toBe(imageUrl("a"));
    expect(photo.alt).toBe("");
    expect(photo.hidden).toBe(true);
    expect(hero.querySelector("circle")).toBeTruthy();
    await act(async () => photo.dispatchEvent(new Event("load")));
    expect(photo.hidden).toBe(false);
    expect(hero.querySelector("circle")).toBeNull();
    expect(customer.querySelector('[data-art-position="right"] [data-visual-image="illustration"] img')?.getAttribute("src"))
      .toBe(imageUrl("c"));

    const action = customer.querySelector<HTMLElement>("button[data-visual-primary] [data-action-art]")!;
    const cutout = action.querySelector('[data-visual-image="cutout"] img')!;
    expect(cutout.getAttribute("src")).toBe(imageUrl("b"));
    expect(action.style.getPropertyValue("--action-duration")).toBe("560ms");
    await act(async () => cutout.dispatchEvent(new Event("error")));
    expect(action.querySelector("img")).toBeNull();
    expect(action.querySelector("circle")?.getAttribute("cx")).toBe("45");
    await press(customer, "Открыть меню");
    expect(customer.querySelector('[data-visual-content="catalog"] [data-visual-image="photo"] img')?.getAttribute("src"))
      .toBe(imageUrl("d"));
  });
});

it("keeps the vector and never requests image URLs outside the canonical image path", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  const root = createRoot(host);
  const invalid = [imageUrl("a").replace("https:", "http:"), imageUrl("b").replace("yleum.ru", "yleum.ru.example"),
    imageUrl("C"), `${imageUrl("d")}?raw=1`, `${imageUrl("e")}\n`, `${imageFolder}/one.png`];
  try {
    await act(async () => root.render(invalid.map(url =>
      <Artwork key={url} art={{ ...imageArtwork, image: { url, kind: "photo" } }} />)));
    expect(host.querySelectorAll("img")).toHaveLength(0);
    expect(host.querySelectorAll("svg circle")).toHaveLength(invalid.length);
  } finally {
    await act(async () => root.unmount());
  }
});

it("keeps conditional and newly added fields inside the same form as step groups change", () => {
  const fields = ["address", "optional", "weight", "notes", "new"].map(id => ({ id }));
  const steps = [{ title: "Адрес", fields: 1 }, { title: "Дополнительно", fields: 1 }, { title: "Груз", fields: 1 }];
  expect(formPages(fields, fields.filter(field => field.id !== "optional"), steps)).toEqual([
    { title: "Адрес", fields: [fields[0]] },
    { title: "Груз", fields: fields.slice(2) },
  ]);
  expect(formPages(fields, fields).map(page => page.fields)).toEqual([fields.slice(0, 3), fields.slice(3)]);
});

it("keeps private drafts and calculations separate and shares only submitted requests", async () => {
  await preview(<AddonRoles />, async ({ customer, staff, admin }) => {
    await fillTextarea(customer, "Личная заметка");
    await press(staff, "Больше");
    await press(customer, "Сохранить ответы · 500 ₽");
    expect(customer.textContent).toContain("Личная заметка");
    for (const team of [staff, admin]) expect(team.textContent).not.toContain("Личная заметка");
    await press(customer, "Отправить заявку");
    expect(staff.textContent).toContain("Личная заметка");
    await press(staff, "Взять в работу");
    await press(admin, "Завершить");
    await press(admin, "Да, завершить");
    expect(customer.textContent).toContain("Выполнена");
  });
});

it("takes a staff request from the project preview to the owner and returns to its updated status", async () => {
  const plan = compileComposition({ preset: "retail", modules: ["forms", "calculator", "requests", "documents"], integrations: [] });
  await preview(<MaxModulePreview preset="retail" projectName="Ворса" composition={plan} layout="project" />,
    async ({ customer, staff, admin, host }) => {
      const roleTabs = host.querySelector<HTMLElement>('[aria-label="Чей экран показать"]')!;
      await press(customer, "Анкеты");
      await fillTextarea(customer, "Личный черновик клиента");
      await press(host, "Создать заявку как сотрудник");
      expect(staff.getAttribute("data-current-phone")).toBe("true");
      expect(staff.querySelector("textarea")?.value).toBe("");
      expect(staff.textContent).toContain("изменения видны только в предпросмотре");
      await fillTextarea(staff, "Нужно подготовить смету");
      await press(staff, "Рассчитать стоимость");
      await press(staff, "Больше");
      await press(staff, "К анкете");
      expect(staff.querySelector("textarea")?.value).toBe("Нужно подготовить смету");
      await press(staff, "Сохранить черновик · 1000 ₽");
      expect(staff.querySelector('article[data-visual-card]')?.textContent).toContain("Черновик");
      expect(staff.textContent).toContain("Нажмите «Отправить заявку»");

      await press(roleTabs, "Администратор");
      await press(admin, "Управление заявками");
      expect(admin.textContent).toContain("Отправленные заявки клиента и сотрудника появятся здесь");
      expect(admin.textContent).not.toContain("Нужно подготовить смету");
      await press(admin, "Документы");
      await press(roleTabs, "Сотрудник");
      await press(staff, "Отправить заявку");
      await press(staff, "Посмотреть у администратора");
      expect(admin.getAttribute("data-current-phone")).toBe("true");
      const ownerRequest = admin.querySelector('article[data-visual-card]')!;
      expect(ownerRequest.textContent).toContain("Нужно подготовить смету");
      expect(ownerRequest.textContent).toContain("От сотрудника");
      expect(ownerRequest.textContent).toContain("1000 ₽");
      await press(admin, "Взять в работу");
      await press(admin, "Завершить");
      await press(admin, "Да, завершить");
      await press(roleTabs, "Сотрудник");
      await press(staff, "Создать заявку");
      await press(roleTabs, "Администратор");
      await press(admin, "Вернуться к заявкам сотрудника");
      expect(staff.getAttribute("data-current-phone")).toBe("true");
      expect(staff.querySelector('article [data-visual-status]')?.textContent).toBe("Выполнена");

      await press(roleTabs, "Клиент");
      await press(customer, "Заявки");
      expect(customer.textContent).not.toContain("Нужно подготовить смету");
      await press(customer, "Заполнить анкету");
      expect(customer.querySelector("textarea")?.value).toBe("Личный черновик клиента");
      await press(customer, "Сохранить ответы · 500 ₽");
      await press(customer, "Открыть документ");
      expect(customer.textContent).toContain("Личный черновик клиента");
      expect(customer.textContent).not.toContain("Нужно подготовить смету");
      expect(admin.textContent).not.toContain("Личный черновик клиента");
    });
});

it("remembers the employee's form step and answers while switching to another screen", async () => {
  const plan = compileComposition({ preset: "retail", modules: ["forms", "requests"], integrations: [] });
  const design: ModuleInterfaceDesign = { roles: { staff: { screens: { forms: { form_steps: [
    { title: "Задача", fields: 1 }, { title: "Уточнения", fields: 3 },
  ] } } } } };
  await preview(<MaxModulePreview preset="retail" composition={plan} layout="project" design={design} />,
    async ({ customer, staff, host }) => {
      await press(host, "Создать заявку как сотрудник");
      await fillTextarea(staff, "Подготовить договор");
      await press(staff, "Дальше");
      expect(staff.textContent).toContain("Шаг 2 из 2");
      await fillTextarea(staff, "Договор поставки");
      await press(staff, "Заявки");
      await press(customer, "Анкеты");
      expect(customer.querySelector("textarea")?.value).toBe("");
      await press(staff, "Создать заявку");
      expect(staff.textContent).toContain("Шаг 2 из 2");
      expect(staff.querySelector("textarea")?.value).toBe("Договор поставки");
      await press(staff, "Назад");
      expect(staff.querySelector("textarea")?.value).toBe("Подготовить договор");
    });
});

it("reserves dates, retains the original total and lets the guest and owner cancel with confirmation", async () => {
  await preview(<AddonRoles />, async ({ customer, staff, admin }) => {
    await press(customer, "Забронировать");
    expect(admin.textContent).toContain("Подтверждена · 1500 ₽");
    expect(customer.textContent).toContain("Зал занят");
    expect(staff.textContent).not.toContain("Отменить бронь");
    await press(admin, "Отменить бронь");
    await press(admin, "Оставить как есть");
    expect(customer.textContent).toContain("Подтверждена");
    await press(customer, "Отменить бронь");
    await press(customer, "Да, отменить");
    expect(admin.textContent).toContain("Бронь отменена");
  });
});

it("binds generated React screens and product cards to the preview cart and checkout", async () => {
  const source = (...children: Frontend["compiled"]["root"]["children"]): Frontend => ({
    jsx: "<section/>", css: ".page {display:grid}",
    compiled: {
      scope: "0123456789abcdef", slots: [], links: [],
      root: { tag: "section", className: "page", children },
      rules: [
        { selector: ".page", body: "display:grid;font-size:clamp(42px,16vw,72px);gap:2.5dvh;padding:1vmin" },
        { selector: ".page > .order [data-add] svg path", body: "stroke:currentColor" },
        { selector: ".page [data-category][data-selected]", body: "color:#abc" },
      ],
    },
  });
  const rail = source(...["home", "catalog", "more"].map((to, index) => ({
    tag: "Go", to, className: "tab", children: [{ text: ["Пирс", "Напитки", "Другие разделы"][index] }],
  })));
  rail.compiled.scope = "0123456789abcd00";
  rail.compiled.links = ["home", "catalog", "more"];
  rail.compiled.rules = [
    { selector: ".page", body: "display:flex" },
    { selector: ".tab", body: "transition:transform 180ms ease" },
    { selector: ".tab:active", body: "transform:scale(.95)" },
  ];
  const design: ModuleInterfaceDesign = { roles: { customer: {
    direction: { font: "sans" }, navigation_frontend: rail,
    frontend: source({ tag: "Go", to: "catalog", children: [{ text: "Попробовать кофе" }] }),
    screens: { catalog: {
      frontend: source({ text: "Наше утро" }, { tag: "Module", children: [] }),
      item_frontend: source({ tag: "Name", children: [] }, { tag: "Price", children: [] },
        { tag: "Buy", className: "order", children: [
          { tag: "Icon", d: "M2 12h20", children: [] }, { text: "Хочу" },
        ] }),
    } },
  } } };
  await preview(<MaxModulePreview preset="cafe" composition={composition} design={design} />, async ({ customer, staff }) => {
    expect(staff.querySelector("[data-yleum-ui]")).toBeNull();
    const rules = () => customer.querySelector("[data-yleum-ui] style")?.textContent;
    const bodyFont = () => customer.querySelector<HTMLElement>('[data-role="customer"]')?.style.getPropertyValue("--preview-body-font");
    expect(bodyFont()).toMatch(/^"Yleum Module Golos Text"/);
    expect(rules()).toContain("clamp(42px,16cqw,72px)!important;gap:2.5cqh!important;padding:1cqmin!important");
    expect(design.roles.customer?.frontend?.compiled.rules[0].body).toContain("16vw");
    expect(rules()).toContain(".yu-0123456789abcdef-page > .yu-0123456789abcdef-order [data-add] svg path");
    const selected = () => customer.querySelector("[data-visual-navigation] [data-selected]")?.textContent;
    expect(selected()).toBe("Пирс");
    expect(customer.querySelector("[data-visual-navigation] style")?.textContent)
      .toContain("prefers-reduced-motion:no-preference");
    await press(customer, "Напитки");
    expect(selected()).toBe("Напитки");
    await press(customer, "Другие разделы");
    expect(customer.querySelector('[aria-label="Найти раздел"]')).toBeTruthy();
    await press(customer, "Пирс");
    await press(customer, "Попробовать кофе");
    expect(bodyFont()).toMatch(/^"Yleum Module Golos Text"/);
    expect(rules()).toContain("16cqw");
    expect(customer.querySelector("[data-yleum-items] style")?.textContent).toContain("16cqw");
    expect(customer.textContent).toContain("Наше утро");
    expect(customer.querySelectorAll("[data-yleum-items] style")).toHaveLength(1);
    expect(customer.querySelector("[data-field=name]")?.textContent).toBe("Капучино");
    const first = () => customer.querySelector("[data-items] [data-item]");
    expect(first()?.querySelector("[data-add]")?.textContent).toBe("Хочу");
    expect(first()?.querySelector("[data-add] svg path")?.getAttribute("d")).toBe("M2 12h20");
    await press(customer, "Капучино");
    expect(customer.querySelector("[data-yleum-items]")).toBeNull();
    await press(customer, "Назад в меню");
    await press(customer, "Добавить «Капучино»");
    expect(first()?.querySelector("[data-add]")).toBeNull();
    expect(first()?.querySelector("[data-stepper] [data-count]")?.textContent).toBe("1");
    expect(first()?.querySelector("[data-plus]")).toBeTruthy();
    expect(first()?.querySelector("[data-minus]")).toBeTruthy();
    await press(customer, "Убрать «Капучино»");
    expect(first()?.querySelector("[data-add]")?.textContent).toBe("Хочу");
    await press(customer, "Добавить «Капучино»");
    await press(customer, "Корзина · 1 шт. 250 ₽");
    await press(customer, "Заказать за 250 ₽");
    expect(staff.textContent).toContain("Капучино");
  });
});

it.each(["project", "draft"] as const)("keeps the %s editor preview interactive without tutorial copy", async layout => {
  const catalog = {items: [], pending: false, failed: false, retry() {}};
  await preview(<MaxModulePreview layout={layout} projectData appearanceStage={layout === "draft"}
    composition={composition} catalogHref="/catalog" catalog={catalog} preset="cafe" />, async ({host}) => {
    const header = host.querySelector("header")!;
    expect(header.textContent).toContain(layout === "project" ? "Предпросмотр" : "Живой предпросмотр");
    expect(header.textContent).not.toMatch(/Каталог из проекта|Как проверить приложение|тестовый заказ|Как наполнить каталог/);
    if (layout === "project") {
      expect(header.querySelector("a")?.getAttribute("href")).toBe("/catalog");
      await press(header, "Ошибка");
      expect(header.querySelector('[aria-pressed=true]')?.textContent).toBe("Ошибка");
    }
  });
});
