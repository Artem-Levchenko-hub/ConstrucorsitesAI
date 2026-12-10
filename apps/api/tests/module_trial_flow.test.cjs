// Real generated stores and PostgreSQL. Only the signed admission relay is simulated.
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");

const root = path.resolve(__dirname, "../src/yleum_api/templates/max-modular/v1");
const modules = process.env.QA_MAX_MODULE_NODE_MODULES;
const connectionString = process.env.QA_MAX_MODULE_TEST_DATABASE_URL;
const read = file => fs.readFileSync(path.join(root, file), "utf8");
const actor = { role: "customer", id: "72" };
const asForm = fields => {
  const form = new FormData();
  for (const [k, v] of Object.entries(fields)) form.set(k, v);
  return form;
};

function installStores(pool) {
  const ts = require(path.join(modules, "typescript"));
  const deps = {
    "node:crypto": crypto, zod: require(path.join(modules, "zod")), "@/lib/db": { pool },
    "next/navigation": { redirect: url => { throw Error(url); } },
    "@/lib/modular/composition.json": {
      composition: { preset: "cafe", integrations: [] }, install_order: ["catalog","cart","orders","booking"],
    },
  };
  const load = file => {
    const js = ts.transpileModule(read(file+".ts"), { compilerOptions: {
      target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, esModuleInterop: true,
    } }).outputText;
    const out = {};
    new Function("exports","require",js)(out, name => {
      if (!(name in deps)) throw Error("Unmapped template dependency "+name);
      return deps[name];
    });
    return out;
  };
  const base = (mod, name) => load("modules/"+mod+"/src/lib/modular/"+mod+"/"+name);
  for (const name of ["business-trial","money","access","transaction"]) {
    deps["./"+name] = deps["@/lib/modular/"+name] = load("common/src/lib/modular/"+name);
  }
  deps["../catalog/kind"] = base("catalog","kind");
  for (const name of ["pickup","fulfillment"]) deps["./"+name] = base("cart",name);
  return { cart: base("cart","store"), booking: base("booking","store") };
}

