// Run with the same isolated PostgreSQL and template dependencies as module_booking_flow.test.cjs.
const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");

const root = path.resolve(__dirname, "../src/yleum_api/templates/max-modular/v1");
const read = name => readFileSync(path.join(root, name), "utf8");
const modules = process.env.QA_MAX_MODULE_NODE_MODULES;
const connectionString = process.env.QA_MAX_MODULE_TEST_DATABASE_URL;
const skip = !modules || !connectionString;

function reminderApi(pool, sources) {
  const ts = require(path.join(modules, "typescript"));
  const dependencies = {
    zod: require(path.join(modules, "zod")),
    "@/lib/db": { pool },
    "@/lib/modular/composition.json": {
      install_order: [...sources, "reminders"],
      composition: { integrations: ["max-notifications"] },
    },
  };
  function load(name) {
    const exports = {};
    const file = `modules/reminders/src/lib/modular/reminders/${name}.ts`;
    const script = ts.transpileModule(read(file), {
      compilerOptions: { module: ts.ModuleKind.CommonJS, esModuleInterop: true },
    }).outputText;
    new Function("exports", "require", script)(exports, key => dependencies[key]);
    return exports;
  }
  const store = load("store");
  dependencies["./store"] = store;
  return { ...store, ...load("rpc") };
}

async function inProject(sources, work) {
  const { Pool } = require(path.join(modules, "pg"));
  const schema = "reminders_test_" + randomUUID().replaceAll("-", "");
  const pool = new Pool({ connectionString, options: "-c search_path=" + schema });
  await pool.query("create schema " + schema);
  try {
    for (const source of sources) {
      const migration = source === "booking" ? "0140_module_booking.sql" : "0167_module_resources.sql";
      await pool.query(read(`modules/${source}/drizzle/${migration}`));
    }
    await pool.query(read("modules/reminders/drizzle/0168_module_reminders.sql"));
    await work(pool, reminderApi(pool, sources));
  } finally {
    await pool.query("drop schema " + schema + " cascade");
    await pool.end();
  }
}

const customer = id => ({ id, role: "customer" });
const admin = { id: "preview", role: "admin" };
const staff = { id: "400", role: "staff" };

function settings() {
  const form = new FormData();
  form.set("enabled", "yes");
  form.set("booking_lead_minutes", "60");
  form.set("rental_reminder_time", "00:00");
  return form;
}

async function claim(api, attempt = randomUUID()) {
  const response = await api.handleModuleReminder({ op: "module-reminder-claim", claim: attempt });
  assert.equal(response.status, 200);
  return (await response.json()).reminder;
}

test("booking claims require admin enable and consent and serialize with a cancellation", { skip }, async () => {
  await inProject(["booking"], async (pool, api) => {
    const initial = await pool.query("select count(*)::int as count from module_reminder_settings");
    assert.equal(initial.rows[0].count, 0);
    assert.deepEqual(await api.loadReminderSettings(), {
      enabled: false, booking_lead_minutes: 60, rental_reminder_time: "10:00",
    });
    async function book(owner, minutes, status = "booked") {
      const { rows } = await pool.query(`with slot as (
        insert into module_booking_slots(service,staff_id,starts_at,ends_at,time_zone,price_minor)
        values ('Стрижка','400',now()+make_interval(mins=>$2),now()+make_interval(mins=>$2+15),'Asia/Tomsk',0)
        returning id
      ) insert into module_bookings(slot_id,customer_id,status) select id,$1,$3 from slot returning id`,
      [owner, minutes, status]);
      return rows[0].id;
    }
    await book("201", -4);
    await book("201", 8, "cancelled");
    await book("201", 90);
    await book("202", 2);
    const cancellable = await book("201", 15);
    await book("201", 25);

    assert.equal(await api.saveReminderSettings(staff, settings()), false);
    assert.equal(await api.saveReminderPreference(customer("201"), true), true);
    assert.equal(await api.saveReminderPreference(customer("202"), true), true);
    assert.equal(await api.saveReminderPreference(customer("202"), false), true);
    assert.equal(await api.loadReminderPreference(customer("202")), false);
    assert.equal(await claim(api), null);
    assert.equal(await api.saveReminderSettings(admin, settings()), true);

    const cancellation = await pool.connect();
    try {
      await cancellation.query("begin");
      await cancellation.query("update module_bookings set status = 'cancelled' where id=$1", [cancellable]);
      const results = await Promise.all(Array.from({ length: 5 }, () => claim(api)));
      const [delivery] = results.filter(Boolean);
      assert.equal(results.filter(Boolean).length, 1);
      assert.equal(delivery.kind, "booking");
      assert.equal(delivery.customer_id, "201");
      assert.equal(delivery.title, "Стрижка");
      assert.match(delivery.event_label, /^\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}$/);
      const before = await pool.query("select subject_id,sent_at from module_reminder_dispatches where id=$1", [delivery.id]);
      assert.notEqual(before.rows[0].subject_id, cancellable);
      assert.equal(before.rows[0].sent_at, null);
      assert.equal(await claim(api), null);
      const response = await api.handleModuleReminder({ op: "module-reminder-confirm", claim: delivery.id });
      assert.deepEqual(await response.json(), { confirmed: true });
      const after = await pool.query("select sent_at from module_reminder_dispatches where id=$1", [delivery.id]);
      assert.ok(after.rows[0].sent_at instanceof Date);
      await book("201", 30);
      assert.equal(await claim(api, delivery.id), null);
      assert.equal((await claim(api)).customer_id, "201");
    } finally {
      await cancellation.query("commit");
      cancellation.release();
    }
    assert.equal(await claim(api), null);
    assert.equal(await api.handleModuleReminder({ op: "describe" }), null);
    assert.equal((await api.handleModuleReminder({ op: "module-reminder-claim", actor: "202" })).status, 400);
  });
});

