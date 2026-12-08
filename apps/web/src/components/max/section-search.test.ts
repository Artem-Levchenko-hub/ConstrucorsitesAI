import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, it } from "vitest";
import { matchesSection } from "./section-search";

it("finds tasks and visible labels regardless of case, spacing and ё", () => {
  expect(matchesSection("documents", "Документы", " скачать   PDF ")).toBe(true);
  expect(matchesSection("booking", "Расписание", "перенести запись")).toBe(true);
  expect(matchesSection("calculator", "Тарифы", "расчет")).toBe(true);
  expect(matchesSection("team", "Команда", "сотрудники")).toBe(true);
  expect(matchesSection("catalog", "Меню", "меню")).toBe(true);
  expect(matchesSection("payments", "Оплата", "скачать PDF")).toBe(false);
});

it("ships the same search in the standalone app and the builder", () => {
  const read = (file: string) => readFileSync(resolve(process.cwd(), file), "utf8").replaceAll("\r\n", "\n");
  expect(read("src/components/max/section-search.ts")).toBe(
    read("../api/src/yleum_api/templates/max-modular/v1/common/src/lib/modular/section-search.ts"),
  );
});
