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
    const file = name.startsWith("common/") ? name + ".ts" : `modules/reminders/src/lib/modular/reminders/${name}.ts`;
    const script = ts.transpileModule(read(file), {
      compilerOptions: { module: ts.ModuleKind.CommonJS, esModuleInterop: true },
    }).outputText;
    new Function("exports", "require", script)(exports, key => dependencies[key]);
    return exports;
  }
  dependencies["./business-trial"]=dependencies["@/lib/modular/business-trial"]=load("common/src/lib/modular/business-trial");
  for (const name of ["access","transaction"]) dependencies["@/lib/modular/"+name] = load("common/src/lib/modular/"+name);
  const store = load("store");
  dependencies["./store"] = store;
  return { ...store, ...load("rpc"), ...dependencies["@/lib/modular/transaction"] };
}

async function inProject(sources, work) {
  const { Pool } = require(path.join(modules, "pg"));
  const schema = "reminders_test_" + randomUUID().replaceAll("-", "");
  const pool = new Pool({ connectionString, options: "-c search_path=" + schema });
  await pool.query("create schema " + schema);
  try {
    await pool.query(read("common/drizzle/0100_module_team.sql"));
    for (const source of sources) {
      const migration = source === "booking" ? "0140_module_booking.sql" : "0167_module_resources.sql";
      await pool.query(read(`modules/${source}/drizzle/${migration}`));
    }
    await pool.query(read("modules/reminders/drizzle/0168_module_reminders.sql"));
    for (const migration of ["0198_module_status_consent","0199_module_status_events","0200_module_delivery_errors"])
      await pool.query(read("modules/reminders/drizzle/"+migration+".sql"));
    if(sources.includes("resources")) await pool.query(read("modules/resources/drizzle/0188_module_resource_handover.sql"));
    if(sources.includes("resources")) await pool.query(read("modules/resources/drizzle/0189_module_resource_extensions.sql"));
    if(sources.includes("booking")) for (const migration of ["0171_module_booking_closures","0173_module_booking_offers","0174_module_booking_absences"])
      await pool.query(read("modules/booking/drizzle/"+migration+".sql"));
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


test("status events stop after refusal, withdrawal, opt-out or a newer offer", {skip}, async () => {
  await inProject(["booking"],async (pool,api) => {
    const visitor = customer("201");
    await pool.query("insert into module_team(max_user_id,role) values ('400','staff')");
    await api.saveReminderSettings(admin,settings());
    await api.saveReminderPreference(visitor,true,true);
    const slots = (await pool.query(`insert into module_booking_slots(service,staff_id,starts_at,ends_at,time_zone,price_minor)
      select 'Укладка','400',now()+n*interval '1 day',now()+n*interval '1 day'+interval '1 hour','UTC',0
      from generate_series(1,2) n returning id`)).rows;
    const id = (await pool.query("insert into module_bookings(slot_id,customer_id) values($1,'201') returning id",[slots[0].id])).rows[0].id;
    const offer = async () => {
      await pool.query(`insert into module_booking_offers(booking_id,target_id) values ($1,$2)
        on conflict(booking_id) do update set id=gen_random_uuid()`,[id,slots[1].id]);
      await api.queueStatus(pool,["reminders"],id,"offer");
    };
    await offer();
    const first = await claim(api);
    assert.equal(first.kind,"offer");
    const verified = await api.handleModuleReminder({op:"module-reminder-check",claim:first.id});
    assert.deepEqual((await verified.json()).reminder,first);
    await api.failed(first.id,"rejected");
    assert.equal(await api.verifyReminder(first.id),null);
    await offer();
    assert.equal(await api.retryReminder(admin,first.id),false);
    const second = await claim(api);
    await pool.query("delete from module_booking_offers where booking_id=$1",[id]);
    assert.equal(await api.verifyReminder(second.id),null);
    await offer();
    const third = await claim(api);
    await pool.query("insert into module_bookings(slot_id,customer_id) values($1,'202')",[slots[1].id]);
    assert.equal(await api.verifyReminder(third.id),null);
    await pool.query("update module_bookings set status='cancelled' where slot_id=$1",[slots[1].id]);
    await offer();
    const fourth = await claim(api);
    await api.saveReminderPreference(visitor,true,false);
    assert.equal(await api.verifyReminder(fourth.id),null);
    await api.saveReminderPreference(visitor,true,true);
    assert.equal(await claim(api),null);
    await offer();
    const disabled = settings();
    disabled.delete("enabled");
    assert.equal(await api.saveReminderSettings({id:"400",role:"admin"},disabled),false);
    await api.saveReminderSettings(admin,disabled);
    await api.saveReminderSettings(admin,settings());
    assert.equal(await claim(api),null);
    await offer();
    const refused = await claim(api);
    await api.failed(refused.id,"token");
    assert.equal((await api.deliveryLog()).find(item=>item.claim===refused.id).retry,true);
    const retry = await Promise.all([api.retryReminder(admin,refused.id),api.retryReminder(admin,refused.id)]);
    assert.equal(retry.filter(Boolean).length,1);
    const pending = await claim(api);
    assert.equal(await api.retryReminder(admin,pending.id),false);
    await api.failed(pending.id,"unknown");
    assert.equal(await api.failed(pending.id,"rejected"),false);
    assert.equal(await api.retryReminder(admin,pending.id),false);
    assert.equal(await claim(api),null);
    assert.equal(await api.saveReminderPreference({id:visitor.id,role:"staff"},false),true);
    assert.equal(await api.loadReminderPreference(visitor),false);
  });
});

test("extended rentals use the new date once, stop on return, and preserve unknown claims", {skip}, async () => {
  await inProject(["resources"],async (pool,api) => {
    await api.saveReminderSettings(admin,settings());
    await api.saveReminderPreference(customer("601"),true);
    const create = async () => (await pool.query(`with resource as (
      insert into module_resources(name,quantity,unit_price_minor,time_zone)
        values ('Палатка',1,0,'UTC') returning id
    ) insert into module_resource_reservations(resource_id,customer_id,request_id,resource_name,starts_on,ends_on,quantity,unit_price_minor,time_zone)
      select id,'601',gen_random_uuid(),'Палатка',(now() at time zone 'UTC')::date-2,
        (now() at time zone 'UTC')::date+1,1,0,'UTC' from resource returning id`)).rows[0].id;
    const extend = id => pool.query(`insert into module_resource_extensions(reservation_id,previous_end,new_end,extra_minor,actor)
      select id,ends_on-1,ends_on,0,'601' from module_resource_reservations where id=$1`,[id]);
    const id = await create();
    const sent = await claim(api);
    assert.ok(await api.verifyReminder(sent.id));
    await api.confirmReminder(sent.id);
    // Simulate an earlier dispatch before extension to tomorrow.
    await extend(id);
    const current = await claim(api);
    assert.notEqual(current.id,sent.id);
    assert.ok(await api.verifyReminder(current.id));
    assert.equal((await api.deliveryLog()).find(row=>row.claim===current.id).subject,id.slice(0,8));
    assert.equal(await claim(api),null);
    await pool.query(`insert into module_resource_handover(reservation_id,issued_at,issued_by,returned_at,returned_by,returned_on)
      values ($1,now(),'400',now(),'400',current_date)`,[id]);
    assert.equal(await api.verifyReminder(current.id),null);
    const other = await create();
    const uncertain = await claim(api);
    await api.failed(uncertain.id,"unknown");
    await extend(other);
    assert.equal(await claim(api),null);
    assert.equal(await api.retryReminder(admin,uncertain.id),false);
  });
});