test("rental claims use the saved return date and local time without booking tables", { skip }, async () => {
  await inProject(["resources"], async (pool, api) => {
    await api.saveReminderSettings(admin, settings());
    await api.saveReminderPreference(customer("601"), true);
    const { rows: [resource] } = await pool.query(`insert into module_resources(name,quantity,unit_price_minor,time_zone)
      values ('Велосипед',1,0,'Pacific/Kiritimati') returning id`);
    async function rent(delta, status) {
      const { rows } = await pool.query(`with value as (
        select (now() at time zone 'Pacific/Kiritimati')::date + $3::integer as return_on
      ) insert into module_resource_reservations(resource_id,customer_id,request_id,resource_name,
        starts_on,ends_on,quantity,unit_price_minor,time_zone,status,cancelled_at)
        select $1,'601',$2,'Велосипед',return_on-1,return_on,1,0,'Pacific/Kiritimati',$4,
          case when $4 = 'cancelled' then now() end from value
        returning to_char(ends_on,'DD.MM.YYYY') as return_label`, [resource.id, randomUUID(), delta, status]);
      return rows[0].return_label;
    }
    await rent(0, "booked");
    await rent(1, "cancelled");
    await rent(2, "booked");
    const expected = await rent(1, "booked");
    const delivery = await claim(api);
    assert.equal(delivery.kind, "rental");
    assert.equal(delivery.customer_id, "601");
    assert.equal(delivery.event_label, expected);
    assert.ok(new Date(delivery.expires_at) > new Date());
    assert.equal(await claim(api), null);
  });
});

test("an app with both sources claims booking and rental reminders", { skip }, async () => {
  await inProject(["booking", "resources"], async (pool, api) => {
    await api.saveReminderSettings(admin, settings());
    await api.saveReminderPreference(customer("791"), true);
    await pool.query(`with slot as (
      insert into module_booking_slots(service,staff_id,starts_at,ends_at,time_zone,price_minor)
      values ('Запись','400',now()+interval '10 minutes',now()+interval '25 minutes','UTC',0) returning id
    ) insert into module_bookings(slot_id,customer_id) select id,'791' from slot`);
    await pool.query(`with resource as (
      insert into module_resources(name,quantity,unit_price_minor,time_zone)
      values ('Аренда',1,0,'UTC') returning id
    ) insert into module_resource_reservations (resource_id,customer_id,request_id,resource_name,
      starts_on,ends_on,quantity,unit_price_minor,time_zone)
      select id,'791',gen_random_uuid(),'Аренда',(now() at time zone 'UTC')::date,
        (now() at time zone 'UTC')::date+1,1,0,'UTC' from resource`);
    assert.deepEqual([(await claim(api)).kind, (await claim(api)).kind].sort(), ["booking", "rental"]);
    assert.equal(await claim(api), null);
  });
});
