"use client";

import { useEffect, useState } from "react";
import { Choices } from "../controls";
import ui from "./booking.module.css";

function localDate(date: Date) {
  return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"), String(date.getDate()).padStart(2, "0")].join("-");
}

export function BookingTimeInput() {
  const [now, setNow] = useState<Date>();
  const [day, setDay] = useState("");
  const [count, setCount] = useState("1");
  const [minutes, setMinutes] = useState("60");
  const [time, setTime] = useState("");
  useEffect(() => {
    const today = new Date();
    setNow(today);
    setDay(localDate(today));
  }, []);
  const next = now && new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
  const zone = now ? Intl.DateTimeFormat().resolvedOptions().timeZone : "";
  const start = new Date(day + "T" + time);
  const valid = Number.isFinite(start.getTime()) && localDate(start) === day &&
    start.getHours() === Number(time.slice(0, 2)) && start.getMinutes() === Number(time.slice(3));
  const past = valid && now && start <= now;
  const limit = Math.min(48, Math.floor(1440 / Number(minutes)));
  const total = Number(count);
  const times = valid && !past && Number.isInteger(total) && total > 0 && total <= limit
    ? Array.from({ length: total + 1 }, (_, index) => new Date(start.getTime() + index * Number(minutes) * 60000))
    : [];
  const clock = (date: Date) => date.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  return <>
    <div className={ui.shortcuts} aria-label="Быстрый выбор даты">
      {now && next && [now,next].map((date,index) => <button key={index} type="button"
        aria-pressed={day === localDate(date)} onClick={() => setDay(localDate(date))}>{index ? "Завтра" : "Сегодня"}</button>)}
    </div>
    <div className={ui.pair}>
      <label>Дата<input type="date" required min={now && localDate(now)} value={day} onChange={e => setDay(e.target.value)} /></label>
      <label>Начало<input required type="time" value={time} onChange={e => { setTime(e.target.value); setNow(new Date()); }}
        ref={node => { if (node) node.setCustomValidity(past ? "Выберите будущее время" : time && day && !valid ? "Проверьте местное время" : ""); }} /></label>
    </div>
    <small aria-live="polite">{past ? "Это время уже прошло. Выберите другое." : "Время на вашем устройстве"}</small>
    <Choices label="Длительность" name="minutes" initial={minutes} onPick={setMinutes} options={[
      ["15","15 мин"], ["30","30 мин"], ["45","45 мин"], ["60","1 час"], ["90","1 ч 30 мин"], ["120","2 часа"],
    ]} />
    <label>Сколько записей открыть подряд
      <input type="number" inputMode="numeric" name="count" min={1} max={limit} required
        value={count} onChange={event => setCount(event.target.value)} />
    </label>
    <small>Для одного визита оставьте 1. Если нужен перерыв, добавьте время до и после него отдельно.</small>
    {times.length > 1 && <output className={ui.interval} aria-live="polite">
      <strong>{start.toLocaleDateString("ru-RU", { day: "numeric", month: "long" })} · {time}–{clock(times[total])}
        {localDate(times[total]) !== day && " следующего дня"}</strong>
      {total > 1 && <span>Начало визитов · {times.slice(0, total).map(clock).join(", ")}</span>}
    </output>}
    <input type="hidden" name="start" value={valid ? start.toISOString() : ""} />
    <input type="hidden" name="timeZone" value={zone} />
  </>;
}
