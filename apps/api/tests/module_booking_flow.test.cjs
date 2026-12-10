// Run with node --test after setting QA_MAX_MODULE_NODE_MODULES to the installed
// MAX template dependencies and QA_MAX_MODULE_TEST_DATABASE_URL to a test PG.
const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");

const root = path.resolve(__dirname, "../src/yleum_api/templates/max-modular/v1");
const read = name => readFileSync(path.join(root, name), "utf8");
const modules = process.env.QA_MAX_MODULE_NODE_MODULES;
const connectionString = process.env.QA_MAX_MODULE_TEST_DATABASE_URL;

// Execute the actual template store with a project-local test pool. No generated
// code, fixtures or test credentials are included in installed projects.
function loadStore(pool, payments = false, moduleName = "booking", preset = "cafe") {
  const ts = require(path.join(modules, "typescript"));
  const dependencies = {
    "node:crypto": require("node:crypto"),
    zod: require(path.join(modules, "zod")),
    "@/lib/db": { pool },
    "@/lib/modular/composition.json": {
      composition: { preset, integrations: payments ? ["yookassa"] : [] },
      install_order: preset === "beauty" ? ["catalog","booking"] : moduleName === "catalog" ? ["catalog"] : moduleName === "cart" ? ["catalog", "cart"] : payments ? ["booking", "payments"] : ["booking"],
    },
  };
  function load(file) {
    const exports = {};
    const source = ts.transpileModule(read(file), {
      compilerOptions: { module: ts.ModuleKind.CommonJS, esModuleInterop: true },
    }).outputText;
    new Function("exports", "require", source)(exports, name => dependencies[name]);
    return exports;
  }
  dependencies["./business-trial"] = dependencies["@/lib/modular/business-trial"] =
    load("common/src/lib/modular/business-trial.ts");
  for (const name of ["money", "transaction", "access"]) {
    dependencies["@/lib/modular/" + name] = load("common/src/lib/modular/" + name + ".ts");
  }
  if (moduleName === "cart" || moduleName === "catalog") {
    dependencies["./sheet"] = load("modules/catalog/src/lib/modular/catalog/sheet.ts");
    const kind = load("modules/catalog/src/lib/modular/catalog/kind.ts");
    dependencies["../catalog/kind"] = dependencies["./kind"] = kind;
  }
  if (moduleName === "cart") {
    for (const name of ["pickup", "fulfillment"]) {
      dependencies["./" + name] = load("modules/cart/src/lib/modular/cart/" + name + ".ts");
    }
  }
  const store = load("modules/" + moduleName + "/src/lib/modular/" + moduleName + "/store.ts");
  return moduleName === "cart"
    ? { ...store, ...dependencies["./pickup"], ...dependencies["@/lib/modular/transaction"] }
    : store;
}

