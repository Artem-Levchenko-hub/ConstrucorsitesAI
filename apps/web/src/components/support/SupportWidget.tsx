"use client";
import { useEffect, useRef, useState, useSyncExternalStore, type CSSProperties } from "react";
import { Headphones, MessageCircleQuestion, MessagesSquare, Sparkles } from "lucide-react";
import { usePathname } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Dialog, DialogContent, DialogDescription, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { useSupportEvents } from "@/hooks/useSupportEvents";
import { clearGuestSupportDrafts, clearSupportReply, clearSupportDraft, readSupportDraft, saveSupportDraft, clearGuestTickets, createSupport, guestCapability, listSupport, readGuestTickets, saveGuestTickets, supportContextOptions, type GuestTicket, type SupportContext, type SupportCreate } from "@/lib/api/support";
import { SupportThread } from "./SupportThread";
import { SupportAssistant } from "./SupportAssistant";
import { useSupportAssistant } from "@/hooks/useSupportAssistant";
import { YleumMark } from "@/components/brand/YleumMark";
import { RequiredCheckboxMessage, useRequiredCheckboxValidation } from "@/components/forms/required-checkbox-validation";
import { supportHours, supportPromise, takeSupportRecovery } from "@/lib/api/support";
import "@/components/max/max-studio.css";
import "./support.css";

// Support positions its own panel against the viewport on both mobile and desktop.
const supportDialogClass = "support-dialog translate-x-0 translate-y-0";

function SupportHeader() {
  return <header className="support-header"><span className="support-brand"><YleumMark tone="mono" /></span><div><DialogTitle>Поддержка Yleum</DialogTitle><DialogDescription>Помощник и команда поддержки</DialogDescription></div></header>;
}

function preserveSuggestionEscape(event: KeyboardEvent) {
  // Radix handles Escape on document capture, before the assistant returns focus.
  if (event.target instanceof Element && event.target.closest(".support-suggestions")) event.preventDefault();
}

function subscribeViewport(changed: () => void) {
  const viewport = window.visualViewport;
  viewport?.addEventListener("resize", changed); viewport?.addEventListener("scroll", changed);
  return () => { viewport?.removeEventListener("resize", changed); viewport?.removeEventListener("scroll", changed); };
}
function viewportSnapshot() {
  const viewport = typeof window === "undefined" ? null : window.visualViewport;
  return viewport ? viewport.height + ":" + viewport.offsetTop + ":" + window.innerHeight : "";
}
function useSupportViewport() {
  const value = useSyncExternalStore(subscribeViewport, viewportSnapshot, () => "");
  if (!value) return { style: undefined, compact: false };
  const [height, top, layoutHeight] = value.split(":");
  const keyboard = Number(height) < Number(layoutHeight) - 100;
  const compact = Number(height) < 520;
  return { style: { "--support-vh": height + "px", "--support-top": top + "px", "--support-bottom": keyboard || compact ? "16px" : "84px", "--support-gap": keyboard || compact ? "32px" : "112px" } as CSSProperties, compact };
}

export function SupportWidget() {
  const pathname = usePathname();
  // The aggregate dashboard has its own identity and never opens account support.
  return pathname === "/admin/product-metrics" ? null : <AccountSupportWidget pathname={pathname}/>;
}

