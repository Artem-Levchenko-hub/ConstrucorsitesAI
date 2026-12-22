"use client";

import Link from "./StudioProjectLink";
import { useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, RotateCcw, Smartphone, UserRoundPlus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ApiError } from "@/lib/api/client";
import { confirmLiveAdmin, getLiveManagement, type LiveManagement } from "@/lib/api/max-module-projects";
import { moduleLink } from "@/lib/max-module-navigation";
import { MaxAdminDesktop } from "./MaxAdminDesktop";
import { MaxOwnerOverview } from "./MaxOwnerOverview";
import { MaxCustomerLink } from "./MaxCustomerLink";
import { MaxModuleAdminAccess } from "./MaxModuleAdminAccess";
import styles from "./max-module-composer.module.css";

function LinkAccount({ projectId, publication, confirmed, refresh }: {
  projectId: string; publication: string;
  confirmed: (count: number) => void; refresh: () => void;
}) {
  const field = useId();
  const [code, setCode] = useState("");
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState("");
  const [done, setDone] = useState(false);
  const attempt = useRef<{ code: string; id: string } | null>(null);
  const inFlight = useRef(false);
  const normalized = code.toLowerCase().trim();
  const valid = /^[0-9a-f]{16}$/.test(normalized);
  const [touched, setTouched] = useState(false);
  const formatError = normalized && !valid && (touched || /[^0-9a-f]/.test(normalized) || normalized.length > 16)
    ? "Введите 16 символов кода: цифры 0–9 и буквы A–F." : "";

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!valid || inFlight.current || done) return;
    inFlight.current = true;
    setPending(true);
    setMessage("");
    try {
      if (attempt.current?.code !== normalized) attempt.current = { code: normalized, id: crypto.randomUUID() };
      const result = await confirmLiveAdmin(projectId, {
        publication_id: publication, code: normalized, operation_id: attempt.current.id,
      });
      if (result.publication_id !== publication) { refresh(); return; }
      confirmed(result.admin_count);
      setDone(true);
      setCode("");
      attempt.current = null;
    } catch (error) {
      setMessage(error instanceof ApiError && error.status === 409
        ? error.message : "Не удалось подтвердить назначение. Можно повторить с тем же кодом.");
      if (error instanceof ApiError && error.status === 409) refresh();
    } finally {
      inFlight.current = false;
      setPending(false);
    }
  }
  if (done) return <><p role="status">Доступ подтверждён. Откройте приложение заново в MAX под этим аккаунтом.</p>
    <Button type="button" variant="outline" onClick={() => setDone(false)}>Подключить ещё один аккаунт</Button></>;
  return <form className={styles.liveForm} onSubmit={submit} aria-busy={pending}>
    <ol className={styles.linkSteps} role="list">
      <li>Откройте приложение в MAX под своим аккаунтом.</li>
      <li>В разделе «Мой профиль» выберите «Связать с кабинетом Yleum» и получите код.</li>
    </ol>
    <div className={styles.codeField}>
      <label htmlFor={field}>Код из профиля MAX</label>
      <Input id={field} value={code} onChange={event => { setCode(event.target.value); setTouched(false); setMessage(""); }}
        onBlur={() => setTouched(true)} autoCapitalize="none" autoCorrect="off" autoComplete="off" spellCheck={false} disabled={pending}
        aria-invalid={Boolean(formatError || message)}
        aria-describedby={field + "-note" + (formatError || message ? " " + field + "-error" : "")}
        maxLength={32} />
      <small id={field + "-note"}>Код действует 10 минут. Права администратора получит аккаунт, который выдал код.</small>
      {(message || formatError) && <p id={field + "-error"} role={message ? "alert" : "status"}>{message || formatError}</p>}
    </div>
    <Button type="submit" disabled={!valid || pending}>{pending ? "Подтверждаем…" : "Назначить администратором"}</Button>
  </form>;
}

function WorkingAppLink({ data }: { data: LiveManagement }) {
  const url = data.max_url ?? data.public_url;
  return url && <Button asChild><a href={url} target="_blank" rel="noopener noreferrer">
    {data.max_url ? "Открыть в MAX" : "Открыть приложение"} <ExternalLink aria-hidden="true" />
  </a></Button>;
}

