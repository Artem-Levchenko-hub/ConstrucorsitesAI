import Link from "./StudioProjectLink";
import { ArrowRight, Coffee, Scissors, Store } from "lucide-react";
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
