import { redirect } from "next/navigation";

import { getMaxAccessServer, getSession } from "@/lib/auth-mock";

export async function getStudioSession() {
  const session = await getSession();
  if (!session) return null;
  if (session.isAnon) redirect("/max/register");
  const access = await getMaxAccessServer();
  const approved = session.registrationVerificationReason === "phone_verification_required"
    && access?.manual_studio_access === true;
  if (!approved && (session.registrationVerificationReason || !access?.can_create_project)) {
    redirect("/max/onboarding");
  }
  return session;
}
