"use client";

import Link from "./StudioProjectLink";
import { moduleLink } from "@/lib/max-module-navigation";
import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowLeft, ChevronRight, RefreshCw, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { apiFetch } from "@/lib/api/client";
import { describeApiError } from "@/lib/api/errors";
import s from "./module-refunds.module.css";

type List = { connected: boolean; more: boolean; items: { id: string; created: string; number: string; purchase?: { kind: string; amount: number; subject: string } | null }[] };
type Refund = { id: string; amount: number; status: string; receipt: string | null };
type Line = { name: string; price: number; count: number };
type Payment = {
  can_sync?: boolean; number: string; shop: string; version: string; test: boolean; status: string;
  total: number; returned: number; blocked: string; receipt: string | null;
  fiscal: boolean; lines: Line[]; refunds: Refund[];
};
const rub = new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB" });
const amount = (n: number) => rub.format(n / 100);
const date = new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short" });
const paymentLabels: Record<string, string> = { succeeded: "Оплачен", canceled: "Отменён", pending: "Ожидает оплаты", waiting_for_capture: "Ожидает подтверждения" };
const refundLabels: Record<string, string> = { succeeded: "ЮKassa подтвердила возврат", canceled: "Возврат отменён", pending: "Возврат обрабатывается" };
const receiptLabels: Record<string, string> = { succeeded: "Чек зарегистрирован", pending: "Чек регистрируется", canceled: "Чек не зарегистрирован. Проверьте его в ЮKassa." };

function Result({ item }: { item: Refund }) {
  return <div className={s.result}>
    <strong>{refundLabels[item.status]} · {amount(item.amount)}</strong>
    <small>Номер возврата {item.id}</small>
    {item.receipt && <span>{receiptLabels[item.receipt]}</span>}
  </div>;
}

function Form({ pay, url, reload }: { pay: Payment; url: string; reload: () => void }) {
  const available = pay.total - pay.returned;
  const [value, setValue] = useState((available / 100).toFixed(2).replace(".", ","));
  const [automatic, setAutomatic] = useState(false);
  const [counts, setCounts] = useState(() => pay.lines.map(() => 0));
  const [email, setEmail] = useState("");
  const [confirm, setConfirm] = useState(false);
  const byItem = pay.fiscal && !automatic;
  const sum = automatic ? available : byItem
    ? pay.lines.reduce((total, row, i) => total + row.price * counts[i], 0)
    : /^\d{1,9}([,.]\d{1,2})?$/.test(value.trim()) ? Math.round(Number(value.replace(",", ".")) * 100) : 0;
  const send = useMutation({
    retry: false,
    mutationFn: () => apiFetch<Refund>(url, { method: "POST", timeoutMs: 65_000, json: {
      version: pay.version, amount: sum, automatic_receipt: automatic,
      ...(byItem ? { quantities: counts, email: email.trim() } : {}),
    } }),
    onSettled: () => setConfirm(false),
  });
  if (send.isSuccess || send.isError) return <div role="status" className={s.stack}>
    {send.data ? <Result item={send.data} /> : <p>{send.error instanceof Error && "status" in send.error && send.error.status ? describeApiError(send.error) : "Нет подтверждения от ЮKassa. Сначала сверьте статус платежа."}</p>}
    <p>После подтверждения обновите статус и нажмите «Обновить учёт», чтобы возврат появился в приложении.</p>
    <Button onClick={reload}>Обновить статус</Button>
  </div>;
  if (pay.blocked) return <p role="status">{pay.blocked}</p>;
  return <form className={s.stack} onSubmit={e => { e.preventDefault(); setConfirm(true); }}>
    <h3>Вернуть покупателю</h3>
    {pay.fiscal && !pay.returned && <label className={s.check}>
      <input type="checkbox" checked={automatic} onChange={e => setAutomatic(e.target.checked)} />
      <span>Вернуть всю сумму с автоматическим чеком
        <small>Выберите, только если в магазине подключены «Чеки от ЮKassa». Состав и адрес возьмутся из исходного платежа.</small>
      </span>
    </label>}
    {byItem && (pay.lines.length ? <>
      <p>Выберите количество для чека возврата</p>
      {pay.lines.map((line, i) => <label key={i} className={s.line}>
        <span>{line.name}<small>{amount(line.price)} за шт. · доступно {line.count}</small></span>
        <input type="number" min={0} max={line.count} required value={counts[i]}
          onChange={e => setCounts(counts.map((n, j) => i === j ? Number(e.target.value) : n))} />
      </label>)}
      <label>Почта покупателя для чека<input type="email" autoComplete="off" maxLength={254} required value={email} onChange={e => setEmail(e.target.value)} /></label>
    </> : <p>Не удалось сверить позиции чека. Для возврата по позициям откройте платёж в ЮKassa.</p>)}
    {!pay.fiscal && <label>Сумма возврата, ₽<input inputMode="decimal" value={value} onChange={e => setValue(e.target.value)} required />
      <small>Можно вернуть до {amount(available)}. Если нужен чек, оформите возврат в ЮKassa.</small></label>}
    {(!byItem || pay.lines.length > 0) && <>
      {(!sum || sum > available) && <small>{byItem ? "Укажите количество для возврата." : "Введите сумму в пределах остатка, до копеек."}</small>}
      <Button type="submit" disabled={!sum || sum > available || send.isPending}>Проверить возврат{sum > 0 && sum <= available ? " · " + amount(sum) : ""}</Button>
    </>}
    <Dialog open={confirm} onOpenChange={open => { if (!send.isPending) setConfirm(open); }}>
      <DialogContent className={s.confirm}>
        <DialogTitle>{pay.test ? "Тестовый возврат" : "Вернуть покупателю"} · {amount(sum)}</DialogTitle>
        <DialogDescription className="break-all">Магазин {pay.shop} · платёж {pay.number}</DialogDescription>
        <p>{pay.test ? "Тестовый платёж. Деньги не переводятся." : "Деньги уйдут на исходный способ оплаты. Отменить отправку нельзя."}</p>
        <p>{automatic ? "Автоматический чек ЮKassa" : byItem ? "Чек на " + email : "Без передачи чека"}. Заказ или запись останутся в прежнем статусе.</p>
        <Button variant="outline" disabled={send.isPending} onClick={() => setConfirm(false)}>Назад</Button>
        <Button className={s.submit} disabled={send.isPending} onClick={() => send.mutate()}>{send.isPending ? "Отправляем…" : "Подтвердить возврат · " + amount(sum)}</Button>
      </DialogContent>
    </Dialog>
  </form>;
}

