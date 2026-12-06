import Link from "next/link";
import styles from "@/app/module-app.module.css";
import type { ModuleViewProps } from "@/lib/modular/actor";
import { listOwnFormSubmissions } from "@/lib/modular/forms/store";
import { sectionHref } from "@/lib/modular/navigation";

export async function DocumentsSection({ actor }: ModuleViewProps) {
  const entries = await listOwnFormSubmissions(actor);
  return <section className={styles.section} aria-labelledby="documents-title">
    <h2 id="documents-title">Документы</h2>
    {!entries.length ? <div className={styles.empty}>
      <p>Заполните анкету, чтобы сохранить ответы и скачать PDF.</p>
      <Link href={sectionHref("forms")}>Открыть анкеты</Link>
    </div> : <ul>
      {entries.map(entry => <li key={entry.id}>
        <p><strong>{entry.title}</strong> · {entry.createdAt.toLocaleDateString("ru-RU", { timeZone: "UTC" })}</p>
        <a href={`/api/modules/documents?submission=${encodeURIComponent(entry.id)}`} download>Скачать PDF</a>
      </li>)}
    </ul>}
  </section>;
}
