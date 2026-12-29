"use client";

import { useId, useMemo, useRef, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BadgeCheck, Ban, ChevronDown, Loader2, RotateCcw, ShieldCheck, ShieldOff } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Textarea } from "@/components/ui/textarea";
import { listAdminUsers, updateAdminRegistrationVerification, updateAdminUser, type AdminRegistrationVerification, type AdminUser, type AdminUserUpdate } from "@/lib/api/admin";
import { AdminCellLabel, AdminSearch, AdminState, AdminStatus, adminDate } from "./AdminPresentation";

const adminUsersKey = ["admin-users"] as const;
const registrationLabels = {
  approve: "Подтвердить регистрацию вручную",
  revoke: "Отозвать ручное подтверждение",
};
type RegistrationAction = keyof typeof registrationLabels;

function hasRegistrationDetails(user: AdminUser) {
  return typeof user.phone_verified === "boolean" &&
    (user.manual_verified_at === null || typeof user.manual_verified_at === "string");
}

function registrationAction(user: AdminUser, currentUserId: string, currentPhoneVerified: boolean): RegistrationAction | null {
  if (!currentPhoneVerified || user.id === currentUserId || !hasRegistrationDetails(user)) return null;
  if (user.manual_verified_at) return "revoke";
  if (user.status !== "active" || !user.email_verified_at || user.phone_verified) return null;
  return user.manual_review_eligible === true ? "approve" : null;
}

function RegistrationStatus({ user }: { user: AdminUser }) {
  if (!hasRegistrationDetails(user)) return null;
  return <>
    <small>{user.phone_verified ? "Телефон подтверждён" : "Телефон не подтверждён"}</small>
    {user.manual_verified_at && <small>
      Регистрация подтверждена вручную · <time dateTime={user.manual_verified_at}>{adminDate(user.manual_verified_at, true)}</time>
    </small>}
  </>;
}

function UserStatus({ status }: { status: string }) {
  if (status === "active") return <AdminStatus tone="success">Активен</AdminStatus>;
  if (status === "suspended") return <AdminStatus tone="warning">Приостановлен</AdminStatus>;
  if (status === "deletion_pending") return <AdminStatus tone="danger">Удаление запрошено</AdminStatus>;
  return <AdminStatus tone="neutral">{status || "Неизвестно"}</AdminStatus>;
}

