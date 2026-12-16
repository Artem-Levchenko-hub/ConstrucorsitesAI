const assert = require("node:assert/strict");
const { existsSync, readFileSync, readdirSync } = require("node:fs");
const { join, resolve, dirname } = require("node:path");
const test = require("node:test");

const root = resolve(__dirname, "../src/yleum_api/templates/max-modular/v1");
const dependencies = process.env.QA_MAX_MODULE_NODE_MODULES || resolve(__dirname, "../../web/node_modules");
function dependency(name) {
  if (name === "zod" && !existsSync(join(dependencies, name))) {
    const store = join(dependencies, ".pnpm");
    const version = readdirSync(store).find(entry => entry.startsWith("zod@"));
    return require(join(store, version, "node_modules", name));
  }
  // Resolve package exports (including @json-render/react/schema) as the app does.
  return require(require.resolve(name, { paths: [dependencies] }));
}

const ts = dependency("typescript");
const { createElement, useContext } = dependency("react");
const { renderToStaticMarkup } = dependency("react-dom/server");

function template(role = "customer", design = {}, preset = "retail", modules = ["analytics", "orders", "forms", "calculator"]) {
  const actor = { id: "preview", role };
  const empty = () => null;
  const mocks = {
    "@/lib/modular/interface.json": { roles: { [role]: design } },
    "@/lib/modular/composition.json": { composition: { preset }, install_order: modules },
    "@/lib/omnia/catalog-server": { getYleumServerAppConfig: async () => ({ config: { app_name: "Пример" } }) },
    "@/lib/modular/actor": { resolveModuleActor: async () => actor },
    "@/lib/modular/controls": { MemberProfile: ({ children }) => children, MoreSections: empty },
    "@/lib/modular/cafe-place": { CafePlace: empty },
    "@/lib/modular/invitations": { IncomingInvite: empty, JoinForm: empty, AdminLinkForm: empty },
    "@/lib/modular/live-management/store": { linkableMaxId: () => false, publishedIdentity: () => null },
    "@/lib/modular/clients": { ClientLink: empty, Clients: empty },
    "@/lib/modular/team": { ModuleTeam: empty },
    "@/lib/modular/views": { CafeTasks: empty, ModuleViews: () => createElement("button", { type: "submit" }, "Рабочее действие") },
    "@/lib/modular/appearance": { resolveAppearance: () => ({ style: {} }) },
  };
  const loaded = new Map();
  function load(path) {
    const source = [path + ".ts", path + ".tsx"].find(existsSync);
    assert.ok(source, `Missing fixture source ${path}`);
    if (loaded.has(source)) return loaded.get(source);
    const module = { exports: {} };
    loaded.set(source, module.exports);
    const { outputText } = ts.transpileModule(readFileSync(source, "utf8"), {
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022,
        jsx: ts.JsxEmit.ReactJSX, esModuleInterop: true },
    });
    new Function("module", "exports", "require", outputText)(module, module.exports, specifier => {
      if (Object.hasOwn(mocks, specifier)) return mocks[specifier];
      if (specifier.endsWith(".css")) return {};
      if (specifier.startsWith("@/")) return load(join(root, "common/src", specifier.slice(2)));
      if (specifier.startsWith(".")) return load(resolve(dirname(source), specifier));
      return dependency(specifier);
    });
    return module.exports;
  }
  return {
    common: name => load(join(root, "common/src", name)),
    forms: name => load(join(root, "modules/forms/src/lib/modular/forms", name)),
  };
}

function inOrder(html, ...markers) {
  let previous = -1;
  for (const marker of markers) {
    const position = html.indexOf(marker);
    assert.ok(position > previous, `Expected '${marker}' after '${markers[markers.indexOf(marker) - 1]}'`);
    previous = position;
  }
}

