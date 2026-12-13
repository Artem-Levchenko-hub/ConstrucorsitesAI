import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import HomePage, { generateMetadata } from "@/app/page";
import MaxProductPage from "@/app/max/product/page";

vi.mock("@/lib/public-billing-plans", () => ({ getPublicBillingPlans: vi.fn(async () => null) }));
vi.mock("@/lib/auth-mock", () => ({ getSession: vi.fn(async () => null) }));

function render(page: Awaited<ReturnType<typeof HomePage>>) {
  return renderToStaticMarkup(page);
}

afterEach(() => vi.unstubAllEnvs());

describe("public MAX entry", () => {
  it.each([
    ["/", HomePage],
    ["/max/product", MaxProductPage],
  ])("keeps %s focused on the authenticated MAX journey", async (_route, Page) => {
    const html = render(await Page());

    expect(html).toContain("data-max-studio");
    expect(html).toContain("Пример интерфейса");
    expect(html).toContain('href="/max/register?next=%2Fmax%2Fmodules"');
    expect(html).toContain('href="/login?next=%2Fmax"');
    expect(html).not.toContain("Веб-приложения");
    expect(html).not.toContain("Лендинги");
    expect(html).not.toContain('href="/max/new"');
  });

  it.each([["/", HomePage], ["/max/product", MaxProductPage]])(
    "opens guest authoring from %s without registration or login in the demo",
    async (_route, Page) => {
      vi.stubEnv("MAX_DEMO_OPENCODE", "1");

      const host = document.createElement("div");
      host.innerHTML = render(await Page());
      expect(host.querySelector("form textarea#yl-hero-prompt")).not.toBeNull();
      expect(host.querySelector(".yl-actions a")?.getAttribute("href")).toBe("#yl-hero-prompt");
      expect(host.textContent).toContain("Без регистрации");
      expect(host.querySelector('a[href*="register"], a[href*="/login"]')).toBeNull();
      expect(host.querySelector('a[href*="/max/modules"]')).toBeNull();
      expect(generateMetadata().description).toContain("Опишите свою идею");
    },
  );
});
