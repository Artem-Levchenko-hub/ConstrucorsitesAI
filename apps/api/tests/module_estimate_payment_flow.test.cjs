// Run with QA_MAX_MODULE_NODE_MODULES and a disposable QA_MAX_MODULE_TEST_DATABASE_URL.
// For a standalone check, set QA_MAX_MODULE_PGLITE to a locally installed PGlite module.
const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");

const templates = path.resolve(__dirname, "../src/yleum_api/templates/max-modular/v1");
const modules = process.env.QA_MAX_MODULE_NODE_MODULES;
const databaseUrl = process.env.QA_MAX_MODULE_TEST_DATABASE_URL;
const pgliteModule = process.env.QA_MAX_MODULE_PGLITE;
const read = file => readFileSync(path.join(templates, file), "utf8");

class ManagementError extends Error {
  constructor(code, status) {
    super(code);
    this.status = status;
  }
}

function loadModuleFiles(pool) {
  const ts = require(path.join(modules, "typescript"));
  const dependencies = {
    zod: require(path.join(modules, "zod")),
    "@/lib/db": { pool },
    "@/lib/modular/composition.json": {
      install_order: ["payments", "forms", "calculator", "requests"],
      composition: { integrations: ["yookassa"] },
    },
    "@/lib/omnia/management-resources": { ManagementError },
  };
  function load(file) {
    const exports = {};
    const code = ts.transpileModule(read(file), {
      compilerOptions: { module: ts.ModuleKind.CommonJS, esModuleInterop: true },
    }).outputText;
    new Function("exports", "require", code)(exports, name => {
      assert.ok(name in dependencies, `Missing dependency: ${name}`);
      return dependencies[name];
    });
    return exports;
  }
  for (const file of ["money", "transaction"]) {
    dependencies[`@/lib/modular/${file}`] = load(`common/src/lib/modular/${file}.ts`);
  }
  dependencies["./model"] = load("modules/forms/src/lib/modular/forms/model.ts");
  return {
    ...load("modules/forms/src/lib/modular/forms/store.ts"),
    ...load("modules/payments/src/lib/modular/payments/store.ts"),
    ...load("integrations/transactions/src/lib/modular/integration-rpc.ts"),
  };
}

async function database() {
  if (databaseUrl) {
    const { Pool } = require(path.join(modules, "pg"));
    const schema = "estimate_payment_test_" + randomUUID().replaceAll("-", "");
    const pool = new Pool({ connectionString: databaseUrl, options: "-c search_path=" + schema });
    await pool.query(`create schema ${schema}`);
    return {
      pool,
      migrate: sql => pool.query(sql),
      async close() {
        await pool.query(`drop schema ${schema} cascade`);
        await pool.end();
      },
    };
  }
  const { PGlite } = require(pgliteModule);
  const pg = new PGlite();
  const pool = {
    async query(sql, args) {
      const result = await pg.query(sql, args);
      return { ...result, rowCount: result.affectedRows || result.rows.length };
    },
    async connect() { return { query: this.query, release() {} }; },
  };
  return { pool, migrate: sql => pg.exec(sql), close: () => pg.close() };
}

test("approved estimate has one full payment visible to its buyer and the team", {
  skip: !modules || !(databaseUrl || pgliteModule),
}, async () => {
  const db = await database();
  const { pool } = db;
  try {
    const api = loadModuleFiles(pool);
    for (const file of [
      "common/drizzle/0100_module_team.sql",
      "modules/forms/drizzle/0165_module_forms.sql",
      "integrations/transactions/drizzle/0151_module_online_payments.sql",
      "integrations/transactions/drizzle/0169_module_form_payments.sql",
    ]) await db.migrate(read(file));
    const staff = { id: "101", role: "staff" };
    const buyer = { id: "102", role: "customer" };
    const stranger = { id: "103", role: "customer" };
    await pool.query("insert into module_team (max_user_id, role) values ($1, 'staff')", [staff.id]);
    const { id: formId } = (await pool.query(`
      insert into module_forms (title, fields, accepts_requests, published, base_price_minor)
      values ('Съёмка', '[]', true, true, 100001) returning id
    `)).rows[0];
    const { id: subject } = (await pool.query(`
      insert into module_form_submissions (form_id, owner_id, submission_key, form_revision,
        title, answers, quote_minor, quote_lines, accepts_requests)
      values ($1, $2, gen_random_uuid(), 1, 'Выездная съёмка', '[]', 264050, '[]', true)
      returning id
    `, [formId, buyer.id])).rows[0];
    await pool.query("insert into module_form_requests (submission_id) values ($1)", [subject]);
    async function rpc(op, actor = buyer, fields = {}) {
      return (await api.handleModuleIntegration({ op, kind: "estimate", subject, actor: actor.id, ...fields })).json();
    }
    const sources = { hasEstimates: true };
    assert.deepEqual(await api.listPayments(buyer, sources, "all", true), []);
    await assert.rejects(rpc("module-payment-reserve"), { message: "quote_changed", status: 409 });
    assert.equal(await api.approveFormEstimate(buyer, subject), false);
    assert.equal(await api.approveFormEstimate(staff, subject), true);
    assert.equal(await api.approveFormEstimate(staff, subject), true);
    await pool.query("update module_forms set base_price_minor = 1 where id = $1", [formId]);
    await assert.rejects(rpc("module-payment-reserve", stranger), { message: "not_found", status: 404 });
    const first = await rpc("module-payment-reserve");
    assert.equal(first.amount, "264050");
    assert.deepEqual(first.lines, [{ name: "Выездная съёмка", quantity: 1, unit_minor: "264050" }]);
    assert.deepEqual(await rpc("module-payment-reserve"), first);
    await assert.rejects(rpc("module-payment-reserve", staff), { message: "not_found", status: 404 });
    await assert.rejects(rpc("module-payment-current", stranger), { message: "not_found", status: 404 });
    assert.equal((await rpc("module-payment-current", staff)).customer_id, buyer.id);
    assert.equal(await api.changeFormRequestStatus(staff, subject, "new", "cancelled"), false);
    await assert.rejects(rpc("module-payment-settle", buyer, {
      intent: first.id, amount: "1", state: "succeeded",
    }), { message: "quote_changed", status: 409 });
    await rpc("module-payment-settle", buyer, { intent: first.id, amount: first.amount, state: "canceled" });
    const second = await rpc("module-payment-reserve");
    assert.notEqual(second.id, first.id);
    await assert.rejects(rpc("module-payment-settle", buyer, {
      intent: first.id, amount: first.amount, state: "succeeded",
    }), { message: "quote_changed", status: 409 });
    const settled = { intent: second.id, amount: second.amount, state: "succeeded" };
    assert.deepEqual(await rpc("module-payment-settle", staff, settled),
      { id: second.id, amount: "264050", state: "succeeded" });
    assert.deepEqual(await rpc("module-payment-reserve"),
      { id: second.id, amount: "264050", state: "succeeded", customer_id: buyer.id });
    assert.equal(await api.changeFormRequestStatus(staff, subject, "new", "cancelled"), false);
    assert.deepEqual(await api.listPayments(stranger, sources, "all", true), []);
    for (const actor of [buyer, staff]) {
      const [result] = await api.listPayments(actor, sources, "paid", true);
      assert.equal(result.amount, "264050");
      assert.equal(result.method, "online");
    }
    assert.equal((await api.listOwnFormRequests(buyer))[0].paymentState, "succeeded");
    assert.equal((await api.listTeamFormRequests(staff, null, 0))[0].paymentState, "succeeded");
  } finally {
    await db.close();
  }
});
