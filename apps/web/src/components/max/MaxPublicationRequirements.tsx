"use client";

import { ArrowRight, Bot, Check, FileCheck2, Hammer, Rocket } from "lucide-react";
import Link from "./StudioProjectLink";
import type { MaxReadiness } from "@/lib/api/types";
import { moduleLink } from "@/lib/max-module-navigation";
import { getMaxJourneyItemHref } from "@/lib/max-journey";

export const PUBLICATION_REQUIREMENTS = [
  {
    id: "build",
    title: "Приложение собрано",
    pending: "собрать приложение",
    description: "Рабочая версия готова в редакторе.",
    action: "В редактор",
    icon: Hammer,
  },
  {
    id: "legal",
    title: "Документы подтверждены",
    pending: "подтвердить документы",
    description: "Проверьте условия и подтвердите документы для пользователей.",
    action: "Подтвердить",
    icon: FileCheck2,
  },
  {
    id: "bot",
    title: "Бот MAX подключён",
    pending: "подключить бота MAX",
    description: "Создайте бота в MAX и вставьте его токен — покажем, где взять.",
    action: "Подключить",
    icon: Bot,
  },
] as const;

/** Требование → этап маршрута, к которому оно относится. */
const STAGE_OF: Record<string, string> = { build: "build", legal: "app", bot: "bot" };

/** «Остался 1 шаг», «Осталось 2 шага» — счёт словами, а не голой цифрой. */
function stepsLeft(count: number): string {
  const tail = count % 100 >= 11 && count % 100 <= 14 ? 0 : count % 10;
  if (tail === 1) return `остался ${count} шаг`;
  if (tail >= 2 && tail <= 4) return `осталось ${count} шага`;
  return `осталось ${count} шагов`;
}

export function MaxPublicationRequirements({ projectId, items, status, promotedId = null, moduleHref, published = false }: {
  projectId: string;
  moduleHref?: string;
  published?: boolean;
  items: MaxReadiness["items"];
  status: "ready" | "loading" | "error";
  /** Шаг, который уже вынесен кнопкой выше: в маршруте он без второй кнопки. */
  promotedId?: string | null;
}) {
  const requirements = moduleHref ? PUBLICATION_REQUIREMENTS.map(item => item.id === "build" ? {
    ...item, title: "Сборка из модулей", pending: "проверить сборку модулей",
    description: "Для публикации используется сохранённая версия модулей и оформления.",
    action: "Проверить модули",
  } : item) : PUBLICATION_REQUIREMENTS;
  function destination(id: string) {
    if (!moduleHref) return getMaxJourneyItemHref(projectId, id);
    if (id === "build") return moduleHref;
    return moduleLink(projectId, id === "legal" ? "documents" : "bot");
  }
  const ready = status === "ready";
  const remaining = ready
    ? requirements.filter(requirement => !items.find(item => item.id === requirement.id)?.done)
    : [];
  const addressDone = ready && items.find(item => item.id === "max_url")?.done === true;
  const heading = published ? "Подготовка завершена" : !ready
    ? "Что нужно до публикации"
    : remaining.length === 0
      ? moduleHref ? "Сборка, документы и бот" : "Всё готово к публикации"
      : `До публикации ${stepsLeft(remaining.length)} из ${requirements.length}`;
  const lead = published ? "Текущая сборка размещена по постоянному адресу." : !ready
    ? status === "loading" ? "Проверяем, что уже сделано." : "Статус шагов появится, когда сервер ответит."
    : remaining.length === 0
      ? moduleHref ? "Подготовка пройдена. Статус размещения показан выше." : "Можно публиковать: дальше дадим постоянный адрес приложения."
      // Названия шагов написаны в прошедшем времени («Документы подтверждены»),
      // поэтому в строке «осталось» берём отдельную форму дела, а не заголовок.
      : `Осталось: ${remaining.map(requirement => requirement.pending).join(", ")}.`;

  return <div className="max-publication-requirements">
    <section aria-label="Путь до публикации">
      <header className="max-requirement-heading">
        <div>
          <h3>{heading}</h3>
          <p>{lead}</p>
        </div>
        {ready && <span className="max-requirement-progress" role="img"
          aria-label={`Готово ${requirements.length - remaining.length} из ${requirements.length}`}>
          {requirements.map((requirement, index) => (
            <span key={requirement.id} data-done={index < requirements.length - remaining.length} />
          ))}
        </span>}
      </header>
      <ul>{requirements.map(requirement => {
        const item = ready ? items.find(entry => entry.id === requirement.id) : undefined;
        const state = !item ? "unknown" : item.done ? "done" : "missing";
        const Icon = requirement.icon;
        const promoted = promotedId !== null && STAGE_OF[requirement.id] === promotedId;
        return <li key={requirement.id} data-requirement={requirement.id} data-state={state} data-promoted={promoted || undefined}>
          <span className="max-requirement-icon" aria-hidden="true">{item?.done ? <Check /> : <Icon />}</span>
          <div><h4>{requirement.title}</h4><p>{requirement.description}</p></div>
          {state === "done" ? <span className="max-requirement-status">Готово</span>
            : state === "unknown" ? <span className="max-requirement-status">{status === "loading" ? "Проверяем…" : "Не проверено"}</span>
            : promoted ? <span className="max-requirement-status max-requirement-now">Делаем сейчас</span>
            : <Link className="max-requirement-action" href={destination(requirement.id)}>{requirement.action}<ArrowRight aria-hidden="true" /></Link>}
        </li>;
      })}
        {/* Шаг после публикации живёт в том же маршруте: владелец должен
            заранее видеть, что его ждёт, но не принимать за требование. */}
        <li data-requirement="max_url" data-state={addressDone ? "done" : "later"}>
          <span className="max-requirement-icon" aria-hidden="true">{addressDone ? <Check /> : <Rocket />}</span>
          <div>
            <h4>Первый вход через MAX</h4>
            <p>Один раз сохраните адрес у бота и откройте приложение в MAX.</p>
          </div>
          {addressDone ? <span className="max-requirement-status">Вход подтверждён</span>
            : <Link className="max-requirement-action" href={published ? "#max-address-setup" : destination("max_url")}>Как это сделать<ArrowRight aria-hidden="true" /></Link>}
        </li>
      </ul>
    </section>
  </div>;
}
