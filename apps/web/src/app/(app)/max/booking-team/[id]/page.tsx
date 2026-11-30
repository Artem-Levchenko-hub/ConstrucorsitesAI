import type { Metadata } from "next";
import { notFound, redirect } from "next/navigation";
import { MaxBookingManagement } from "@/components/max/MaxBookingDesk";
import { MaxStaffShell } from "@/components/max/MaxStaffShell";
import { getSession } from "@/lib/auth-mock";
import { maxStaffProjectPath, maxStaffReturnPath } from "@/lib/max-staff-path";

export const metadata: Metadata = { title: "Расписание специалиста — Yleum", robots: { index: false, follow: false } };

export default async function BookingTeamProjectPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const path = maxStaffProjectPath(id, true);
  if (!maxStaffReturnPath(path)) notFound();
  const session = await getSession();
  if (!session || session.isAnon) redirect(`/login?next=${encodeURIComponent(path)}`);
  return <MaxStaffShell bookingOnly project>
    <MaxBookingManagement staff bookingOnly key={`${session.id}:${id}`} projectId={id} userKey={session.id} />
  </MaxStaffShell>;
}
