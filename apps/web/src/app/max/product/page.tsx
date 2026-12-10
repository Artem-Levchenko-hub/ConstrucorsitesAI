import type { Metadata } from "next";

import { YleumLandingPage } from "@/components/marketing/YleumLandingPage";

export const metadata: Metadata = {
  title: "Yleum — конструктор мини-приложений для MAX",
  description: "Соберите приложение для салона, кафе или магазина из готовых модулей. Онлайн-запись, каталог и заказы в MAX. Отдельные экраны для клиента, сотрудника и администратора.",
  alternates: { canonical: "/max/product" },
};

export default YleumLandingPage;
