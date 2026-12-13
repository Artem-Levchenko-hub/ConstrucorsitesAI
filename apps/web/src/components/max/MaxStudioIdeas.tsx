import Link from "next/link";
import { ArrowRight, Coffee, Scissors, ShoppingBag, Store } from "lucide-react";
import { modules, presets, type PresetId } from "@/lib/max-composer";

const presetIcons = { retail: Store, beauty: Scissors, cafe: Coffee };

export function ModulePresetIcon({ preset, className }: { preset: PresetId; className?: string }) {
  const Icon = presetIcons[preset];
  return <Icon className={className} aria-hidden="true" />;
}

export function MaxStudioIdeas() {
  return <section className="max-studio-ideas" aria-labelledby="max-ideas-heading">
    <header>
      <h2 id="max-ideas-heading">Готовые решения</h2>
      <p>Выберите набор модулей для своего бизнеса</p>
    </header>
    <div className="max-studio-ideas-grid" oai-annotation-container="">
      {presets.map(preset => <Link key={preset.id} href={`/max/modules?preset=${preset.id}`} className="max-studio-idea" oai-annotatable={preset.name}>
        <span className="max-studio-idea-icon"><ModulePresetIcon preset={preset.id} className="size-4" /></span>
        <span className="max-studio-idea-copy">
          <span className="max-studio-idea-title">{preset.name}</span>
          <span className="max-studio-idea-text">{modules.filter(module => preset.recommended.includes(module.id)).map(module => module.name).join(" · ")}</span>
        </span>
        <span className="max-studio-idea-go">Собрать из модулей <ArrowRight className="size-3.5" aria-hidden="true" /></span>
      </Link>)}
    </div>
  </section>;
}

export type MaxStudioIdea = {
  key: string;
  title: string;
  audience: string;
  idea: string;
  primaryAction: string;
  appType: "loyalty" | "catalog" | "booking";
  icon: typeof Coffee;
};

const MAX_STUDIO_IDEAS: MaxStudioIdea[] = [
  {
    key: "coffee",
    title: "Кофейня",
    audience: "Постоянные гости кофейни",
    idea: "Меню с ценами, предзаказ к выдаче и баллы за каждую покупку. Гость выбирает напиток, оплачивает и забирает без очереди.",
    primaryAction: "Заказать кофе к выдаче",
    appType: "loyalty",
    icon: Coffee,
  },
  {
    key: "barber",
    title: "Барбершоп",
    audience: "Клиенты барбершопа",
    idea: "Онлайн-запись к мастеру: услуги с ценами и длительностью, свободное время на неделю вперёд, напоминание в боте.",
    primaryAction: "Записаться к мастеру",
    appType: "booking",
    icon: Scissors,
  },
  {
    key: "shop",
    title: "Магазин",
    audience: "Покупатели магазина",
    idea: "Каталог товаров с фото, размерами и наличием, избранное и оформление заказа с доставкой или самовывозом.",
    primaryAction: "Оформить заказ",
    appType: "catalog",
    icon: ShoppingBag,
  },
];

export function MaxAgentIdeas({ onPick, disabled }: { onPick: (idea: MaxStudioIdea) => void; disabled: boolean }) {
  return (
    <section className="max-studio-ideas" aria-labelledby="max-ideas-heading">
      <header>
        <h2 id="max-ideas-heading">Идеи для старта</h2>
        <p>Выберите описание, дополните его и создайте своё приложение</p>
      </header>
      <div className="max-studio-ideas-grid">
        {MAX_STUDIO_IDEAS.map(idea => {
          const Icon = idea.icon;
          return (
            <button key={idea.key} type="button" disabled={disabled} data-idea={idea.key} className="max-studio-idea" onClick={() => onPick(idea)}>
              <span className="max-studio-idea-icon" aria-hidden="true"><Icon className="size-4" /></span>
              <span className="max-studio-idea-copy">
                <span className="max-studio-idea-title">{idea.title}</span>
                <span className="max-studio-idea-text">{idea.idea}</span>
                <span className="max-studio-idea-action">{idea.primaryAction}</span>
              </span>
              <span className="max-studio-idea-go" aria-hidden="true"><span>Использовать описание</span><ArrowRight className="size-3.5" /></span>
            </button>
          );
        })}
      </div>
    </section>
  );
}