export function AdminUsersPanel({ currentUserId, currentPhoneVerified }: {
  currentUserId: string;
  currentPhoneVerified: boolean;
}) {
  const queryClient = useQueryClient();
  const id = useId();
  const [search, setSearch] = useState("");
  const [registrationDialog, setRegistrationDialog] = useState<{ user: AdminUser; action: RegistrationAction } | null>(null);
  const [registrationNote, setRegistrationNote] = useState("");
  const actionButtons = useRef(new Map<string, HTMLButtonElement>());
  const registrationTrigger = useRef<HTMLButtonElement | null>(null);
  const submittingRegistration = useRef(false);
  const users = useQuery({ queryKey: adminUsersKey, queryFn: () => listAdminUsers(), retry: false });
  function refreshAdminData() {
    void queryClient.invalidateQueries({ queryKey: adminUsersKey });
    void queryClient.invalidateQueries({ queryKey: ["admin-audit"] });
  }
  const update = useMutation({
    mutationFn: ({ user, change }: { user: AdminUser; change: AdminUserUpdate }) => updateAdminUser(user.id, change),
    onSuccess: user => {
      refreshAdminData();
      toast.success(`Аккаунт ${user.email} обновлён`);
    },
    onError: error => toast.error("Не удалось обновить аккаунт", { description: error instanceof Error ? error.message : "Повторите попытку" }),
  });
  const verification = useMutation({
    mutationFn: ({ userId, ...change }: AdminRegistrationVerification & { userId: string }) =>
      updateAdminRegistrationVerification(userId, change),
    onSuccess: (user, { approved }) => {
      queryClient.setQueryData<AdminUser[]>(adminUsersKey, rows => rows?.map(row => row.id === user.id ? user : row));
      refreshAdminData();
      setRegistrationDialog(null);
      toast.success(approved ? "Регистрация подтверждена вручную" : "Ручное подтверждение регистрации отозвано", { description: user.email });
    },
    onSettled: () => { submittingRegistration.current = false; },
  });
  const visible = useMemo(() => {
    const needle = search.trim().toLocaleLowerCase("ru-RU");
    return (users.data ?? []).filter(user => !needle || user.email.toLocaleLowerCase("ru-RU").includes(needle));
  }, [search, users.data]);
  const selectedUser = registrationDialog && users.data?.find(user => user.id === registrationDialog.user.id);
  const canApplyRegistrationAction = Boolean(selectedUser && registrationDialog &&
    registrationAction(selectedUser, currentUserId, currentPhoneVerified) === registrationDialog.action);
  const note = registrationNote.trim();
  const noteLength = Array.from(note).length;
  const validNote = noteLength >= 4 && noteLength <= 300;
  function submitRegistration(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submittingRegistration.current || !registrationDialog || !canApplyRegistrationAction || !validNote) return;
    submittingRegistration.current = true;
    verification.mutate({ userId: registrationDialog.user.id, approved: registrationDialog.action === "approve", note });
  }
  if (users.isLoading) return <AdminState loading title="Загружаем аккаунты" />;
  if (users.isError) return <AdminState error title="Аккаунты не загрузились" description={users.error instanceof Error ? users.error.message : "Повторите попытку"} retry={() => void users.refetch()} />;

  return <div className="admin-panel">
    <div className="admin-toolbar">
      <AdminSearch label="Поиск аккаунтов" placeholder="Email" value={search} onChange={setSearch} />
      <p className="admin-count"><strong>{visible.length}</strong> из {users.data?.length ?? 0} загруженных</p>
    </div>
    {!currentPhoneVerified && users.data?.some(hasRegistrationDetails) &&
      <p className="admin-list-caption">Для ручного подтверждения и отзыва подтвердите телефон в своём аккаунте.</p>}
    {update.isError && <p className="admin-inline-error" role="alert">Изменение не сохранено. {update.error instanceof Error ? update.error.message : "Повторите попытку."}</p>}
    {visible.length === 0 ? <AdminState title={search.trim() ? "Ничего не найдено" : "Аккаунтов пока нет"} description={search.trim() ? "Попробуйте другой email." : undefined} /> :
      <div className="admin-table-wrap"><table role="table" className="admin-table admin-users-table" aria-label="Аккаунты">
        <thead><tr>{[["identity", "Аккаунт"], ["role", "Роль"], ["status", "Статус"], ["balance", "Баланс"], ["actions", ""]].map(([id, label]) =>
          <th key={id} scope="col" id={`admin-users-${id}`}>{label || <span className="sr-only">Действия</span>}</th>)}</tr></thead>
        <tbody>{visible.map(user => {
          const isSelf = user.id === currentUserId;
          const action = registrationAction(user, currentUserId, currentPhoneVerified);
          const pending = (update.isPending && update.variables?.user.id === user.id) ||
            (verification.isPending && verification.variables?.userId === user.id);
          return <tr key={user.id} role="row">
            <td role="cell" headers="admin-users-identity"><AdminCellLabel>Аккаунт</AdminCellLabel>
              <div className="admin-identity"><strong>{user.email}</strong>{isSelf && <span className="admin-self">Вы</span>}</div>
              <small className={user.email_verified_at ? "" : "admin-attention"}>{user.email_verified_at ? "Email подтверждён" : "Email не подтверждён"}</small>
              <RegistrationStatus user={user} />
              <small className="admin-date">Создан {adminDate(user.created_at)} · {user.last_login_at ? `Вход ${adminDate(user.last_login_at)}` : "Ещё не входил"}</small>
            </td>
            <td role="cell" headers="admin-users-role"><AdminCellLabel>Роль</AdminCellLabel><span className={user.is_admin ? "admin-role" : "admin-muted"}>{user.is_admin && <ShieldCheck aria-hidden="true" />} {user.is_admin ? "Администратор" : "Пользователь"}</span></td>
            <td role="cell" headers="admin-users-status"><AdminCellLabel>Статус</AdminCellLabel><UserStatus status={user.status} /></td>
            <td role="cell" headers="admin-users-balance"><AdminCellLabel>Баланс</AdminCellLabel><span className="admin-money">{Number(user.wallet_balance_rub).toLocaleString("ru-RU")} ₽</span></td>
            <td role="cell" headers="admin-users-actions" className="admin-row-actions">
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    ref={button => {
                      if (button) actionButtons.current.set(user.id, button);
                      else actionButtons.current.delete(user.id);
                    }}
                    variant="outline"
                    size="sm"
                    disabled={pending}
                    aria-label={`Действия с аккаунтом ${user.email}`}
                  >
                    {pending && <Loader2 className="animate-spin motion-reduce:animate-none" aria-hidden="true" />}Действия<ChevronDown aria-hidden="true" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent data-max-studio className="admin-action-menu" align="end" onCloseAutoFocus={event => {
                  if (registrationDialog?.user.id === user.id) event.preventDefault();
                }}>
                  <DropdownMenuLabel className="admin-menu-label">{user.email}</DropdownMenuLabel>
                  {!user.email_verified_at && <DropdownMenuItem disabled={pending} onSelect={() => update.mutate({ user, change: { email_verified: true } })}><BadgeCheck />Подтвердить email</DropdownMenuItem>}
                  {action && <DropdownMenuItem disabled={pending} onSelect={() => {
                    registrationTrigger.current = actionButtons.current.get(user.id) ?? null;
                    verification.reset();
                    setRegistrationNote("");
                    setRegistrationDialog({ user, action });
                  }}>
                    {action === "approve" ? <BadgeCheck aria-hidden="true" /> : <RotateCcw aria-hidden="true" />}
                    {registrationLabels[action]}
                  </DropdownMenuItem>}
                  {user.role === "admin"
                    ? <DropdownMenuItem disabled={pending || isSelf} onSelect={() => update.mutate({ user, change: { role: "user" } })}><ShieldOff />Снять права</DropdownMenuItem>
                    : <DropdownMenuItem disabled={pending} onSelect={() => update.mutate({ user, change: { role: "admin" } })}><ShieldCheck />Сделать админом</DropdownMenuItem>}
                  <DropdownMenuSeparator />
                  {user.status === "active"
                    ? <DropdownMenuItem className="admin-danger-action" disabled={pending || isSelf} onSelect={() => update.mutate({ user, change: { status: "suspended" } })}><Ban />Приостановить</DropdownMenuItem>
                    : <DropdownMenuItem disabled={pending} onSelect={() => update.mutate({ user, change: { status: "active" } })}><RotateCcw />Восстановить</DropdownMenuItem>}
                  {isSelf && <p className="admin-menu-note">Нельзя снять права или приостановить свой аккаунт.</p>}
                </DropdownMenuContent>
              </DropdownMenu>
            </td>
          </tr>;
        })}</tbody>
      </table></div>}
    <Dialog open={registrationDialog !== null} onOpenChange={open => {
      if (!open && !submittingRegistration.current) setRegistrationDialog(null);
    }}>
      {registrationDialog && <DialogContent
        data-max-studio
        className="account-dialog aria-busy:[&>button]:hidden"
        aria-busy={verification.isPending}
        onCloseAutoFocus={event => {
          event.preventDefault();
          registrationTrigger.current?.focus({ preventScroll: true });
          registrationTrigger.current = null;
        }}
      >
        <DialogTitle className="pr-7">{registrationLabels[registrationDialog.action]}</DialogTitle>
        <DialogDescription className="break-words">
          <strong>{registrationDialog.user.email}</strong>
          {registrationDialog.action === "approve" && <span className="mt-1 block">
            Пользователь получит доступ в Studio. Для платежей и бонусов потребуется телефон, подтверждённый по SMS.
          </span>}
        </DialogDescription>
        <form className="space-y-4" onSubmit={submitRegistration}>
          <div className="space-y-2">
            <label htmlFor={`${id}-registration-note`} className="text-sm font-medium">Причина</label>
            <Textarea
              id={`${id}-registration-note`}
              aria-describedby={`${id}-registration-note-hint`}
              aria-invalid={noteLength > 300}
              value={registrationNote}
              onChange={event => setRegistrationNote(event.target.value)}
              disabled={verification.isPending}
              required
            />
            <p id={`${id}-registration-note-hint`} className="text-xs text-fg-secondary">
              От 4 до 300 символов. Причина появится в журнале. {noteLength}/300
            </p>
          </div>
          {verification.error && <p className="admin-inline-error" role="alert">Не удалось обновить подтверждение. {verification.error.message}</p>}
          {!canApplyRegistrationAction && !verification.isPending &&
            <p className="admin-inline-error" role="alert">Состояние аккаунта изменилось. Проверьте аккаунт и откройте действие заново.</p>}
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" disabled={verification.isPending} onClick={() => setRegistrationDialog(null)}>Отмена</Button>
            <Button
              type="submit"
              variant={registrationDialog.action === "approve" ? "primary" : "destructive"}
              disabled={!validNote || !canApplyRegistrationAction || verification.isPending}
            >
              {verification.isPending ? "Сохраняем…" : registrationDialog.action === "approve" ? "Подтвердить" : "Отозвать"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>}
    </Dialog>
  </div>;
}
