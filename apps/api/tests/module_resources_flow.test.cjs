// Run with the isolated template dependencies and PostgreSQL test database:
// QA_MAX_MODULE_NODE_MODULES, QA_MAX_MODULE_TEST_DATABASE_URL, node --test.
const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");

const root = path.resolve(__dirname, "../src/yleum_api/templates/max-modular/v1");
const read = file => readFileSync(path.join(root, file), "utf8");
const modules = process.env.QA_MAX_MODULE_NODE_MODULES;
const connectionString = process.env.QA_MAX_MODULE_TEST_DATABASE_URL;

function loadStore(pool, moduleName = "resources") {
  const ts = require(path.join(modules, "typescript"));
  const dependencies = { zod: require(path.join(modules, "zod")), "@/lib/db": { pool } };
  function load(file) {
    const exports = {};
    const source = ts.transpileModule(read(file), {
      compilerOptions: { module: ts.ModuleKind.CommonJS, esModuleInterop: true },
    }).outputText;
    new Function("exports", "require", source)(exports, name => dependencies[name]);
    return exports;
  }
  for (const name of ["money", "transaction"]) {
    dependencies[`@/lib/modular/${name}`] = load(`common/src/lib/modular/${name}.ts`);
  }
  const base = `modules/${moduleName}/src/lib/modular/${moduleName}`;
  if (moduleName === "forms") {
    dependencies["./model"] = load(base + "/model.ts");
    dependencies["@/lib/modular/composition.json"] = { install_order: ["forms", "requests"] };
  }
  return load(base + "/store.ts");
}

function form(values) {
  const result = new FormData();
  for (const [key, value] of Object.entries(values)) result.set(key, String(value));
  return result;
}

function day(today, offset) {
  return new Date(Date.parse(today) + offset * 86400000).toISOString().slice(0, 10);
}

const owner = { role: "admin", id: "preview" };
const visitor = { role: "customer", id: "21" };
const other = { role: "customer", id: "22" };

