import type { PresetId } from "./max-composer";

export type DemoItem = { id: string; name: string; detail: string; price: number; stock?: number; photo?: string; bookable?: boolean; category?: string };
export type DemoOrder = { id: number; name: string; total: number; lines: { id: string; quantity: number }[]; pickup?: string; comment?: string; status: "accepted" | "ready" | "completed" | "cancelled"; paid: boolean };
export type DemoBooking = { id: number; time: string; name: string; total: number; paid: boolean; done: boolean; cancelled?: boolean };

const retailItems: DemoItem[] = [
  { id: "thermo", name: "Термокружка", detail: "450 мл · графит", price: 1290 },
  { id: "bag", name: "Сумка для покупок", detail: "Плотный хлопок", price: 890 },
  { id: "bottle", name: "Бутылка для воды", detail: "600 мл · сталь", price: 1090 },
];
const beautyItems: DemoItem[] = [
  { id: "cut", name: "Стрижка и укладка", detail: "60 минут · мастер Анна", price: 2400 },
  { id: "brows", name: "Оформление бровей", detail: "30 минут · мастер Ольга", price: 1400 },
  { id: "care", name: "Уход для волос", detail: "45 минут · мастер Анна", price: 1900 },
];
const cafeItems: DemoItem[] = [
  { id: "cap", name: "Капучино", detail: "300 мл · кофейня на углу", price: 250 },
  { id: "croissant", name: "Миндальный круассан", detail: "120 г · своя выпечка", price: 320 },
  { id: "bowl", name: "Боул с курицей", detail: "340 г · до 16:00", price: 520 },
  { id: "filter", name: "Фильтр-кофе", detail: "250 мл · зерно дня", price: 210 },
  { id: "cheesecake", name: "Лимонный чизкейк", detail: "130 г · песочная основа", price: 360 },
  { id: "toast", name: "Тост с грибами", detail: "220 г · на закваске", price: 430 },
  { id: "tea", name: "Облепиховый чай", detail: "350 мл · с имбирём", price: 290 },
  { id: "granola", name: "Гранола с ягодами", detail: "180 г · с йогуртом", price: 390 },
];

export const demoPresets = {
  retail: { title: "Тёплый склад", description: "Выберите товары и заберите заказ в магазине.", items: retailItems, bookingName: "Визит в магазин" },
  beauty: { title: "Студия Линия", description: "Выберите услугу, мастера и свободное время.", items: beautyItems, bookingName: "Стрижка и укладка" },
  cafe: { title: "Мука и кофе", description: "Закажите заранее или забронируйте столик.", items: cafeItems, bookingName: "Столик на двоих" },
} satisfies Record<PresetId, { title: string; description: string; items: DemoItem[]; bookingName: string }>;

export function demoCart(items: DemoItem[], quantities: Record<string, number>) {
  return items.flatMap(item => {
    const quantity = Math.min(quantities[item.id] ?? 0, previewQuantityLimit(item));
    return quantity > 0 ? [{ ...item, quantity }] : [];
  });
}

export function previewQuantityLimit({ stock }: DemoItem) { return Math.min(stock ?? 20, 20); }

const rubles = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 2 });
export function formatDemoPrice(price: number) { return `${rubles.format(price)} ₽`; }

export const demoOrderStatus = { accepted: "Принят", ready: "Готов к выдаче", completed: "Выдан", cancelled: "Отменён" } as const;
export const demoTimes = ["10:30", "12:30", "14:00", "16:30"];
