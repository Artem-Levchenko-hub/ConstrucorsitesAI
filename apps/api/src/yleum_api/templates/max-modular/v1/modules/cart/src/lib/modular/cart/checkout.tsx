"use client";

import { useEffect, useRef, useState, useTransition, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { Choices, CountField } from "@/lib/modular/controls";
import { rubles } from "@/lib/modular/money";
import styles from "@/app/module-app.module.css";
import ui from "./queue.module.css";

type Result = { href: string } | { message: string; review?: boolean };
type Slot = { id:string; starts_at:Date; ends_at:Date; capacity:number; booked:number; closed:boolean };
type Schedule = { scheduled:boolean; lead_minutes:number; windows:Slot[] };

function useZone() {
  const [zone,setZone] = useState("UTC");
  useEffect(() => setZone(Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"),[]);
  return zone;
}
function clock(value:Date, zone:string) {
  return value.toLocaleTimeString("ru-RU",{timeZone:zone,hour:"2-digit",minute:"2-digit"});
}
function day(value:Date,zone:string) {
  return value.toLocaleDateString("ru-RU",{timeZone:zone,weekday:"short",day:"numeric",month:"short"});
}

export function Due({ start,end }: { start:Date; end:Date|null }) {
  const zone=useZone();
  return <time dateTime={start.toISOString()}>{day(start,zone)} · {clock(start,zone)}
    {end && " – " + (day(start,zone) === day(end,zone) ? "" : day(end,zone)+" ") + clock(end,zone)}</time>;
}

export function PickupSeries() {
  const [date,setDate]=useState("");
  const [time,setTime]=useState("");
  const [duration,setDuration]=useState("30");
  const [count,setCount]=useState("4");
  const start = new Date(date+"T"+time);
  const local = Number.isFinite(start.valueOf()) && start.getHours()===Number(time.slice(0,2)) && start.getMinutes()===Number(time.slice(3,5));
  const zone=useZone();
  const valid = local && Number.isInteger(+count) && +count>=1 && +count<=48;
  return <>
    <h4>Открыть время выдачи</h4>
    <div className={ui.pair}>
      <label>Дата<input type="date" required value={date} onChange={e=>setDate(e.target.value)}/></label>
      <label>Начало<input type="time" required value={time} onChange={e=>setTime(e.target.value)}/></label>
    </div>
    <small>Время на вашем устройстве · {zone}</small>
    <input type="hidden" name="start" value={local ? start.toISOString() : ""}/>
    <Choices name="duration" label="Длина одного интервала" initial={duration} onPick={setDuration}
      options={[["15","15 мин"],["30","30 мин"],["60","1 час"],["120","2 часа"]]}/>
    <label>Интервалов подряд<input type="number" min={1} max={48} required name="count" value={count} onChange={e=>setCount(e.target.value)}/></label>
    <CountField name="capacity" label="Заказов на интервал" max={500} initial={5}/>
    {valid && <p role="status">Приём заказов по времени · <Due start={start} end={new Date(+start + +count * +duration * 60000)}/></p>}
    <small>После открытия покупатели смогут оформить заказ только на свободное время. Ранее принятые заказы сохранятся.</small>
    <button type="submit" name="intent" value="open" disabled={!valid}>Открыть интервалы</button>
  </>;
}

function PickupChoice({ windows,selected,onPick }:{ windows:Slot[]; selected:string; onPick:(id:string)=>void }) {
  const zone=useZone();
  const days=Array.from(new Set(windows.map(w=>day(w.starts_at,zone))));
  const chosen=windows.find(w=>w.id===selected);
  const [browsing,browse]=useState("");
  const current=days.includes(browsing) ? browsing : chosen ? day(chosen.starts_at,zone) : days[0];
  if (!days.length) return <p role="status">Свободного времени выдачи пока нет. Корзина сохранена. Загляните позже.</p>;
  return <fieldset className={ui.slots}>
    <legend>Когда заберёте заказ?</legend>
    {days.length>1 ? <div className={ui.days}>{days.map(name=><button type="button" className={styles.secondaryAction} key={name}
      aria-pressed={name===current} onClick={()=>{ if(name!==current){browse(name);onPick("");} }}>{name}</button>)}</div> : <strong>{current}</strong>}
    <div className={ui.times}>{windows.filter(w=>day(w.starts_at,zone)===current).map(w=><label key={w.id}>
      <input type="radio" name="window" value={w.id} required checked={w.id===selected} onChange={()=>onPick(w.id)}/>
      <span>{clock(w.starts_at,zone)} – {clock(w.ends_at,zone)}</span>
    </label>)}</div>
    <small>Ваше местное время · {zone}. Место закрепится после оформления.</small>
    {selected && !chosen && <p role="status">Выбранное время уже недоступно. Выберите другое.</p>}
  </fieldset>;
}

type Draft = { note:string; time:string; selected:string; prices:Record<string,number>; review:boolean };
function readDraft(storage:string):Draft|null {
  try {
    const data=JSON.parse(sessionStorage.getItem(storage) ?? "null");
    return data && typeof data.note==="string" && typeof data.time==="string" && typeof data.selected==="string" && data.prices ? data : null;
  } catch { return null; }
}

export function Checkout({ request, quote, amount, available, cafe, hasPayments, fallbackAction, submitAction, owner, prices, names, schedule }: {
  request: string; quote: string; amount: number; available: boolean; cafe: boolean; hasPayments: boolean;
  fallbackAction: (form: FormData) => Promise<void>;
  submitAction: (form: FormData) => Promise<Result>;
  owner:string; names:Record<string,string>; prices:Record<string,number>; schedule:Schedule;
}) {
  const router = useRouter();
  const storage="pickup-draft:"+owner;
  const [draft,setDraft]=useState<Draft|null>(null);
  const [accepted,setAccepted]=useState("");
  const [message,setMessage]=useState("");
  const [sending,setSending]=useState(false);
  const [refreshing,transition]=useTransition();
  const lock=useRef(false);
  const completed=useRef(false);
  const latest=useRef<Draft|null>(null);
  // A lost response must retry the same checkout, even after a parent refresh.
  const [key]=useState(request);
  const busy=sending||refreshing;

  function save(next:Draft) {
    latest.current=next;
    setDraft(next);
    if (!completed.current) {
      try { sessionStorage.setItem(storage,JSON.stringify(next)); } catch { /* private webview */ }
    }
  }
  useEffect(()=>{
    // Keep a first-seen price for every newly added item. Preserve typed notes
    // across server refreshes even in webviews with session storage disabled.
    const saved=latest.current ?? readDraft(storage);
    const baseline=Object.fromEntries(Object.keys(prices).map(id=>[id,saved?.prices[id] ?? prices[id]]));
    save({...saved, time:saved?.time ?? "", note:saved?.note ?? "", selected:saved?.selected ?? "",
      prices:baseline, review:Boolean(saved?.review)});
  },[storage,prices]);
  const data=draft ?? {time:"",note:"",selected:"",prices,review:false};
  const review=data.review || Object.entries(prices).some(([id,price])=>id in data.prices && price!==data.prices[id]);
  const choiceReady=!schedule.scheduled || schedule.windows.some(w=>w.id===data.selected);
  const allowed=draft!==null && available && choiceReady && (!review || accepted===quote);
  async function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || lock.current || !allowed) return;
    const form=new FormData(event.currentTarget);
    lock.current=true;
    setSending(true);
    setMessage("");
    try {
      const result=await submitAction(form);
      if ("href" in result) {
        completed.current=true;
        try { sessionStorage.removeItem(storage); } catch { /* private webview */ }
        transition(()=>router.push(result.href));
      } else {
        if(result.review) { save({...data,review:true}); setAccepted(""); }
        setMessage(result.message);
        transition(()=>router.refresh());
      }
    } catch {
      setMessage("Не получили подтверждение. Проверьте свои заказы. Если заказа нет, повторите отправку здесь.");
    } finally { lock.current=false; setSending(false); }
  }
  return <form className={`${styles.form} ${styles.checkout}`} data-visual-form="" action={fallbackAction} onSubmit={submit} aria-busy={busy}>
    <input type="hidden" name="request" value={key}/>
    <input type="hidden" name="quote" value={quote}/>
    {schedule.scheduled ? <PickupChoice windows={schedule.windows} selected={data.selected} onPick={selected=>save({...data,selected})}/> : <>
      {schedule.lead_minutes>0 && <p>Обычно готовим за {schedule.lead_minutes} мин. Дождитесь отметки «Готов к выдаче».</p>}
      <label>Когда удобно забрать?
        <input name="time" value={data.time} onChange={e=>save({...data,time:e.target.value})} maxLength={64} placeholder="Например, сегодня к 14:30"/>
        <small>Это пожелание, точное время не бронируется.</small>
      </label>
    </>}
    <label>{cafe ? "Комментарий для кафе" : "Комментарий к заказу"}
      <textarea name="note" value={data.note} onChange={e=>save({...data,note:e.target.value})} maxLength={300} rows={2} placeholder="Необязательно"/>
    </label>
    <p className={styles.summaryLine}><span>Итого</span><strong data-visual-price="">{rubles.format(amount/100)}</strong></p>
    <p>Самовывоз{hasPayments && amount>0 ? " · Оплата после оформления" : ""}</p>
    {!available && <p>Проверьте количество и уберите недоступные позиции выше.</p>}
    {message && <p role="status" className={styles.lineWarning}>{message}</p>}
    {review && available && <ul className={styles.lines}>
      {Object.entries(prices).map(([id,price])=>id in data.prices && price!==data.prices[id]
        ? <li key={id}>{names[id]} · было {rubles.format(data.prices[id]/100)}, теперь {rubles.format(price/100)} за шт.</li> : null)}
    </ul>}
    {review && available && <label className={ui.agree}><input type="checkbox" required checked={accepted===quote} onChange={e=>setAccepted(e.target.checked ? quote : "")}/>
      Подтверждаю обновлённый состав и сумму {rubles.format(amount/100)}</label>}
    <button data-visual-primary="" data-visual-form-action="" type="submit" disabled={busy || !allowed}>{busy ? "Проверяем заказ…" : `Заказать за ${rubles.format(amount/100)}`}</button>
  </form>;
}
