import { DownloadAnswer } from "@/lib/modular/forms/respond";
import styles from "@/app/module-app.module.css";
import type { ModuleViewProps } from "@/lib/modular/actor";
import { rubles } from "@/lib/modular/money";
import { submissionHistory } from "@/lib/modular/forms/store";
import { HistoryPages, SubmissionDate } from "@/lib/modular/forms/view";
import { sectionHref } from "@/lib/modular/navigation";

export async function DocumentsSection({ actor, query }: ModuleViewProps) {
  const archive = await submissionHistory(actor, "documents", query.page);
  return <section className={styles.section} aria-labelledby="documents-title">
    <h2 id="documents-title">Документы</h2>
    {!archive.entries.length ? <div className={styles.empty}>
      <p>{actor.role === "customer" ? "Заполните анкету, чтобы сохранить ответы и скачать PDF."
        : "Клиенты скачивают PDF из своих сохранённых ответов. Здесь видны только ваши личные документы."}</p>
      <a className={styles.scheduleLink} href={sectionHref("forms")}>Открыть анкеты</a>
    </div> : <ul data-visual-list="" className={styles.list}>
      {archive.entries.map(entry => <li className={styles.item} key={entry.id}>
        <h3>{entry.title}</h3>
        <p>№ {entry.id.slice(0,8)} · версия формы {entry.version}</p>
        {entry.expires&&<p>{entry.expired?"Срок истёк":"Стоимость действует до"} · <SubmissionDate date={entry.expires}/></p>}
        {entry.confirmed&&<p data-visual-status="">Сумма подтверждена</p>}
        <SubmissionDate date={entry.createdAt} />
        {entry.quoteMinor !== null && <p data-visual-price="">{rubles.format(entry.quoteMinor / 100)}</p>}
        {actor.role === "customer" && <a className={styles.scheduleLink}
          href={sectionHref("forms", { response: entry.id })}>Посмотреть ответы</a>}
        <DownloadAnswer id={entry.id} />
      </li>)}
    </ul>}
    <HistoryPages screen="documents" {...archive} />
  </section>;
}