test("installed layout schema accepts partial plans and rejects forbidden orders", () => {
  const { readRoleDesign } = template().common("lib/modular/interface");
  const read = (name, design) => readRoleDesign({ roles: { [name]: design } }, name);
  const valid = { screen_blocks: ["module"], form_blocks: ["total"], field_order: [16, 1] };
  assert.deepEqual(read("customer", { home_blocks: ["action"], screens: { calculator: valid } }).screens.calculator, valid);
  assert.deepEqual(read("customer", { screens: { forms: { field_order: ["  Тип заявки  ", "Адрес"] } } }).screens.forms,
    { field_order: ["Тип заявки", "Адрес"] });
  assert.deepEqual(read("staff", { screens: { orders: { screen_blocks: ["module"], field_order: null } } }).screens.orders,
    { screen_blocks: ["module"], field_order: null });
  assert.deepEqual(read("customer", { screens: { orders: valid } }).screens, {});
  assert.deepEqual(read("staff", { screens: { forms: valid } }).screens, {});
  for (const bad of [{ screen_blocks: ["intro", "intro"] }, { screen_blocks: [] }, { form_blocks: ["script"] },
    { form_blocks: [] }, { field_order: [] }, { field_order: [1, 1] }, { field_order: [0] },
    { field_order: [17] }, { field_order: [1.5] }, { field_order: ["Тип заявки", 1] },
    { field_order: ["Адрес", "  АДРЕС  "] }, { field_order: [" "] }, { field_order: ["А".repeat(121)] }]) {
    assert.deepEqual(read("customer", { screens: { forms: bad } }).screens, {});
  }
});

test("installed customer home renders the full setup copy across all presets", async () => {
  const title = "Мастерская";
  const description = "О".repeat(499) + "🧁";
  const design = { home_title: title, home_description: description };
  for (const preset of ["cafe", "beauty", "retail"]) {
    const { default: Page } = template("customer", design, preset, ["catalog", "booking"]).common("app/page");
    const html = renderToStaticMarkup(await Page({ searchParams: Promise.resolve({}) }));
    assert.ok(html.includes(`<h1>${title}</h1>`), `Missing title for ${preset}`);
    assert.ok(html.includes(`<p>${description}</p>`), `Missing complete description for ${preset}`);
    if (preset === "cafe") {
      assert.match(html, /data-visual-content="catalog"/);
      assert.match(html, /Рабочее действие/);
    } else {
      assert.match(html, /href="\/\?section=catalog"/);
    }
  }

  const { readRoleDesign } = template().common("lib/modular/interface");
  const read = customer => readRoleDesign({ roles: { customer } }, "customer");
  assert.equal(read({ home_title: ` ${"🧁".repeat(60)} ` }).home_title, "🧁".repeat(60));
  assert.equal(read({ home_title: "🧁".repeat(61) }).home_title, undefined);
  assert.equal(read({ home_description: description + "а" }).home_description, undefined);
  assert.deepEqual(read({ screens: { catalog: { description: "а".repeat(161) } } }).screens, {});
});

test("an unresolved field order leaves every field in its original place", () => {
  const { orderedFields } = template().common("lib/modular/interface-visual");
  const fields = [{ id: "gate", label: "Тип заявки" }, { id: "topic", label: "Пожелания" },
    { id: "address", label: "Адрес", showWhen: { fieldId: "gate" } }];
  const ids = (items) => items.map(field => field.id);
  for (const plan of [[3, 4], [3, 0], [3, "Адрес"], ["Адрес", "Нет такого заголовка"],
    ["Адрес", "  АДРЕС  "], ["Ад"]]) {
    assert.deepEqual(ids(orderedFields(fields, plan)), ids(fields));
  }
  const ambiguous = [...fields, { id: "second-address", label: "  АДРЕС  " }];
  assert.deepEqual(ids(orderedFields(ambiguous, ["Пожелания", "Адрес"])), ids(ambiguous));
  assert.deepEqual(ids(orderedFields(fields, [3, 2])), ["gate", "address", "topic"]);
  assert.deepEqual(ids(orderedFields(fields, ["  АДРЕС  ", "Пожелания"])), ["gate", "address", "topic"]);
  const subset = fields.slice(1);
  assert.deepEqual(ids(orderedFields(fields, ["Адрес", "Тип заявки"], subset)), ["address", "topic"]);
});

