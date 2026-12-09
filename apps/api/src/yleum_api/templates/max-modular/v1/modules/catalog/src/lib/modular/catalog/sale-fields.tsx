"use client";

import { useState } from "react";
import { Choices } from "@/lib/modular/controls";

export function SaleFields({
  schedule,
  initial,
  autoService,
  stock,
  family,
  copy,
  locked,
}: {
  schedule: boolean;
  initial: string;
  autoService: boolean;
  stock: number;
  family?: string;
  copy?: boolean;
  locked?: boolean;
}) {
  const [kind, setKind] = useState(initial);
  const service = schedule && (kind === "service" || (kind === "auto" && autoService));
  return (
    <>
      {schedule && (
        <Choices
          label="Как клиент получит позицию"
          name="kind"
          initial={initial}
          onPick={setKind}
          options={[
            ["service", "Запись на услугу"],
            ["product", "Покупка товара"],
            ["auto", autoService ? "Автоматически · запись" : "Автоматически · по расписанию"],
          ]}
        />
      )}
      {!service && (
        <label>
          Общая карточка товара
          <input
            name="family"
            maxLength={120}
            required={copy}
            readOnly={locked}
            defaultValue={family}
            placeholder="Например, Капучино"
          />
          <small>
            Для разных размеров или цветов укажите одинаковое название карточки. Для одиночного товара
            оставьте пустым.
          </small>
        </label>
      )}
      {service ? (
        <>
          <input type="hidden" name="stock" value={stock} />
          <small>Добавьте время для записи в расписании. Остаток для услуги не нужен.</small>
        </>
      ) : (
        <label>
          В наличии, шт.
          <input name="stock" type="number" min="0" max="1000000" required defaultValue={stock} />
          <small>Товар с нулевым остатком нельзя купить.</small>
        </label>
      )}
    </>
  );
}
