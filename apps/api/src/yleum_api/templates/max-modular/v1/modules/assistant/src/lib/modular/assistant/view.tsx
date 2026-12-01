import type { ModuleViewProps } from "@/lib/modular/actor";
import styles from "@/app/module-app.module.css";
import { AssistantChat } from "./chat";

const title = { customer: "ИИ-помощник", staff: "Проверка помощника", admin: "ИИ-помощник приложения" };

export function AssistantSection({ actor }: ModuleViewProps) {
  return <section className={styles.section} aria-labelledby="assistant-title">
    <h2 id="assistant-title">{title[actor.role]}</h2>
    {actor.id === "preview" ? <p>Провайдера, ключ и инструкцию настраивает владелец в студии Yleum. Чат доступен после открытия приложения в MAX.</p>
      : <AssistantChat key={actor.id} actor={actor.id} />}
  </section>;
}
