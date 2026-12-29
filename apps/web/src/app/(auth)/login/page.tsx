import { Suspense } from "react";
import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { AuthCard } from "@/components/auth/AuthCard";
import { LoginForm } from "@/components/auth/LoginForm";
import { LoginProviders } from "@/components/auth/OAuthButtons";
import { oauthErrorMessage } from "@/lib/oauth-login";
import { listOAuthProviders } from "@/lib/oauth-login-server";
import { enabledMaxStaffReturnPath, maxStaffEnabled, maxStaffReturnPath } from "@/lib/max-staff-path";

export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ next?: string; oauth_error?: string }>;
}) {
  const { next: requestedNext, oauth_error: oauthError } = await searchParams;
  const staffPath = maxStaffReturnPath(requestedNext);
  const staffReturn = enabledMaxStaffReturnPath(staffPath, maxStaffEnabled);
  const next = staffReturn ?? (staffPath ? "/max" : requestedNext);
  const maxFlow = next?.startsWith("/max") ?? false;
  const registerPath = maxFlow ? "/max/register" : "/register";
  const registerReturn = maxFlow ? staffReturn : next;
  const registerHref = registerReturn ? `${registerPath}?next=${encodeURIComponent(registerReturn)}` : registerPath;

  const providers = listOAuthProviders();
  const t = await getTranslations("auth");
  const oauthMessage = oauthErrorMessage(oauthError);

  return (
    <AuthCard metricRoute="login"
      title={maxFlow ? "Вход в Yleum" : t("login.title")}
      footer={
        <>
          {t("login.noAccount")}{" "}
          <Link
            data-product-action="open_signup" href={registerHref}
            className="text-accent hover:text-accent-hover transition"
          >
            {t("login.registerLink")}
          </Link>
        </>
      }
    >
      {oauthMessage && (
        <p role="alert" className="rounded-[8px] bg-danger/10 px-4 py-3 text-sm text-danger-fg">
          {oauthMessage}
        </p>
      )}
      <LoginForm next={next} />
      <Suspense fallback={<p role="status" className="text-sm text-fg-secondary">Загружаем другие способы входа…</p>}>
        <LoginProviders providers={providers} next={next} />
      </Suspense>
    </AuthCard>
  );
}
