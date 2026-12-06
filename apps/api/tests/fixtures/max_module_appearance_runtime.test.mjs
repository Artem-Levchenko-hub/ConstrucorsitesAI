import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";
import { runInThisContext } from "node:vm";
import test from "node:test";

const [root, dependencies] = process.argv.slice(2);
const require = createRequire(import.meta.url);
const ts = require(join(dependencies, "typescript"));
const readSource = (path) => readFileSync(join(root, "src", path), "utf8");
const loadDependency = (name) => name.startsWith("@/")
  ? JSON.parse(readSource(name.slice(2)))
  : require(join(dependencies, name));

function loadRuntime(path) {
  const { outputText } = ts.transpileModule(readSource(path), {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
      esModuleInterop: true,
    },
  });
  const exports = {};
  runInThisContext("(function (exports, require) {" + outputText + "\n})", { filename: path })(
    exports, loadDependency,
  );
  return exports;
}

const legacy = { accent: "#31334a", surface: "#f1ebe2", radius: 12, font: "sans" };
const saved = (version, fields) => "module-theme:" + version + ":" + JSON.stringify(fields);
const catalog = loadDependency("@/lib/modular/appearance-catalog.json");
const assets = loadDependency("@/lib/modular/appearance-font-assets.json");

test("v1 uses four strict fields; v2 resolves palette and typography independently", () => {
  const { resolveAppearance } = loadRuntime("lib/modular/appearance.ts");
  const baseline = resolveAppearance("", true);
  assert.equal(baseline.style["--module-accent"], "#20362e");
  assert.equal(baseline.style["--module-heading"], "system-ui, sans-serif");
  assert.equal(baseline.stylesheet, undefined);
  const old = resolveAppearance(saved("v1", legacy), true);
  assert.equal(old.style["--module-accent"], legacy.accent);
  assert.equal(old.style["--module-surface"], legacy.surface);
  assert.equal(old.style["--module-heading"], "Arial, sans-serif");

  const palette = catalog.palettes[0];
  const typography = catalog.typography.find(({ heading_scale }) => heading_scale !== 1);
  assert.ok(typography);
  assert.deepEqual(
    resolveAppearance(saved("v1", { ...legacy, palette_id: palette.id }), true).style,
    baseline.style,
  );
  assert.deepEqual(
    resolveAppearance(saved("v2", { ...legacy, palette_id: "missing", typography_id: "missing" }), true),
    old,
  );
  assert.equal(
    resolveAppearance(saved("v2", { ...legacy, palette_id: palette.id }), true).stylesheet,
    undefined,
  );
  const typeOnly = resolveAppearance(saved("v2", { ...legacy, typography_id: typography.id }), true);
  assert.equal(typeOnly.paletteId, undefined);
  assert.equal(typeOnly.style["--module-accent"], legacy.accent);

  const styled = resolveAppearance(
    saved("v2", { ...legacy, palette_id: palette.id, typography_id: typography.id }),
    true,
  );
  const { tokens } = palette;
  assert.equal(styled.paletteId, palette.id);
  assert.equal(styled.typographyId, typography.id);
  assert.deepEqual(styled.style, {
    colorScheme: tokens.text === "#FFFFFF" ? "dark" : "light",
    "--module-error": tokens.text === "#FFFFFF" ? "#FFB9AD" : "#9C2C2C",
    "--module-accent": tokens.primary,
    "--module-on-accent": tokens.on_primary,
    "--module-surface": tokens.surface,
    "--module-radius": "12px",
    "--module-heading": typography.heading_stack,
    "--module-body": typography.body_stack,
    "--module-heading-scale": typography.heading_scale,
    "--module-banner": tokens.banner,
    "--module-on-banner": tokens.on_banner,
    "--ink": tokens.text,
    "--muted": tokens.muted,
    "--line": tokens.border,
    "--paper": tokens.surface,
    "--dock": tokens.surface,
    "--wash": tokens.background,
    "--selection": tokens.selection,
    "--module-on-selection": tokens.on_selection,
  });
  assert.equal(styled.stylesheet, "/module-fonts/appearance.css");
});

