// Run via test_max_module_forms_upgrade.py with a fresh assembled package.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { randomUUID: uuid } = require("node:crypto");
const base = process.argv[2];
const deps = process.env.QA_MAX_MODULE_NODE_MODULES;
const ts = require(path.join(deps, "typescript"));
const { Pool } = require(path.join(deps, "pg"));
const schema = "form_test_" + uuid().replaceAll("-", "");
const pool = new Pool({
  connectionString: process.env.QA_MAX_MODULE_TEST_DATABASE_URL,
  options: "-c search_path=" + schema,
});
const read = (file) => fs.readFileSync(file, "utf8");
const modules = new Map();
function load(file) {
  if (modules.has(file)) return modules.get(file);
  const exports = {};
  modules.set(file, exports);
  const code = ts.transpileModule(read(file + ".ts"), {
    compilerOptions: {
      target: ts.ScriptTarget.ES2022,
      module: ts.ModuleKind.CommonJS,
      esModuleInterop: true,
    },
  }).outputText;
  new Function("exports", "require", code)(exports, (name) => {
    if (name === "@/lib/db") return { pool };
    if (name.startsWith("node:")) return require(name);
    if (name === "zod") return require(path.join(deps, name));
    const local = name.startsWith("@/")
      ? path.join(base, "src", name.slice(2))
      : path.resolve(path.dirname(file), name);
    return local.endsWith(".json") ? require(local) : load(local);
  });
  return exports;
}
const lib = (name) => load(path.join(base, "src/lib/modular", name));
const body = (fields) => {
  const data = new FormData();
  for (const [k, v] of Object.entries(fields)) data.set(k, v);
  return data;
};
const admin = { id: "preview", role: "admin" },
  staff = { id: "11", role: "staff" },
  buyer = { id: "90", role: "customer" },
  other = { id: "91", role: "customer" };
