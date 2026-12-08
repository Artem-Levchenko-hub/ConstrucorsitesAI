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
  const [repeat, setRepeat] = useState(false);
  const [weeks, setWeeks] = useState("1");
  const [weekdays, setWeekdays] = useState<number[]>([]);
  const [pause, setPause] = useState(false);
  const [after, setAfter] = useState("1");
  const [length, setLength] = useState("60");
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
  const withBreak = pause && total > 1;
  const span = total * Number(minutes) + (withBreak ? Number(length) : 0);
  const weekday = (start.getDay() + 6) % 7;
  const days = valid ? [start] : [];
  if (repeat && valid && Number.isInteger(Number(weeks)) && Number(weeks) <= 25) {
    for (let offset = 1; offset < Number(weeks) * 7; offset++) {
      if ((weekday + offset) % 7 !== weekday && !weekdays.includes((weekday + offset) % 7)) continue;
      const date = new Date(start);
      date.setDate(start.getDate() + offset);
      days.push(date);
    }
  }
  const clockShift = days.some(date => date.getHours() !== start.getHours() || date.getMinutes() !== start.getMinutes() ||
    date.getTimezoneOffset() !== new Date(date.getTime() + span * 60000).getTimezoneOffset());
  const times = valid && !past && Number.isInteger(total) && total > 0 && total <= limit
    ? Array.from({ length: total + 1 }, (_, index) => new Date(start.getTime() + (index * Number(minutes) + (withBreak && index >= Number(after) ? Number(length) : 0)) * 60000))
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
        ref={node => { if (node) node.setCustomValidity(clockShift ? "Разделите даты перехода на другое время" : past ? "Выберите будущее время" : time && day && !valid ? "Проверьте местное время" : ""); }} /></label>
    </div>
    <small aria-live="polite">{past ? "Это время уже прошло. Выберите другое." : "Время на вашем устройстве"}</small>
    <Choices label="Длительность" name="minutes" initial={minutes} onPick={setMinutes} options={[
      ["15","15 мин"], ["30","30 мин"], ["45","45 мин"], ["60","1 час"], ["90","1 ч 30 мин"], ["120","2 часа"],
    ]} />
    <label>Сколько записей открыть подряд
      <input type="number" inputMode="numeric" name="count" min={1} max={limit} required
        value={count} onChange={event => setCount(event.target.value)} />
    </label>
    <small>Количество на один рабочий день.</small>
    {total > 1 && <button className={ui.toggle} type="button" aria-expanded={withBreak}
      onClick={() => setPause(!pause)}>{withBreak ? "Убрать перерыв" : "+ Добавить перерыв"}</button>}
    {withBreak && <div className={ui.pair}>
      <label>После какой записи<input name="pauseAfter" type="number" min={1} max={total - 1} required
        value={after} onChange={event => setAfter(event.target.value)} /></label>
      <label>Перерыв, мин<input name="pauseMinutes" type="number" min={1} max={1440 - total * Number(minutes)} required
        value={length} onChange={event => setLength(event.target.value)} /></label>
    </div>}
    <button className={ui.toggle} type="button" aria-expanded={repeat}
      onClick={() => setRepeat(!repeat)}>{repeat ? "Оставить только первую дату" : "+ Повторять по дням недели"}</button>
    {repeat && <fieldset className={ui.week}>
      <legend>В какие дни открывать запись</legend>
      <small>Начинаем с выбранной даты. Её день недели уже включён.</small>
      <div>{["Пн","Вт","Ср","Чт","Пт","Сб","Вс"].map((label, index) =>
        <button key={label} type="button" disabled={index === weekday}
          aria-pressed={index === weekday || weekdays.includes(index)}
          onClick={() => setWeekdays(current => current.includes(index)
            ? current.filter(day => day !== index) : [...current, index])}>{label}</button>)}</div>
      <label>Сколько недель<input type="number" min={1} max={25} required value={weeks}
        onChange={event => setWeeks(event.target.value)} /></label>
      {days.slice(1).map(date => <input key={date.toISOString()} type="hidden" name="repeatStart" value={date.toISOString()} />)}
    </fieldset>}
    {clockShift && <p role="alert">В эти дни переводят часы. Разделите расписание на периоды до и после перевода.</p>}
    {times.length > 1 && <output className={ui.interval} aria-live="polite">
      {repeat && <strong>Дней · {days.length}　Всего записей · {days.length * total}</strong>}
      {repeat && <span>Последний день · {days[days.length - 1].toLocaleDateString("ru-RU")}</span>}
      <strong>{start.toLocaleDateString("ru-RU", { day: "numeric", month: "long" })} · {time}–{clock(times[total])}
        {localDate(times[total]) !== day && " следующего дня"}</strong>
      {total > 1 && <span>Начало визитов · {times.slice(0, total).map(clock).join(", ")}</span>}
    </output>}
    <input type="hidden" name="start" value={valid ? start.toISOString() : ""} />
    <input type="hidden" name="timeZone" value={zone} />
  </>;
}
