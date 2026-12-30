import { readFileSync, readdirSync } from "node:fs";
import { join, resolve } from "node:path";

import postcss from "postcss";
import { expect, it } from "vitest";

it("keeps visible vertical scrollbar styles global across pages and nested panels", () => {
  const src = resolve("src");
  const overrides: string[] = [];
  for (const file of readdirSync(src, { recursive: true, encoding: "utf8" })) {
    if (!file.endsWith(".css") || file === join("app", "globals.css")) continue;
    const css = readFileSync(join(src, file), "utf8");
    if (!css.includes("scrollbar")) continue;

    postcss.parse(css).walkRules((rule) => {
      if (/::-webkit-scrollbar-(thumb|track|button)/.test(rule.selector)) {
        overrides.push(`${file}: ${rule.selector}`);
      }
      rule.walkDecls(/^scrollbar-(width|color)$/, (decl) => {
        if (decl.prop === "scrollbar-width" && decl.value === "none") return;
        overrides.push(`${file}: ${rule.selector} { ${decl.toString()} }`);
      });
    });
  }
  expect(overrides).toEqual([]);
});
