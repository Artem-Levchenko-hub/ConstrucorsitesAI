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
function loadStore(pool, payments = false, moduleName = "booking") {
  const ts = require(path.join(modules, "typescript"));
  const dependencies = {
    "node:crypto": require("node:crypto"),
    zod: require(path.join(modules, "zod")),
    "@/lib/db": { pool },
    "@/lib/modular/composition.json": {
      composition: { preset: "cafe", integrations: payments ? ["yookassa"] : [] },
      install_order: moduleName === "catalog" ? ["catalog"] : moduleName === "cart" ? ["catalog", "cart"] : payments ? ["booking", "payments"] : ["booking"],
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
  for (const name of ["money", "transaction"]) {
    dependencies["@/lib/modular/" + name] = load("common/src/lib/modular/" + name + ".ts");
  }
  if (moduleName === "cart" || moduleName === "catalog") {
    dependencies["./sheet"] = load("modules/catalog/src/lib/modular/catalog/sheet.ts");
    const kind = load("modules/catalog/src/lib/modular/catalog/kind.ts");
    dependencies["../catalog/kind"] = dependencies["./kind"] = kind;
  }
  return load("modules/" + moduleName + "/src/lib/modular/" + moduleName + "/store.ts");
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
    await pool.query("insert into module_team(max_user_id,role) values ('11','staff'),('12','staff')");
    await pool.query(`insert into module_booking_slots(service,staff_id,starts_at,ends_at,time_zone,price_minor)
      values ('Старая запись','11',now()+interval '2 days',now()+interval '2 days 1 hour','Asia/Tomsk',0)`);
    await pool.query(read("modules/booking/drizzle/0161_module_booking_guests.sql"));
    await pool.query(read("common/drizzle/0170_module_team_profiles.sql"));
    await pool.query(read("modules/booking/drizzle/0171_module_booking_closures.sql"));
    const api = loadStore(pool);
    const start = new Date(Date.now() + 86400000).toISOString();
    const add = (service, staff, seats, offset = 0, price = "0", count = "1") => {
      const form = new FormData();
      const time = new Date(Date.parse(start) + offset * 3600000).toISOString();
      for (const [key, value] of Object.entries({ service, staff, seats, price, count, start: time, minutes: "60", timeZone: "Asia/Tomsk" })) {
        form.set(key, value);
      }
      return api.addBookingSlot(form);
    };
    const hosts = await Promise.all([add("У окна", "11", "4"), add("У  ОКНА", "12", "4")]);
    assert.deepEqual(hosts.sort(), ["added", "overlap"]);
    const admin = { role: "admin", id: "13" };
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
    assert.equal(await api.addBookingSlot(shift),"added");
    shift.set("start",instant(192));
    assert.equal(await api.addBookingSlot(shift),"overlap");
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
      assert.equal(await ledger.recordPayment(admin,{hasBookings:true},pay),"paid");
    }
    assert.equal((await find(admin,{method:"terminal"}))[0].terminal_total,"50000");
    assert.equal((await find(other,{method:"terminal"}))[0].terminal_total,"25000");
    assert.deepEqual(await find({id:"12",role:"staff"},{method:"terminal"}),[]);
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
    for (const name of ["0110_module_catalog","0160_module_cafe_details","0169_module_catalog_kind"]) {
      await pool.query(read("modules/catalog/drizzle/"+name+".sql"));
    }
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