test("café capacity, parallel hosts, reservation races and existing bookings", {
  skip: !modules || !connectionString,
}, async () => {
  const { Pool } = require(path.join(modules, "pg"));
  const schema = "booking_test_" + randomUUID().replaceAll("-", "");
  const pool = new Pool({ connectionString, options: "-c search_path=" + schema });
  await pool.query("create schema " + schema);
  try {
    await pool.query(read("common/drizzle/0100_module_team.sql"));
    await pool.query(read("modules/booking/drizzle/0140_module_booking.sql"));
    await pool.query("insert into module_team(max_user_id,role) values ('11','staff'),('12','staff'),('13','admin')");
    await pool.query(`insert into module_booking_slots(service,staff_id,starts_at,ends_at,time_zone,price_minor)
      values ('Старая запись','11',now()+interval '2 days',now()+interval '2 days 1 hour','Asia/Tomsk',0)`);
    await pool.query(read("modules/booking/drizzle/0161_module_booking_guests.sql"));
    await pool.query(read("common/drizzle/0170_module_team_profiles.sql"));
    await pool.query(read("modules/booking/drizzle/0171_module_booking_closures.sql"));
    await pool.query(read("modules/booking/drizzle/0172_module_booking_waitlist.sql"));
    await pool.query(read("modules/booking/drizzle/0173_module_booking_offers.sql"));
    await pool.query(read("modules/booking/drizzle/0174_module_booking_absences.sql"));
    await pool.query(read("common/drizzle/0184_module_team_log.sql"));
    await pool.query(read("common/drizzle/0185_module_staff_limits.sql"));
    const api = loadStore(pool);
    const start = new Date(Date.now() + 86400000).toISOString();
    const add = (service, staff, seats, offset = 0, price = "0", count = "1") => {
      const form = new FormData();
      const time = new Date(Date.parse(start) + offset * 3600000).toISOString();
      for (const [key, value] of Object.entries({ service, staff, seats, price, count, start: time, minutes: "60", timeZone: "Asia/Tomsk" })) {
        form.set(key, value);
      }
      return api.addBookingSlot(admin, form);
    };
    const admin = { role: "admin", id: "13" };
    const hosts = await Promise.all([add("У окна", "11", "4"), add("У  ОКНА", "12", "4")]);
    assert.deepEqual(hosts.sort(), ["added", "overlap"]);
    const buyer = { role: "customer", id: "21" };
    const other = { role: "customer", id: "22" };
    const [table] = await api.listBookingSlots(admin, "schedule", "");
    assert.equal(await add("У двери", table.staff_id, "2"), "added");
    assert.equal(await add("Личная встреча", table.staff_id, ""), "overlap");
    assert.equal(await add("Балкон", table.staff_id, "0"), "invalid");
    assert.equal((await api.listBookingSlots(buyer, "available", "", { guests: 3 })).length, 1);
    const openings = await api.availableDays(undefined, 3);
    assert.equal(openings.length, 1);
    assert.equal(openings[0].starts_at.toISOString(), start);
    assert.equal(openings[0].seats, 4);
    assert.equal(openings[0].has_capacity, true);
    assert.deepEqual(await api.availableDays(undefined, 5), []);
    const id = table.slot_id;
    assert.equal(await api.reserveSlot(buyer, id), "unavailable");
    assert.equal(await api.reserveSlot(buyer, id, "5"), "unavailable");
    const race = await Promise.all([api.reserveSlot(buyer, id, "3"), api.reserveSlot(other, id, "2")]);
    assert.deepEqual([...race].sort(), ["booked", "unavailable"]);
    const winner = race[0] === "booked" ? buyer : other;
    const guests = winner === buyer ? 3 : 2;
    assert.equal(await api.reserveSlot(winner, id, String(guests)), "booked");
    const staff = { role: "staff", id: table.staff_id };
    assert.deepEqual((await api.listBookingSlots(admin, "confirmed", "")).map(row => row.slot_id), [id]);
    const free = await api.listBookingSlots(staff, "free", "");
    assert.ok(free.some(row => row.service === "У двери"));
    assert.ok(free.every(row => !row.booking_id && row.slot_id !== id && row.starts_at > new Date()));
    assert.deepEqual(await api.listBookingSlots({ role: "staff", id: "99" }, "confirmed", ""), []);
    assert.deepEqual(await api.listBookingSlots(winner, "confirmed", ""), []);
    const [visit] = await api.listBookingSlots(staff, "schedule", "", { compact: true });
    assert.equal(visit.guests, guests);
    assert.equal((await api.listBookingSlots(admin, "schedule", "", { compact: true }))[0].guests, guests);
    assert.equal((await api.listBookingSlots(winner, "mine", ""))[0].guests, guests);
    const stranger = winner === buyer ? other : buyer;
    assert.equal(await api.updateBooking(stranger, visit.booking_id, "cancel"), "unavailable");
    assert.equal(await api.updateBooking(staff, visit.booking_id, "cancel"), "unavailable");
    assert.equal(await api.updateBooking(admin, visit.booking_id, "complete"), "unavailable");
    assert.equal(await api.updateBooking(admin, visit.booking_id, "cancel"), "updated");
    assert.equal((await api.releasedBookings(winner, 0))[0].id, visit.booking_id);
    assert.deepEqual(await api.releasedBookings(stranger, 0), []);
    assert.deepEqual(await api.releasedBookings(staff, 0), []);
    assert.equal((await api.releasedBookings(admin, 0))[0].id, visit.booking_id);
    assert.equal(await api.reserveSlot(winner, id, "1"), "booked");
    const again = (await api.listBookingSlots(winner, "mine", "")).find(row => row.slot_id === id);
    assert.equal(await api.updateBooking(winner, again.booking_id, "cancel"), "updated");
    assert.equal(await api.reserveSlot(buyer, id, "1"), "booked");
    const [legacy] = await api.listBookingSlots(buyer, "available", "Старая запись");
    assert.equal(legacy.seats, null);
    assert.equal(await api.reserveSlot(buyer, legacy.slot_id), "booked");

    await pool.query(read("modules/payments/drizzle/0150_module_payments.sql"));
    await pool.query(read("modules/payments/drizzle/0186_module_refunds.sql"));
    await pool.query(read("integrations/transactions/drizzle/0151_module_online_payments.sql"));
    const paidApi = loadStore(pool, true);
    for (const [offset, seats, price] of [[3, "4", "20"], [4, "1", "20"], [5, "4", "30"],
      [6, "4", "20"], [7, "4", "20"], [8, "4", "20"]]) {
      assert.equal(await add("Сад", "11", seats, offset, price), "added");
    }
    const [original, small, expensive, busy, a, b] = await paidApi.listBookingSlots(buyer, "available", "Сад");
    assert.equal(await paidApi.reserveSlot(buyer, original.slot_id, "3"), "booked");
    assert.equal(await paidApi.reserveSlot(other, busy.slot_id, "1"), "booked");
    const [current] = await paidApi.listBookingSlots(buyer, "mine", "Сад");
    const source = current.booking_id;
    const ledger = loadStore(pool, true, "payments");
    const invoices = actor => ledger.listPayments(actor, { hasBookings: true }, "all", false);
    const [invoice] = await invoices(buyer);
    assert.equal(invoice.slot_id, original.slot_id);
    assert.equal(invoice.subject, source);
    assert.match(invoice.visit, /\d{2}\.\d{2}\.\d{4} · \d{2}:\d{2}/);
    assert.deepEqual(await invoices({ role: "staff", id: "12" }), []);
    assert.equal((await invoices(admin)).length, 2);
    assert.equal((await ledger.listPayments(admin, { hasBookings: true }, "all", false, undefined, 1, 1)).length, 1);
    const find = (actor, journal) => ledger.listPayments(actor, { hasBookings:true }, "all", false, undefined, 0, 1, journal);
    assert.equal((await find(buyer,{number:source.slice(0,8).toUpperCase()}))[0].subject,source);
    assert.deepEqual(await find(other,{number:source}),[]);
    assert.deepEqual(await find(admin,{day:"2026-02-31"}),[]);
    assert.deepEqual(await find(admin,{number:"%"}),[]);
    const move = await paidApi.movableBooking(buyer, source);
    const offered = await paidApi.listBookingSlots(buyer, "available", "Сад", { move });
    assert.deepEqual(offered.map(slot => slot.slot_id), [a.slot_id, b.slot_id]);
    assert.equal((await paidApi.availableDays(move)).length > 0, true);
    for (const target of [small, expensive, busy]) {
      assert.equal(await paidApi.moveBooking(buyer, source, target.slot_id), "unavailable");
    }
    assert.equal((await paidApi.movableBooking(buyer, source)).guests, 3);
    await pool.query(`insert into module_online_payments(kind,subject_id,customer_id,amount_minor)
      values ('booking',$1,$2,2000)`, [source, buyer.id]);
    assert.equal(await paidApi.moveBooking(buyer, source, a.slot_id), "unchanged");
    assert.equal(await paidApi.updateBooking(admin, source, "cancel"), "unavailable");
    await pool.query("update module_online_payments set state='canceled' where subject_id=$1", [source]);
    const changes = await Promise.all([a, b].map(target => paidApi.moveBooking(buyer, source, target.slot_id)));
    assert.deepEqual(changes.sort(), ["moved", "unchanged"]);
    const updated = await paidApi.listBookingSlots(buyer, "mine", "Сад");
    assert.equal(updated.length, 1);
    assert.equal(updated[0].guests, 3);
    assert.notEqual(updated[0].booking_id, source);
    await pool.query(`insert into module_payments(kind,subject_id,customer_id,amount_minor,method,confirmed_by)
      values ('booking',$1,$2,2000,'cash','11')`, [updated[0].booking_id, buyer.id]);
    assert.equal(await paidApi.updateBooking(admin, updated[0].booking_id, "cancel"), "unavailable");
    assert.equal(await paidApi.moveBooking(buyer, updated[0].booking_id, original.slot_id), "unchanged");

    // A conflict in the middle must not open the first or the last interval.
    assert.equal(await add("Смена", "11", "", 101), "added");
    assert.equal(await add("Серия", "11", "", 100, "0", "3"), "overlap");
    assert.equal((await pool.query("select count(*) from module_booking_slots where service='Серия'")).rows[0].count, "0");
    assert.equal(await add("Серия", "11", "", 110, "0", "0"), "invalid");
    assert.equal(await add("Серия", "11", "", 110, "0", "25"), "invalid");
    const concurrent = await Promise.all(["11", "12"].map(staff => add("Терраса", staff, "4", 120, "750", "3")));
    assert.deepEqual(concurrent.sort(), ["added", "overlap"]);
    const day = (await pool.query(`
      select starts_at, ends_at, seats, price_minor from module_booking_slots s
      join module_booking_capacity c on c.slot_id=s.id where service='Терраса' order by starts_at
    `)).rows;
    assert.equal(day.length, 3);
    assert.ok(day.every(row => Number(row.seats) === 4 && Number(row.price_minor) === 75000));
    assert.deepEqual(day.map(row => +row.starts_at), [120,121,122].map(hour => Date.parse(start) + hour * 3600000));
    assert.ok(day.every(row => row.ends_at - row.starts_at === 3600000));

    const shift = new FormData();
    const instant = hours => new Date(Date.parse(start) + hours*3600000).toISOString();
    for (const [key,value] of Object.entries({service:"Неделя",staff:"11",start:instant(240),timeZone:"Asia/Tomsk",
      minutes:"60",count:"3",price:"250",pauseAfter:"1",pauseMinutes:"30",repeatStart:instant(408)})) shift.set(key,value);
    assert.equal(await api.addBookingSlot(admin, shift),"added");
    shift.set("start",instant(192));
    assert.equal(await api.addBookingSlot(admin, shift),"overlap");
    const slots = (await pool.query("select id,starts_at from module_booking_slots where service='Неделя' order by starts_at")).rows;
    assert.deepEqual(slots.map(row=>row.starts_at.toISOString()),[240,241.5,242.5,408,409.5,410.5].map(instant));
    assert.equal(await paidApi.reserveSlot(buyer,slots[0].id),"booked");
    const access = new FormData();
    access.set("access","close");
    access.set("staff","11");
    access.set("first",instant(216).slice(0,10));
    access.set("last",instant(264).slice(0,10));
    assert.equal(await api.setScheduleAccess(buyer,access),"unchanged");
    assert.equal(await api.setScheduleAccess({id:"11",role:"staff"},access),"unchanged");
    assert.equal(await api.setScheduleAccess(admin,access),"closedVisits");
    assert.equal((await paidApi.listBookingSlots(buyer,"mine","Неделя")).length,1);
    assert.equal((await paidApi.listBookingSlots(other,"available","Неделя")).length,3);
    assert.notEqual(await paidApi.reserveSlot(other,slots[1].id),"booked");
    access.set("target",slots[1].id);
    access.set("access","reopen");
    assert.equal(await api.setScheduleAccess(admin,access),"reopened");
    assert.equal(await paidApi.reserveSlot(other,slots[1].id),"booked");
    const oldVisit = (await paidApi.listBookingSlots(buyer,"mine","Неделя"))[0];
    const transfer = actor => paidApi.moveBooking(actor,oldVisit.booking_id,slots[3].id);
    assert.equal(await transfer(other),"unchanged");
    assert.equal(await transfer({id:"11",role:"staff"}),"unchanged");
    assert.equal(await transfer(admin),"moved");
    assert.equal((await paidApi.listBookingSlots(buyer,"mine","Неделя"))[0].slot_id,slots[3].id);
    const pay = new FormData();
    pay.set("kind","booking");
    pay.set("method","terminal");
    for (const actor of [buyer,other]) {
      pay.set("subject",(await paidApi.listBookingSlots(actor,"mine","Неделя"))[0].booking_id);
      pay.set("amount","24999");
      assert.equal(await ledger.recordPayment(admin,{hasBookings:true},pay),"unavailable");
      pay.set("amount","25000");
      assert.equal(await ledger.recordPayment(admin,{hasBookings:true},pay),"paid");
    }
    assert.equal((await find(admin,{method:"terminal"}))[0].terminal_total,"50000");
    assert.equal((await find(other,{method:"terminal"}))[0].terminal_total,"25000");
    assert.deepEqual(await find({id:"12",role:"staff"},{method:"terminal"}),[]);

    // Leave applies before a series exists, and reopening keeps separately closed slots closed.
    const host = {id:"11", role:"staff"};
    const secondHost = {id:"12", role:"staff"};
    const formOf = data => {
      const form = new FormData();
      for (const [k,v] of Object.entries(data)) form.set(k,v);
      return form;
    };
    const daytime = n => new Date(Date.now() + n * 86400000).toISOString().slice(0,10);
    const date1 = daytime(60), date2 = daytime(61), date3 = daytime(62);
    const leave = formOf({staff:"11",first:date2,last:date2});
    assert.equal(await api.saveAbsence(host,leave),"unchanged");
    assert.equal(await api.saveAbsence(admin,leave),"away");
    const shifts = formOf({staff:"11",service:"Укладка",start:date1+"T03:00:00Z",minutes:"60",timeZone:"Asia/Tomsk"});
    shifts.append("repeatStart",date2+"T03:00:00Z");
    shifts.append("repeatStart",date3+"T03:00:00Z");
    assert.equal(await api.addBookingSlot(admin, shifts),"skippedDays");
    const [sourceTime,laterTime] = await api.listBookingSlots(buyer,"available","Укладка");
    assert.equal(laterTime.starts_at.toISOString().slice(0,10),date3);
    const alternate = formOf({staff:"12",service:"Укладка",start:date2+"T03:00:00Z",minutes:"60",timeZone:"Asia/Tomsk"});
    assert.equal(await api.addBookingSlot(admin, alternate),"added");
    const replacement = (await api.listBookingSlots(buyer,"available","Укладка",{day:date2}))[0];
    assert.equal(await paidApi.reserveSlot(buyer,sourceTime.slot_id),"booked");
    const originalVisit = (await paidApi.listBookingSlots(buyer,"mine","Укладка"))[0].booking_id;
    assert.equal(await paidApi.moveBooking(admin,originalVisit,replacement.slot_id,true),"unavailable");
    assert.equal(await paidApi.proposeMove(secondHost,originalVisit,replacement.slot_id),"unchanged");
    await pool.query("insert into module_staff_limits(max_user_id,area) values ('11','booking')");
    assert.equal(await paidApi.canManageVisits(host),false);
    assert.equal(await paidApi.proposeMove(host,originalVisit,replacement.slot_id),"unchanged");
    await pool.query("delete from module_staff_limits where max_user_id='11' and area='booking'");
    assert.equal(await paidApi.proposeMove(host,originalVisit,replacement.slot_id),"proposed");
    assert.deepEqual(await paidApi.visitOffers(other),[]);
    assert.deepEqual(await paidApi.visitOffers(secondHost),[]);
    const priorOffer = (await paidApi.visitOffers(buyer))[0];
    assert.equal(priorOffer.free,true);
    assert.equal(await paidApi.answerOffer(admin,originalVisit,priorOffer.id,"accept"),"unchanged");
    assert.equal(await paidApi.answerOffer(other,originalVisit,priorOffer.id,"dismiss"),"unchanged");
    assert.equal(await paidApi.proposeMove(admin,originalVisit,replacement.slot_id),"proposed");
    assert.equal(await paidApi.answerOffer(buyer,originalVisit,priorOffer.id,"accept"),"unchanged");
    const nextOffer = (await paidApi.visitOffers(buyer))[0];
    assert.equal(await paidApi.answerOffer(buyer,originalVisit,nextOffer.id,"dismiss"),"declined");
    assert.equal(await paidApi.proposeMove(admin,originalVisit,replacement.slot_id),"proposed");
    const currentOffer = (await paidApi.visitOffers(buyer))[0];
    assert.equal(await paidApi.reserveSlot(other,replacement.slot_id),"booked");
    assert.equal((await paidApi.visitOffers(buyer))[0].free,false);
    assert.equal(await paidApi.answerOffer(buyer,originalVisit,currentOffer.id,"accept"),"unavailable");
    assert.equal((await paidApi.listBookingSlots(buyer,"mine","Укладка"))[0].booking_id,originalVisit);
    const taken = (await paidApi.listBookingSlots(other,"mine","Укладка"))[0];
    assert.equal(await paidApi.updateBooking(other,taken.booking_id,"cancel"),"updated");
    const accepts = await Promise.all([1,2].map(()=>paidApi.answerOffer(buyer,originalVisit,currentOffer.id,"accept")));
    assert.deepEqual(accepts.sort(),["moved","unchanged"]);
    assert.equal((await paidApi.listBookingSlots(buyer,"mine","Укладка"))[0].slot_id,replacement.slot_id);
    assert.equal(await paidApi.moveBooking(buyer,(await paidApi.listBookingSlots(buyer,"mine","Укладка"))[0].booking_id,sourceTime.slot_id,true),"moved");

    assert.equal(await api.setScheduleAccess(admin,formOf({target:laterTime.slot_id,access:"close"})),"closed");
    assert.equal(await api.saveAbsence(admin,formOf({staff:"11",first:date1,last:date3})),"closedVisits");
    assert.equal((await api.listBookingSlots(buyer,"mine","Укладка"))[0].absent,true);
    const absence = (await api.listAbsences(host)).find(item=>item.first===date1);
    assert.equal(await api.removeAbsence(buyer,absence.id),"unchanged");
    assert.equal(await api.removeAbsence(admin,absence.id),"back");
    assert.equal(await api.reserveSlot(other,laterTime.slot_id),"unavailable");

    // One slot reopens, two customers see it. Only the winner exits the waiting list.
    const wish = formOf({service:"Укладка",first:date3,last:date3,earliest:"09:59",latest:"10:00"});
    assert.equal(await api.joinWaitlist(host,wish),"unchanged");
    assert.equal(await api.joinWaitlist(buyer,formOf({...Object.fromEntries(wish),service:"Нет такой услуги"})),"invalid");
    const outsider = { role: "admin", id: "999" };
    assert.equal(await api.addBookingSlot(outsider, alternate), "invalid");
    assert.equal(await api.setScheduleAccess(outsider,formOf({target:laterTime.slot_id,access:"reopen"})),"unchanged");
    for (const customer of [buyer,other]) {
      assert.equal(await api.joinWaitlist(customer,wish),"waiting");
      assert.equal(await api.joinWaitlist(customer,wish),"alreadyWaiting");
      assert.equal((await api.waiting(customer))[0].match,null);
    }
    assert.equal(await api.setScheduleAccess(admin,formOf({target:laterTime.slot_id,access:"reopen"})),"reopened");
    assert.equal((await api.waiting(host,0,true)).length,2);
    assert.equal((await api.waiting(secondHost,0,true)).length,0);
    const wishes = await Promise.all([buyer,other].map(async actor=>({actor,row:(await api.waiting(actor))[0]})));
    assert.equal(wishes[0].row.match.slot_id,laterTime.slot_id);
    assert.equal(await api.resolveWait(other,wishes[0].row.id,null,""),"unchanged");
    assert.equal(await api.resolveWait(buyer,wishes[0].row.id,replacement.slot_id,""),"unavailable");
    const booked = await Promise.all(wishes.map(({actor,row})=>api.resolveWait(actor,row.id,row.match.slot_id,"")));
    const loser = wishes[booked.indexOf("unavailable")];
    assert.deepEqual(booked.sort(),["booked","unavailable"]);
    assert.equal((await api.waiting(loser.actor))[0].match,null);
    assert.equal(await api.resolveWait(loser.actor,loser.row.id,null,""),"left");
    assert.deepEqual(await api.waiting(admin),[]);
  } finally {
    try { await pool.query("drop schema " + schema + " cascade"); }
    finally { await pool.end(); }
  }
});

