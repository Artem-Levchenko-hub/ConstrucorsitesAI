import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { AuthCard } from "@/components/auth/AuthCard";
import { LoginForm } from "@/components/auth/LoginForm";
import { OAuthButtons } from "@/components/auth/OAuthButtons";
import { oauthErrorMessage } from "@/lib/oauth-login";
import { listOAuthProviders } from "@/lib/oauth-login-server";
import { isMaxOpenCodeDemo } from "@/lib/max-demo-mode";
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

  const [t, providers] = await Promise.all([getTranslations("auth"), listOAuthProviders()]);
  const demo = isMaxOpenCodeDemo();
  const oauthMessage = oauthErrorMessage(oauthError);

  return (
    <AuthCard metricRoute="login"
      title={maxFlow ? "Вход в Yleum" : t("login.title")}
      footer={demo ? <Link href="/">Попробовать без регистрации</Link> :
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
      <LoginForm next={next} demo={demo} />
      <OAuthButtons providers={providers} next={next} />
    </AuthCard>
  );
}
