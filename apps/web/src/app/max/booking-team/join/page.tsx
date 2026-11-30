import type { Metadata } from "next";
import { MaxStaffInvite } from "@/components/max/MaxStaffInvite";
import { getSession } from "@/lib/auth-mock";
import { serverApiFetch } from "@/lib/api/server";

export const metadata: Metadata = { title: "Приглашение к онлайн-записи — Yleum", robots: { index: false, follow: false }, referrer: "no-referrer" };

export default async function BookingTeamJoinPage() {
  const session = await getSession();
  const authenticated = Boolean(session && !session.isAnon);
  const access = authenticated ? await serverApiFetch<{ email_delivery_configured: boolean }>("/api/max/account/access") : null;
  return <MaxStaffInvite bookingOnly authenticated={authenticated} verified={Boolean(session?.emailVerifiedAt)}
    email={authenticated ? session?.email ?? null : null} emailDeliveryAvailable={Boolean(access?.email_delivery_configured)} />;
}
