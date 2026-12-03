"use client";

import { useRef, useState, useSyncExternalStore, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { BarChart3, CalendarDays, Coffee, CreditCard, Link2, MessageSquare, Package, ReceiptText, Scissors, ShoppingCart, Store } from "lucide-react";
import { Button } from "@/components/ui/button";
import { describeApiError } from "@/lib/api/errors";
import { createModuleProject, installModuleProject, moduleProjectQueryKey } from "@/lib/api/max-module-projects";
import {
  compileComposition, integrations, modules, presets, restoreComposition, selectionForPreset,
  type ComposerSelection, type IntegrationId, type ModuleId,
} from "@/lib/max-composer";
import { MaxModulePreview } from "./MaxModulePreview";
import { MaxStudioHeader } from "./MaxStudioHeader";
import { MaxStudioTabs } from "./MaxStudioTabs";
import styles from "./max-module-composer.module.css";

const presetIcons = { retail: Store, beauty: Scissors, cafe: Coffee };
const moduleIcons = { catalog: Package, cart: ShoppingCart, orders: ReceiptText, booking: CalendarDays,
  payments: CreditCard, analytics: BarChart3, assistant: MessageSquare };
const subscribeToStorage = (listener: () => void) => {
  window.addEventListener("storage", listener);
  return () => window.removeEventListener("storage", listener);
};
const initialStorage = () => null;

function toggled<T>(items: T[], id: T, enabled: boolean) {
  return enabled ? [...items, id] : items.filter(item => item !== id);
}

export function MaxModuleComposer({ email, ownerKey }: { email: string; ownerKey: string }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const [draft, setDraft] = useState<ComposerSelection | null>(null);
  const [message, setMessage] = useState("");
  const intent = useRef<{ signature: string; id: string } | null>(null);
  const storageKey = `yleum:module-composer:v1:${ownerKey}`;
  const intentKey = `${storageKey}:create`;
  const cached = useSyncExternalStore(subscribeToStorage, () => {
    try { return window.localStorage.getItem(storageKey); } catch { return null; }
  }, initialStorage);
  const selection = draft ?? restoreComposition(cached) ?? selectionForPreset(presets[0]);
  const composition = compileComposition(selection);

  function apply(next: ComposerSelection) {
    setDraft(next);
    setMessage("");
    try { window.localStorage.setItem(storageKey, JSON.stringify(next)); } catch { /* Optional local draft. */ }
  }

  function updateModule(id: ModuleId, enabled: boolean) {
    apply({ ...selection, modules: toggled(selection.modules, id, enabled) });
  }

  function updateIntegration(id: IntegrationId, enabled: boolean) {
    apply({ ...selection, integrations: toggled(selection.integrations, id, enabled) });
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (creating || !name.trim() || !composition.selectedModules.length || composition.warnings.length) return;
    const title = name.trim();
    const packageSelection: ComposerSelection = {
      preset: selection.preset,
      modules: composition.selectedModules.map(module => module.id),
      integrations: composition.selectedIntegrations.map(integration => integration.id),
    };
    const signature = JSON.stringify([title, packageSelection]);
    if (!intent.current) {
      try {
        const saved = JSON.parse(window.sessionStorage.getItem(intentKey) ?? "null");
        if (saved?.signature === signature && typeof saved.id === "string" &&
            /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(saved.id)) {
          intent.current = { signature, id: saved.id };
        }
      } catch { /* The in-memory receipt is sufficient when storage is disabled. */ }
    }
    const id = intent.current?.signature === signature ? intent.current.id : crypto.randomUUID();
    intent.current = { signature, id };
    try { window.sessionStorage.setItem(intentKey, JSON.stringify(intent.current)); } catch {}
    setMessage("");
    setCreating(true);
    try {
      const project = await createModuleProject({
        name: title, request_id: id, composition: packageSelection,
      });
      const installed = await installModuleProject(project.id).catch(() => undefined);
      if (installed) queryClient.setQueryData(moduleProjectQueryKey(project.id), installed);
      router.push(`/max/modules/${encodeURIComponent(project.id)}`);
      try { window.sessionStorage.removeItem(intentKey); } catch {}
    } catch (error) {
      setMessage(describeApiError(error, "Не удалось создать проект. Попробуйте ещё раз."));
      setCreating(false);
    }
  }

  return <div data-max-studio className="max-studio-workspace">
    <MaxStudioHeader email={email} showLearning={false} />
    <main className="max-projects-main">
      <div className={`max-projects-content ${styles.workspace}`}>
        <MaxStudioTabs active="modules" />
        <header className={styles.heading}>
          <div><h1>Сборка из модулей</h1><p>Выберите сценарий бизнеса и проверьте, как он работает для клиента, сотрудника и администратора.</p></div>
          <form onSubmit={create} className={styles.save}>
            <label htmlFor="module-project-name">Название приложения</label>
            <div className={styles.createRow}>
              <input id="module-project-name" value={name} onChange={event => setName(event.target.value)} required maxLength={100} disabled={creating} />
              <Button type="submit" disabled={creating || !name.trim() || !composition.selectedModules.length || composition.warnings.length > 0}>
                {creating ? "Создаём…" : "Собрать приложение"}
              </Button>
            </div>
            {message && <small role="status">{message}</small>}
          </form>
        </header>
        <div className={styles.layout}>
          <section aria-labelledby="preset-title" className={styles.presets}>
            <h2 id="preset-title">Для какого бизнеса?</h2>
            <div className={styles.presetList} role="group" aria-label="Пресет приложения">
              {presets.map(preset => {
                const Icon = presetIcons[preset.id];
                return <button key={preset.id} type="button" aria-pressed={preset.id === selection.preset}
                  onClick={() => { if (preset.id !== selection.preset) apply(selectionForPreset(preset)); }}>
                  <Icon aria-hidden="true" /><strong>{preset.name}</strong><small>{preset.summary}</small>
                </button>;
              })}
            </div>
          </section>
          <MaxModulePreview key={selection.preset} preset={selection.preset} composition={composition} />
          <div className={styles.configuration}>
            <section aria-labelledby="composer-modules-title" className={styles.settings}>
              <header><h2 id="composer-modules-title">Модули</h2><span>{composition.selectedModules.length} из {modules.length}</span></header>
              {composition.warnings.length > 0 && <p className={styles.warning} role="status">{composition.warnings.join(" ")}</p>}
              <div className={styles.settingsList}>{modules.map(module => {
                const Icon = moduleIcons[module.id];
                const requiredBy = composition.requiredBy.get(module.id);
                return <label key={module.id} className={styles.setting}>
                  <Icon aria-hidden="true" />
                  <span><strong>{module.name}</strong><small>{module.summary}</small>
                    {requiredBy && <small className={styles.depends}>Нужен для {Array.from(requiredBy).join(", ")}</small>}</span>
                  <input type="checkbox" aria-label={module.name} checked={Boolean(requiredBy) || selection.modules.includes(module.id)}
                    disabled={Boolean(requiredBy)} onChange={event => updateModule(module.id, event.target.checked)} />
                </label>;
              })}</div>
            </section>
            <section aria-labelledby="composer-integrations-title" className={styles.settings}>
              <header><h2 id="composer-integrations-title">Интеграции</h2>{composition.selectedIntegrations.length > 0 && (
                <span>Выбрано {composition.selectedIntegrations.length}</span>)}</header>
              <p>Сервисы добавятся в сборку. Подключить аккаунты можно в кабинете проекта.</p>
              <div className={styles.settingsList}>{integrations.map(integration => <label key={integration.id} className={styles.setting}>
                <Link2 aria-hidden="true" /><span><strong>{integration.name}</strong><small>{integration.summary}</small></span>
                <input type="checkbox" aria-label={integration.name} checked={selection.integrations.includes(integration.id)}
                  onChange={event => updateIntegration(integration.id, event.target.checked)} />
              </label>)}</div>
            </section>
          </div>
        </div>
      </div>
    </main>
  </div>;
}