test("resource reservation add-on runs against its own migrations", {
  skip: !modules || !connectionString,
}, async t => {
  const { Pool } = require(path.join(modules, "pg"));
  const schema = "resource_test_" + randomUUID().replaceAll("-", "");
  const pool = new Pool({ connectionString, options: "-c search_path=" + schema });
  await pool.query("create schema " + schema);
  try {
    // Load the public store first, then exercise the live migration with no other modules installed.
    const api = loadStore(pool);
    await pool.query(read("modules/resources/drizzle/0167_module_resources.sql"));
    async function add(name, quantity, price) {
      const request = form({ id: randomUUID(), name, quantity, price, timeZone: "Europe/Moscow" });
      assert.equal(await api.addResource(visitor, request), "forbidden");
      assert.equal(await api.addResource(owner, request), "added");
      assert.equal(await api.addResource(owner, request), "added");
      const matches = (await api.listResources()).filter(resource => resource.name === name);
      assert.equal(matches.length, 1);
      return matches[0];
    }
    function selection(resource, from, until, quantity = 1) {
      return { resource: resource.id, start: day(resource.today, from), end: day(resource.today, until), quantity: String(quantity) };
    }
    function confirm(terms, totalMinor, requestId = randomUUID()) {
      return form({ ...terms, totalMinor, requestId });
    }

    await t.test("validates local calendar days and keeps the accepted total in kopecks", async () => {
      const request = { id: randomUUID(), name: "Проектор", quantity: "3", price: "120,05", timeZone: "Europe/Moscow" };
      assert.equal(await api.addResource(owner, form({ ...request, timeZone: "Europe/Nowhere" })), "invalid");
      assert.equal(await api.addResource(owner, form({ ...request, price: "120,005" })), "invalid");
      const resource = await add("Проектор", 3, "120,05");
      const terms = selection(resource, 1, 4, 2);
      const quote = await api.quoteResource(terms);
      assert.equal(quote.status, "available");
      assert.equal(quote.remaining, 3);
      assert.equal(quote.days, 3);
      assert.equal(quote.totalMinor, 72030);
      for (const invalid of [
        { ...terms, start: "2030-02-29" }, selection(resource, -1, 4), selection(resource, 3, 3),
        selection(resource, 3, 2), selection(resource, 1, 367), selection(resource, 1, 2, 0),
      ]) assert.equal((await api.quoteResource(invalid)).status, "invalid");
      assert.equal((await api.reserveResource(visitor, confirm(terms, 72029))).status, "changed");
      const saved = await api.reserveResource(visitor, confirm(terms, quote.totalMinor));
      assert.equal(saved.status, "saved");
      const owned = await api.loadOwnedReservation(visitor, saved.id);
      assert.equal(owned.unit_price_minor, 12005);
      assert.equal(owned.starts_on, terms.start);
      assert.equal(owned.ends_on, terms.end);
      assert.equal(owned.time_zone, "Europe/Moscow");
      assert.equal(owned.status, "booked");
      const revise = (actor, quantity) => api.reviseResource(actor, form({
        id: resource.id, quantity, previous: "3:12005", price: "150",
      }));
      assert.equal(await revise(visitor, 3), "forbidden");
      assert.equal(await revise(owner, 1), "occupied");
      assert.equal(await revise(owner, 2), "updated");
      assert.equal(await revise(owner, 3), "stale");
      assert.equal((await api.loadOwnedReservation(visitor, saved.id)).unit_price_minor, 12005);
      assert.equal((await api.quoteResource(selection(resource, 6, 7))).totalMinor, 15000);
      assert.equal(await api.loadOwnedReservation(other, saved.id), null);
      assert.equal(await api.loadOwnedReservation(owner, saved.id), null);
      assert.deepEqual(await api.listResourceReservations(other, "all"), []);
      assert.equal((await api.listResourceReservations(owner, "all"))[0].id, saved.id);
      assert.equal(await api.cancelResourceReservation(other, saved.id), "unavailable");
      assert.equal(await api.cancelResourceReservation(owner, saved.id), "unavailable");
    });

    await t.test("deduplicates retries, serializes competing reservations and releases capacity on cancel", async () => {
      const resource = await add("Велосипед", 3, "100");
      const terms = selection(resource, 2, 4, 2);
      const request = confirm(terms, 40000);
      const otherRequest = confirm(terms, 40000);
      const [saved, retry, lost] = await Promise.all([
        api.reserveResource(owner, request), api.reserveResource(owner, request),
        api.reserveResource(other, otherRequest),
      ]);
      // Either actor can acquire the row first. Only the winning actor receives a reservation.
      assert.deepEqual(saved, retry);
      assert.deepEqual([saved.status, lost.status].sort(), ["saved", "unavailable"]);
      const winner = saved.status === "saved" ? owner : other;
      const winning = saved.status === "saved" ? saved : lost;
      assert.equal((await api.listResourceReservations(winner, "mine")).filter(row => row.resource_id === resource.id).length, 1);
      assert.equal((await api.quoteResource(terms)).remaining, 1);
      assert.equal(await api.cancelResourceReservation(winner, winning.id), "cancelled");
      assert.equal(await api.cancelResourceReservation(winner, winning.id), "cancelled");
      assert.equal((await api.loadOwnedReservation(winner, winning.id)).status, "cancelled");
      assert.equal((await api.quoteResource(terms)).remaining, 3);
      assert.deepEqual(await api.reserveResource(winner, winner === owner ? request : otherRequest), winning);
      assert.equal((await api.reserveResource(visitor, confirm(terms, 40000))).status, "saved");
    });

    await t.test("only an administrator can release another person's reservation from management", async () => {
      const resource = await add("Студия", 1, "0");
      const terms = selection(resource, 1, 3);
      const saved = await api.reserveResource(visitor, confirm(terms, 0));
      assert.equal(saved.status, "saved");
      for (const actor of [other, { role: "staff", id: "11" }]) {
        assert.equal(await api.cancelResourceReservation(actor, saved.id, "manage"), "unavailable");
      }
      assert.equal((await api.quoteResource(terms)).remaining, 0);
      assert.equal(await api.cancelResourceReservation(owner, saved.id, "manage"), "cancelled");
      assert.equal((await api.loadOwnedReservation(visitor, saved.id)).status, "cancelled");
      assert.equal((await api.quoteResource(terms)).remaining, 1);
    });

    await t.test("uses peak daily occupancy and returns units on the return date", async () => {
      const resource = await add("Каяк", 2, "0");
      assert.equal((await api.reserveResource(visitor, confirm(selection(resource, 1, 2), 0))).status, "saved");
      assert.equal((await api.reserveResource(other, confirm(selection(resource, 2, 3), 0))).status, "saved");
      const covering = selection(resource, 1, 3);
      assert.equal((await api.quoteResource(covering)).remaining, 1);
      assert.equal((await api.reserveResource(owner, confirm(covering, 0))).status, "saved");
      assert.equal((await api.quoteResource(covering)).status, "unavailable");
      assert.equal((await api.quoteResource(selection(resource, 3, 4, 2))).remaining, 2);
    });
  } finally {
    await pool.query("drop schema " + schema + " cascade");
    await pool.end();
  }
});

test("withdrawal is owner-only and respects both orderings of a team claim", {
  skip: !modules || !connectionString,
}, async () => {
  const { Pool } = require(path.join(modules, "pg"));
  const pool = new Pool({ connectionString, max: 1 });
  const api = loadStore(pool, "forms");
  try {
    await pool.query("create temporary table module_form_submissions(id uuid primary key, owner_id text)");
    await pool.query("create temporary table module_form_requests(submission_id uuid primary key, status text, updated_at timestamptz)");
    const id = randomUUID();
    await pool.query("insert into module_form_submissions values ($1,$2)", [id, visitor.id]);
    await pool.query("insert into module_form_requests values ($1,'new',now())", [id]);
    for (const actor of [owner, other]) assert.equal(await api.withdrawFormRequest(actor, id), false);
    assert.equal(await api.withdrawFormRequest(visitor, id), true);
    assert.equal(await api.changeFormRequestStatus(owner, id, "new", "in_progress"), false);
    await pool.query("update module_form_requests set status = 'new'");
    assert.equal(await api.changeFormRequestStatus(owner, id, "new", "in_progress"), true);
    assert.equal(await api.withdrawFormRequest(visitor, id), false);
    assert.equal((await pool.query("select status from module_form_requests")).rows[0].status, "in_progress");
  } finally {
    await pool.end();
  }
});
