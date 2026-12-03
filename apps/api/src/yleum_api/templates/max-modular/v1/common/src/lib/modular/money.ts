import { z } from "zod";

export const rubles = new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB", minimumFractionDigits: 0, maximumFractionDigits: 2 });
export const money = z.string().regex(/^\d{1,8}(?:[.,]\d{1,2})?$/).transform(value => {
  const [whole, fraction = ""] = value.split(/[.,]/);
  return Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
}).pipe(z.number().max(1_000_000_000));
