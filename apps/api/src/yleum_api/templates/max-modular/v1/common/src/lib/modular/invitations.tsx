"use client";

import { useFormStatus } from "react-dom";
import { useActionState, useEffect, useState, type ReactNode } from "react";
import { getMaxWebApp } from "@/lib/max/bridge";
import { applyInvite, invite } from "./team-actions";
import { requestAdminLink } from "./live-management/action";
import styles from "@/app/module-app.module.css";

function Submit({ children }: { children: ReactNode }) {
  const { pending } = useFormStatus();
  return <button disabled={pending}>{pending ? "Сохраняем…" : children}</button>;
}

function Copy({ value, label }: { value: string; label: string }) {
  const [notice, setNotice] = useState("");
  return (
    <div>
      <label>
        {label}
        <input readOnly value={value} onFocus={(e) => e.currentTarget.select()} />
      </label>
      <button
        type="button"
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(value);
            setNotice("Скопировано");
          } catch {
            setNotice("Выделите текст в поле и скопируйте вручную.");
          }
        }}
      >
        Скопировать
      </button>{" "}
      <small role="status">{notice}</small>
    </div>
  );
}

export function InviteForm() {
  const [state, submit] = useActionState<{ message: string; token?: string; link?: string }, FormData>(
    invite,
    { message: "" },
  );
  return (
    <form className={styles.form} action={submit} data-inline-result>
      <p>
        Сотрудник откроет приложение в MAX и попросит доступ. Сверьте MAX ID перед подтверждением. Сначала
        откроется просмотр, затем вы сможете выбрать разрешённые действия.
      </p>
      <label>
        Имя для клиентов
        <input name="label" required maxLength={64} placeholder="Анна" />
      </label>
      <label>
        Имя бота для ссылки, если знаете
        <input name="bot" autoCapitalize="none" placeholder="@имя_бота" />
      </label>
      <small>
        Сверьте имя именно с ботом этого приложения. Без имени выдадим только код. Его можно ввести в разделе
        «Мой профиль».
      </small>
      <Submit>{state.token ? "Создать ещё одно приглашение" : "Создать приглашение"}</Submit>
      <p role="status">{state.message}</p>
      {state.link && <Copy key={state.link} label="Ссылка для запуска в MAX" value={state.link} />}
      {state.token && <Copy key={state.token} label="Одноразовый код" value={state.token} />}
    </form>
  );
}

export function JoinForm({ token = "" }: { token?: string }) {
  const [message, submit] = useActionState(applyInvite, "");
  return (
    <form className={styles.form} action={submit} data-inline-result>
      <label>
        Приглашение в команду · только для сотрудников
        <input
          name="token"
          autoCapitalize="none"
          autoComplete="off"
          defaultValue={token}
          required
          placeholder="Код от администратора"
        />
      </label>
      <Submit>Запросить доступ сотрудника</Submit>
      {message && <p role="status">{message}</p>}
    </form>
  );
}

export function AdminLinkForm() {
  const [state, submit, pending] = useActionState<{code?: string; notice: string}, FormData>(
    () => requestAdminLink(), { notice: "" },
  );
  return <form className={styles.form} action={submit} data-inline-result>
    <strong>Связать с кабинетом Yleum</strong>
    <small>Для владельца бизнеса. Получите код и введите его в разделе «Управление» в Yleum в течение 10 минут. Права администратора получит этот аккаунт MAX.</small>
    <button type="submit" disabled={pending}>{pending ? "Получаем код…" : state.code ? "Получить новый код" : "Получить код"}</button>
    {state.notice && <p role="status">{state.notice}</p>}
    {state.code && <Copy key={state.code} label="Код для кабинета Yleum" value={state.code} />}
  </form>;
}

export function IncomingInvite() {
  const [token, setToken] = useState("");
  useEffect(() => {
    const query = new URLSearchParams(location.search);
    const app = getMaxWebApp();
    // Launch hints only populate a form. No team mutation happens until the
    // signed applicant submits and an active administrator confirms the ID.
    const unsafe = app?.initDataUnsafe as { start_param?: unknown } | undefined;
    const raw =
      new URLSearchParams(app?.initData ?? "").get("start_param") ||
      (typeof unsafe?.start_param === "string" ? unsafe.start_param : "") ||
      query.get("WebAppStartParam") ||
      query.get("startapp");
    if (raw && /^team_[a-f0-9]{32}$/.test(raw)) setToken(raw.slice(5));
  }, []);
  return token ? (
    <section className={styles.section}>
      <h2>Вас пригласили в команду</h2>
      <JoinForm token={token} />
      <button type="button" onClick={() => setToken("")}>
        Остаться клиентом
      </button>
    </section>
  ) : null;
}