test("repeat uses current prices, preserves a nonempty cart and never creates an order", {
  skip: !modules || !connectionString,
}, async () => {
  const { Pool } = require(path.join(modules, "pg"));
  const schema = "cart_test_" + randomUUID().replaceAll("-", "");
  const pool = new Pool({ connectionString, options: "-c search_path=" + schema });
  await pool.query("create schema " + schema);
  try {
    await pool.query(read("modules/catalog/drizzle/0110_module_catalog.sql"));
    await pool.query(read("modules/cart/drizzle/0120_module_cart.sql"));
    for (const file of [
      "common/drizzle/0100_module_team.sql", "common/drizzle/0170_module_team_profiles.sql",
      "modules/catalog/drizzle/0180_module_catalog_display.sql",
      "modules/cart/drizzle/0176_module_pickup_windows.sql", "modules/cart/drizzle/0177_module_order_fulfillment.sql",
      "modules/cart/drizzle/0178_module_order_substitutions.sql", "modules/cart/drizzle/0179_module_pickup_policy.sql",
    ]) await pool.query(read(file));
    const api = loadStore(pool, false, "cart");
    const customer = { role: "customer", id: "31" };
    const order = randomUUID(), item = randomUUID();
    await pool.query("insert into module_catalog_items(id,name,price_minor,in_stock) values ($1,'Tea',19000,4)", [item]);
    await pool.query("insert into module_orders(id,customer_id,checkout_id,total_minor,status) values ($1,'31',$2,30000,'collected')", [order, randomUUID()]);
    await pool.query("insert into module_order_items values ($1,$2,'Tea',2,15000)", [order, item]);
    assert.equal(await api.repeatOrder({ ...customer, id: "32" }, order), "repeat-unavailable");
    const replies = await Promise.all([api.repeatOrder(customer, order), api.repeatOrder(customer, order)]);
    assert.deepEqual(replies.sort(), ["cart-not-empty", "repeat-changed"]);
    assert.equal((await api.loadCart(customer)).amount, 38000);
    assert.equal((await pool.query("select id from module_orders")).rowCount, 1);
    await pool.query("delete from module_cart_items");
    await pool.query("update module_catalog_items set visible=false");
    assert.equal(await api.repeatOrder(customer, order), "repeat-unavailable");
    assert.equal((await api.loadCart(customer)).lines.length, 0);

    await pool.query(read("modules/cart/drizzle/0121_module_order_cancellations.sql"));
    await pool.query(read("modules/cart/drizzle/0162_module_pickup_notes.sql"));
    await pool.query(`insert into module_orders(customer_id,checkout_id,total_minor,status,created_at)
      select '31',gen_random_uuid(),100,'collected',now()+n*interval '1 second' from generate_series(1,55) n`);
    const browse = (actor, offset, number = "") => api.listOrders(actor, "all", undefined, { offset, number });
    assert.equal((await browse(customer, 0)).length, 26);
    assert.equal((await browse(customer, 50)).at(-1).id, order);
    const number = order.slice(0, 8);
    assert.equal((await browse(customer, 0, number))[0].id, order);
    assert.equal((await browse({ role: "staff", id: "11" }, 0, number))[0].id, order);
    assert.deepEqual(await browse({ role: "customer", id: "32" }, 0, number), []);
    assert.deepEqual(await browse(customer, 0, "____"), []);
  } finally {
    try { await pool.query("drop schema " + schema + " cascade"); }
    finally { await pool.end(); }
  }
});