test("default sheet settings stay in place when only one axis is selected", () => {
  const { resolveAppearance } = loadRuntime("lib/modular/appearance.ts");
  const preset = loadDependency("@/lib/modular/theme.json");
  const baseline = resolveAppearance("", true);
  const palette = catalog.palettes[0];
  const typography = catalog.typography[0];

  const typographyOnly = resolveAppearance(saved("v2", { ...preset, typography_id: typography.id }), true);
  assert.equal(typographyOnly.style["--module-accent"], baseline.style["--module-accent"]);
  assert.equal(typographyOnly.customColors, false);
  assert.equal(typographyOnly.customFont, true);
  assert.equal(typographyOnly.style["--module-surface"], baseline.style["--module-surface"]);
  assert.equal(typographyOnly.style["--module-radius"], baseline.style["--module-radius"]);
  assert.equal(typographyOnly.style["--module-heading"], typography.heading_stack);
  assert.equal(typographyOnly.style["--wash"], undefined);

  const paletteOnly = resolveAppearance(saved("v2", { ...preset, palette_id: palette.id }), true);
  assert.equal(paletteOnly.customColors, true);
  assert.equal(paletteOnly.customFont, false);
  assert.equal(paletteOnly.style["--module-heading"], baseline.style["--module-heading"]);
  assert.equal(paletteOnly.style["--module-body"], undefined);
  assert.equal(paletteOnly.stylesheet, undefined);
  assert.equal(paletteOnly.style["--wash"], palette.tokens.background);

  assert.deepEqual(
    resolveAppearance(saved("v2", { ...preset, palette_id: "missing", typography_id: "missing" }), true),
    baseline,
  );
  assert.deepEqual(
    resolveAppearance(saved("v2", { ...preset, palette_id: palette.id, typography_id: false }), true),
    paletteOnly,
  );
});

test("v1 remains explicit and v2 retains manually changed values by field", () => {
  const { resolveAppearance } = loadRuntime("lib/modular/appearance.ts");
  const preset = loadDependency("@/lib/modular/theme.json");
  const baseline = resolveAppearance("", true);
  const palette = catalog.palettes[0];
  const typography = catalog.typography[0];

  const explicit = resolveAppearance(saved("v1", preset), true);
  assert.equal(explicit.customColors, true);
  assert.equal(explicit.customFont, true);
  assert.equal(explicit.style["--module-accent"], preset.accent);
  assert.equal(explicit.style["--module-heading"], "Georgia, serif");

  const customSurface = resolveAppearance(
    saved("v2", { ...preset, surface: legacy.surface, radius: legacy.radius, typography_id: typography.id }),
    true,
  );
  assert.equal(customSurface.customColors, true);
  assert.equal(customSurface.style["--module-surface"], legacy.surface);
  assert.equal(customSurface.style["--module-radius"], legacy.radius + "px");
  assert.equal(customSurface.style["--module-accent"], baseline.style["--module-accent"]);

  const customFont = resolveAppearance(saved("v2", { ...preset, font: legacy.font, palette_id: palette.id }), true);
  assert.equal(customFont.customFont, true);
  assert.equal(customFont.style["--module-heading"], "Arial, sans-serif");
  assert.equal(customFont.stylesheet, undefined);

  const sameHex = resolveAppearance(
    saved("v2", { ...preset, accent: preset.accent.toUpperCase(), typography_id: typography.id }),
    true,
  );
  assert.equal(sameHex.customColors, false);
  assert.equal(sameHex.style["--module-accent"], baseline.style["--module-accent"]);
});

