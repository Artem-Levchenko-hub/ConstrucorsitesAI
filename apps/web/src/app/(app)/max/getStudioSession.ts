import { redirect } from "next/navigation";

import { getMaxAccessServer, getSession } from "@/lib/auth-mock";

export async function getStudioSession() {
  const session = await getSession();
  if (!session) return null;
  if (session.isAnon) redirect("/max/register");
  if (session.registrationVerificationReason || !(await getMaxAccessServer())?.can_create_project) {
    redirect("/max/onboarding");
  }
  return session;
}