test("the cafe booking sheet handles tables and services without replacing the owner's title", async () => {
  const render = async (design, query) => {
    const { default: Page } = template("customer", design, "cafe", ["catalog", "booking"]).common("app/page");
    return renderToStaticMarkup(await Page({ searchParams: Promise.resolve({ section: "booking", ...query }) }));
  };
  assert.match(await render({}, {}), /Бронь столика/);
  for (const query of [{ service: "Дегустация" }, { service: "У окна", day: "2026-12-18" }]) {
    assert.match(await render({}, query), /Бронирование/);
  }
  const custom = { screens: { booking: { title: "День на берегу" } } };
  assert.match(await render(custom, { service: "Дегустация" }), /День на берегу/);
});

test("catalog action placement is local and preserves the installed action and default theme", async () => {
  const { default: Page } = template("customer", {
    home_layout: "direct", primary: "catalog",
    screens: { catalog: { direction: { catalog_action: "right" } } },
  }, "retail", ["catalog", "cart", "orders"]).common("app/page");
  const render = async section => renderToStaticMarkup(await Page({ searchParams: Promise.resolve({ section }) }));
  const catalog = await render("catalog");
  assert.match(catalog, /data-visual-catalog-action="right"/);
  assert.doesNotMatch(catalog, /data-visual-direction=/);
  assert.equal(catalog.match(/Рабочее действие/g).length, 1);
  assert.doesNotMatch(await render("cart"), /data-visual-catalog-action=/);
});

test("direct entry renders the chosen module and honors explicit routes and screen overrides", async () => {
  const { default: Page } = template("customer", {
    home_layout: "direct", primary: "calculator", direction: { composition: "atelier" },
    screens: { calculator: { direction: { composition: "studio" } } },
  }).common("app/page");
  const render = async searchParams => renderToStaticMarkup(await Page({ searchParams: Promise.resolve(searchParams) }));
  const landing = await render({});
  assert.match(landing, /data-visual-content="calculator"/);
  assert.match(landing, /data-composition="studio"/);
  assert.equal(landing.match(/Рабочее действие/g).length, 1);
  const other = await render({ section: "orders" });
  assert.match(other, /data-visual-content="orders"/);
  assert.match(other, /data-composition="atelier"/);
  assert.match(other, /href="\/\?section=calculator"/);
});

test("the installed screen moves real subtrees in HTML order, leaving the working action intact", async () => {
  const { default: Page } = template("customer", { screens: { calculator: {
    title: "Текущий расчёт",
    components: ["top", "body", "bottom"].map(slot => ({ slot, title: `Блок ${slot}` })),
    artwork: { background: "#ffffff", shapes: [{ kind: "circle", x: 207, y: 80, radius: 30, color: "#123456" }] },
    screen_blocks: ["bottom", "module", "artwork", "intro"],
  } } }).common("app/page");
  const html = renderToStaticMarkup(await Page({ searchParams: Promise.resolve({ section: "calculator" }) }));
  inOrder(html, "Блок bottom", "Рабочее действие", 'cx="207"', "Текущий расчёт", "Блок top", "Блок body");
  assert.match(html, /<button type="submit">Рабочее действие<\/button>/);
  assert.equal(html.match(/Рабочее действие/g).length, 1);
});

test("an explicit home action keeps the staff and admin fallback destinations", async () => {
  for (const [role, destination] of [["staff", "orders"], ["admin", "analytics"]]) {
    const { default: Page } = template(role, { home_title: "Вступление", home_blocks: ["action", "intro"] }).common("app/page");
    const html = renderToStaticMarkup(await Page({ searchParams: Promise.resolve({}) }));
    inOrder(html, 'data-home-block="action"', 'data-home-block="intro"', "Вступление");
    assert.match(html, new RegExp(`data-home-block="action"><a[^>]*href="/\\?section=${destination}"`));
    assert.equal(html.match(/data-visual-primary=/g).length, 1);
  }
});