test("ten successful actions across orders and bookings; rejected attempts preserve business data", {
  skip: !modules || !connectionString,
}, async t => {
  const { Pool } = require(path.join(modules,"pg"));
  const schema = "trial_"+crypto.randomUUID().replaceAll("-","");
  const pool = new Pool({ connectionString, options: "-c search_path="+schema+",public" });
  const project = crypto.randomUUID(), key = crypto.randomBytes(32).toString("hex");
  const origin = "https://test-project.invalid";
  const env = {
    OMNIA_PUBLIC_APP_ORIGIN: origin, OMNIA_PROJECT_ID: project,
    YLEUM_BUSINESS_ANALYTICS_RELAY: "https://relay.invalid",
    YLEUM_BUSINESS_ANALYTICS_KEY: key,
  };
  const previous = Object.fromEntries(Object.keys(env).map(k => [k, process.env[k]]));
  Object.assign(process.env, env);
  const receipts = new Map(), attempts = [];
  let paid = false, outage = false;
  t.mock.method(globalThis, "fetch", async (url, opts) => {
    assert.equal(url.href, "https://relay.invalid/__yleum/business-admission");
    const [v, claims, mac] = opts.headers["X-Yleum-Business-Assertion"].split(".");
    assert.equal(v, "v1");
    assert.equal(mac, crypto.createHmac("sha256", Buffer.from(key,"hex")).update(v+"."+claims).digest("hex"));
    const decoded = JSON.parse(Buffer.from(claims,"base64url").toString());
    assert.deepEqual([opts.method,decoded.project_id,decoded.max_user_id,decoded.path,decoded.body_sha256],
      ["POST",project,actor.id,"/api/runtime/projects/"+project+"/business-admission",
        crypto.createHash("sha256").update(opts.body).digest("hex")]);
    const { action, receipt, attempt } = JSON.parse(opts.body);
    assert.match(receipt, /^[a-f0-9]{64}$/);
    assert.match(attempt, /^[a-f0-9-]{36}$/);
    attempts.push({action,receipt,attempt});
    if (action === "abandon") {
      if (receipts.get(receipt) === attempt) receipts.delete(receipt);
      return { status: 204 };
    }
    assert.equal(action, "admit");
    if (paid) return { status: 200 };
    if (!receipts.has(receipt) && receipts.size >= 10) return { status: 402 };
    if (!receipts.has(receipt)) receipts.set(receipt,attempt);
    if (outage) throw Error("synthetic acknowledgement lost");
    return { status: 204 };
  });
  try {
    await pool.query("create schema "+schema);
    const dirs = ["common", "integrations/transactions", ...fs.readdirSync(path.join(root,"modules")).map(m => "modules/"+m)];
    const sql = dirs.filter(d => fs.existsSync(path.join(root,d,"drizzle"))).flatMap(d =>
      fs.readdirSync(path.join(root,d,"drizzle")).filter(n => n.endsWith(".sql")).map(n => [n,d]));
    for (const [file,dir] of sql.sort()) await pool.query(read(dir+"/drizzle/"+file));
    const { cart, booking } = installStores(pool);
    const item = crypto.randomUUID(), initialStock = 25;
    await pool.query("insert into module_catalog_items(id,name,price_minor,in_stock) values($1,'Tea',5000,$2)", [item,initialStock]);
    await pool.query("insert into module_team(max_user_id,role) values('44','staff')");
    const { rows: slots } = await pool.query(`insert into module_booking_slots(service,staff_id,starts_at,ends_at,time_zone,price_minor)
      select 'Visit','44',now()+n*interval '1 day',now()+n*interval '1 day'+interval '1 hour','Asia/Tomsk',0
      from generate_series(3,6) n returning id`);
    const prepareOrder = async () => {
      await pool.query("insert into module_cart_items(customer_id,item_id,quantity) values($1,$2,1)",[actor.id,item]);
      return asForm({ request:crypto.randomUUID(), quote:(await cart.loadCart(actor)).quote });
    };
    const stock = async () => (await pool.query("select in_stock from module_catalog_items where id=$1",[item])).rows[0].in_stock;
    const mine = () => booking.listBookingSlots(actor,"mine","");
    // Unknown outcomes roll back the cart, stock and order. The same receipt + attempt
    // is retried and then abandoned before the customer chooses to try again.
    const first = await prepareOrder();
    outage = true;
    await assert.rejects(cart.placeOrder(actor,first), /admission=unavailable/);
    assert.deepEqual(attempts.map(a=>a.action),["admit","admit","abandon"]);
    assert.equal(new Set(attempts.map(a=>a.attempt)).size,1);
    assert.equal(receipts.size,0);
    assert.equal(await stock(),initialStock);
    assert.equal((await cart.loadCart(actor)).lines.length,1);
    outage = false;
    const firstOrder = await cart.placeOrder(actor,first);
    assert.ok(firstOrder.id);
    for (let i=1;i<9;i++) assert.ok((await cart.placeOrder(actor,await prepareOrder())).id);
    assert.equal(await booking.reserveSlot(actor,slots[0].id), "booked");
    assert.equal(receipts.size,10);
    const count = attempts.length;
    assert.deepEqual(await cart.placeOrder(actor,first),firstOrder);
    assert.equal(await booking.reserveSlot(actor,slots[0].id), "booked");
    const [oldVisit] = await mine();
    assert.equal(await booking.moveBooking(actor,oldVisit.booking_id,slots[1].id), "moved");
    assert.equal((await mine())[0].slot_id,slots[1].id);
    assert.equal(attempts.length,count);
    const last = await prepareOrder();
    await assert.rejects(cart.placeOrder(actor,last), /section=cart&admission=closed/);
    await assert.rejects(booking.reserveSlot(actor,slots[2].id), /section=booking&admission=closed/);
    assert.equal((await cart.loadCart(actor)).lines.length,1);
    assert.equal(await stock(),initialStock-9);
    assert.equal((await cart.listOrders(actor,"all")).length,9);
    assert.deepEqual(await cart.listOrders({ ...actor, id:"73" },"all"),[]);
    assert.deepEqual((await mine()).map(b=>b.slot_id),[slots[1].id]);

    // A project snapshot from before the first order can retry that exact checkout.
    // The central receipt survives restoring project data. Reuse an occupied slot
    // only for that same intent; a new request was refused above.
    const beforeReplay = attempts.length;
    await pool.query("delete from module_order_items where order_id=$1",[firstOrder.id]);
    await pool.query("delete from module_orders where id=$1",[firstOrder.id]);
    await pool.query("update module_catalog_items set in_stock=in_stock+1 where id=$1",[item]);
    assert.ok((await cart.placeOrder(actor,first)).id);
    assert.equal(attempts.length,beforeReplay+1);
    assert.equal(attempts.at(-1).receipt,attempts[0].receipt);
    assert.equal(receipts.size,10);
    paid = true;
    await prepareOrder();
    assert.ok((await cart.placeOrder(actor,last)).id);
    assert.equal(receipts.size,10);
    delete process.env.OMNIA_PUBLIC_APP_ORIGIN;
    const beforePreview = attempts.length;
    assert.equal(await booking.reserveSlot(actor,slots[2].id), "booked");
    assert.equal(attempts.length,beforePreview);
  } finally {
    for (const [k,v] of Object.entries(previous)) {
      if (v === undefined) delete process.env[k]; else process.env[k]=v;
    }
    try { await pool.query("drop schema if exists "+schema+" cascade"); }
    finally { await pool.end(); }
  }
});
