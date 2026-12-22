import { FileText, ShieldCheck, ExternalLink, ChevronDown } from "lucide-react";
import type { MaxProjectConfigPayload } from "@/lib/api/types";

type Props = { app: MaxProjectConfigPayload };

// Draft copies of the modular runtime pages in max_project_kit.py.
// Keep the text and conditional sections aligned with the published templates.
function Privacy({ app }: Props) {
  if (app.legal.policy_text?.trim()) return <p className="whitespace-pre-wrap">{app.legal.policy_text}</p>;
  const operator = app.operator.legal_name || app.app_name;
  return (
    <>
      <p><strong>Оператор:</strong> {operator}</p>
      {app.support.email && <p><strong>Контакт по вопросам данных:</strong> {app.support.email}</p>}
      <h4>Какие данные обрабатываются</h4>
      <p>
        Приложение получает от MAX только идентификатор пользователя — он нужен, чтобы
        различать пользователей и хранить их действия, заказы, записи и обращения. Имя,
        фамилия, имя пользователя, язык и фотография из MAX не запрашиваются и не сохраняются.
        Другие сведения приложение запрашивает у пользователя явно и только для конкретной функции.
      </p>
      <h4>Цели и срок обработки</h4>
      <p>
        Данные используются для исполнения запросов пользователя, поддержки, безопасности
        и улучшения сервиса. Они хранятся не дольше, чем требуют эти цели и закон.
      </p>
      <h4>Права пользователя</h4>
      <p>
        Пользователь может запросить сведения, исправление или удаление данных через
        страницу поддержки. Согласие на необязательные уведомления можно отозвать.
      </p>
      <p>Возрастная маркировка: {app.legal.age_rating}.</p>
      <p>Дата актуализации: {new Date().toLocaleDateString("ru-RU")}.</p>
    </>
  );
}

function Terms({ app }: Props) {
  const operator = app.operator.legal_name || app.app_name;
  return (
    <>
      <p>
        Эти условия регулируют использование мини-приложения «{app.app_name}».
        Владелец сервиса: {operator}.
      </p>
      <h4>Возможности сервиса</h4>
      <p>{app.summary}</p>
      <h4>Правила</h4>
      <p>
        Нельзя нарушать закон, права других лиц, пытаться получить чужие данные,
        вмешиваться в работу сервиса или использовать его для спама и обмана.
      </p>
      {app.legal.has_sales && (
        <>
          <h4>Заказы и оплата</h4>
          <p>
            Итоговая цена, состав заказа, способ оплаты, отмены и возврата показываются
            до подтверждения. Платёж обрабатывает указанный при оформлении провайдер.
          </p>
        </>
      )}
      {app.legal.has_user_content && (
        <>
          <h4>Пользовательский контент</h4>
          <p>
            Запрещён незаконный и оскорбительный контент. Владелец вправе ограничить
            доступ и удалить нарушение; жалобу можно отправить через поддержку.
          </p>
        </>
      )}
      <p>Возрастная маркировка: {app.legal.age_rating}.</p>
    </>
  );
}

function policyLink(value: string) {
  try {
    const url = new URL(value);
    return url.protocol === "https:" ? url.href : null;
  } catch {
    return null;
  }
}

export function MaxDocumentReview({ app }: Props) {
  const address = app.legal.policy_url.trim();
  const href = policyLink(address);
  const privacy = <><ShieldCheck aria-hidden="true" />Политика конфиденциальности</>;
  return <div className="max-doc-review">
    {address ? <div className="max-doc-external">
      {href ? <a href={href} target="_blank" rel="noopener noreferrer">
        {privacy}<span>Открыть <ExternalLink aria-hidden="true" /></span>
      </a> : <><strong>{privacy}</strong><p role="alert">Проверьте HTTPS-ссылку во вкладке «Владелец и политика».</p></>}
    </div> : <details>
      <summary>{privacy}<span>Читать <ChevronDown aria-hidden="true" /></span></summary>
      <article><Privacy app={app} /></article>
    </details>}
    <details>
      <summary><FileText aria-hidden="true" />Условия использования<span>Читать <ChevronDown aria-hidden="true" /></span></summary>
      <article><Terms app={app} /></article>
    </details>
  </div>;
}