export function MaxModuleManagement({ id, refunds, children, catalog = false }: { id: string; refunds: boolean; catalog?: boolean; children: ReactNode }) {
  const client = useQueryClient();
  const queryKey = ["max-module-live-management", id] as const;
  const query = useQuery({ queryKey, queryFn: ({ signal }) => getLiveManagement(id, signal),
    refetchOnMount: "always", staleTime: 0, retry: false });
  const data = query.data;
  const refresh = () => { void query.refetch(); };
  // Only an observed absence of a publication may open the editable draft.
  // In particular, cached draft data cannot mask an outage or a new release on remount.
  if (!query.isError && (!data || (data.state === "not_published" && query.isFetching))) {
    return <p className={styles.workPanel} role="status">Проверяем публикацию…</p>;
  }
  if (!query.isError && data?.state === "not_published") {
    return <><p className={styles.draftScope}><strong>Черновик.</strong> Подготовьте приложение и команду. Затем заполните документы, подключите бота и опубликуйте приложение.{catalog && <> Для массовой загрузки откройте «Каталог» → «Из таблицы».</>}</p>{children}</>;
  }
  function confirmed(count: number) {
    client.setQueryData<LiveManagement>(queryKey, old =>
      old?.state === "ready" && old.publication_id === data?.publication_id ? { ...old, admin_count: count } : old);
  }
  const ready = data?.state === "ready" && data.publication_id !== null;
  return <div className={styles.flowBody}><section className={styles.liveCabinet} aria-label="Управление публикацией">
    {query.isError || !data || (!ready && data.state !== "requires_update") ? <div className={styles.workPanel}>
      <h2>Рабочий кабинет недоступен</h2>
      <p role="alert">Не удалось проверить действующую публикацию. Изменения не вносились.</p>
      <Button variant="outline" type="button" disabled={query.isFetching} onClick={refresh}>Проверить ещё раз</Button>
    </div> : <>
      <header>
        <h2>Управление</h2>
        <p>Работайте с приложением с компьютера или откройте его в MAX.</p>
      </header>
      {ready && <MaxAdminDesktop key={id + data.publication_id} id={id} data={data} />}
      <div className={styles.managementGrid}>
        <section className={styles.managementCard}>
          <h3><Smartphone aria-hidden="true" />Рабочее приложение</h3>
          <p>Здесь работают сотрудники и обслуживаются клиенты.</p>
          <div className={styles.liveActions}>
            <WorkingAppLink data={data} />
            {refunds && <Link href={moduleLink(id, "operations", "refunds")}><RotateCcw aria-hidden="true" size={16} />Возвраты платежей</Link>}
          </div>
          {catalog && <details className="mt-3 text-sm">
            <summary className="cursor-pointer py-3 font-semibold">Как наполнить каталог</summary>
            <p>Войдите в кабинет администратора или откройте приложение в MAX. В разделе «Товары и услуги» добавьте позицию или выберите «Из таблицы» для загрузки нескольких товаров.</p>
            <p className="mt-2">Загрузите CSV или TSV в UTF-8, до 100 строк за раз. Перед импортом проверьте остатки и настройку «Сразу показать клиентам».</p>
          </details>}
          {data.max_url && <MaxCustomerLink key={data.max_url} url={data.max_url} />}
        </section>
        {ready && data.publication_id ? <section className={styles.managementCard}>
          <h3><UserRoundPlus aria-hidden="true" />{data.admin_count === 0 ? "Подключите первого администратора" : "Доступ администратора"}</h3>
          <LinkAccount key={id + data.publication_id} projectId={id} publication={data.publication_id}
            confirmed={count => { confirmed(count); void client.invalidateQueries({ queryKey: ["max-module-live-admins", id, data.publication_id] }); }}
            refresh={refresh} />
          <MaxModuleAdminAccess key={data.publication_id} id={id} publication={data.publication_id}
            count={data.admin_count ?? 0} update={confirmed} refresh={refresh} />
        </section> : <section className={styles.managementCard}>
          <h3><UserRoundPlus aria-hidden="true" />Обновите модули для подключения администратора</h3>
          <p>Проверьте обновление в разделе модулей, примените его и опубликуйте версию. При обновлении рабочие данные сохраняются.</p>
          <Link href={moduleLink(id, "modules", "update")}>Перейти к обновлению модулей</Link>
        </section>}
      </div>
      {ready && data.publication_id && <MaxOwnerOverview key={data.publication_id} id={id} publication={data.publication_id} />}
    </>}
  </section></div>;
}