/** Global owner of identity checks, the support socket, and private cache cleanup. */
function AccountSupportWidget({ pathname }: { pathname: ReturnType<typeof usePathname> }) {
  const client = useQueryClient();
  const context = useQuery(supportContextOptions);
  const adminCount = useQuery({ queryKey: ["support", context.data?.user_id, "new-count"], queryFn: ({ signal }) => listSupport("status=new&archived=false&limit=1", true, signal), enabled: !!context.data?.is_admin && !context.isError, retry: false, refetchInterval: 30_000 });
  const [open, setOpen] = useState(false);
  const [checking, setChecking] = useState(false);
  const identity = context.data ? `${context.data.user_id ?? "guest"}:${context.data.is_admin}` : undefined;
  const [entry, setEntry] = useState<{ principal: string; recovery: GuestTicket | null; requested: string | null } | null>(null);
  const pendingNavigation = useRef<{ principal: string | null; recovery: GuestTicket | null; requested: string | null } | null>(null);
  // A previous principal's explicit capability must never reach a newly mounted thread.
  const recovery = entry && entry.principal === identity ? entry.recovery : null;
  const requested = entry && entry.principal === identity ? entry.requested : null;
  useEffect(() => client.getQueryCache().subscribe(event => {
    if (event.query.queryKey[0] !== "support-context" || event.type !== "updated" || event.action.type !== "success") return;
    const current = event.query.state.data as SupportContext | undefined;
    if (!current) return;
    const principal = `${current.user_id ?? "guest"}:${current.is_admin}`;
    setEntry(value => value && value.principal !== principal ? null : value);
    const navigation = pendingNavigation.current;
    if (!navigation) return;
    pendingNavigation.current = null;
    if (navigation.principal && navigation.principal !== principal) return;
    if (navigation.recovery && !current.user_id) saveGuestTickets([...readGuestTickets().filter(item => item.id !== navigation.recovery!.id), navigation.recovery]);
    setEntry({ principal, recovery: navigation.recovery, requested: navigation.requested }); setOpen(true);
  }), [client]);
  useEffect(() => {
    let active = true;
    const readNavigation = async () => {
      if (!active) return;
      const recovered = takeSupportRecovery();
      const url = new URL(window.location.href), candidate = url.searchParams.get("support_ticket");
      const requested = candidate && /^[0-9a-f-]{36}$/.test(candidate) ? candidate : null;
      if (requested) {
        url.searchParams.delete("support_ticket");
        window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
      }
      if (!recovered && !requested) return;
      const known = client.getQueryData<SupportContext>(supportContextOptions.queryKey);
      pendingNavigation.current = { principal: known ? `${known.user_id ?? "guest"}:${known.is_admin}` : null, recovery: recovered, requested };
      // Keep the unbound link for Retry; only a successful context event may activate it.
      await client.fetchQuery({ ...supportContextOptions, staleTime: 0 });
    };
    const restoreNavigation = () => { void readNavigation().catch(() => { if (active) setOpen(true); }); };
    queueMicrotask(restoreNavigation);
    window.addEventListener("hashchange", restoreNavigation);
    return () => { active = false; window.removeEventListener("hashchange", restoreNavigation); };
  }, [client]);
  const previous = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (identity === undefined) return;
    if (previous.current !== undefined && previous.current !== identity) {
      void client.cancelQueries({ queryKey: ["support"] }); client.removeQueries({ queryKey: ["support"] }); clearGuestTickets(); clearSupportDraft(); clearSupportReply();
    }
    if (context.data?.user_id) { clearGuestTickets(); clearGuestSupportDrafts(); }
    previous.current = identity;
  }, [identity, client, context.data?.user_id]);
  useEffect(() => {
    let mounted = true;
    const verify = () => {
      setChecking(true);
      void client.fetchQuery({ ...supportContextOptions, staleTime: 0 }).finally(() => { if (mounted) setChecking(false); }).catch(() => {});
    };
    verify(); window.addEventListener("focus", verify);
    return () => { mounted = false; window.removeEventListener("focus", verify); };
  }, [pathname, client]);
  return <Dialog open={open} onOpenChange={setOpen}>
    <DialogTrigger asChild><button type="button" className="support-launcher" data-metrics-ignore data-max-studio aria-label="Открыть поддержку" title="Поддержка Yleum"><MessageCircleQuestion size={24} aria-hidden="true" />{context.data?.is_admin && !context.isError && !context.isFetching && !!adminCount.data?.new_count && <span className="support-badge" aria-label={`${adminCount.data.new_count} новых обращений`}>{adminCount.data.new_count}</span>}</button></DialogTrigger>
    {context.data && <SupportSession key={`${identity}:${recovery?.id ?? requested ?? ""}`} context={context.data} recovery={recovery} requested={requested} available={!context.isError} open={open} checking={checking} newCount={adminCount.data?.new_count ?? 0} />}
    {open && (context.isError || !context.data) && <DialogContent data-metrics-ignore data-max-studio className={supportDialogClass} overlayClassName="support-overlay"><SupportHeader />{context.isError ? <p role="alert">Не удалось подключиться. <button onClick={() => void context.refetch()}>Повторить</button></p> : <p role="status">Подключаем поддержку…</p>}</DialogContent>}
  </Dialog>;
}

