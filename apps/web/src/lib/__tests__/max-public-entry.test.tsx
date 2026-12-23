import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import HomePage from "@/app/page";
import MaxProductPage from "@/app/max/product/page";

vi.mock("@/lib/public-billing-plans", () => ({ getPublicBillingPlans: vi.fn(async () => null) }));
vi.mock("@/lib/auth-mock", () => ({ getSession: vi.fn(async () => null) }));

function render(page: Awaited<ReturnType<typeof HomePage>>) {
  return renderToStaticMarkup(page);
}

describe("public MAX entry", () => {
  it.each([
    ["/", HomePage],
    ["/max/product", MaxProductPage],
  ])("keeps %s focused on the authenticated MAX journey", async (_route, Page) => {
    const html = render(await Page());

    expect(html).toContain("data-max-studio");
    expect(html).toContain("Пример интерфейса");
    expect(html).toContain('href="/max/register?next=%2Fmax"');
    expect(html).not.toContain("%2Fmax%2Fmodules");
    expect(html).toContain('href="/login?next=%2Fmax"');
    expect(html).not.toContain("Веб-приложения");
    expect(html).not.toContain("Лендинги");
    expect(html).not.toContain('href="/max/new"');
  });
});
