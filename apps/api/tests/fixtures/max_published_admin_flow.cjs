// The signed MAX/Yleum identities are test inputs. Storage, role resolution and
// navigation come from the packaged application selected by the Python test.
const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");

const deps = process.env.QA_MAX_MODULE_NODE_MODULES;
const root = process.env.QA_MAX_MODULE_COMPILED_APP;
const connectionString = process.env.QA_MAX_MODULE_TEST_DATABASE_URL;
const migrations = ["0202_module_admin_links.sql", "0203_module_admin_revocations.sql"];

function packagedRuntime(overrides) {
  const ts = require(path.join(deps, "typescript"));
  const cache = new Map();
  function load(name, parent = root) {
    if (Object.hasOwn(overrides, name)) return overrides[name];
    if (name.startsWith("node:")) return require(name);
    if (!name.startsWith(".") && !name.startsWith("@/"))
      return require(path.join(deps, name));
    const base = name.startsWith("@/") ? path.join(root, "src", name.slice(2)) : path.resolve(parent, name);
    const file = base.endsWith(".json") ? base : base + ".ts";
    assert.ok(file.startsWith(root + path.sep));
    if (cache.has(file)) return cache.get(file);
    if (file.endsWith(".json")) return JSON.parse(fs.readFileSync(file, "utf8"));
    const output = ts.transpileModule(fs.readFileSync(file, "utf8"), {
      compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true },
    }).outputText;
    const exports = {};
    cache.set(file, exports);
    new Function("exports", "require", output)(exports, (key) => load(key, path.dirname(file)));
    return exports;
  }
  return load;
}