test("customer form controls preserve conditional dependencies, pages, prices and submit actions", () => {
  const runtime = template();
  const { FormDesignProvider, FormDesignContext } = runtime.common("lib/modular/form-design-context");
  const { RespondForm } = runtime.forms("respond");
  const field = (id, label, settings = {}) => ({ id, label, kind: "text", required: false, options: [], priceMinor: null, showWhen: null, ...settings });
  const fields = [field("gate", "Доставка", { kind: "checkbox" }), field("other", "Примечание"),
    field("address", "Адрес доставки", { showWhen: { fieldId: "gate", value: "yes" } }),
    field("date", "Дата доставки"), field("contact", "Телефон")];
  const definition = { title: "Расчёт", description: "", fields, basePriceMinor: 10000, acceptsRequests: true, published: true };
  const steps = [{ title: "Адреса", fields: 3 }, { title: "Контакты", fields: 2 }];
  const order = { blocks: ["actions", "total"], fields: ["  Телефон  ", "АДРЕС ДОСТАВКИ", "Примечание"] };
  function LegacyConsumer() {
    assert.deepEqual(useContext(FormDesignContext), steps);
    return null;
  }
  const render = (step, gate) => renderToStaticMarkup(createElement(FormDesignProvider, { steps, order },
    createElement(LegacyConsumer), createElement(RespondForm, {
      definition, priced: true, initial: { key: "fixture", step, answers: { gate }, sequence: 0 },
      submitAction: async () => ({ href: "/?section=orders" }), saveAction: async () => true,
    })));

  const first = render(0, "yes");
  inOrder(first, "Дальше", "Доставка", "Адрес доставки", "Примечание");
  assert.doesNotMatch(first, /Телефон|Итого/);
  assert.doesNotMatch(render(0, "no"), /Адрес доставки/);
  const last = render(1, "yes");
  inOrder(last, "Назад", "Рассчитать и сохранить", "Итого", "Телефон", "Дата доставки");
  assert.match(last, /data-visual-primary="" type="submit"/);
  assert.doesNotMatch(last, /Примечание|Адрес доставки/);
});


test("React design scopes CSS, keeps navigation and mounts the installed module once", async () => {
  const source = child => ({
    jsx: "<section/>", css: ".stage {display:grid}",
    compiled: {
      scope: "0123456789abcdef", slots: [], links: [],
      root: { tag: "section", className: "stage", children: [child] },
      rules: [{ selector: ".stage", body: "display:grid" }],
    },
  });
  const home = source({ tag: "Go", to: "catalog", children: [{ text: "Открыть витрину" }] });
  const catalog = source({ tag: "Module", children: [] });
  const app = template("customer", {
    frontend: home, screens: { catalog: { frontend: catalog } },
  }, "retail", ["catalog", "cart", "orders"]);
  const { default: Page } = app.common("app/page");
  const render = async searchParams => renderToStaticMarkup(await Page({ searchParams: Promise.resolve(searchParams) }));
  const landing = await render({});
  assert.match(landing, /href="\/\?section=catalog"[^>]*>Открыть витрину/);
  assert.match(landing, /data-yleum-ui="0123456789abcdef"/);
  assert.match(landing, /\.yu-0123456789abcdef-stage\{display:grid\}/);
  const section = await render({ section: "catalog" });
  assert.equal(section.match(/Рабочее действие/g).length, 1);
  assert.match(section, /class="yu-0123456789abcdef-stage"/);
  const { isFrontend } = app.common("lib/modular/react-frontend");
  assert.equal(isFrontend(home), true);
  home.compiled.rules[0].body = "background:url(https://example.org)";
  assert.equal(isFrontend(home), false);
  home.compiled.rules[0] = { selector: ".stage,body", body: "display:grid" };
  assert.equal(isFrontend(home), false);
});