test("sheet import validates the entire batch, serializes retries and protects visibility", {
  skip: !modules || !connectionString,
}, async () => {
  const { Pool } = require(path.join(modules, "pg"));
  const schema = "sheet_" + randomUUID().replaceAll("-", "");
  const pool = new Pool({ connectionString, options: "-c search_path=" + schema });
  await pool.query("create schema " + schema);
  try {
    for (const name of ["0110_module_catalog","0160_module_cafe_details","0169_module_catalog_kind","0180_module_catalog_display","0181_module_catalog_extras"]) {
      await pool.query(read("modules/catalog/drizzle/"+name+".sql"));
    }
    await pool.query(read("common/drizzle/0100_module_team.sql"));
    await pool.query("insert into module_team(max_user_id,role) values ('11','staff'),('13','admin')");
    const api = loadStore(pool,false,"catalog");
    const admin = {id:"13",role:"admin"}, staff = {id:"11",role:"staff"};
    const text = "Чай;99,50;4;Бар\nКофе\t250\t5";
    assert.equal(await api.importProducts(staff,text,true),"invalid");
    assert.equal(await api.importProducts(admin,text+"\nСок;0;-1",true),"invalid");
    assert.equal(await api.importProducts(admin,text+"\nчай;2;3",true),"invalid");
    const results = await Promise.all([1,2].map(()=>api.importProducts(admin,text,false)));
    assert.equal(results.filter(x=>x==="imported").length,1);
    const rows = await api.listCatalog(true,"","","all");
    assert.equal(rows.length,2);
    const tea = rows.find(row=>row.name==="Чай");
    assert.equal(tea.price_minor,9950);
    assert.equal(tea.category,"Бар");
    assert.deepEqual(await api.listCatalog(false,"","","all"),[]);
    const form = new FormData();
    form.set("id",tea.id);
    form.set("revision",String(tea.revision));
    form.set("show","yes");
    assert.equal(await api.setVisibility(staff,form),"invalid");
    assert.equal(await api.setVisibility(admin,form),"saved");
    assert.equal(await api.setVisibility(admin,form),"conflict");
    assert.equal((await api.listCatalog(false,"","","all")).length,1);
  } finally {
    try { await pool.query("drop schema " + schema + " cascade"); }
    finally { await pool.end(); }
  }
});