async function run() {
  await pool.query("create schema " + schema);
  try {
    for (const file of fs.readdirSync(path.join(base, "drizzle")).sort()) {
      if (/^0[1-9]\d\d_.*\.sql$/.test(file)) await pool.query(read(path.join(base, "drizzle", file)));
    }
    const forms = lib("forms/store"),
      policy = lib("forms/policy"),
      flow = lib("forms/workflow"),
      pdf = lib("documents/pdf");
    const id = uuid(),
      quantity = uuid(),
      flag = uuid(),
      hidden = uuid();
    const field = { required: true, optionsText: "", priceRubles: "", showWhen: null };
    const config = {
      title: "Мастерская",
      description: "",
      basePriceRubles: "",
      minimumRubles: "250",
      validDays: 5,
      retainDays: 30,
      issuer: "ООО Пример",
      logo: Buffer.alloc(30720, 145).toString("base64"),
      acceptsRequests: true,
      published: true,
      fields: [
        {
          ...field,
          id: quantity,
          kind: "number",
          label: "Количество",
          priceRubles: "100",
          tiers: [{ from: "5", rubles: "70" }],
        },
        { ...field, id: flag, kind: "checkbox", required: false, label: "Доставка" },
        { ...field, id: hidden, kind: "text", label: "Адрес", showWhen: { fieldId: flag, value: "yes" } },
      ],
    };
    assert.equal(await forms.saveFormDefinition(staff, id, 0, config), "invalid");
    assert.equal(await forms.saveFormDefinition(admin, id, 0, config), "saved");
    const key = uuid(),
      draft = { key, sequence: 2, step: 0, answers: { [quantity]: "5", [flag]: "no", [hidden]: "Скрыто" } };
    assert.equal(await policy.writeDraft(buyer, id, 1, draft), true);
    assert.equal(await policy.writeDraft(buyer, id, 1, { ...draft, sequence: 1 }), false);
    assert.deepEqual((await policy.readDraft(buyer, id, 1)).answers, { [quantity]: "5", [flag]: "no" });
    assert.equal(await policy.readDraft(other, id, 1), null);
    const send = (n, k = uuid(), v = 1) =>
      forms.saveFormSubmission(
        buyer,
        id,
        v,
        "calculator",
        body({ submissionKey: k, [quantity]: n, [hidden]: "Скрыто" }),
      );
    const saved = await send(5, key);
    assert.ok(saved.id, JSON.stringify(saved));
    assert.deepEqual(await send(5, key), saved);
    assert.equal(await policy.writeDraft(buyer, id, 1, { ...draft, sequence: 3 }), false);
    assert.equal(await policy.readDraft(buyer, id, 1), null);
    const get = (which) => forms.loadOwnFormSubmissionDetail(buyer, which);
    const entry = await get(saved.id);
    assert.equal(entry.quoteMinor, 35000);
    assert.equal(entry.answers.length, 2);
    assert.equal(entry.issuer, config.issuer);
    assert.equal(await forms.loadOwnFormSubmissionDetail(other, saved.id), null);
    assert.equal(await forms.loadOwnFormSubmissionDetail(admin, saved.id), null);
    const auth = { resolveModuleActor: async () => other };
    modules.set(path.join(base, "src/lib/modular/actor"), auth);
    const route = load(path.join(base, "src/app/api/modules/documents/route"));
    const request = new Request("https://example.invalid/?submission=" + saved.id);
    assert.equal((await route.GET(request)).status, 404);
    auth.resolveModuleActor = async () => admin;
    assert.equal((await route.GET(request)).status, 404);
    auth.resolveModuleActor = async () => buyer;
    const download = await route.GET(request);
    assert.equal(download.status, 200);
    assert.equal(download.headers.get("cache-control"), "private, no-store");
    assert.ok(Buffer.from(await download.arrayBuffer()).includes("/Subtype /Image"));
    const rendered = pdf.makeDocumentPdf(entry.title, [entry.issuer], entry.logo);
    assert.ok(rendered.includes("/Subtype /Image"));
    fs.writeFileSync(path.join(base, "example.pdf"), rendered);
    const cheap = await send(1);
    assert.equal((await get(cheap.id)).quoteMinor, 25000);
    assert.equal(await forms.sendFormRequest(buyer, saved.id), false);
    assert.equal(await policy.confirmQuote(other, saved.id), false);
    assert.equal(await policy.confirmQuote(buyer, saved.id), true);
    assert.equal(await forms.sendFormRequest(buyer, saved.id), true);
    await pool.query(
      "update module_form_receipts set valid_until=now()-interval '1 minute' where submission_id=$1",
      [cheap.id],
    );
    assert.equal(await policy.confirmQuote(buyer, cheap.id), false);
    await pool.query("update module_form_receipts set purge_after=now()-interval '1 minute'");
    assert.equal(await get(cheap.id), null);
    assert.ok(await get(saved.id));
    await pool.query("insert into module_team(max_user_id,role) values('11','staff')");
    await pool.query(
      "insert into module_team_profiles(max_user_id,display_name,position_name) values ('11','Анна','Мастер')",
    );
    const change = (actor, v, action, data = {}, request = saved.id) =>
      flow.updateRequest(actor, request, v, action, body(data));
    await pool.query("insert into module_staff_limits values ('11','requests')");
    assert.equal(await change(staff, 0, "take"), "changed");
    await pool.query("delete from module_staff_limits");
    assert.equal(await change(admin, 0, "assign", { assignee: staff.id }), "updated");
    assert.equal(await change(staff, 1, "note", { note: "Внутреннее" }), "updated");
    assert.equal(await change(staff, 1, "completed"), "changed");
    assert.ok(!JSON.stringify(await flow.customerUpdate(buyer, saved.id)).includes("Внутреннее"));
    assert.equal((await flow.teamDetail(admin, saved.id))[0].note, "Внутреннее");
    assert.equal(await flow.customerUpdate(other, saved.id), null);
    assert.equal((await forms.listTeamFormRequests(staff, null, 0)).length, 1);
    const item = uuid();
    await pool.query(
      "insert into module_catalog_items(id,name,price_minor,in_stock) values ($1,'Кофе',35000,3)",
      [item],
    );
    await pool.query("insert into module_cart_items values ($1,$2,1)", [buyer.id, item]);
    await pool.query(
      "insert into module_booking_slots(service,staff_id,starts_at,ends_at,time_zone,price_minor) values('Приём','11',now()+interval '1 day',now()+interval '25 hours','UTC',25000)",
    );
    const options = await flow.offers(staff, 0);
    const offer = (t) => ({ item: t.id, quantity: 1, kind: t.kind, token: flow.token(t) });
    assert.equal(await change(staff, 2, "propose", offer(options.items[0])), "updated");
    assert.equal(await change(other, 3, "convert"), "changed");
    await pool.query("update module_catalog_items set price_minor=36000");
    assert.equal(await change(buyer, 3, "convert"), "unavailable");
    await pool.query("update module_catalog_items set price_minor=35000");
    assert.deepEqual((await Promise.all([change(buyer, 3, "convert"), change(buyer, 3, "convert")])).sort(), [
      "changed",
      "updated",
    ]);
    assert.equal((await pool.query("select id from module_orders")).rowCount, 1);
    assert.equal((await pool.query("select quantity from module_cart_items")).rows[0].quantity, 1);
    const carry = { ...draft, key: uuid() };
    assert.equal(await policy.writeDraft(buyer, id, 1, carry), true);
    assert.equal((await forms.listFormDefinitions(buyer))[0].hasDraft, true);
    assert.equal((await forms.listFormDefinitions(other))[0].hasDraft, false);
    assert.equal(
      await forms.saveFormDefinition(admin, id, 1, {
        ...config,
        issuer: "Новая компания",
        minimumRubles: "500",
      }),
      "saved",
    );
    const migrated = await policy.readDraft(buyer, id, 2);
    assert.equal(migrated.answers[quantity], "5");
    assert.equal(migrated.step, 0);
    assert.equal(await policy.writeDraft(buyer, id, 1, { ...carry, sequence: 4 }), false);
    assert.equal((await get(saved.id)).issuer, config.issuer);
    assert.equal((await get(saved.id)).quoteMinor, 35000);
    const next = await send(1, uuid(), 2);
    assert.equal((await get(next.id)).quoteMinor, 50000);
    assert.equal(await policy.confirmQuote(buyer, next.id), true);
    assert.equal(await forms.sendFormRequest(buyer, next.id), true);
    assert.equal(await change(staff, 0, "take", {}, next.id), "updated");
    assert.equal(
      await change(staff, 1, "deadline", { deadline: new Date(Date.now() - 60000).toISOString() }, next.id),
      "updated",
    );
    for (const filter of ["mine", "late"])
      assert.equal((await forms.listTeamFormRequests(staff, filter, 0))[0].id, next.id);
    assert.equal(await change(staff, 2, "propose", offer(options.visits[0]), next.id), "updated");
    assert.equal(await change(buyer, 3, "convert", {}, next.id), "updated");
    assert.equal((await pool.query("select customer_id from module_bookings")).rows[0].customer_id, buyer.id);
  } finally {
    await pool.query("drop schema " + schema + " cascade");
    await pool.end();
  }
}
run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
