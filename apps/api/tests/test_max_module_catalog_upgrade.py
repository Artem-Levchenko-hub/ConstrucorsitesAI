"""Exercise the actual catalog store after additive upgrade, including staff revocation."""

import os
from pathlib import Path
from subprocess import run

import pytest

ROOT = Path(__file__).resolve().parents[1] / "src/yleum_api/templates/max-modular/v1"

HARNESS = r"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const deps = process.env.QA_MAX_MODULE_NODE_MODULES;
const root = process.argv[2];
const ts = require(path.join(deps, "typescript"));
const read = (file) => fs.readFileSync(path.join(root, file), "utf8");
const modules = {
  zod: require(path.join(deps, "zod")),
  "@/lib/modular/composition.json": {
    install_order: ["catalog", "booking", "cart"],
    composition: { preset: "cafe" },
  },
};
function load(file) {
  const script = ts.transpileModule(read(file), {
    compilerOptions: {
      esModuleInterop: true,
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
    },
  }).outputText;
  const exports = {};
  new Function("require", "exports", script)((key) => modules[key], exports);
  return exports;
}
const catalog = "modules/catalog/src/lib/modular/catalog/";
function form(values) {
  const data = new FormData();
  for (const [name, value] of Object.entries(values))
    for (const entry of [].concat(value)) data.append(name, entry);
  return data;
}
async function test() {
  modules["@/lib/modular/money"] = load("common/src/lib/modular/money.ts");
  const sheet = (modules["./sheet"] = load(catalog + "sheet.ts"));
  const csv =
    '\ufeffНазвание,Цена,Остаток,Категория\r\n"Раф, ""Лес""\x22,"219,50",3,"Кофе; чай"\r\n';
  const parsed = sheet.readSheet(csv, true);
  assert.equal(parsed.length, 1);
  assert.equal(parsed[0].item.name, 'Раф, "Лес"');
  assert.equal(parsed[0].item.price, 21950);
  assert.equal(sheet.readSheet('"Раф;10;3', true)[0].item, null);
  assert.equal(sheet.readSheet('"Раф"oops;10;3', true)[0].item, null);
  assert.equal(sheet.readSheet('"Кофе\nс молоком";10;3\nЧай\t2\t4', true)[1].line, 3);
  assert.equal(sheet.readSheet("Чай;1;2\nчай;1;2", true)[1].item, null);
  if (!process.env.QA_MAX_MODULE_TEST_DATABASE_URL) return;
  const schema = "catalog_" + require("node:crypto").randomUUID().replaceAll("-", "");
  const pool = new (require(path.join(deps, "pg")).Pool)({
    connectionString: process.env.QA_MAX_MODULE_TEST_DATABASE_URL,
    options: "-c search_path=" + schema,
  });
  const sql = (q, args) => pool.query(q, args);
  try {
    await sql("create schema " + schema);
    await sql(read("common/drizzle/0100_module_team.sql"));
    await sql(read("common/drizzle/0184_module_team_log.sql"));
    await sql("create table module_booking_slots(service text)");
    const migration = (name) => sql(read("modules/catalog/drizzle/" + name + ".sql"));
    for (const name of [
      "0110_module_catalog",
      "0160_module_cafe_details",
      "0164_module_stock_access",
      "0169_module_catalog_kind",
    ])
      await migration(name);
    await sql(
      "insert into module_team(max_user_id,role) values('11','staff'),('13','admin')",
    );
    const original = (
      await sql(
        "insert into module_catalog_items(name,price_minor,in_stock) " +
          "values('Кофе 200 мл',15000,3) returning id",
      )
    ).rows[0].id;
    await migration("0180_module_catalog_display");
    await migration("0181_module_catalog_extras");
    modules["@/lib/db"] = { pool };
    modules["./business-trial"] = modules["@/lib/modular/business-trial"] =
      load("common/src/lib/modular/business-trial.ts");
    for (const name of ["transaction", "access"])
      modules["@/lib/modular/" + name] = load("common/src/lib/modular/" + name + ".ts");
    const kind = (modules["./kind"] = load(catalog + "kind.ts"));
    const api = load(catalog + "store.ts");
    const admin = { id: "13", role: "admin" },
      staff = { id: "11", role: "staff" };
    const listing = (admin = false, search = "") =>
      api.listCatalog(admin, "", search, "all");
    const item = (id) => api.getVisibleCatalogItem(id);
    const key = (row) => row.id + ":" + row.revision;
    const batch = (who, operation, rows, value = "") =>
      api.changeBatch(who, form({ operation, selected: rows.map(key), value }));
    assert.equal((await item(original)).focus_x, 50);
    const copy = form({
      source: original,
      sourceRevision: 1,
      name: "Кофе 400 мл",
      description: "",
      kind: "product",
      family: "Кофе",
      focusX: 25,
      focusY: 80,
      zoom: 140,
      price: 240,
      stock: 5,
      visible: "on",
    });
    const parallel = await Promise.all([
      api.saveCatalogItem(admin, copy),
      api.saveCatalogItem(admin, copy),
    ]);
    assert.deepEqual(parallel.sort(), ["conflict", "saved"]);
    assert.equal((await listing()).length, 1);
    assert.equal((await listing())[0].variant_count, 2);
    const [small, large] = await api.visibleVariants(original);
    assert.equal(large.zoom, 140);
    assert.equal(small.in_stock, 3);
    assert.equal((await listing(false, "400"))[0].id, large.id);
    assert.equal(await api.importProducts(admin, csv, true), "imported");
    const extra = (await listing(true, "Раф"))[0];
    assert.equal(
      await api.saveExtras(admin, form({ main: key(large), extra: key(extra) })),
      "extras-saved",
    );
    assert.equal((await api.visibleExtras(large.id))[0].id, extra.id);
    assert.equal((await item(large.id)).has_extras, true);
    assert.equal(await batch(admin, "hide", [extra]), "saved");
    assert.deepEqual(await api.visibleExtras(large.id), []);
    assert.equal(await batch(admin, "price", [small, large], "42"), "conflict");
    assert.equal((await item(original)).price_minor, 15000);
    assert.equal(await batch(staff, "price", [small], "1"), "access-denied");
    const end = new Date(Date.now() + 3600000).toISOString();
    assert.equal(await batch(staff, "pause", [small], end), "access-denied");
    const membership = (
      await sql("select granted_at::text from module_team where max_user_id='11'")
    ).rows[0].granted_at;
    for (const access of ["allow", "revoke"]) {
      assert.equal(
        await api.changeStockAccess(admin, form({ access, member: "11", membership })),
        "access-saved",
      );
      if (access === "allow")
        assert.equal(await batch(staff, "pause", [small], end), "pause-saved");
    }
    assert.equal((await sql("select count(*)::int from module_team_log")).rows[0].count, 2);
    assert.equal(await batch(staff, "resume", [await item(original)]), "access-denied");
    assert.equal((await listing())[0].id, large.id);
    assert.equal((await listing())[0].cursor_id, [large.id, small.id].sort()[0]);
    const canSell = async () =>
      (
        await sql(
          "select (" +
            kind.sellingSql +
            ") as ok from module_catalog_items item where id=$1",
          [original],
        )
      ).rows[0].ok;
    assert.equal(await canSell(), false);
    await sql("update module_catalog_display set paused_until=now()-interval '1 minute'");
    assert.equal(await canSell(), true);
    assert.equal((await item(original)).in_stock, 3);
    assert.equal(await batch(admin, "hide", [await item(original)]), "saved");
    assert.equal(await item(original), null);
    assert.deepEqual(
      (await api.visibleVariants(original)).map((x) => x.id),
      [large.id],
    );
    assert.equal(await batch(admin, "family", [await item(large.id)], ""), "saved");
    assert.deepEqual(await api.visibleVariants(original), []);
    await sql("delete from module_team where max_user_id='13'");
    assert.equal(await batch(admin, "hide", [await item(large.id)]), "access-denied");
  } finally {
    try {
      await sql("drop schema if exists " + schema + " cascade");
    } finally {
      await pool.end();
    }
  }
}
test().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
"""


@pytest.mark.parametrize("database", [False, True], ids=["sheet", "postgres-upgrade"])
def test_catalog_upgrade(tmp_path, database):
    env = os.environ.copy()
    if not database:
        env.pop("QA_MAX_MODULE_TEST_DATABASE_URL", None)
    elif not env.get("QA_MAX_MODULE_TEST_DATABASE_URL"):
        pytest.skip("Set QA_MAX_MODULE_TEST_DATABASE_URL to an isolated test database")
    template = Path(__file__).resolve().parents[2] / "orchestrator/templates/max-miniapp-nextjs"
    deps = Path(os.environ.get("QA_MAX_MODULE_NODE_MODULES", template / "node_modules")).resolve()
    if not (deps / "typescript/lib/typescript.js").is_file():
        pytest.skip("Locked MAX template dependencies unavailable")
    script = tmp_path / "catalog.cjs"
    script.write_text(HARNESS, encoding="utf-8")
    result = run(
        ["node", str(script), str(ROOT)],
        env={**env, "QA_MAX_MODULE_NODE_MODULES": str(deps)},
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=45,
    )
    assert result.returncode == 0, result.stdout + result.stderr