function SyncReturns({ url }: { url: string }) {
  const sync = useMutation({
    retry: false,
    mutationFn: () => apiFetch<{ count: number; status: string }>(url + "/sync", { method: "POST", json: {}, timeoutMs: 65_000 }),
  });
  return <section className={s.setup}>
    <h3>Обновить статус в приложении</h3>
    <p>Перенесём подтверждённую оплату или отмену и все возвраты в опубликованное приложение. Деньги не списываются и не возвращаются.</p>
    <Button disabled={sync.isPending} onClick={() => sync.mutate()}>{sync.isPending ? "Сверяем…" : "Обновить учёт"}</Button>
    {sync.data && <p role="status">{sync.data.status === "canceled" ? "Отмена подтверждена." : "Оплата подтверждена."} Учтено возвратов · {sync.data.count}. Обновите журнал в приложении.</p>}
    {sync.error && <p role="alert">{describeApiError(sync.error)}</p>}
  </section>;
}

function Details({ url, back }: { url: string; back: () => void }) {
  const query = useQuery({ queryKey: ["owner-refund", url], gcTime: 0, retry: false, refetchOnWindowFocus: false,
    queryFn: ({ signal }) => apiFetch<Payment>(url, { signal, cache: "no-store", timeoutMs: 60_000 }) });
  const reload = () => { void query.refetch(); };
  const pay = query.data;
  return <div className={s.stack}>
    <div className={s.bar}>
      <Button variant="outline" onClick={back}><ArrowLeft size={16}/>К платежам</Button>
      <Button variant="outline" disabled={query.isFetching} onClick={reload}><RefreshCw size={16}/>Сверить с ЮKassa</Button>
    </div>
    {query.isFetching ? <p role="status">Сверяем платёж, возвраты и чеки…</p> : query.error ? <p role="alert">{describeApiError(query.error)}</p> : pay && <>
      <div><h2>{pay.test && "Тестовый платёж · "}{paymentLabels[pay.status]}</h2><small>Магазин {pay.shop} · {pay.number}</small></div>
      <dl className={s.totals}>
        <div><dt>Платёж</dt><dd>{amount(pay.total)}</dd></div>
        <div><dt>Возвращено</dt><dd>{amount(pay.returned)}</dd></div>
      </dl>
      {pay.receipt && <p>{receiptLabels[pay.receipt]}</p>}
      {pay.refunds.map(item => <Result key={item.id} item={item}/>)}
      {pay.can_sync && <SyncReturns key={pay.version} url={url} />}
      <Form key={query.dataUpdatedAt} pay={pay} url={url} reload={reload} />
    </>}
  </div>;
}

