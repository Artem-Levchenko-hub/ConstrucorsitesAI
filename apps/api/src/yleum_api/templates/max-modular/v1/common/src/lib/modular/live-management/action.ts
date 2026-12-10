"use server";

import { getMaxUser } from "@/lib/max/session";
import { issueLinkCode } from "./store";

export async function requestAdminLink(): Promise<{code?: string; notice: string}> {
  const signed = await getMaxUser();
  const code = signed && await issueLinkCode(signed.id);
  return code
    ? { code, notice: "Код действует 10 минут. Введите его в кабинете этого проекта в Yleum." }
    : { notice: "Чтобы получить код, откройте опубликованное приложение через MAX." };
}