test("v2 retains explicit v1 preferences equal to the preset and supports resetting catalog choices", () => {
  const { resolveAppearance } = loadRuntime("lib/modular/appearance.ts");
  const preset = loadDependency("@/lib/modular/theme.json");
  const typography = catalog.typography[0];
  const palette = catalog.palettes[0];

  const savedV1 = resolveAppearance(saved("v1", preset), true);
  const upgraded = resolveAppearance(
    saved("v2", { ...preset, typography_id: typography.id, legacy: "both" }), true,
  );
  assert.equal(upgraded.style["--module-heading"], typography.heading_stack);
  assert.equal(upgraded.style["--module-accent"], savedV1.style["--module-accent"]);
  assert.equal(upgraded.style["--module-surface"], savedV1.style["--module-surface"]);
  assert.equal(upgraded.customColors, true);

  const paletteOnly = resolveAppearance(saved("v2", { ...preset, palette_id: palette.id, legacy: "none" }), true);
  assert.equal(paletteOnly.paletteId, palette.id);
  assert.equal(paletteOnly.customFont, false);

  const reset = resolveAppearance("", true);
  assert.equal(reset.style["--module-accent"], "#20362e");
  assert.equal(reset.style["--module-heading"], "system-ui, sans-serif");
  assert.equal(reset.customColors, false);
  assert.equal(reset.customFont, false);
  assert.equal(reset.stylesheet, undefined);
  assert.deepEqual(resolveAppearance(saved("v2", { ...preset, legacy: "none" }), true), reset);
});

test("v2 flags cover independent manual settings while radius stays separate", () => {
  const { resolveAppearance } = loadRuntime("lib/modular/appearance.ts");
  const baseline = resolveAppearance("", true);

  const fontOnly = resolveAppearance(saved("v2", { ...legacy, legacy: "font" }), true);
  assert.equal(fontOnly.customFont, true);
  assert.equal(fontOnly.customColors, false);
  assert.equal(fontOnly.style["--module-heading"], "Arial, sans-serif");
  assert.equal(fontOnly.style["--module-accent"], baseline.style["--module-accent"]);
  assert.equal(fontOnly.style["--module-surface"], baseline.style["--module-surface"]);
  assert.equal(fontOnly.style["--module-radius"], legacy.radius + "px");

  const colorsOnly = resolveAppearance(saved("v2", { ...legacy, legacy: "colors" }), true);
  assert.equal(colorsOnly.customColors, true);
  assert.equal(colorsOnly.customFont, false);
  assert.equal(colorsOnly.style["--module-accent"], legacy.accent);
  assert.equal(colorsOnly.style["--module-surface"], legacy.surface);
  assert.equal(colorsOnly.style["--module-heading"], baseline.style["--module-heading"]);

  const reset = resolveAppearance("", false);
  const radiusOnly = resolveAppearance(saved("v2", { ...legacy, legacy: "none" }), false);
  assert.deepEqual(radiusOnly, {
    ...reset,
    style: { ...reset.style, "--module-radius": legacy.radius + "px" },
  });
});

test("only catalogued font files are served and the licence is available", async () => {
  const { GET } = loadRuntime("app/module-fonts/[file]/route.ts");
  const request = (file) => GET(new Request("http://localhost/module-fonts/" + file), {
    params: Promise.resolve({ file }),
  });
  const css = await request("appearance.css");
  assert.equal(css.headers.get("content-type"), "text/css; charset=utf-8");
  assert.equal(await css.text(), assets.stylesheet);
  assert.doesNotMatch(assets.stylesheet, /url\(\s*["']?(?:https?:)?\/\//i);
  const [filename, encoded] = Object.entries(assets.fonts)[0];
  const font = await request(filename);
  assert.equal(font.headers.get("content-type"), "font/woff2");
  assert.match(font.headers.get("cache-control"), /\bimmutable\b/);
  const decoded = Buffer.from(await font.arrayBuffer());
  assert.equal(decoded.toString("ascii", 0, 4), "wOF2");
  assert.deepEqual(decoded, Buffer.from(encoded, "base64"));

  const licenses = await request("licenses.txt");
  assert.equal(licenses.headers.get("content-type"), "text/plain; charset=utf-8");
  assert.equal(await licenses.text(), assets.licenses);
  assert.match(assets.licenses, /SIL OPEN FONT LICENSE/i);
  assert.equal((await request("missing.woff2")).status, 404);
  assert.equal((await request("constructor")).status, 404);
});
