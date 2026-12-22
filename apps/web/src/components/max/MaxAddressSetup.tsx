"use client";

import { useState } from "react";
import { Check, Copy, ExternalLink } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { MaxIntegration } from "@/lib/api/types";
import { getMaxMiniAppUrl } from "@/lib/max-integration-flow";
import { copyMaxLaunchUrl } from "@/lib/max-launch-steps";

export function MaxAddressSetup({ url, bot, state }: {
  url: string;
  bot?: MaxIntegration;
  state: "address" | "waiting" | "verified";
}) {
  const [notice, setNotice] = useState("");
  const launch = getMaxMiniAppUrl(bot);
  const name = bot?.bot_username ? "@" + bot.bot_username : bot?.bot_name;
  async function copy() {
    setNotice(await copyMaxLaunchUrl(url)
      ? "Адрес скопирован"
      : "Браузер не дал скопировать адрес. Выделите ссылку выше и скопируйте вручную.");
  }

  return <div id="max-address-setup" className="mt-4 grid min-w-0 gap-3 text-sm">
    {state === "waiting" && <>
      <p>Настройте кнопку бота{name ? " " + name : ""} один раз. При обновлении приложения адрес сохранится.</p>
      <p>Нажмите «Подключить в MAX». Скопируем адрес и откроем кабинет. В настройках бота откройте «Мини-приложение», вставьте ссылку, выберите кнопку запуска и сохраните.</p>
    </>}
    <p>Служебный адрес для настройки бота. Клиентам отправляйте ссылку на бота в MAX.</p>
    <div className="flex min-w-0 items-center gap-2 rounded-lg border px-3 py-1">
      <span className="min-w-0 flex-1 select-all break-all" data-testid="max-launch-app-url" title={url}>{url}</span>
      <Button type="button" variant="ghost" size="icon" aria-label="Скопировать адрес приложения" onClick={() => void copy()}><Copy aria-hidden="true" /></Button>
    </div>
    {notice && <p role="status">{notice}</p>}
    {state === "waiting" && <>
      <div className="flex flex-wrap items-center gap-3">
        <Button asChild><a href="https://business.max.ru/self/chat-bots" target="_blank" rel="noopener noreferrer"
          onClick={() => void copy()} data-testid="max-open-business-cabinet">Подключить в MAX <ExternalLink aria-hidden="true" /></a></Button>
        {launch && <Button asChild variant="outline"><a href={launch} target="_blank" rel="noopener noreferrer">Проверить запуск</a></Button>}
      </div>
      <p role="status">Ждём первого входа. После сохранения откройте приложение через бота в MAX. Статус обновится автоматически.</p>
    </>}
    {state === "verified" && <p role="status" className="flex items-center gap-2"><Check aria-hidden="true" className="size-4 text-emerald-600" />Вход через MAX подтверждён</p>}
  </div>;
}
