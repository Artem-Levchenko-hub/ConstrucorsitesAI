"use client";

import Link from "./StudioProjectLink";
import { useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ApiError } from "@/lib/api/client";
import { confirmLiveAdmin, getLiveManagement, type LiveManagement } from "@/lib/api/max-module-projects";
import { moduleLink } from "@/lib/max-module-navigation";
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
  return <form className={styles.liveForm} onSubmit={submit}>
    <p>Откройте приложение в MAX под своим аккаунтом. В разделе «Мой профиль» выберите «Связать с кабинетом Yleum» и получите код.</p>
    <label htmlFor={field}>Код из профиля MAX</label>
    <Input id={field} value={code} onChange={event => { setCode(event.target.value); setMessage(""); }}
      autoCapitalize="none" autoCorrect="off" autoComplete="off" spellCheck={false} disabled={pending}
      aria-describedby={field + "-note"} maxLength={32} />
    <small id={field + "-note"}>Действует 10 минут. Аккаунт, который выдал код, получит права администратора.</small>
    <Button type="submit" disabled={!valid || pending}>{pending ? "Подтверждаем…" : "Назначить администратором"}</Button>
    {message && <p role="alert">{message}</p>}
  </form>;
}

function WorkingAppLink({ data }: { data: LiveManagement }) {
  const url = data.max_url ?? data.public_url;
  return url && <Button asChild><a href={url} target="_blank" rel="noopener noreferrer">
    {data.max_url ? "Открыть в MAX" : "Открыть приложение"} <ExternalLink aria-hidden="true" />
  </a></Button>;
}

export function MaxModuleManagement({ id, refunds, children }: { id: string; refunds: boolean; children: ReactNode }) {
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
    return <><p className={styles.draftScope}><strong>Черновик.</strong> Здесь вы готовите приложение к первой публикации.</p>{children}</>;
  }
  function confirmed(count: number) {
    client.setQueryData<LiveManagement>(queryKey, old =>
      old?.state === "ready" && old.publication_id === data?.publication_id ? { ...old, admin_count: count } : old);
  }
  const ready = data?.state === "ready" && data.publication_id !== null;
  return <div className={styles.flowBody}><section className={`${styles.workPanel} ${styles.liveCabinet}`} aria-label="Управление публикацией">
    {query.isError || !data || (!ready && data.state !== "requires_update") ? <>
      <h2>Рабочий кабинет недоступен</h2>
      <p role="alert">Не удалось проверить действующую публикацию. Изменения не вносились.</p>
      <Button variant="outline" type="button" disabled={query.isFetching} onClick={refresh}>Проверить ещё раз</Button>
    </> : <>
      <h2>Рабочее приложение</h2>
      <p>В этом приложении работают сотрудники и обслуживаются клиенты. Откройте его в MAX под аккаунтом администратора.</p>
      <div className={styles.liveActions}><WorkingAppLink data={data} />
        {refunds && <Link href={moduleLink(id, "operations", "refunds")}>Возвраты платежей</Link>}
      </div>
      {ready && data.publication_id ? <section className={styles.liveAccess}>
        <h3>{data.admin_count === 0 ? "Подключите первого администратора" : "Доступ администратора"}</h3>
        <LinkAccount key={id + data.publication_id} projectId={id} publication={data.publication_id}
          confirmed={count => { confirmed(count); void client.invalidateQueries({ queryKey: ["max-module-live-admins", id, data.publication_id] }); }}
          refresh={refresh} />
        <MaxModuleAdminAccess key={data.publication_id} id={id} publication={data.publication_id}
          count={data.admin_count ?? 0} update={confirmed} refresh={refresh} />
      </section> : <section className={styles.liveAccess}>
        <h3>Обновите модули для подключения администратора</h3>
        <p>Проверьте обновление в разделе модулей, примените его и опубликуйте версию. При обновлении рабочие данные сохраняются.</p>
        <Link href={moduleLink(id, "modules", "update")}>Перейти к обновлению модулей</Link>
      </section>}
    </>}
  </section></div>;
}
