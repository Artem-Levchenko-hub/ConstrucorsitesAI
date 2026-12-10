import { ProductMetricsScreen } from "@/components/marketing/ProductMetrics";
import {
  CreditCard,
  LayoutGrid,
  LogOut,
  ScanSearch,
  Receipt,
  Shield,
  UserRound,
  WalletCards,
} from "lucide-react";
import Link from "next/link";

import { logoutAction } from "@/app/(auth)/actions";
import { BrandMark } from "@/components/marketing/BrandMark";
import { LearningButton } from "@/components/learning/ProductLearning";
import { Button } from "@/components/ui/button";
import type { AccountView } from "@/components/account/AccountControlCenter";
import { AccountPageTransition } from "./AccountPageTransition";
import { getMaxAdminAccessServer } from "@/lib/auth-mock";
import "@/components/max/max-studio.css";
import "./account.css";

const navigation = [
  ["profile", "/account", UserRound, "Профиль"],
  ["security", "/account/security", Shield, "Безопасность"],
  ["billing", "/billing", WalletCards, "Баланс"],
  ["transactions", "/billing/transactions", Receipt, "Операции"],
  ["plan", "/billing/plan", CreditCard, "Тариф"],
] as const;

const copy: Record<AccountView, { eyebrow: string; title: string; lead: string }> = {
  all: { eyebrow: "10 / Account", title: "Аккаунт", lead: "Профиль, безопасность и биллинг. Аккаунт — это email и пароль, реквизиты не нужны." },
  profile: { eyebrow: "10 / Account", title: "Профиль", lead: "Основные данные аккаунта и управление удалением." },
  security: { eyebrow: "10 / Account", title: "Безопасность", lead: "Активные сессии, устройства и отзыв доступа." },
  billing: { eyebrow: "10 / Billing", title: "Баланс и пополнение", lead: "Пакеты использования и безопасная оплата на стороне ЮKassa." },
  transactions: { eyebrow: "10 / Billing", title: "Операции", lead: "История платежей, начислений и статусов." },
  plan: { eyebrow: "10 / Billing", title: "Управление тарифом", lead: "Режим эксплуатации приложения и доступные лимиты." },
  admin: { eyebrow: "Admin / Control", title: "Админ-центр", lead: "Аккаунты, обращения в поддержку и журнал административных изменений." },
};

export async function AccountShell({
  email,
  active,
  hideHeading = false,
  children,
}: {
  email: string;
  active: AccountView;
  hideHeading?: boolean;
  children: React.ReactNode;
}) {
  const page = copy[active];
  const isAdmin = await getMaxAdminAccessServer();
  return (
    <div data-max-studio className="account-shell">
      {active !== "admin" && active !== "security" && <ProductMetricsScreen route={(active === "profile" || active === "all") ? "account" : "billing"} />}
      <header className="max-topbar">
        <BrandMark href="/max" />
        <div className="max-topbar-actions account-user">
          <Button asChild variant="secondary" size="nav" className="hidden md:inline-flex">
            <Link data-learning="account-projects" href="/max"><LayoutGrid aria-hidden="true" />К приложениям</Link>
          </Button>
          {active !== "admin" && <LearningButton />}
          <span>{email}</span>
          <form data-metrics-ignore action={logoutAction}>
            <Button type="submit" variant="secondary" size="nav" className="w-11 px-0" aria-label="Выйти из аккаунта">
              <LogOut aria-hidden="true" />
            </Button>
          </form>
        </div>
      </header>
      <div className="account-layout">
        <aside className="account-sidebar">
          <p>Аккаунт</p>
          <nav data-learning="account-navigation" aria-label="Разделы аккаунта">{navigation.map(([id, href, Icon, label]) => <Link key={id} data-product-action={active === "profile" && ["billing","transactions","plan"].includes(id) ? "open_billing" : undefined} href={href} aria-current={active === id ? "page" : undefined}>
            <Icon className="size-4" />{label}</Link>)}</nav>
          {isAdmin && <Link className="account-admin" data-metrics-ignore href="/admin/max" aria-current={active === "admin" ? "page" : undefined}>
            <ScanSearch className="size-4" />Админ-центр</Link>}
          {active !== "admin" && <Link data-metrics-ignore href="/legal/cookies#analytics">Настройки аналитики</Link>}</aside>
        <main className="account-main">
          <AccountPageTransition transitionKey={active}>
            {!hideHeading && (
              <header className="account-heading">
                <h1>{page.title}</h1>
                <p>{page.lead}</p>
              </header>
            )}
            {children}
          </AccountPageTransition>
        </main>
      </div>
    </div>
  );
}
