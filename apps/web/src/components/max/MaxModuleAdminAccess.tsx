"use client";

import { useRef, useState } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api/client";
import { getLiveAdmins, revokeLiveAdmin, type LiveAdmin } from "@/lib/api/max-module-projects";
import styles from "./max-module-composer.module.css";

function accountName(admin: LiveAdmin) {
  return [admin.display_name, `MAX ··· ${admin.id_suffix}`].filter(Boolean).join(" · ");
}

export function MaxModuleAdminAccess({ id, publication, count, update, refresh }: {
  id: string; publication: string; count: number; update: (n: number) => void; refresh: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [target, setTarget] = useState<{ member: LiveAdmin; operation: string } | null>(null);
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState("");
  const inFlight = useRef(false);
  const list = useInfiniteQuery({
    queryKey: ["max-module-live-admins", id, publication],
    queryFn: async ({ pageParam, signal }) => {
      const page = await getLiveAdmins(id, publication, pageParam, signal);
      if (page.publication_id !== publication) throw new Error("Публикация изменилась");
      return page;
    },
    initialPageParam: null as string | null, getNextPageParam: page => page.next_cursor ?? undefined,
    enabled: open, retry: false,
  });
  async function revoke() {
    if (!target || inFlight.current) return;
    setPending(true);
    inFlight.current = true;
    try {
      const result = await revokeLiveAdmin(id, {
        publication_id: publication, reference: target.member.reference, operation_id: target.operation,
      });
      if (result.publication_id !== publication) { setTarget(null); refresh(); return; }
      update(result.admin_count);
      setNotice(`Доступ администратора отозван у ${accountName(target.member)}.`);
      setTarget(null);
      await list.refetch();
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        setTarget(null);
        setNotice("Список изменился. Проверьте текущее назначение перед отзывом.");
        await list.refetch();
        refresh();
      } else {
        setNotice("Не удалось подтвердить отзыв. Можно повторить это же действие.");
      }
    } finally { setPending(false); inFlight.current = false; }
  }
  if (!open && count === 0) return null;
  const admins = list.data?.pages.flatMap(page => page.admins) ?? [];
  return <section className={styles.liveAccess} aria-label="Действующие администраторы">
    <Button variant="outline" type="button" aria-expanded={open} disabled={pending}
      onClick={() => { setOpen(!open); setTarget(null); setNotice(""); }}>
      {open ? "Скрыть список" : `Администраторы (${count})`}
    </Button>
    {open && <>
      {list.isPending ? <p role="status">Загружаем список…</p> : list.isError ? <>
        <p role="alert">Не удалось загрузить список администраторов.</p>
        <Button type="button" variant="outline" onClick={() => { void list.refetch(); }}>Обновить список</Button>
      </> : <>
        {admins.length === 0 ? <p>Пока никто не назначен.</p> : <ul className={styles.adminRows}>{admins.map(admin =>
          <li key={admin.reference}><span>{accountName(admin)}</span>
            <Button type="button" variant="outline" disabled={pending}
              aria-label={`Снять доступ у ${accountName(admin)}`}
              onClick={() => { setTarget({ member: admin, operation: crypto.randomUUID() }); setNotice(""); }}>
              Снять доступ
            </Button>
          </li>)}</ul>}
        {list.hasNextPage && <Button variant="outline" type="button" disabled={list.isFetchingNextPage || pending}
          onClick={() => { void list.fetchNextPage(); }}>Показать ещё</Button>}
      </>}
      {target && <div className={styles.liveAccess} role="group" aria-label="Подтверждение отзыва">
        <h3>Снять права у {accountName(target.member)}?</h3>
        <p>{count === 1 ? "Это последний администратор. Нового можно подключить из этого кабинета." :
          "Этот аккаунт больше не сможет управлять приложением как администратор."}</p>
        <div className={styles.liveActions}><Button type="button" variant="outline" disabled={pending} onClick={() => setTarget(null)}>Отмена</Button>
          <Button type="button" disabled={pending || list.isError} onClick={() => { void revoke(); }}>
            {pending ? "Снимаем доступ…" : "Подтвердить отзыв"}
          </Button></div>
      </div>}
      {notice && <p role="status">{notice}</p>}
    </>}
  </section>;
}
