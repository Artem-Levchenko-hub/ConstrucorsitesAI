export async function bookingRequest(request, actor, operation, payload = {}, signal) {
  const response = await request(`/api/omnia/integrations/booking-${operation}`, {
    method: "POST",
    credentials: "same-origin",
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ expectedActor: actor, payload }),
    signal,
  });
  const value = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(value?.error?.message || "Расписание временно недоступно. Попробуйте ещё раз.");
  }
  if (value === null) throw new Error("Не удалось подтвердить результат. Обновите расписание.");
  return value;
}
