import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { MaxStaffProjects } from "@/components/max/MaxStaffProjects";
import { MaxStaffShell } from "@/components/max/MaxStaffShell";
import { getSession } from "@/lib/auth-mock";
import { MAX_BOOKING_TEAM_PATH } from "@/lib/max-staff-path";

export const metadata: Metadata = { title: "Кабинет специалиста — Yleum", robots: { index: false, follow: false } };

export default async function BookingTeamPage() {
  const session = await getSession();
  if (!session || session.isAnon) redirect(`/login?next=${encodeURIComponent(MAX_BOOKING_TEAM_PATH)}`);
  return <MaxStaffShell bookingOnly><MaxStaffProjects bookingOnly userId={session.id} /></MaxStaffShell>;
}
