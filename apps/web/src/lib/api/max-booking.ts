import { apiFetch } from "./client";
import type { Project } from "./types";

export type BookingSlot = {
  id: string; service_id: string; staff_name: string; starts_at: string; ends_at: string;
};
export type BookingVisit = {
  id: string; slot: BookingSlot; service_title: string;
  status: "confirmed" | "cancelled" | "completed";
};
export type BookingDesk = {
  title: string; time_zone: string; role: "owner" | "specialist";
  server_time: string;
  services: { id: string; title: string; price: string; description: string }[];
  specialists: { id: string; name: string }[];
  slots: BookingSlot[];
  appointments: BookingVisit[];
};
type SlotInput = { service_id: string; staff_id: string; local_start: string; duration_minutes: number };

const path = (id: string) => `/api/projects/${encodeURIComponent(id)}/max/booking`;

export function installBooking(input: { name: string; time_zone: string; request_id: string }) {
  return apiFetch<Project>("/api/max/templates/booking", { method: "POST", json: input });
}
export function getBookingDesk(id: string, signal?: AbortSignal) {
  return apiFetch<BookingDesk>(path(id), { cache: "no-store", signal });
}
export function addBookingSlot(id: string, input: SlotInput) {
  return apiFetch<BookingSlot>(`${path(id)}/slots`, { method: "POST", json: input });
}
export function closeBookingSlot(id: string, slot: string) {
  return apiFetch<void>(`${path(id)}/slots/${encodeURIComponent(slot)}`, { method: "DELETE" });
}
export function updateBookingVisit(id: string, visit: string, status: "cancelled" | "completed") {
  return apiFetch<BookingVisit>(`${path(id)}/appointments/${encodeURIComponent(visit)}/${status}`, { method: "POST" });
}
