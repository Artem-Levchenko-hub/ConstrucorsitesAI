"use client";

import { useState } from "react";
import { Choices } from "@/lib/modular/controls";

export function SaleFields({ schedule, initial, autoService, stock }: {
  schedule: boolean; initial: string; autoService: boolean; stock: number;
}) {
  const [kind, setKind] = useState(initial);
  const service = schedule && (kind === "service" || (kind === "auto" && autoService));
  return <>
    {schedule && <Choices label="Как клиент получит позицию" name="kind" initial={initial} onPick={setKind}
      options={[["service", "Запись на услугу"], ["product", "Покупка товара"],
        ["auto", autoService ? "Автоматически · запись" : "Автоматически · по расписанию"]]} />}
    {service ? <><input type="hidden" name="stock" value={stock} />
      <small>Добавьте время для записи в расписании. Остаток для услуги не нужен.</small></> :
      <label>В наличии, шт.<input name="stock" type="number" min="0" max="1000000" required defaultValue={stock} />
        <small>Товар с нулевым остатком нельзя купить.</small></label>}
  </>;
}
