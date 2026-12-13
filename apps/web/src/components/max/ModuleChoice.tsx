"use client";

import { useId } from "react";
import { Check, Eye, LockKeyhole, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { modules, resolveModules, type ModuleId } from "@/lib/max-composer";
import { ModuleExampleScene } from "./ModuleExampleScene";
import styles from "./max-module-composer.module.css";

type Module = (typeof modules)[number];
type Example = { benefit: string; description: string; setup?: string };

const examples: Record<ModuleId, Example> = {
  catalog: {
    benefit: "Показать товары и цены",
    description: "Выложите товары или услуги в одном месте. Покупатель откроет карточку товара и выберет подходящий вариант.",
    setup: "После сборки добавьте свои позиции, цены и фотографии в каталог.",
  },
  cart: {
    benefit: "Собрать покупку и увидеть итог",
    description: "Покупатель меняет количество товаров и сразу видит сумму. После оформления заказ увидит сотрудник.",
  },
  orders: {
    benefit: "Узнать, готов ли заказ",
    description: "Клиент видит свои покупки и их статус. Попробуйте отметить выдачу заказа от лица сотрудника.",
  },
  booking: {
    benefit: "Записаться на удобное время",
    description: "Клиент выбирает свободное время для стрижки или, например, бронирует столик. Запись попадает в расписание команды.",
  },
  payments: {
    benefit: "Принять оплату за заказ или запись",
    description: "Клиент видит, за что платит и сколько. После подтверждения платежа команда видит, что заказ оплачен.",
    setup: "Нужна корзина или бронирование. Для онлайн-оплаты подключите ЮKassa. В примере деньги не списываются.",
  },
  analytics: {
    benefit: "Увидеть выручку и заказы",
    description: "Владелец сравнивает показатели за разные периоды, чтобы понять, когда больше заказов и выручки.",
  },
  assistant: {
    benefit: "Ответить на вопросы в чате",
    description: "Покупатель задаёт вопрос своими словами. Помощник отвечает по правилам вашего бизнеса.",
    setup: "Задайте инструкцию и подключите ключ ИИ. Здесь показан готовый ответ без обращения к модели.",
  },
  forms: {
    benefit: "Уточнить детали у клиента",
    description: "Клиент отвечает на ваши вопросы. Если на ковре есть пятна, появится ещё один вопрос о том, где они.",
    setup: "Ответы сохраняются у клиента. Чтобы передать их команде, добавьте «Заявки».",
  },
  calculator: {
    benefit: "Сразу посчитать стоимость",
    description: "Клиент указывает площадь ковра и видит цену чистки. Попробуйте увеличить площадь и посмотрите, как меняется итог.",
    setup: "После сборки укажите свой тариф и доплаты.",
  },
  requests: {
    benefit: "Получать заявки и менять статус",
    description: "Клиент отправляет заполненную анкету. Сотрудник видит её в списке и берёт в работу. Клиент видит новый статус.",
  },
  documents: {
    benefit: "Сохранить смету или ответы",
    description: "Клиент сможет скачать свои ответы и поделиться ими. Откройте образец сметы, которую он получит после расчёта.",
    setup: "Чтобы в документе была стоимость, добавьте «Расчёт цены».",
  },
  resources: {
    benefit: "Сдать зал или технику на срок",
    description: "Клиент выбирает даты аренды. Приложение проверяет, свободен ли зал или оборудование на весь срок.",
  },
  ai_tasks: {
    benefit: "Дать совет по ответам клиента",
    description: "Клиент заполняет анкету и получает персональный результат. Например, рекомендации по уходу за ковром.",
    setup: "Укажите задачу и подключите ключ ИИ. В примере ответ подготовлен заранее.",
  },
  reminders: {
    benefit: "Напомнить о визите или возврате",
    description: "Бот сам пишет в MAX перед записью или возвратом аренды. Клиенту не нужно запрашивать статус в чате.",
    setup: "Нужны «Уведомления MAX», запись или бронь ресурсов и согласие клиента. Пример не отправляет сообщений.",
  },
};

export function ModuleChoice({ item, checked, requiredBy, onChange, action }: {
  item: Module; checked: boolean; requiredBy?: Set<string>;
  onChange: (enabled: boolean) => void; action?: string;
}) {
  const descriptionId = useId();
  const { benefit, description, setup } = examples[item.id];
  const required = requiredBy?.size ? Array.from(requiredBy) : null;
  const Indicator = required ? LockKeyhole : checked ? Check : Plus;
  const dependencies = resolveModules([item.id]).selectedModules.filter(module => module.id !== item.id);

  return <div className={`${styles.choice} ${styles.moduleChoice}`} oai-annotatable={item.name}>
    <label className={styles.moduleLabel}>
      <input type="checkbox" className={styles.choiceControl} aria-label={item.name} aria-describedby={descriptionId}
        data-product-action={action} checked={checked} disabled={!!required} onChange={event => onChange(event.target.checked)} />
      <span className={styles.choiceMark} aria-hidden="true"><Indicator /></span>
      <strong>{item.name}</strong>
      <span className={styles.choiceDescription} id={descriptionId}>
        <small>{benefit}</small>
        {required && <small className={styles.depends}>Для {required.map(name => `«${name}»`).join(", ")}</small>}
      </span>
    </label>
    <Dialog>
      <DialogTrigger asChild>
        <button type="button" className={styles.exampleTrigger} aria-label={`Как работает модуль «${item.name}»`}>
          <span className={styles.examplePoster}><ModuleExampleScene id={item.id} compact /></span>
          <span className={styles.exampleLink}><Eye aria-hidden="true" />Как работает</span>
        </button>
      </DialogTrigger>
      <DialogContent data-product-shell data-max-studio className={styles.exampleDialog}>
        <DialogHeader className="pr-8">
          <span className={styles.exampleKicker}>Попробуйте на примере</span>
          <DialogTitle>{item.name}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        <ModuleExampleScene id={item.id} />
        {(setup || dependencies.length > 0) && <div className={styles.exampleSetup}>
          {!!dependencies.length && <p>Автоматически подключим {dependencies.map(module => `«${module.name}»`).join(" и ")}.</p>}
          {setup && <p>{setup}</p>}
        </div>}
        <div className={styles.exampleFooter}>
          <DialogClose asChild><Button type="button" variant="outline">К модулям</Button></DialogClose>
          {checked ? <span><Check aria-hidden="true" />Уже выбран</span> :
            <DialogClose asChild><Button type="button" data-product-action={action} onClick={() => onChange(true)}>
              Добавить модуль
            </Button></DialogClose>}
        </div>
      </DialogContent>
    </Dialog>
  </div>;
}
