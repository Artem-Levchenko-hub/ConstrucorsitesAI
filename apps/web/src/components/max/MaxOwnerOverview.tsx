"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CalendarDays } from "lucide-react";
import { ApiError } from "@/lib/api/client";
import { getLiveOverview, type LiveOverview } from "@/lib/api/max-module-projects";
import { Button } from "@/components/ui/button";
import styles from "./max-module-composer.module.css";

export function OverviewRows({ data }: { data: LiveOverview }) {
  const { orders, catalog, bookings, resources } = data;
  if (!orders && !catalog && !bookings && !resources) return <p>В этой версии нет модулей для сводки.</p>;
  return <div className={styles.overviewRows}>
    {orders && <section><h4>Заказы</h4>
      <p>Новые · {orders.submitted}</p><p>Готовы к выдаче · {orders.ready}</p>
    </section>}
    {catalog && <section><h4>Каталог</h4>
      <p>Всего позиций · {catalog.total}</p><p>Скрыто · {catalog.hidden}</p>
      <p>На витрине без остатка · {catalog.empty}</p>
    </section>}
    {bookings && <section><h4>Ближайшие записи</h4>
      {!bookings.length && <p>Записей нет.</p>}
      {bookings.map((b, i) => <p key={i}><strong>{b.starts}</strong> · {b.zone}<br/>{b.specialist} · {b.service}</p>)}
    </section>}
    {resources && <section><h4>Бронь ресурсов</h4>
      {!resources.length && <p>Бронирований нет.</p>}
      {resources.map((r, i) => <p key={i}><strong>{r.name} · {r.quantity} шт.</strong><br/>{r.starts} — {r.ends}</p>)}
    </section>}
  </div>;
}

export function MaxOwnerOverview({ id, publication }: { id: string; publication: string }) {
  const [open, setOpen] = useState(false);
  const query = useQuery({
    queryKey: ["max-owner-overview", id, publication],
    queryFn: ({ signal }) => getLiveOverview(id, publication, signal),
    enabled: open, retry: false, gcTime: 0, refetchOnWindowFocus: false,
  });
  const unsupported = query.error instanceof ApiError && String(query.error.code) === "unsupported";
  return <details className={styles.ownerOverview} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary><CalendarDays size={20} aria-hidden="true" />Сводка рабочего приложения</summary>
    {open && <>
      {query.isFetching ? <p role="status">Получаем данные публикации…</p>
        : query.isError ? <p role="alert">{unsupported
          ? "Эта публикация ещё не поддерживает сводку. Для просмотра откройте MAX. Сводка появится после обновления модулей и публикации новой версии."
          : "Не удалось получить рабочие данные. Обновите страницу и проверьте публикацию."}</p>
        : query.data && <>
          <p>Только для просмотра. Для записей и бронирований показаны ближайшие 20 в каждом разделе.</p>
          <OverviewRows data={query.data} />
        </>}
      {!unsupported && <Button type="button" variant="outline" disabled={query.isFetching}
        onClick={() => void query.refetch()}>Обновить сводку</Button>}
    </>}
  </details>;
}
