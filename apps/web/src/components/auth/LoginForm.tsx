"use client";

import Link from "next/link";
import { useActionState } from "react";
import { recoverAuthAction } from "@/lib/auth-action-recovery";
import { withDemoSession } from "@/lib/demo-session";
import { AuthPageRefresh } from "@/components/auth/AuthPageRefresh";
import { PasswordField } from "@/components/auth/PasswordField";
import { useTranslations } from "next-intl";
import { loginAction } from "@/app/(auth)/actions";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

const recoverableAction = recoverAuthAction(loginAction);
const demoLogin = recoverAuthAction((state, data) => withDemoSession(() => loginAction(state, data), "login"));

export function LoginForm({ next, demo = false }: { next?: string; demo?: boolean }) {
  const [state, formAction, pending] = useActionState(demo ? demoLogin : recoverableAction, {
    error: null,
  });
  const t = useTranslations("auth.form");

  return (
    <form data-product-action="submit_login" action={formAction} className="space-y-4">
      {next && <input type="hidden" name="next" value={next} />}

      <div className="space-y-2">
        <Label htmlFor="email">{t("emailLabel")}</Label>
        <Input
          id="email"
          name="email"
          type="email"
          autoComplete="email"
          required
        />
      </div>

      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <Label htmlFor="password">{t("passwordLabel")}</Label>
          <Link href="/forgot-password" className="text-xs text-accent hover:underline">
            Забыли пароль?
          </Link>
        </div>
        <PasswordField
          id="password"
          name="password"
          showLabel={t("showPassword")}
          hideLabel={t("hidePassword")}
          autoComplete="current-password"
          required
        />
      </div>

      {state.error && <p role="alert" className="text-xs text-danger">{state.error}</p>}

      {state.refreshRequired && <AuthPageRefresh />}

      <Button
        type="submit"
        variant="primary"
        size="lg"
        className="w-full rounded-[8px]"
        disabled={pending || state.refreshRequired}
      >
        {pending ? t("loginPending") : t("loginButton")}
      </Button>
    </form>
  );
}
