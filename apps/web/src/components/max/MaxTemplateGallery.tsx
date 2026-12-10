"use client";

import { ProductMetricsScreen } from "@/components/marketing/ProductMetrics";
import { useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { ArrowUpRight, CalendarDays, Check, Clock3, UsersRound } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { installBooking } from "@/lib/api/max-booking";
import { describeApiError } from "@/lib/api/errors";
import { MaxStudioHeader } from "./MaxStudioHeader";
import { MaxStudioTabs } from "./MaxStudioTabs";
import styles from "./max-templates.module.css";

const times = ["10:30", "12:30", "14:30"];
const zones = [
  ["Europe/Kaliningrad", "Калининград · UTC+2"], ["Europe/Moscow", "Москва · UTC+3"],
  ["Europe/Samara", "Самара · UTC+4"], ["Asia/Yekaterinburg", "Екатеринбург · UTC+5"],
  ["Asia/Omsk", "Омск · UTC+6"], ["Asia/Tomsk", "Томск · UTC+7"],
  ["Asia/Irkutsk", "Иркутск · UTC+8"], ["Asia/Yakutsk", "Якутск · UTC+9"],
  ["Asia/Vladivostok", "Владивосток · UTC+10"], ["Asia/Magadan", "Магадан · UTC+11"],
  ["Asia/Kamchatka", "Петропавловск-Камчатский · UTC+12"],
];

export function MaxTemplateGallery({ email, ownerKey }: { email: string; ownerKey: string }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const liveRequest = useRef<{ input: string; id: string } | null>(null);
  const [selected, select] = useState("12:30");
  const [open, setOpen] = useState(false);
  const storageKey = `yleum:booking-install:${ownerKey}`;
  const [name, setName] = useState("");
  const [zone, setZone] = useState("Europe/Moscow");
  const install = useMutation({
    retry: false,
    mutationFn: async () => {
      const input = { name: name.trim(), time_zone: zone };
      const fingerprint = JSON.stringify(input);
      let previous = liveRequest.current;
      if (!previous) {
        try { previous = JSON.parse(sessionStorage.getItem(storageKey) || "null"); } catch { /* storage is optional */ }
      }
      const id = previous?.input === fingerprint && typeof previous.id === "string" ? previous.id : crypto.randomUUID();
      liveRequest.current = { input: fingerprint, id };
      try { sessionStorage.setItem(storageKey, JSON.stringify(liveRequest.current)); } catch { /* in-memory retry */ }
      return installBooking({ ...input, request_id: id });
    },
    onSuccess: (project) => {
      try { sessionStorage.removeItem(storageKey); } catch { /* storage is optional */ }
      router.push(`/max/${project.id}/manage`);
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
  });

  return <div data-max-studio className="max-studio-workspace">
    <ProductMetricsScreen route="builder" />
    <MaxStudioHeader email={email} showLearning={false} />
    <main className="max-projects-main">
      <div className="max-projects-content">
        <MaxStudioTabs active="templates" />
        <header className={styles.heading}>
          <h1>Шаблонные генерации</h1>
          <p>Готовые мини-приложения для MAX. Установите шаблон и добавьте свои данные.</p>
        </header>
        <article className={styles.card} aria-labelledby="booking-template-title">
          <div className={styles.info}>
            <div className={styles.icon}><CalendarDays aria-hidden="true" /></div>
            <h2 id="booking-template-title">Онлайн-запись</h2>
            <p>Для салонов, студий и частных специалистов. Клиент выбирает услугу и время прямо в MAX.</p>
            <ul>
              <li><CalendarDays aria-hidden="true" /> Расписание, перенос и отмена визитов</li>
              <li><UsersRound aria-hidden="true" /> Кабинет владельца и доступ для специалистов</li>
            </ul>
            <Button size="lg" type="button" data-product-action="select_preset" onClick={() => { install.reset(); setOpen(true); }}>
              Установить шаблон <ArrowUpRight aria-hidden="true" />
            </Button>
            <span className={styles.meta}>Создаётся без запроса к ИИ.</span>
          </div>
          <div className={styles.showcase}>
            <div className={styles.demo}>
              <div className={styles.demoHeader}><strong>Студия «Линия»</strong><span>Демо</span></div>
              <div className={styles.demoBody}>
                <h3>Выберите время</h3>
                <div className={styles.demoService}><strong>Стрижка</strong><span><Clock3 aria-hidden="true" /> 45 минут</span></div>
                <div className={styles.demoSlots} aria-label="Время в демо">
                  {times.map(time => <button type="button" key={time} aria-pressed={selected === time} onClick={() => select(time)}>{time}</button>)}
                </div>
                <p className={styles.demoReceipt}><Check aria-hidden="true" /> Выбрано {selected}</p>
              </div>
            </div>
          </div>
        </article>
      </div>
    </main>
    <Dialog open={open} onOpenChange={value => { if (!install.isPending) setOpen(value); }}>
      <DialogContent>
        <DialogHeader><DialogTitle>Установить онлайн-запись</DialogTitle><DialogDescription>В кабинете вы сможете добавить услуги, время приёма и сотрудников.</DialogDescription></DialogHeader>
        <form data-product-action="create_project" className={styles.form} onSubmit={event => { event.preventDefault(); if (name.trim().length >= 2 && !install.isPending) install.mutate(); }}>
          <label>Название приложения<Input required minLength={2} maxLength={100} value={name} placeholder="Например, Студия «Линия»" onChange={event => setName(event.target.value)} disabled={install.isPending} /></label>
          <label>Часовой пояс расписания<select value={zone} onChange={event => setZone(event.target.value)} disabled={install.isPending}>
            {zones.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select></label>
          {install.isError && <p role="alert">{describeApiError(install.error, "Не удалось установить шаблон. Попробуйте ещё раз.")}</p>}
          <Button type="submit" disabled={name.trim().length < 2 || install.isPending}>{install.isPending ? "Устанавливаем…" : "Создать приложение"}</Button>
        </form>
      </DialogContent>
    </Dialog>
  </div>;
}
