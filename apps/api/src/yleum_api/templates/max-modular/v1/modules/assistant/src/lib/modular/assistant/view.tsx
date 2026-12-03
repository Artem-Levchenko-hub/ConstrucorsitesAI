import type { ModuleViewProps } from "@/lib/modular/actor";
import styles from "@/app/module-app.module.css";
import { AssistantChat } from "./chat";

const title = { customer: "ИИ-помощник", staff: "Проверка помощника", admin: "ИИ-помощник приложения" };

export function AssistantSection({ actor }: ModuleViewProps) {
  return <section className={styles.section} aria-labelledby="assistant-title">
    <h2 id="assistant-title">{title[actor.role]}</h2>
    {actor.id === "preview" ? <div className={styles.empty}>
      <strong>Чат открывается в MAX</strong>
      <p>Провайдера, ключ и роль помощника можно настроить в разделе «Модули и интеграции» в Yleum.</p>
    </div>
      : <AssistantChat key={actor.id} actor={actor.id} />}
  </section>;
}
