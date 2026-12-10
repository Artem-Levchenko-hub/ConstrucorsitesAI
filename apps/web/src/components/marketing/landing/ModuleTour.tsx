"use client";

import Image from "next/image";
import { useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  BatteryFull,
  Coffee,
  Scissors,
  ShoppingBag,
  Signal,
  Wifi,
} from "lucide-react";

import { MaxPhoneFrame } from "@/components/max/MaxPhoneFrame";

const screens = [
  ["model", "Выбор времени", "Клиент выбирает стрижку и свободный час."],
  ["mine-reload", "Мои записи", "Клиент видит цену и может перенести или отменить визит."],
  ["staff-reload", "Сотрудник", "Мастер видит выбранную услугу и сумму к оплате."],
  ["admin-reload", "Администратор", "Администратор видит запись и может закрыть время мастера."],
] as const;

export function BookingTour() {
  const [index, setIndex] = useState(0);
  const [file, title, caption] = screens[index];
  return (
    <figure className="ym-tour" aria-label="Пример записи в салон">
      <MaxPhoneFrame device="iphone-15-pro" className="ym-device">
        <div className="ym-display">
          <div className="ym-status" aria-hidden="true">
            <span>9:41</span>
            <i />
            <span className="ym-indicators">
              <Signal />
              <Wifi />
              <BatteryFull />
            </span>
          </div>
          <Image
            key={file}
            src={`/product/booking/${file}.png`}
            width={1081}
            height={1999}
            unoptimized
            priority
            alt={title + ". " + caption}
          />
          <div className="ym-home-indicator" aria-hidden="true">
            <i />
          </div>
        </div>
      </MaxPhoneFrame>
      <figcaption>
        <button
          type="button"
          data-product-action="tour_prev" aria-label="Предыдущий экран"
          onClick={() => setIndex((index + screens.length - 1) % screens.length)}
        >
          <ArrowLeft />
        </button>
        <span aria-live="polite" aria-atomic="true">
          {title}
          <small>
            Пример салона · {index + 1} из {screens.length}
          </small>
          <span className="sr-only">{caption}</span>
        </span>
        <button
          type="button"
          data-product-action="tour_next" aria-label="Следующий экран"
          onClick={() => setIndex((index + 1) % screens.length)}
        >
          <ArrowRight />
        </button>
      </figcaption>
    </figure>
  );
}

const cases = [
  {
    id: "beauty",
    name: "Салон",
    icon: Scissors,
    title: "От выбора услуги до визита",
    modules: "Каталог услуг, запись, платежи, статистика",
    roles: [
      "Выбирает услугу, видит цену и свободное время. Может перенести визит в «Моих записях».",
      "Открывает свою смену, видит ближайшие визиты и отмечает выполненные услуги в пределах своих прав.",
      "Добавляет мастеров и цены, открывает часы, отмечает выходные. На один час можно предложить несколько услуг.",
    ],
  },
  {
    id: "cafe",
    name: "Кафе",
    icon: Coffee,
    title: "Заказ к выдаче и бронь столика",
    modules: "Меню, корзина, заказы, бронирование",
    roles: [
      "Выбирает блюда, собирает заказ и проверяет его статус. Для визита в кафе выбирает столик и время.",
      "Видит поступившие заказы и брони. Меняет статус заказа по мере готовности.",
      "Ведёт меню и цены, открывает время для брони, следит за заказами и загрузкой команды.",
    ],
  },
  {
    id: "retail",
    name: "Магазин",
    icon: ShoppingBag,
    title: "От корзины до самовывоза",
    modules: "Каталог, корзина, заказы, платежи",
    roles: [
      "Смотрит товары, выбирает количество и оформляет самовывоз. Возвращается к заказу в приложении.",
      "Проверяет состав заказа, отмечает готовность и выдачу.",
      "Управляет ассортиментом, ценами и остатками. Настраивает выдачу и видит результаты продаж.",
    ],
  },
] as const;

export function BusinessExamples() {
  const [index, setIndex] = useState(0);
  const example = cases[index];
  return (
    <section id="examples" className="ym-block yl-wrap" data-marketing-section="examples">
      <h2>Одно приложение для клиента и команды</h2>
      <div className="ym-picker" role="group" aria-label="Примеры для бизнеса">
        {cases.map(({ id, name, icon: Icon }, i) => (
          <button
            key={id}
            type="button"
            aria-pressed={i === index}
            data-product-action={`example_${id}`} data-marketing="scenario_select"
            data-placement={id}
            onClick={() => setIndex(i)}
          >
            <Icon size={18} />
            {name}
          </button>
        ))}
      </div>
      <div className="ym-example" aria-live="polite">
        <div>
          <h3>{example.title}</h3>
          <p>Для этого сценария подойдут модули</p>
          <strong>{example.modules}</strong>
        </div>
        <dl>
          {example.roles.map((text, i) => (
            <div key={i}>
              <dt>{["Клиент", "Сотрудник", "Администратор"][i]}</dt>
              <dd>{text}</dd>
            </div>
          ))}
        </dl>
      </div>
    </section>
  );
}
