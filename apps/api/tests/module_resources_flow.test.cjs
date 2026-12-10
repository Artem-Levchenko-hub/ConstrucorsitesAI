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
  dependencies["node:crypto"] = require("node:crypto");
  dependencies["./business-trial"] = dependencies["@/lib/modular/business-trial"] =
    load("common/src/lib/modular/business-trial.ts");
  for (const name of ["money", "transaction", "access"]) {
    dependencies[`@/lib/modular/${name}`] = load(`common/src/lib/modular/${name}.ts`);
  }
  const base = `modules/${moduleName}/src/lib/modular/${moduleName}`;
  if (moduleName === "forms") {
    dependencies["node:crypto"]=require("node:crypto");
    dependencies["./model"] = load(base + "/model.ts");
    dependencies["@/lib/modular/composition.json"] = { install_order: ["forms", "requests"] };
    return {...load(base+"/store.ts"),...load(base+"/workflow.ts")};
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
    await pool.query(read("common/drizzle/0100_module_team.sql"));
    await pool.query(read("common/drizzle/0185_module_staff_limits.sql"));
    await pool.query("insert into module_team(max_user_id,role) values ('11','staff')");
    // Simulate deployment over a real reservation made before deposits existed.
    const legacy = (await pool.query(`
      with item as (insert into module_resources(name,quantity,unit_price_minor,time_zone)
        values ('Старый комплект',1,100,'UTC') returning id)
      insert into module_resource_reservations
        (resource_id,customer_id,request_id,resource_name,starts_on,ends_on,quantity,unit_price_minor,time_zone)
      select id,'21',gen_random_uuid(),'Старый комплект',(now() at time zone 'UTC')::date,
        (now() at time zone 'UTC')::date+1,1,100,'UTC' from item returning id
    `)).rows[0];
    for (const migration of ["0187_module_resource_terms","0188_module_resource_handover","0189_module_resource_extensions"]) {
      await pool.query(read("modules/resources/drizzle/"+migration+".sql"));
    }
    const staff = { role:"staff", id:"11" };
    const previous = await api.loadOwnedReservation(visitor,legacy.id);
    assert.equal(previous.deposit_minor,0);
    assert.equal(previous.prep_days,0);
    assert.equal(await api.recordHandover(staff,form({reservation:legacy.id,action:"issue",note:"Кейс"})),"issued");
    assert.equal(await api.recordHandover(staff,form({reservation:legacy.id,action:"return"})),"returned");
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

    await t.test("deposit terms, preparation, issue, damage and recorded settlement are shared safely",async () => {
      const item = await add("Камера",2,"100");
      const terms = selection(item,0,2,2);
      const old = confirm(terms,40000);
      assert.equal(await api.reviseResource(owner,form({
        id:item.id,quantity:2,previous:api.termsVersion(item),price:"100",deposit:"1000,25",prep:1,
      })),"updated");
      assert.equal((await api.reserveResource(visitor,old)).status,"changed");
      const quote = await api.quoteResource(terms);
      assert.equal(quote.depositMinor,200050);
      old.set("depositMinor",String(quote.depositMinor));
      const saved = await api.reserveResource(visitor,old);
      assert.equal(saved.status,"saved");
      assert.equal((await api.quoteResource(selection(item,2,3))).remaining,0);
      assert.equal((await api.quoteResource(selection(item,3,4))).remaining,2);
      const calendar = await api.weeklyCapacity(item,item.today);
      assert.equal(calendar[2].entries[0].state,"Подготовка");
      const act = (who,action,fields={})=>api.recordHandover(who,form({reservation:saved.id,action,...fields}));
      const kit = {note:"Камеры 1 и 2 в чехлах",received:200050};
      assert.equal(await act(visitor,"issue",kit),"forbidden");
      await pool.query("insert into module_staff_limits values ('11','resources')");
      assert.equal(await api.canWork(staff),false);
      assert.equal(await act(staff,"issue",kit),"forbidden");
      await pool.query("delete from module_staff_limits where max_user_id='11'");
      assert.equal(await act(staff,"issue",{...kit,received:0}),"invalid");
      assert.equal(await act(staff,"issue",kit),"issued");
      assert.equal(await act(staff,"issue",kit),"stale");
      assert.equal(await api.cancelResourceReservation(owner,saved.id,"manage"),"unavailable");
      assert.equal(await act(staff,"return",{note:"Трещина корпуса"}),"returned");
      assert.equal((await api.quoteResource(selection(item,5,6))).remaining,0);
      assert.equal(await act(staff,"restore"),"forbidden");
      assert.equal(await act(owner,"restore"),"restored");
      assert.equal((await api.quoteResource(selection(item,0,1))).remaining,0);
      assert.equal((await api.quoteResource(selection(item,1,2))).remaining,2);
      assert.equal(await act(staff,"settle",{refunded:"2000,50"}),"forbidden");
      assert.equal(await act(owner,"settle",{refunded:"2500"}),"settlement");
      assert.equal(await act(owner,"settle",{refunded:"1800"}),"settlement");
      assert.equal(await act(owner,"settle",{refunded:"1800",note:"Ремонт"}),"settled");
      assert.equal(await act(owner,"settle",{refunded:"2000,50"}),"settlement");
      const receipt = await api.loadOwnedReservation(visitor,saved.id);
      assert.equal(receipt.refunded_minor,180000);
      assert.equal(receipt.settlement_note,"Ремонт");
      assert.equal(receipt.issue_note,kit.note);
      assert.equal(receipt.damage,"Трещина корпуса");
      assert.equal(await api.loadOwnedReservation(other,saved.id),null);
    });

    await t.test("overdue units remain unavailable until actual return and revoked staff cannot release them",async () => {
      const item = await add("Микрофон",1,"0");
      const saved = await api.reserveResource(visitor,confirm(selection(item,0,1),0));
      const act = action => api.recordHandover(staff,form({reservation:saved.id,action,note:action==="issue"?"В футляре":""}));
      assert.equal(await act("issue"),"issued");
      await pool.query("update module_resource_reservations set starts_on=starts_on-2, ends_on=ends_on-2 where id=$1",[saved.id]);
      assert.equal((await api.quoteResource(selection(item,2,3))).remaining,0);
      assert.equal((await api.weeklyCapacity(item,item.today))[0].entries[0].state,"Просрочено");
      await pool.query("delete from module_team where max_user_id='11'");
      assert.equal(await act("return"),"forbidden");
      await pool.query("insert into module_team(max_user_id,role) values ('11','staff')");
      assert.equal(await act("return"),"returned");
      assert.equal((await api.quoteResource(selection(item,2,3))).remaining,1);
    });

    await t.test("numbered units cannot be issued twice or removed while out",async () => {
      const item = await add("Объектив",2,"0");
      const visits = await Promise.all([visitor,other].map(actor =>
        api.reserveResource(actor,confirm(selection(item,0,1),0))));
      const issue = (visit,units) => api.recordHandover(staff,form({
        reservation:visit.id,action:"issue",note:"Без царапин",units,
      }));
      const race = await Promise.all(visits.map(visit => issue(visit,"2")));
      assert.deepEqual([...race].sort(),["issued","units"]);
      assert.deepEqual(await api.availableUnits(item.id),[1]);
      const loser = race.indexOf("units");
      assert.equal(await api.cancelResourceReservation(owner,visits[loser].id,"manage"),"cancelled");
      assert.equal(await api.reviseResource(owner,form({
        id:item.id,quantity:1,previous:api.termsVersion(item),price:"0",
      })),"assigned");
      assert.deepEqual((await api.weeklyCapacity(item,item.today))[0].entries[0].units,[2]);
    });

    await t.test("extension and a new rental compete for one interval under the same lock",async () => {
      const item = await add("Штатив",1,"20");
      const request = confirm(selection(item,0,2),4000);
      const saved = await api.reserveResource(visitor,request);
      const extend = form({reservation:saved.id,previous:day(item.today,2),end:day(item.today,4),extra:4000});
      assert.equal(await api.extendResource(other,extend),"stale");
      const [result,next] = await Promise.all([
        api.extendResource(visitor,extend),api.reserveResource(other,confirm(selection(item,2,4),4000)),
      ]);
      assert.ok((result==="extended" && next.status==="unavailable") || (result==="conflict" && next.status==="saved"));
      if (result==="conflict") {
        assert.equal(await api.cancelResourceReservation(other,next.id),"cancelled");
        assert.equal(await api.extendResource(visitor,extend),"extended");
      }
      assert.equal(await api.extendResource(visitor,extend),"stale");
      assert.deepEqual(await api.reserveResource(visitor,request),saved);
      const visit = await api.loadOwnedReservation(visitor,saved.id);
      assert.equal(visit.extensions.length,1);
      assert.equal(visit.extensions[0].extra,4000);
      assert.equal(api.reservationTotalMinor(visit),8000);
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
    await pool.query("create temporary table module_team(max_user_id text primary key,granted_at timestamptz)");
    await pool.query("create temporary table module_team_profiles(max_user_id text primary key,display_name text)");
    await pool.query(read("modules/forms/drizzle/0193_module_request_events.sql").replace("CREATE TABLE","CREATE TEMPORARY TABLE"));
    await pool.query("insert into module_form_requests values ($1,'new',now())", [id]);
    for (const actor of [owner, other]) assert.equal(await api.withdrawFormRequest(actor, id), false);
    assert.equal(await api.withdrawFormRequest(visitor, id), true);
    assert.equal(await api.updateRequest(owner,id,0,"take",form({})), "changed");
    await pool.query("update module_form_requests set status = 'new'");
    assert.equal(await api.updateRequest(owner,id,0,"take",form({})), "updated");
    assert.equal(await api.withdrawFormRequest(visitor, id), false);
    assert.equal((await pool.query("select status from module_form_requests")).rows[0].status, "in_progress");
  } finally {
    await pool.end();
  }
});
