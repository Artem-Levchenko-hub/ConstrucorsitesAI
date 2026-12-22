import { z } from "zod";
import type { OwnerIdentity } from "@/lib/omnia/management-auth";
import { adminLinkStatus, confirmLink } from "./store";
import { handleModuleAdminAccess } from "./admin-access";

const statusOp = "module-admin-link-status";
const confirmOp = "module-admin-link-confirm";
const request = z.discriminatedUnion("op", [
  z.object({op: z.literal(statusOp)}).strict(),
  z.object({op: z.literal(confirmOp), code: z.string().regex(/^[0-9a-f]{16}$/), operation_id: z.string().uuid()}).strict(),
]);
const headers = { "Cache-Control": "no-store" };
function error(code: "invalid_request" | "revision_conflict" | "operation_conflict") {
  const message = {
    invalid_request: "Код не подходит. Получите новый в профиле приложения.",
    revision_conflict: "Права участника изменились. Проверьте роль в команде.",
    operation_conflict: "Подтверждение уже использовано для другого кода.",
  }[code];
  return Response.json({ error: { code, message } }, { status: code === "invalid_request" ? 400 : 409, headers });
}

// Only called from the existing owner route after its signed request has been verified.
export async function handleModuleAdminLink(raw: unknown, identity: OwnerIdentity): Promise<Response | null> {
  if (!raw || typeof raw !== "object" || !("op" in raw)) return null;
  if (raw.op === "module-desktop-login") {
    const { desktopLogin } = await import("./desktop");
    return desktopLogin(raw);
  }
  if (raw.op === "module-owner-overview") {
    if (Object.keys(raw).length !== 1) return error("invalid_request");
    const { ownerOverview } = await import("./overview");
    return ownerOverview();
  }
  if (raw.op !== statusOp && raw.op !== confirmOp) return handleModuleAdminAccess(raw, identity);
  const parsed = request.safeParse(raw);
  if (!parsed.success) return error("invalid_request");
  const payload = parsed.data;
  const result = payload.op === statusOp ? await adminLinkStatus() : await confirmLink(identity, payload.code, payload.operation_id);
  return "error" in result ? error(result.error) : Response.json(result, { headers });
}
