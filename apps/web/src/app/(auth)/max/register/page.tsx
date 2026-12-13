import Link from "next/link";
import { redirect } from "next/navigation";
import { isMaxOpenCodeDemo } from "@/lib/max-demo-mode";

import { OAuthButtons } from "@/components/auth/OAuthButtons";
import { BrandMark } from "@/components/marketing/BrandMark";
import { MaxRegisterForm } from "@/components/max/MaxRegisterForm";
import { ProductMetricsScreen } from "@/components/marketing/ProductMetrics";
import { getSession } from "@/lib/auth-mock";
import { listOAuthProviders } from "@/lib/oauth-login-server";
import { safeReturnPath } from "@/lib/auth-return";
import { enabledMaxStaffReturnPath, maxStaffEnabled, maxStaffReturnPath } from "@/lib/max-staff-path";
import "@/components/max/max-studio.css";
import "@/components/marketing/max-public.css";

export default async function MaxRegisterPage({ searchParams }: { searchParams?: Promise<{ next?: string }> }) {
  if (isMaxOpenCodeDemo()) redirect("/");
  const requestedNext = (await searchParams)?.next;
  const staffPath = maxStaffReturnPath(requestedNext);
  const staffReturn = enabledMaxStaffReturnPath(staffPath, maxStaffEnabled);
  const next = staffReturn ?? (staffPath ? "/max" : safeReturnPath(requestedNext)) ?? "/max";
  const session = await getSession();
  const providers = await listOAuthProviders();

  return (
    <main data-max-studio className="max-auth-shell">
      <ProductMetricsScreen route="register" />
      <header>
        <div className="flex items-center gap-3">
          <BrandMark />
          <span className="h-5 w-px bg-border-default" />
          <span className="text-sm text-fg-secondary">Yleum</span>
        </div>
        <Link data-product-action="open_login" href={staffReturn ? `/login?next=${encodeURIComponent(staffReturn)}` : "/login?next=/max"} className="max-public-link">
          Уже есть аккаунт
        </Link>
      </header>

      <div className="max-auth-layout">
        <section className="max-auth-card">
          <h1>Регистрация</h1>
          <div className="mt-6">
            <MaxRegisterForm next={next} existingSession={Boolean(session && !session.isAnon)}>
              <div className="mt-6"><OAuthButtons providers={providers} next={next} /></div>
            </MaxRegisterForm>
          </div>
        </section>
      </div>
    </main>
  );
}
