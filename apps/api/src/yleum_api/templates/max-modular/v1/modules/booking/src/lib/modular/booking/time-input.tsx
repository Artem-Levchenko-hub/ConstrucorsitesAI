"use client";

import { useState } from "react";

export function BookingTimeInput() {
  const [stamp, setStamp] = useState({ value: "", zone: "" });
  return <>
    <label>Начало по вашему времени<input required type="datetime-local" onChange={event => {
      const local = event.currentTarget.value;
      const time = new Date(local);
      const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
      setStamp({ value: Number.isFinite(time.getTime()) ? time.toISOString() : "", zone });
    }} /></label>
    <input type="hidden" name="start" value={stamp.value} />
    <input type="hidden" name="timeZone" value={stamp.zone} />
  </>;
}