test("pickup capacity, consent, prices, responsibility, stock and handover across roles", {
  skip: !modules || !connectionString,
}, async () => {
  const { Pool } = require(path.join(modules, "pg"));
  const schema = "pickup_test_" + randomUUID().replaceAll("-", "");
  const pool = new Pool({ connectionString, options: "-c search_path=" + schema });
  await pool.query("create schema " + schema);
  try {
    for (const file of [
      "common/drizzle/0100_module_team.sql", "common/drizzle/0170_module_team_profiles.sql",
      "common/drizzle/0185_module_staff_limits.sql", "modules/catalog/drizzle/0110_module_catalog.sql",
      "modules/catalog/drizzle/0180_module_catalog_display.sql", "modules/cart/drizzle/0120_module_cart.sql",
      "modules/cart/drizzle/0121_module_order_cancellations.sql", "modules/cart/drizzle/0162_module_pickup_notes.sql",
      "modules/cart/drizzle/0176_module_pickup_windows.sql", "modules/cart/drizzle/0177_module_order_fulfillment.sql",
      "modules/cart/drizzle/0178_module_order_substitutions.sql", "modules/cart/drizzle/0179_module_pickup_policy.sql",
    ]) await pool.query(read(file));
    const api = loadStore(pool, false, "cart");
    const form = fields => {
      const body = new FormData();
      for (const [key, value] of Object.entries(fields)) body.set(key, value);
      return body;
    };
    const admin = { role:"admin", id:"1" };
    const staff = ["2","3"].map(id => ({ role:"staff", id }));
    const customers = ["4","5"].map(id => ({ role:"customer", id }));
    await pool.query("insert into module_team(max_user_id,role) values ('1','admin'),('2','staff'),('3','staff')");
    const original = randomUUID(), replacement = randomUUID();
    await pool.query("insert into module_catalog_items(id,name,price_minor,in_stock) values ($1,'Tea',19000,4),($2,'Coffee',23000,1)",[original,replacement]);
    const open = form({ intent:"open", start:new Date(Date.now()+86400000).toISOString(), duration:30, count:1, capacity:1 });
    assert.equal(await api.editPickup(staff[0],open),"unavailable");
    assert.equal(await api.editPickup(admin,open),"pickup-opened");
    assert.equal(await api.editPickup(admin,open),"window-conflict");
    const window = (await api.pickupSchedule(false)).windows[0].id;
    const requests = await Promise.all(customers.map(async who => {
      await api.changeCart(who, form({ item:original, quantity:"add" }));
      return form({ request:randomUUID(), window, quote:(await api.loadCart(who)).quote });
    }));
    const results = await Promise.all(customers.map((who,i)=>api.placeOrder(who,requests[i])));
    const lost = results.indexOf("slot-gone");
    assert.ok(lost >= 0);
    const first = results[1-lost].id;
    assert.ok(first);
    assert.deepEqual(await api.placeOrder(customers[1-lost],requests[1-lost]), { id:first });
    assert.equal((await api.pickupSchedule(false)).windows.length,0);
    assert.equal(await api.changeOrder(customers[1-lost],form({ order:first,status:"submitted",revision:0,intent:"cancel" })),"cancelled");
    assert.equal((await api.pickupSchedule(false)).windows.length,1);
    const buyer = customers[lost];
    await pool.query("update module_catalog_items set price_minor=21000 where id=$1",[original]);
    assert.equal(await api.placeOrder(buyer,requests[lost]),"quote-changed");
    requests[lost].set("quote",(await api.loadCart(buyer)).quote);
    const { id:order } = await api.placeOrder(buyer,requests[lost]);
    assert.ok(order);
    const act = (who,revision,intent,fields={}) => api.changeOrder(who,form({ order,revision,status:"submitted",intent,...fields }));
    const claims = await Promise.all(staff.map(who=>act(who,0,"claim")));
    assert.deepEqual([...claims].sort(),["assigned","taken"]);
    const handler = staff[claims.indexOf("assigned")];
    await pool.query("insert into module_staff_limits values ($1,'orders')",[handler.id]);
    assert.equal(await act(handler,1,"advance"),"read-only");
    await pool.query("delete from module_staff_limits");
    assert.equal(await act(handler,1,"cancel"),"reason-required");
    const proposals = await Promise.all([handler, admin].map(who => act(who,1,"propose",{original,replacement})));
    assert.deepEqual(proposals.sort(),["proposed","stale"]);
    assert.equal((await pool.query("select id from module_order_substitutions where state='pending'")).rowCount,1);
    await pool.query("update module_order_fulfillment set due_at=now()-interval '1 minute' where order_id=$1",[order]);
    assert.deepEqual((await api.listOrders(handler,"mine")).map(x=>x.id),[order]);
    assert.equal((await api.listOrders(admin,"overdue"))[0].overdue,true);
    const current = async () => (await api.listOrders(buyer,"all",order))[0];
    const proposal = (await current()).proposal.id;
    assert.equal(await api.orderAwaitingSubstitution(pool,order),true);
    assert.equal(await act(handler,2,"advance"),"awaiting-choice");
    assert.equal(await act(customers[1-lost],2,"accept",{proposal}),"unavailable");
    await pool.query("update module_catalog_items set price_minor=24000 where id=$1",[replacement]);
    assert.equal(await act(buyer,2,"accept",{proposal}),"replacement-unavailable");
    await pool.query("update module_catalog_items set price_minor=23000 where id=$1",[replacement]);
    await pool.query("insert into module_catalog_display(item_id,paused_until) values ($1,now()+interval '1 hour')",[replacement]);
    assert.equal(await act(buyer,2,"accept",{proposal}),"replacement-unavailable");
    await pool.query("delete from module_catalog_display");
    assert.equal(await act(buyer,2,"accept",{proposal}),"accepted");
    assert.equal(await act(buyer,2,"accept",{proposal}),"stale");
    assert.equal(await api.orderAwaitingSubstitution(pool,order),false);
    assert.equal(+(await current()).total_minor,23000);
    assert.deepEqual((await pool.query("select in_stock from module_catalog_items order by name")).rows.map(x=>x.in_stock),[0,4]);
    assert.equal(await act(handler,3,"advance"),"updated");
    assert.equal(await act(handler,4,"advance",{status:"ready"}),"confirm-required");
    assert.equal(await act(handler,4,"advance",{status:"ready",handover:order}),"updated");
    assert.equal(await act(handler,4,"advance",{status:"ready",handover:order}),"unavailable");
    assert.equal((await current()).status,"collected");
    assert.equal((await api.listOrders(admin,"overdue")).length,0);
    assert.equal((await api.pickupSchedule(false)).windows.length,0);
  } finally {
    try { await pool.query("drop schema " + schema + " cascade"); }
    finally { await pool.end(); }
  }
});