function SupportSession({ context, available, open, checking, newCount, recovery, requested }: { context: SupportContext; available: boolean; open: boolean; checking: boolean; newCount: number; recovery: GuestTicket | null; requested: string | null }) {
  const client = useQueryClient();
  const scope = context.user_id ?? "guest";
  const [draft] = useState(() => readSupportDraft(scope));
  const [view, setView] = useState<"help" | "contact" | "history">(() => recovery || requested ? "history" : draft ? "contact" : "help");
  const assistant = useSupportAssistant();
  const viewport = useSupportViewport();
  const [guests, setGuests] = useState<GuestTicket[]>(() => context.user_id ? [] : readGuestTickets());
  const [selected, setSelected] = useState<string | null>(recovery?.id ?? requested);
  const [subject, setSubject] = useState(draft?.subject ?? "");
  const [message, setMessage] = useState(draft?.message ?? "");
  const [email, setEmail] = useState(draft?.email ?? "");
  const [consent, setConsent] = useState(draft?.privacy_accepted ?? false);
  const validation = useRequiredCheckboxValidation();
  const [website, setWebsite] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const [receipt, setReceipt] = useState("");
  const [offset, setOffset] = useState(0);
  const attempt = useRef<SupportCreate | null>(draft);
  const busy = useRef(false);
  const active = useRef(true);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
  const selectedGuest = recovery?.id === selected ? recovery : guests.find(item => item.id === selected);
  // Keep unsent form state through transient context failures, but grant no UI or live access.
  useSupportEvents(available ? context.user_id : null, available && context.is_admin, available ? selectedGuest : undefined);
  const history = useQuery({ queryKey: ["support", scope, "history", offset], queryFn: ({ signal }) => listSupport(`limit=50&offset=${offset}`, false, signal), enabled: available && open && !!context.user_id && !checking, retry: false });
  function contactOperator(question = "") {
    // A handoff may prefill a fresh form, never overwrite an existing draft or send it.
    if (question && !subject.trim() && !message.trim()) {
      setSubject("Вопрос к поддержке"); setMessage(question);
    }
    setSelected(null); setView("contact");
  }
  async function submit() {
    if (!available || busy.current || !subject.trim() || !message.trim() || (!context.user_id && (!email.trim() || !consent))) return;
    busy.current = true; setPending(true); setError("");
    const content = { subject: subject.trim(), message: message.trim(), source_path: window.location.pathname.slice(0, 512), website, ...(!context.user_id ? { email: email.trim(), privacy_accepted: consent } : {}) };
    // Retain an identical retry's key and guest capability even when delivery is ambiguous.
    const prior = attempt.current;
    if (!prior || prior.subject !== content.subject || prior.message !== content.message || prior.email !== content.email || prior.website !== website) attempt.current = { ...content, request_id: crypto.randomUUID(), ...(!context.user_id ? { guest_token: prior?.guest_token ?? guestCapability() } : {}) };
    const payload = attempt.current!;
    saveSupportDraft(scope, payload);
    try {
      const ticket = await createSupport(payload);
      if (!active.current) return;
      if (payload.guest_token) {
        const items = [...guests.filter(item => item.id !== ticket.id), { id: ticket.id, reference: ticket.reference, token: payload.guest_token }];
        setGuests(items); saveGuestTickets(items);
      }
      client.setQueryData(["support", scope, "detail", ticket.id], ticket);
      setSelected(ticket.id); setView("history"); setReceipt(ticket.reference); setSubject(""); setMessage(""); attempt.current = null; clearSupportDraft();
      void client.invalidateQueries({ queryKey: ["support"] });
    } catch { setError("Не удалось отправить. Черновик сохранён — попробуйте ещё раз."); }
    finally { busy.current = false; setPending(false); }
  }
  if (!open || !available) return null;
  return <DialogContent data-metrics-ignore data-max-studio className={supportDialogClass} overlayClassName="support-overlay" style={viewport.style} data-compact={viewport.compact || undefined} onEscapeKeyDown={preserveSuggestionEscape}>
    <SupportHeader />
    {context.is_admin && <a className="support-admin-link" href="/admin/max?tab=support">Обращения пользователей{newCount ? " · " + newCount + " новых" : ""}</a>}
    {checking && <p className="support-checking" role="status">Проверяем доступ…</p>}
    <div className="support-session-frame" hidden={checking} inert={checking}>
      <nav className="support-navigation" aria-label="Раздел поддержки">
        <button type="button" aria-label="Автопомощник" aria-pressed={view === "help"} onClick={() => { setSelected(null); setView("help"); }}><Sparkles size={16} aria-hidden="true" />Помощник</button>
        <button type="button" aria-label="Написать оператору" aria-pressed={view === "contact"} onClick={() => contactOperator(assistant.question.trim())}><Headphones size={16} aria-hidden="true" />Оператор</button>
        <button type="button" aria-label="Мои обращения" aria-pressed={view === "history"} onClick={() => { setSelected(null); setView("history"); }}><MessagesSquare size={16} aria-hidden="true" />Обращения{(context.user_id ? history.data?.total : guests.length) ? <span className="support-nav-count">{context.user_id ? history.data?.total : guests.length}</span> : null}</button>
      </nav>
      <div className="support-view">
        {selected ? <div className="support-thread-view"><button className="support-back" type="button" onClick={() => { setSelected(null); setReceipt(""); setView("history"); }}>← Все обращения</button>{receipt && <p role="status" className="support-receipt">Обращение {receipt} принято. Переписка сохранена.</p>}<SupportThread key={selected} id={selected} scope={scope} token={selectedGuest?.token} /></div> : <>
          <div hidden={view !== "help"} className="support-help-panel"><SupportAssistant session={assistant} onContact={contactOperator} /></div>
          <div hidden={view !== "contact"} className="support-contact-panel support-scroll">
            <div className="support-panel-heading"><span className="support-panel-icon"><Headphones size={22} aria-hidden="true" /></span><h3>Давайте поможем лично</h3><p>Опишите вопрос. Ответим здесь и уведомим по email.</p><p>{supportHours}. {supportPromise}. Это срок первого ответа, а не решения вопроса.</p></div>
            <form hidden={view !== "contact"} className="support-form" onSubmit={event => { event.preventDefault(); void submit(); }}>
              <label>Тема<input aria-label="Тема обращения" maxLength={160} required value={subject} disabled={pending} onChange={event => setSubject(event.target.value)} placeholder="Коротко о вашем вопросе" /></label>
              <label>Сообщение<textarea aria-label="Сообщение" maxLength={8000} required rows={4} value={message} disabled={pending} onChange={event => setMessage(event.target.value)} placeholder="Что вы делали и какая помощь нужна?" /></label>
              {!context.user_id && <><label>Email для ответа<input aria-label="Ваш email" type="email" autoComplete="email" maxLength={254} required value={email} disabled={pending} onChange={event => setEmail(event.target.value)} placeholder="you@example.com" /></label><label className="support-consent"><input type="checkbox" required checked={consent} disabled={pending} {...validation.propsFor("privacy_accepted", event => setConsent(event.target.checked))} /><span>Согласен на обработку данных обращения для ответа службы поддержки. <a href="/legal/privacy" target="_blank" rel="noreferrer">Политика конфиденциальности</a></span></label><RequiredCheckboxMessage error={validation.errorFor("privacy_accepted")} /><p className="support-meta">История доступна в этом браузере и по личной ссылке из письма с подтверждением. Сохраните письмо и не передавайте ссылку другим людям.</p></>}
              <label className="support-trap" aria-hidden="true">Сайт<input name="website" tabIndex={-1} autoComplete="off" value={website} onChange={event => setWebsite(event.target.value)} /></label>
              {error && <p role="alert" className="support-error">{error}</p>}
              <button className="support-primary" type="submit" disabled={pending}>{pending ? "Отправляем…" : "Отправить обращение"}</button>
              <p className="support-meta">Не отправляйте пароли, коды подтверждения и данные карты.</p>
            </form>
          </div>
          <section hidden={view !== "history"} className="support-history support-scroll">
            <div className="support-panel-heading"><span className="support-panel-icon"><MessagesSquare size={22} aria-hidden="true" /></span><h3>Ваши обращения</h3><p>Вопросы, ответы команды и история переписки.</p></div>
            {history.isError && <p role="alert">Не удалось загрузить историю. <button onClick={() => void history.refetch()}>Повторить</button></p>}
            {context.user_id && history.isPending && <p role="status">Загружаем историю…</p>}
            {(context.user_id ? history.data?.items ?? [] : guests).map(item => <button className="support-history-ticket" type="button" key={item.id} aria-label={item.reference + ("subject" in item ? " · " + item.subject : "")} onClick={() => setSelected(item.id)}><span>{item.reference}</span>{"subject" in item && <strong>{item.subject}</strong>}<span className="support-meta">Открыть переписку →</span></button>)}
            {!(context.user_id ? history.data?.total : guests.length) && !history.isLoading && <div className="support-empty"><p>Пока всё спокойно</p><span>Здесь появятся ваши обращения. Если нужна помощь — мы рядом.</span><button className="support-primary" type="button" onClick={() => contactOperator()}>Написать оператору</button></div>}
            {context.user_id && (history.data?.total ?? 0) > 50 && <div className="support-actions"><button disabled={offset === 0} onClick={() => setOffset(value => Math.max(0, value - 50))}>Назад</button><button disabled={offset + 50 >= (history.data?.total ?? 0)} onClick={() => setOffset(value => value + 50)}>Далее</button></div>}
          </section>
        </>}
      </div>
    </div>
  </DialogContent>;
}