export function MaxModuleRefunds({ project }: { project: string }) {
  const [search, setSearch] = useState("");
  const [number, setNumber] = useState("");
  const [page, setPage] = useState(0);
  const [selected, setSelected] = useState("");
  const root = "/api/max/module-projects/" + encodeURIComponent(project) + "/refunds";
  const list = useQuery({ queryKey: ["owner-payments", project, number, page], enabled: !selected, gcTime: 0, retry: false,
    queryFn: ({ signal }) => apiFetch<List>(root + "?page=" + page + "&number=" + encodeURIComponent(number), { signal, cache: "no-store" }) });
  const canSearch = Boolean(list.data?.connected || list.data?.items.length || number || page > 0);
  return <section className={s.panel} aria-label="Возвраты ЮKassa">
    {selected ? <Details url={root + "/" + selected} back={() => setSelected("")}/> : <>
      <h2>Возвраты</h2>
      <p>Только владелец проекта может вернуть деньги. Если оплата зависла, найдите счёт, сверьте статус с ЮKassa и нажмите «Обновить учёт», когда платёж подтвердится или отменится.</p>
      {list.data?.connected === false && <div className={s.setup}>
        <h3>Подключите магазин ЮKassa</h3>
        <p>Откройте подключения, выберите ЮKassa и укажите магазин. Для возврата по старому платежу нужен тот же магазин, который принял оплату.</p>
        <Link href={moduleLink(project, "modules", "services")}>Перейти к подключениям <ChevronRight size={18}/></Link>
      </div>}
      {canSearch && <>
      <form className={s.search} onSubmit={e => { e.preventDefault(); setNumber(search.trim()); setPage(0); }}>
        <label className={s.searchLabel} htmlFor="refund-search">Номер платежа, заказа, записи или код операции</label>
        <input id="refund-search" name="number" aria-label="Номер платежа, заказа, записи или код операции" placeholder="Введите номер" value={search} onChange={e => setSearch(e.target.value)} maxLength={128}/>
        <Button variant="outline" type="submit"><Search size={16}/>Найти</Button>
      </form>
      {number && <Button variant="outline" onClick={() => { setSearch(""); setNumber(""); setPage(0); }}>Все платежи</Button>}
      </>}
      {list.error ? <p role="alert">{describeApiError(list.error)}</p> : !list.data ? <p role="status">Загружаем платежи…</p> :
        list.data.items.length ? <div>{list.data.items.map(item => <button key={item.id} className={s.payment} onClick={() => setSelected(item.id)}>
          <span>{item.purchase && <><strong>{item.purchase.kind === "booking" ? "Запись" : "Заказ"} · {amount(item.purchase.amount)}</strong><small>{item.purchase.subject}</small></>}
            {date.format(new Date(item.created))}<small>ЮKassa · {item.number}</small></span><ChevronRight size={18}/></button>)}</div>
        : !canSearch ? null : <p className={s.empty}>{number ? "Платёж не найден. Для старого счёта введите код операции из журнала или полный ID платежа ЮKassa. Если деньги списаны, сверьте операцию в магазине. Не просите платить повторно." : "Платежей пока нет. Здесь появятся платежи по заказам и записям этого приложения."}</p>}
      <div className={s.bar}>
        {page > 0 && <Button variant="outline" onClick={() => setPage(page - 1)}>Предыдущие</Button>}
        {list.data?.more && <Button variant="outline" onClick={() => setPage(page + 1)}>Следующие</Button>}
      </div>
    </>}
  </section>;
}