test("salon services share one hour across customer, staff, catalog, moves and closures", {
  skip: !modules || !connectionString,
}, async () => {
  const { Pool } = require(path.join(modules, "pg"));
  const schema = "salon_" + randomUUID().replaceAll("-", "");
  const pool = new Pool({ connectionString, options: "-c search_path=" + schema });
  await pool.query("create schema " + schema);
  try {
    await pool.query(read("common/drizzle/0100_module_team.sql"));
    await pool.query(read("modules/booking/drizzle/0140_module_booking.sql"));
    await pool.query(read("modules/booking/drizzle/0161_module_booking_guests.sql"));
    await pool.query(read("common/drizzle/0170_module_team_profiles.sql"));
    await pool.query(read("modules/booking/drizzle/0171_module_booking_closures.sql"));
    await pool.query(read("modules/booking/drizzle/0172_module_booking_waitlist.sql"));
    await pool.query(read("modules/booking/drizzle/0173_module_booking_offers.sql"));
    await pool.query(read("modules/booking/drizzle/0174_module_booking_absences.sql"));
    await pool.query(read("common/drizzle/0184_module_team_log.sql"));
    await pool.query(read("common/drizzle/0185_module_staff_limits.sql"));
    await pool.query(read("modules/catalog/drizzle/0110_module_catalog.sql"));
    await pool.query(read("modules/catalog/drizzle/0169_module_catalog_kind.sql"));
    await pool.query("insert into module_team(max_user_id,role) values ('11','staff'),('13','admin')");
    const api = loadStore(pool, false, "booking", "beauty");
    const admin = { role:"admin", id:"13" }, staff = { role:"staff", id:"11" };
    const people = [{ role:"customer", id:"21" }, { role:"customer", id:"22" }];
    const ids = (await pool.query(`insert into module_catalog_items(name,price_minor,in_stock,visible)
      values ('Short',110000,1,true),('Long',210000,1,true) returning id`)).rows.map(x => x.id);
    const start = new Date(Date.now()+4*86400000).toISOString().slice(0,10)+"T10:00:00.000Z";
    const day = start.slice(0,10);
    const form = new FormData();
    for (const [k,v] of Object.entries({staff:"11",start,minutes:"60",timeZone:"UTC",first:day,last:day})) form.set(k,v);
    form.append("service",ids[0]);
    assert.equal(await api.addBookingSlot(admin,form,true),"added");
    form.append("service",ids[1]);
    assert.equal(await api.extendServices(staff,form),"invalid");
    assert.equal(await api.extendServices(admin,form),"extended");
    assert.equal(await api.extendServices(admin,form),"noMatching");
    const list = (actor,filter) => api.listBookingSlots(actor,filter,"");
    const hours = await list(staff,"free");
    assert.equal(hours.length,1);
    assert.equal(hours[0].alternatives.length,2);
    const offers = await list(people[0],"available");
    assert.deepEqual(offers.map(x=>x.price_minor).sort(),[110000,210000]);
    assert.ok((await api.listCatalogBookingAvailability(ids)).every(x=>x.starts_at.toISOString()===start));
    const race = await Promise.all(people.map((person,i)=>api.reserveSlot(person,offers[i].slot_id)));
    assert.deepEqual([...race].sort(),["booked","unavailable"]);
    assert.equal(await api.hasAvailableTime(),false);
    assert.ok((await api.listCatalogBookingAvailability(ids)).every(x=>!x.starts_at));
    const i = race.indexOf("booked"), winner = people[i];
    assert.equal((await list(people[1-i],"mine")).length,0);
    const [visit] = await list(winner,"mine");
    assert.equal(visit.service,offers[i].service);
    assert.equal(visit.price_minor,offers[i].price_minor);
    assert.deepEqual((await list(admin,"schedule")).map(x=>x.booking_id),[visit.booking_id]);
    form.set("start",day+"T11:00:00.000Z");
    assert.equal(await api.addBookingSlot(admin,form,true),"added");
    const target = (await list(winner,"available")).find(x=>x.service===visit.service);
    assert.equal(await api.moveBooking(winner,visit.booking_id,target.slot_id),"moved");
    assert.equal((await list(winner,"available")).length,2);
    const [moved] = await list(winner,"mine");
    assert.equal(moved.price_minor,visit.price_minor);
    await api.updateBooking(winner,moved.booking_id,"cancel");
    assert.equal((await list(winner,"available")).length,4);
    form.set("target",offers[0].slot_id);
    form.set("access","close");
    assert.equal(await api.setScheduleAccess(admin,form),"closed");
    assert.equal(await api.reserveSlot(winner,offers[1].slot_id),"unavailable");
    form.set("access","reopen");
    assert.equal(await api.setScheduleAccess(admin,form),"reopened");
    assert.equal(await api.reserveSlot(winner,offers[1-i].slot_id),"booked");
    assert.ok((await api.releasedBookings(winner,0)).every(x=>x.service===visit.service));

    // An extension racing a closure must never reopen the second service.
    form.set("start",day+"T12:00:00.000Z");
    form.set("service",ids[0]);
    assert.equal(await api.addBookingSlot(admin,form,true),"added");
    const noon = (await list(staff,"free")).find(x=>x.starts_at.getUTCHours()===12);
    form.append("service",ids[1]);
    form.set("target",noon.slot_id);
    form.set("access","close");
    await Promise.all([api.extendServices(admin,form),api.setScheduleAccess(admin,form)]);
    assert.ok(!(await list(winner,"available")).some(x=>x.starts_at.getUTCHours()===12));
  } finally {
    try { await pool.query("drop schema " + schema + " cascade"); }
    finally { await pool.end(); }
  }
});
