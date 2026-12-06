import type { ModuleViewProps } from "@/lib/modular/actor";
import { CustomerForms } from "@/lib/modular/forms/view";
import { sectionHref } from "@/lib/modular/navigation";
import styles from "@/app/module-app.module.css";

export function CalculatorSection(props: ModuleViewProps) {
  if (props.actor.role === "customer") return <CustomerForms {...props} screen="calculator" />;
  return <section className={styles.section}>
    <h2>Расчёт стоимости</h2>
    {props.actor.role === "admin" ? <div className={styles.empty}>
      Настройте в форме базовую цену, цену за единицу или доплату.
      <p><a className={styles.scheduleLink} href={sectionHref("forms")}>Настроить формы</a></p>
    </div> : <div className={styles.empty}>Стоимость для клиентов настраивает администратор.</div>}
  </section>;
}
