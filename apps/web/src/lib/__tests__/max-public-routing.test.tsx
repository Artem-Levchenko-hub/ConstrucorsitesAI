import { Children, isValidElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

import HomePage from "@/app/page";
import MaxProductPage from "@/app/max/product/page";
import PricingPage from "@/app/pricing/page";
import RegisterPage from "@/app/(auth)/register/page";
import { OAuthButtons } from "@/components/auth/OAuthButtons";
import { RegisterForm } from "@/components/auth/RegisterForm";

const { getSessionMock } = vi.hoisted(() => ({
  getSessionMock: vi.fn(),
}));

vi.mock("@/lib/auth-mock", () => ({ getSession: getSessionMock }));
vi.mock("@/lib/public-billing-plans", () => ({ getPublicBillingPlans: async () => null }));
vi.mock("@/lib/oauth-login-server", () => ({
  listOAuthProviders: async () => [{ provider: "vk", label: "VK ID" }],
}));

vi.mock("next-intl/server", () => ({
  getTranslations: vi.fn(async () => (key: string) => key),
}));

describe("public MAX routing", () => {
  beforeEach(() => getSessionMock.mockReset());

  const landingPages = [["home", HomePage], ["product", MaxProductPage]] as const;

  it.each(landingPages)("offers a direct return to the studio on the signed-in %s page", async (_, page) => {
    getSessionMock.mockResolvedValue({ id: "owner", isAnon: false });
    const html = renderToStaticMarkup(await page());

    expect(html).toMatch(/<a\b[^>]*href="\/max"[^>]*>Мои приложения<\/a>/);
    expect(html).not.toContain('href="/max/modules');
    expect(html).toContain('href="/billing/plan"');
    expect(html).not.toContain('href="/login?next=%2Fmax"');
    expect(html).not.toContain('href="/max/register?next=%2Fmax"');
  });

  it.each(landingPages)("keeps sign-in and registration on the guest %s page", async (_, page) => {
    getSessionMock.mockResolvedValue(null);
    const html = renderToStaticMarkup(await page());

    expect(html).toContain('href="/login?next=%2Fmax"');
    expect(html).toContain('href="/max/register?next=%2Fmax"');
    expect(html).not.toContain("%2Fmax%2Fmodules");
    expect(html).toContain('href="/login?next=/billing/plan"');
  });

  it("sends guest pricing through login with an explicit safe return", async () => {
    getSessionMock.mockResolvedValue(null);
    const html = renderToStaticMarkup(await PricingPage());

    expect(html).toContain('href="/login?next=/billing/plan"');
    expect(html).not.toContain('href="/billing/plan"');
  });

  it("opens account pricing directly for a valid session", async () => {
    getSessionMock.mockResolvedValue({
      id: "user-1",
      email: "owner@example.test",
      isAnon: false,
      emailVerifiedAt: "2026-09-07T00:00:00.000Z",
      status: "active",
    });
    const html = renderToStaticMarkup(await PricingPage());

    expect(html).toContain('href="/billing/plan"');
    expect(html).not.toContain('href="/login?next=/billing/plan"');
  });

  it("sends bare public registration to the consent-enforcing MAX flow", async () => {
    await expect(RegisterPage({ searchParams: Promise.resolve({}) })).rejects.toMatchObject({
      digest: expect.stringContaining("/max/register"),
    });
  });

  it("keeps explicit legacy return and provenance registrations intact", async () => {
    const page = await RegisterPage({
      searchParams: Promise.resolve({ next: "/projects/shared", source: "share", ref: "project-42" }),
    });
    const children = Children.toArray(page.props.children).filter(isValidElement);
    const form = children.find((child) => child.type === RegisterForm) as
      | React.ReactElement<React.ComponentProps<typeof RegisterForm>>
      | undefined;

    expect(form?.props).toMatchObject({
      next: "/projects/shared",
      source: "share",
      referrerProjectId: "project-42",
    });
    // Вход через провайдера ведёт на ту же страницу, что и обычная регистрация.
    const oauth = children.find((child) => child.type === OAuthButtons) as
      | React.ReactElement<React.ComponentProps<typeof OAuthButtons>>
      | undefined;
    expect(oauth?.props).toMatchObject({
      next: "/projects/shared",
      providers: [{ provider: "vk", label: "VK ID" }],
    });
  });
});
