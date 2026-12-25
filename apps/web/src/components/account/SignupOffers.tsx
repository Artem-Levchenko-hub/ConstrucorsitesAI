"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api/client";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

type Offer = {
  id: string; plan: "business" | "pro"; suffix: string; days: number;
  expires_at: string; uses: number; capacity: number; disabled: boolean;
};
const path = "/api/admin/signup-offers";

export function SignupOffers() {
  const [code, setCode] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const list = useQuery({ queryKey: ["signup-offers"], enabled: open, retry: false,
    queryFn: () => apiFetch<Offer[]>(path) });

  async function change(values?: FormData, id?: string) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      if (values) {
        const issued = await apiFetch<{code: string}>(path, { method: "POST",
          json: Object.fromEntries(values) });
        setCode(issued.code);
      } else {
        await apiFetch(path + "/" + id + "/disable", { method: "POST" });
        setCode("");
      }
      await list.refetch();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Обновите список перед повтором");
    } finally { setBusy(false); }
  }

  return <section className="space-y-4">
    <button className="support-ticket" type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
      <strong>Промокоды при регистрации</strong>
      <span className="support-meta">{open ? "Свернуть" : "Выдать Pro или Business без автопродления"}</span>
    </button>
    {open && <>
      <form className="grid gap-3 text-sm sm:grid-cols-2" onSubmit={event => {
        event.preventDefault();
        void change(new FormData(event.currentTarget));
      }}>
        <label>Тариф<select name="plan" className="block h-10 w-full rounded-lg border bg-surface px-3">
          <option value="business">Business</option><option value="pro">Pro</option>
        </select></label>
        <label>Срок тарифа, дней<Input type="number" required name="days" min={1} max={366} defaultValue={30} /></label>
        <label>Активаций<Input type="number" required name="capacity" min={1} max={10000} defaultValue={1} /></label>
        <label>Срок для ввода, дней<Input type="number" required name="valid_days" min={1} max={366} defaultValue={30} /></label>
        <Button type="submit" disabled={busy || Boolean(code)}>Выпустить промокод</Button>
      </form>
      {code && <div role="status" className="space-y-2 rounded-xl bg-surface p-3">
        Скопируйте код сейчас. Позже будут видны только последние 4 знака.
        <Input aria-label="Новый промокод" readOnly value={code} onFocus={event => event.target.select()} />
        <Button onClick={() => setCode("")}>Скопировал, скрыть</Button>
      </div>}
      {(list.isError || error) && <p role="alert">{error || "Не удалось загрузить список кодов"}</p>}
      {list.data?.map(row => {
        const closed = row.disabled || row.capacity <= row.uses || Date.parse(row.expires_at) <= list.dataUpdatedAt;
        return <div key={row.id} className="flex flex-wrap items-center justify-between gap-2 border-t pt-3 text-sm">
          <div><strong>•••• {row.suffix} · {row.plan === "pro" ? "Pro" : "Business"} · {row.days} дн.</strong>
            <p>Активаций {row.uses} из {row.capacity} · {closed ? "Закрыт" :
              "Ввод до " + new Date(row.expires_at).toLocaleString("ru-RU")}</p></div>
          {!closed && <Button variant="outline" type="button" disabled={busy} onClick={() => {
            if (window.confirm("Закрыть код для новых регистраций? Активированные тарифы сохранятся.")) void change(undefined, row.id);
          }}>Закрыть код</Button>}
        </div>;
      })}
    </>}
  </section>;
}