test("owner links a verified MAX account on an existing publication without touching transactions", async () => {
  assert.ok(["localhost", "127.0.0.1", "[::1]"].includes(new URL(connectionString).hostname));
  const { Pool } = require(path.join(deps, "pg"));
  const schema = "pub_admin_" + randomUUID().replaceAll("-", "");
  const pool = new Pool({ connectionString, options: "-c search_path=" + schema });
  const identity = { project_id: randomUUID(), owner_id: randomUUID(), publication_id: randomUUID() };
  Object.assign(process.env, {
    YLEUM_OWNER_PROJECT_ID: identity.project_id,
    YLEUM_OWNER_ID: identity.owner_id,
    YLEUM_OWNER_PUBLICATION_ID: identity.publication_id,
    YLEUM_OWNER_ASSERTION_KEY: require("node:crypto").randomBytes(32).toString("hex"),
  });
  let user = null;
  const incoming = new Headers();
  const load = packagedRuntime({
    "@/lib/db": { pool },
    "next/cache": { revalidatePath: () => {} },
    "next/navigation": { redirect: () => { throw Error("unexpected redirect"); } },
    "next/headers": { headers: async () => incoming },
    "@/lib/max/session": { getMaxUser: async () => user },
  });
  const { resolveModuleActor } = load("@/lib/modular/actor");
  const { requestAdminLink } = load("@/lib/modular/live-management/action");
  const { handleModuleAdminLink } = load("@/lib/modular/live-management/rpc");
  const { appNavigation, activeSection } = load("@/lib/modular/navigation");
  const sections = load("@/lib/modular/composition.json").install_order;
  const sql = (query, values) => pool.query(query, values).then(result => result.rows);
  const business = async () => ({
    orders: await sql("select * from module_orders order by id"),
    bookings: await sql("select * from module_bookings order by id"),
    slots: await sql("select * from module_booking_slots order by id"),
  });
  const confirm = async (code, operation = randomUUID(), owner = identity) => {
    const response = await handleModuleAdminLink({
      op: "module-admin-link-confirm", code, operation_id: operation,
    }, owner);
    assert.ok(response);
    return { status: response.status, body: await response.json() };
  };
  const currentRole = async () => (await resolveModuleActor()).role;
  const adminAccess = async (op, fields) => {
    const response = await handleModuleAdminLink({ op, ...fields }, identity);
    assert.ok(response);
    return { status: response.status, body: await response.json() };
  };
  const admins = async () => {
    const response = await adminAccess("module-admin-access-list", { cursor: null });
    assert.equal(response.status, 200);
    return response.body.admins;
  };
  const revoke = (reference, operation_id) =>
    adminAccess("module-admin-access-revoke", { reference, operation_id });
  const destinations = async () => appNavigation(sections, await currentRole(), false);
  const migrate = file => sql(fs.readFileSync(path.join(root, "drizzle", file), "utf8"));
  let created = false;
  try {
    await sql("create schema " + schema);
    created = true;
    // Install the previous version, give it business data, then upgrade in place.
    for (const file of fs.readdirSync(path.join(root, "drizzle")).sort())
      if (!migrations.includes(file)) await migrate(file);
    await sql(
      "insert into module_orders(customer_id,checkout_id,total_minor) values('707',$1,14000)",
      [randomUUID()]
    );
    await sql(`
      with slot as (
        insert into module_booking_slots(service,staff_id,starts_at,ends_at,time_zone,price_minor)
        values ('Session','42',now(),now()+interval '1 hour','UTC',7000) returning id
      )
      insert into module_bookings(slot_id,customer_id) select id,'707' from slot
    `);
    const before = await business();
    assert.equal(before.orders.length, 1);
    assert.equal(before.bookings.length, 1);
    for (const migration of migrations) await migrate(migration);
    assert.deepEqual(await business(), before);
    assert.equal((await requestAdminLink()).code, undefined);
    user = { id: "preview" };
    assert.equal((await requestAdminLink()).code, undefined);
    user = { id: "1415510141" };
    assert.equal(await currentRole(), "customer");
    assert.equal((await destinations()).some(item => item.id === "team"), false);
    assert.deepEqual(await sql("select 1 from module_admin_links"), []);
    const issue = async () => {
      const { code } = await requestAdminLink();
      assert.match(code, /^[0-9a-f]{16}$/);
      return code;
    };
    const login = () => handleModuleAdminLink({
      op: "module-desktop-login", code_hash: "a".repeat(64), ticket_hash: "b".repeat(64),
    }, identity);
    incoming.set("x-omnia-desktop-member", user.id);
    assert.equal((await login()).status, 400);
    const obsolete = await issue(), expired = await issue();
    assert.equal((await confirm(obsolete)).status, 400);
    await sql("update module_admin_links set expires_at=now()-interval '1 second'");
    assert.equal((await confirm(expired)).status, 400);
    assert.equal(await currentRole(), "customer");
    const code = await issue();
    for (const key of ["project_id", "owner_id", "publication_id"]) {
      assert.equal((await confirm(code, randomUUID(), { ...identity, [key]: randomUUID() })).status, 400);
    }
    assert.equal((await confirm("")).status, 400);
    assert.equal(await currentRole(), "customer");
    const operation = randomUUID();
    const responses = await Promise.all([confirm(code, operation), confirm(code, operation)]);
    for (const response of responses) {
      assert.deepEqual(response, { status: 200, body: { available: true, admin_count: 1 } });
    }
    assert.equal(await currentRole(), "admin");
    const { membership } = await (await login()).json();
    assert.match(membership, /^\d+$/);
    incoming.set("x-omnia-desktop-grant", membership);
    assert.deepEqual(await resolveModuleActor(), { id:user.id, role:"admin", desktop:true });
    const { invite } = load("@/lib/modular/team-actions");
    const form = new FormData();
    form.set("label", "Desktop test");
    assert.ok((await invite({ message: "" }, form)).token);
    assert.equal((await sql("select issuer from module_team_invites where label='Desktop test'"))[0].issuer, user.id);
    incoming.delete("x-omnia-desktop-grant");
    assert.equal(activeSection({ section: "team" }, await destinations()), "team");
    assert.equal((await sql("select 1 from module_team_log")).length, 2);
    assert.equal((await confirm(code)).status, 400);
    assert.equal((await confirm(await issue(), operation)).status, 409);

    // Two owner sessions can race a retry and a revoke. Whichever locks first,
    // the final state is revoked and neither replay creates a second audit entry.
    const [listed] = await admins();
    assert.match(listed.reference, /^[0-9a-f]{64}$/);
    const revokeOperation = randomUUID();
    const [retry, removal, duplicate] = await Promise.all([
      confirm(code, operation), revoke(listed.reference, revokeOperation), revoke(listed.reference, revokeOperation),
    ]);
    assert.ok(retry.status === 200 || retry.status === 409);
    assert.equal(removal.status, 200);
    assert.equal(duplicate.status, 200);
    assert.deepEqual(await admins(), []);
    assert.equal(await currentRole(), "customer");
    assert.equal((await sql("select 1 from module_team_log")).length, 3);
    assert.equal((await confirm(code, operation)).status, 409);

    // A verified, freshly approved membership has a new reference. Neither an
    // earlier confirmation nor an earlier revoke may affect the new membership.
    const newCode = await issue(), newOperation = randomUUID();
    assert.equal((await confirm(newCode, newOperation)).status, 200);
    const [newMember] = await admins();
    assert.notEqual(newMember.reference, listed.reference);
    incoming.set("x-omnia-desktop-grant", membership);
    assert.equal(await resolveModuleActor(), null);
    await assert.rejects(invite({ message: "" }, form));
    incoming.delete("x-omnia-desktop-grant");
    assert.equal((await revoke(listed.reference, revokeOperation)).status, 200);
    assert.equal((await revoke(listed.reference, randomUUID())).status, 409);
    assert.equal((await revoke(newMember.reference, revokeOperation)).status, 409);
    assert.equal(await currentRole(), "admin");
    // Membership changed since the confirmed operation. A retry cannot regrant it.
    await sql("update module_team set role='staff', granted_at=clock_timestamp() where max_user_id=$1", [user.id]);
    await sql("insert into module_staff_limits(max_user_id,area) values($1,'orders')", [user.id]);
    assert.equal((await confirm(newCode, newOperation)).status, 409);
    const staffCode = await issue();
    assert.equal((await confirm(staffCode)).status, 409);
    assert.equal(await currentRole(), "staff");
    assert.deepEqual(
      await sql("select area from module_staff_limits where max_user_id=$1", [user.id]),
      [{ area: "orders" }]
    );
    assert.equal((await sql("select 1 from module_team_log")).length, 4);
    assert.deepEqual(await business(), before);
  } finally {
    try { if (created) await sql("drop schema " + schema + " cascade"); }
    finally { await pool.end(); }
  }
});
