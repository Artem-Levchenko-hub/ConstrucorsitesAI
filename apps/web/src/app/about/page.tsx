import { Bot, Building2, Code2, ShieldCheck, Users, Waypoints } from "lucide-react";

import { InfoGrid, PublicPageShell } from "@/components/marketing/PublicPageShell";

export default function AboutPage() {
  return (
    <PublicPageShell metricRoute="company"
      eyebrow="О продукте"
      title="Yleum помогает бизнесу запустить мини-приложение в MAX"
      lead="Владелец выбирает модули, настраивает работу команды и публикует приложение. Клиент открывает его из бота MAX."
    >
      <InfoGrid
        items={[
          { Icon: Waypoints, title: "Сборка из модулей", text: "Начните с магазина, салона или кафе. Подключите каталог, запись, заказы и другие нужные разделы." },
          { Icon: Code2, title: "Настройка без кода", text: "Выберите оформление. ИИ может предложить другую компоновку в пределах установленных модулей." },
          { Icon: Bot, title: "Запуск через бота", text: "Создайте бота в MAX, пройдите необходимые проверки и подключите его к проекту." },
          { Icon: ShieldCheck, title: "Разделение доступа", text: "Клиенты видят свои записи и заказы. Рабочие действия сотрудников зависят от назначенных прав." },
          { Icon: Building2, title: "Управление", text: "Наполняйте каталог и расписание, следите за заказами и показателями подключённых разделов." },
          { Icon: Users, title: "Проверка перед запуском", text: "Просмотрите экраны клиента, сотрудника и администратора. После публикации проверьте вход через MAX." },
        ]}
      />
    </PublicPageShell>
  );
}
