from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from yleum_api.services import build_plan as build_plan_service
from yleum_api.services.max_generation_contract import (
    build_max_product_contract,
    max_completion_gap,
    max_source_completion_gap,
    normalize_max_globals_css,
    requested_max_capabilities,
    unsafe_max_backend_paths,
)

COMPLEX_BRIEF = """
ИИ тренер следит за сном и питанием, показывает статистику тренировок с графиком.
Нужны профиль пользователя, история действий, уведомления, loading/empty/error/retry.
"""

WIZARD_INFRASTRUCTURE = (
    "Используй готовую обвязку MAX Bridge, серверную проверку initData, "
    "MAX-профиль пользователя и webhook бота из шаблона. "
    "Не добавляй отдельную регистрацию или вход по email."
)


def test_wizard_infrastructure_does_not_request_a_product_profile() -> None:
    brief = "Нужные возможности: История действий.\n" + WIZARD_INFRASTRUCTURE
    assert [key for key, _, _ in requested_max_capabilities(brief)] == ["history"]


def test_explicit_profile_survives_wizard_infrastructure() -> None:
    brief = "Нужные возможности: Профиль пользователя.\n" + WIZARD_INFRASTRUCTURE
    assert [key for key, _, _ in requested_max_capabilities(brief)] == ["profile"]


def test_wizard_management_metadata_is_not_a_visitor_ui_requirement() -> None:
    brief = (
        "Что должно делать приложение: справка о рабочем времени.\n"
        "Управление в Yleum: Каталог, Заявки. Подключи штатные бизнес-модули "
        "из .omnia/management.json; данные меняются обычными формами без генерации. "
        "Профиль, настройки и статистика доступны каждому приложению. "
        "Личные данные пользователей не превращай в общий реестр владельца."
    )
    assert requested_max_capabilities(brief) == []
    actual_requirements = "Нужные возможности: Каталог и профиль пользователя.\n" + brief
    assert {key for key, _, _ in requested_max_capabilities(actual_requirements)} == {
        "catalog", "profile",
    }


def _crm_product_files() -> dict[str, str]:
    return {
        "src/app/page.tsx": (
            'import { MyLeads } from "@/components/MyLeads";\n'
            'import { CreateLead } from "@/components/CreateLead";\n'
            "export default function Page(){ return <main><h1>Заявка в amoCRM</h1>"
            "<CreateLead/><MyLeads/></main>; }"
        ),
        "src/components/MyLeads.tsx": (
            'import { getYleumLeads } from "@/lib/omnia/integration-client";\n'
            "async function load(){ const result = await getYleumLeads(); "
            "return result.items; }\n"
            "export function MyLeads({items}){ return <section><h2>Мои заявки</h2>"
            "{items.map(item => <p key={item.id}>{item.status_name}</p>)}"
            "<button onClick={load}>Обновить</button></section>; }"
        ),
        "src/components/CreateLead.tsx": (
            'import { createYleumLead } from "@/lib/omnia/integration-client";\n'
            "async function submit(){ return await createYleumLead({"
            'name: "QA", phone: "0000000000", idempotency_key: "qa"}); }\n'
            "export function CreateLead(){ return <form><button onClick={submit}>"
            "Отправить заявку</button></form>; }"
        ),
    }


def _portable_crm_files() -> dict[str, str]:
    return {
        **_crm_product_files(),
        ".omnia/cell.json": json.dumps({
            "version": 1,
            "tasks": [{"name": "final-test", "role": "full_build", "argv": ["pnpm", "test"]}],
            "services": [{"name": "web", "argv": ["pnpm", "start"]}],
            "routes": [{"path": "/", "service": "web", "port": 3000}],
        }),
    }


def test_portable_crm_history_passes_the_actual_finalization_path() -> None:
    brief = "Нужные возможности: История действий.\n" + WIZARD_INFRASTRUCTURE
    assert max_source_completion_gap(brief, _portable_crm_files(), portable=True) is None
    assert "профиль пользователя" in str(max_source_completion_gap(
        "История заявок и профиль пользователя.\n" + WIZARD_INFRASTRUCTURE,
        _portable_crm_files(), portable=True,
    ))


@pytest.mark.parametrize("legacy_sql", [None, "", "-- obsolete core SQL"])
def test_portable_compatibility_schema_does_not_require_legacy_core_sql(
    legacy_sql: str | None,
) -> None:
    files = _portable_crm_files()
    files["src/lib/db/schema.ts"] = 'export const maxUsers = pgTable("max_users", {});'
    files["drizzle/0100_product.sql"] = "CREATE TABLE product_records (subject text);"
    if legacy_sql is not None:
        files["drizzle/0000_max_core.sql"] = legacy_sql
        files["drizzle/0001_business_core.sql"] = legacy_sql

    assert max_source_completion_gap("История заявок.", files, portable=True) is None
    # The same declaration still requires its physical tables in a legacy app.
    legacy_gap = max_source_completion_gap("История заявок.", files, portable=False)
    assert legacy_gap is not None and "drizzle/0000_max_core.sql" in legacy_gap


def test_portable_starter_exception_does_not_accept_a_missing_product_screen() -> None:
    files = _portable_crm_files()
    files["src/lib/db/schema.ts"] = 'export const maxUsers = pgTable("max_users", {});'
    files.pop("src/app/page.tsx")
    files["src/app/layout.tsx"] = "export default function Layout({children}) { return children; }"

    gap = max_source_completion_gap("История заявок.", files, portable=True)

    assert gap is not None and "src/app/page.tsx" in gap


def test_portable_next_draft_with_helpers_but_no_root_screen_is_incomplete() -> None:
    files = _portable_crm_files()
    page = files.pop("src/app/page.tsx")
    files["src/app/layout.tsx"] = "export default function Layout({children}) { return children; }"
    gap = max_source_completion_gap("Покажи историю заявок.", files, portable=True)
    assert gap is not None and "src/app/page.tsx" in gap
    files["src/app/(product)/page.tsx"] = page
    assert max_source_completion_gap("Покажи историю заявок.", files, portable=True) is None


@pytest.mark.parametrize(("path", "source"), [
    ("src/components/Scratch.tsx", "export const scratch = 'Unwired product search';"),
    ("src/app/page.tsx", "// Search will be implemented in a later change."),
    ("src/app/page.tsx", "/* Search will be implemented in a later change. */"),
    ("src/app/page.tsx", "import type { Search } from '../components/SearchSchema';"),
    ("src/app/page.tsx", "import { Search } from '../components/SearchSchema';"),
    ("src/app/api/products/route.ts", "export const GET = () => Response.json({search: []});"),
])
def test_portable_ui_capability_requires_reachable_source(path: str, source: str) -> None:
    files = {
        ".omnia/cell.json": _portable_crm_files()[".omnia/cell.json"],
        "src/app/page.tsx": "export default function Page() { return <main>Products</main>; }",
        "src/components/SearchSchema.ts": "export const Search = 'unused runtime search';",
    }
    files[path] = files.get(path, "") + "\n" + source

    gap = max_source_completion_gap("Add product search.", files, portable=True)

    assert gap is not None and "поиск" in gap


def test_portable_ui_capability_can_be_implemented_through_an_alias_and_barrel() -> None:
    files = {
        ".omnia/cell.json": _portable_crm_files()[".omnia/cell.json"],
        "src/app/(product)/page.tsx": (
            'import { Products } from "@/features/products";\n'
            "export default function Page() { return <Products />; }"
        ),
        "src/features/products/index.ts": 'export { Products } from "./Products";',
        "src/features/products/Products.tsx": (
            "'use client';\nimport { useState } from 'react';\n"
            "export function Products() {\n"
            "const [query, setQuery] = useState('');\n"
            "const shown = ['Bags', 'Rings'].filter(item => item.toLowerCase().includes(query));\n"
            "return <section><input aria-label='Поиск' value={query} "
            "onChange={event => setQuery(event.target.value)} />{shown.join(', ')}</section>; }"
        ),
    }

    assert max_source_completion_gap("Add product search.", files, portable=True) is None


def test_portable_unreachable_managed_sdk_call_does_not_prove_history() -> None:
    files = _portable_crm_files()
    files["src/app/page.tsx"] = "export default function Page() { return <main>CRM</main>; }"

    gap = max_source_completion_gap("Покажи историю заявок.", files, portable=True)

    assert gap is not None and "история действий" in gap


def test_portable_direct_python_service_checks_its_entrypoint_for_capabilities() -> None:
    manifest = json.loads(_portable_crm_files()[".omnia/cell.json"])
    manifest["services"][0]["argv"] = ["python3", "server.py"]
    files = {
        ".omnia/cell.json": json.dumps(manifest),
        "server.py": '# search page planned\nfrom http.server import HTTPServer\n',
        "unused.py": 'SEARCH_LABEL = "The product search control is in another module"',
    }

    assert "поиск" in str(max_source_completion_gap("Add search.", files, portable=True))
    files["server.py"] += 'from screens import page\n'
    files["screens.py"] = 'page = \'<input type="search" aria-label="Search">\'\n'

    assert max_source_completion_gap("Add search.", files, portable=True) is None


@pytest.mark.parametrize("portable", [False, True])
def test_api_only_source_requires_actual_endpoint_and_accepts_technical_root(portable):
    files = {
        ".omnia/cell.json": _portable_crm_files()[".omnia/cell.json"],
        "src/app/layout.tsx": "export default function Layout({children}) { return children; }",
        "src/app/page.tsx": "export default function Page(){ return 'Service'; }",
        "src/app/api/yleum-readiness/route.ts": "export const GET = () => new Response('ok')",
    }
    request = "API-only: provide an authenticated read-only statistics endpoint."
    assert "API route" in str(max_source_completion_gap(request, files, portable=portable))
    files["src/app/api/stats/route.ts"] = (
        "import { getMaxUser } from '@/lib/max/session';\n"
        "export async function GET(){ const actor = await getMaxUser();"
        "return actor ? Response.json({ total: 0 }) : new Response(null, {status: 401}); }"
    )
    assert max_source_completion_gap(request, files, portable=portable) is None


@pytest.mark.parametrize("portable", [False, True])
def test_max_build_plan_checks_the_requested_api_path_and_method(portable: bool) -> None:
    files = {
        ".omnia/cell.json": _portable_crm_files()[".omnia/cell.json"],
        "src/app/page.tsx": (
            "export default function Page() { return <main>Currency rates</main>; }"
        ),
        "src/app/api/revisions/route.ts": "export const GET = () => Response.json({items: []});",
        "src/app/(product)/api/exchange-rates/[id]/route.ts": (
            "// export function PATCH() {}\n"
            "export const GET = () => Response.json({rate: null});"
        ),
    }
    request = (
        "API-only: implement GET /api/exchange-rates and PATCH /api/exchange-rates/[id]. "
        "Do not add POST /api/billing."
    )

    gap = max_source_completion_gap(request, files, portable=portable)

    assert gap is not None and "GET /api/exchange-rates" in gap
    assert "PATCH /api/exchange-rates/[id]" in gap
    assert "POST /api/billing" not in gap
    files["src/app/api/exchange-rates/route.ts"] = (
        "export const GET = () => Response.json({items: []});"
    )
    files["src/app/(product)/api/exchange-rates/[id]/route.ts"] += (
        "\nasync function updateRate() { return Response.json({ok: true}); }\n"
        "export { updateRate as PATCH };"
    )

    assert max_source_completion_gap(request, files, portable=portable) is None


def test_max_build_plan_does_not_turn_analysis_into_an_edit() -> None:
    files = {
        ".omnia/cell.json": _portable_crm_files()[".omnia/cell.json"],
        "src/app/page.tsx": (
            "export default function Page() { return <main>Currency rates</main>; }"
        ),
    }

    assert max_source_completion_gap(
        "Review GET /api/exchange-rates. Do not change anything.", files, portable=True,
    ) is None


def test_max_build_plan_does_not_require_a_reviewed_endpoint_in_a_mixed_edit() -> None:
    files = {
        ".omnia/cell.json": _portable_crm_files()[".omnia/cell.json"],
        "app/page.jsx": "export default function Page() { return <main>Rates</main>; }",
        "app/api/exchange-rates.json/route.js": (
            "export function GET() { return Response.json({rates: []}); }"
        ),
    }
    request = "Review POST /api/archive and implement GET /api/exchange-rates.json."

    assert max_source_completion_gap(request, files, portable=True) is None
    del files["app/api/exchange-rates.json/route.js"]
    gap = max_source_completion_gap(request, files, portable=True)
    assert gap is not None and "GET /api/exchange-rates.json" in gap
    assert "POST /api/archive" not in gap


def test_max_build_plan_option_disables_the_source_gate(monkeypatch) -> None:
    monkeypatch.setattr(
        build_plan_service, "get_settings", lambda: SimpleNamespace(use_build_plan=False),
    )
    files = {
        ".omnia/cell.json": _portable_crm_files()[".omnia/cell.json"],
        "src/app/page.tsx": "export default function Page() { return <main>Rates</main>; }",
    }

    assert max_source_completion_gap(
        "Implement GET /api/exchange-rates.", files, portable=True,
    ) is None


def _portable_coffee_files() -> dict[str, str]:
    return {
        **_portable_crm_files(),
        "src/app/page.tsx": (
            'import { CoffeeApp } from "@/components/CoffeeApp";\n'
            "export default function Page() { return <CoffeeApp />; }"
        ),
        "src/components/CoffeeApp.tsx": (
            'import "./coffee.css";\n'
            'export function CoffeeApp() { return <main className="cf-main">'
            '<header className="cf-header"><h1 className={"cf-title"}>Кофейня</h1></header>'
            '<article className="cf-card"><button className="cf-btn">Заказать</button>'
            "</article></main>; }"
        ),
        "src/components/coffee.css": (
            ".qa-main { display: grid; }\n"
            ".qa-header, .qa-card { background: #efebe5; }\n"
            ".qa-card > .qa-btn:hover { color: brown; }\n"
            ".qa-banner { font-size: 2rem; }"
        ),
    }


@pytest.mark.parametrize("primary_action_only", [False, True])
def test_portable_finalization_reports_disconnected_component_styles(
    primary_action_only: bool,
) -> None:
    files = _portable_coffee_files()
    files["package.json"] = json.dumps({
        "scripts": {"build": "next build", "test": "node --test tests/first-use.test.mjs"},
        "dependencies": {"next": "15.5.24"},
    })
    files["tests/first-use.test.mjs"] = (
        "test('order coffee', async () => exerciseFirstUse(journey));"
    )
    gap = max_source_completion_gap(
        "Меню кофейни", files, portable=True, primary_action_only=primary_action_only,
    )

    assert gap is not None
    assert "src/components/CoffeeApp.tsx" in gap
    assert "src/components/coffee.css" in gap
    assert ".cf-title" in gap
    assert ".qa-*" in gap

    files["src/components/coffee.css"] += "\n.cf-main { display: grid; }"
    assert max_source_completion_gap(
        "Меню кофейни", files, portable=True, primary_action_only=primary_action_only,
    ) is None


@pytest.mark.parametrize("stylesheet", [
    ".cf-main { display: grid; }",
    "@media (width > 400px) { .layout { & .cf-title { color: brown; } } }",
    r".\63 f-title { font-size: 2rem; }",
    '[class~="cf-title"] { font-size: 2rem; }',
    '[class^="cf-"] { font-size: 2rem; }',
    '[class*="cf-"] { font-size: 2rem; }',
    "@utility cf-* { color: brown; }",
])
def test_portable_styles_can_be_defined_outside_the_component_stylesheet(stylesheet: str) -> None:
    files = {
        **_portable_coffee_files(),
        "src/app/layout.tsx": (
            'import "./globals.css"; export default function Layout({children}) '
            "{ return <html><body>{children}</body></html>; }"
        ),
        "src/app/globals.css": stylesheet,
    }

    assert max_source_completion_gap("Меню кофейни", files, portable=True) is None


@pytest.mark.parametrize(("path", "source"), [
    ("src/components/orphan.css", ".cf-main { display: grid; }"),
    ("src/app/globals.css", "/* .cf-main { display: grid; } */"),
    ("src/app/globals.css", 'body::after { content: ".cf-main"; }'),
    ("src/components/CoffeeApp.tsx", 'function read() { document.querySelector(".cf-main"); }'),
])
def test_unloaded_or_non_style_class_references_do_not_hide_disconnected_styles(
    path: str, source: str,
) -> None:
    files = _portable_coffee_files()
    files["src/app/layout.tsx"] = (
        'import "./globals.css"; export default function Layout({children}) '
        "{ return <html><body>{children}</body></html>; }"
    )
    files["src/app/globals.css"] = ""
    files[path] = files.get(path, "") + "\n" + source

    gap = max_source_completion_gap("Меню кофейни", files, portable=True)

    assert gap is not None and ".cf-*" in gap


@pytest.mark.parametrize("import_retained", [False, True])
def test_unrendered_component_styles_do_not_block_the_home_route(import_retained: bool) -> None:
    files = _portable_coffee_files()
    files["src/app/page.tsx"] = (
        ('import { CoffeeApp } from "../components/CoffeeApp";\n' if import_retained else "")
        + "export default function Page() { return <main>Справка</main>; }"
    )

    assert max_source_completion_gap("Справка", files, portable=True) is None


def test_home_route_can_keep_legacy_class_hooks_on_styled_elements() -> None:
    files = _portable_coffee_files()
    path = "src/components/CoffeeApp.tsx"
    files[path] = re.sub(r'"cf-([a-z-]+)"', r'"cf-\1 qa-\1"', files[path])

    assert max_source_completion_gap("Меню кофейни", files, portable=True) is None


@pytest.mark.parametrize(("rule", "expects_gap"), [
    (".cf-main { color: brown; }", True),
    (".label :global(.cf-main) { color: brown; }", False),
])
def test_only_global_css_module_rules_may_style_raw_class_names(
    rule: str, expects_gap: bool,
) -> None:
    files = _portable_coffee_files()
    path = "src/components/CoffeeApp.tsx"
    files[path] = 'import labels from "./labels.module.css";\n' + files[path].replace(
        "Кофейня</h1>", 'Кофейня<span className={labels.label}>Меню</span></h1>',
    )
    files["src/components/labels.module.css"] = ".label { font-size: 1rem; }\n" + rule

    gap = max_source_completion_gap("Меню кофейни", files, portable=True)

    assert (gap is not None) is expects_gap


@pytest.mark.parametrize("body", [
    'function CoffeeApp() { return <main>Меню</main>; } return <CoffeeApp />;',
    'if (process.env.LOCAL_MENU) return <main>Меню</main>; return <CoffeeApp />;',
])
def test_ambiguous_home_render_does_not_reject_imported_styles(body: str) -> None:
    files = _portable_coffee_files()
    files["src/app/page.tsx"] = (
        'import { CoffeeApp } from "@/components/CoffeeApp";'
        f"export default function Page() {{ {body} }}"
    )

    assert max_source_completion_gap("Меню кофейни", files, portable=True) is None


def test_early_component_return_does_not_reject_unreachable_markup() -> None:
    files = _portable_coffee_files()
    path = "src/components/CoffeeApp.tsx"
    files[path] = files[path].replace(
        "function CoffeeApp() { return",
        'function CoffeeApp() { if (true) return <main style={{color: "brown"}}>Меню</main>; '
        "return",
    )

    assert max_source_completion_gap("Меню кофейни", files, portable=True) is None


@pytest.mark.parametrize(("specifier", "entrypoint"), [
    ("@/styles", "src/styles/index.ts"),
    ("../styles", "src/styles/index.js"),
])
def test_home_route_can_load_styles_from_directory_import(specifier: str, entrypoint: str) -> None:
    files = _portable_coffee_files()
    files["src/app/layout.tsx"] = (
        f'import "{specifier}"; export default function Layout({{children}}) '
        "{ return <html><body>{children}</body></html>; }"
    )
    files[entrypoint] = 'import "./shared.css";'
    files["src/styles/shared.css"] = ".cf-main { display: grid; }"

    assert max_source_completion_gap("Меню кофейни", files, portable=True) is None


def test_unresolved_local_style_dependency_leaves_coverage_unknown() -> None:
    files = _portable_coffee_files()
    path = "src/components/CoffeeApp.tsx"
    files[path] = 'import "@/additional-styles";\n' + files[path]

    assert max_source_completion_gap("Меню кофейни", files, portable=True) is None


def test_home_route_can_style_elements_through_type_selectors() -> None:
    files = _portable_coffee_files()
    files["src/components/coffee.css"] += (
        "\nmain, article { display: grid; }"
        "\nheader, h1, button { font-weight: 700; color: brown; }"
    )

    assert max_source_completion_gap("Меню кофейни", files, portable=True) is None


def test_large_transitive_script_does_not_enter_the_stylesheet_analysis() -> None:
    files = _portable_coffee_files()
    path = "src/components/CoffeeApp.tsx"
    files[path] = 'import "./menu";\n' + files[path]
    files["src/components/menu.ts"] = "export {};\n" + "void 0;\n" * 10_000

    assert max_source_completion_gap("Меню кофейни", files, portable=True) is None


def test_many_loaded_attribute_rules_leave_style_coverage_undetermined() -> None:
    files = _portable_coffee_files()
    path = "src/components/CoffeeApp.tsx"
    files[path] = files[path].replace(
        "</main>", '<p className="cf-main">Меню</p>' * 512 + "</main>",
    )
    files["src/components/coffee.css"] += "\n".join(
        f'[class*="variant-{index}"] {{ color: brown; }}' for index in range(2_000)
    )

    assert max_source_completion_gap("Меню кофейни", files, portable=True) is None


@pytest.mark.parametrize(("tsx", "more_files"), [
    (
        'import "./coffee.css"; import styles from "./coffee.module.css"; '
        'export function CoffeeApp() { return <main className={styles["cf-main"]}>'
        '<header className={styles["cf-header"]}>Кофейня</header>'
        '<article className={styles["cf-card"]}>Меню</article></main>; }',
        {"src/components/coffee.module.css": ".cf-main { display: grid; }"},
    ),
    (
        'import "./coffee.css"; export function CoffeeApp() {'
        'return <main className="flex bg-stone-100 p-4">'
        '<h1 className="text-xl font-bold">Кофейня</h1></main>; }',
        {"src/app/globals.css": '@import "tailwindcss";'},
    ),
    (
        'import "./coffee.css"; export function CoffeeApp() {'
        'return <main className="cf-main" style={{display: "grid"}}>'
        '<header className="cf-header" style={{padding: 16}}>Кофейня</header>'
        '<article className="cf-card" style={{color: "brown"}}>Меню</article>'
        '<button className="cf-btn" style={{color: "brown"}}>Заказать</button></main>; }',
        {},
    ),
])
def test_portable_source_accepts_other_component_styling(
    tsx: str, more_files: dict[str, str],
) -> None:
    files = {
        **_portable_coffee_files(),
        **more_files,
        "src/components/CoffeeApp.tsx": tsx,
    }

    assert max_source_completion_gap("Меню кофейни", files, portable=True) is None


def test_portable_crm_history_keeps_manifest_and_runtime_checks() -> None:
    files = _portable_crm_files()
    files.pop(".omnia/cell.json")
    assert "manifest" in str(max_source_completion_gap("История заявок", files, portable=True))
    assert "runtime_check" in str(max_completion_gap(
        "История заявок", _portable_crm_files(), {}, portable=True,
    ))


@pytest.mark.parametrize("portable", [False, True])
def test_crm_sdk_arrow_handler_before_jsx_is_a_real_call(portable: bool) -> None:
    files = _portable_crm_files() if portable else _crm_product_files()
    files["src/components/MyLeads.tsx"] = (
        'import { getYleumLeads } from "@/lib/omnia/integration-client"; '
        'export function MyLeads(){ const load = async () => { '
        'const result = await getYleumLeads(); console.log(result.items); }; '
        'return <section><button onClick={load}>Обновить</button></section>; }'
    )
    assert max_source_completion_gap("История заявок", files, portable=portable) is None


def test_crm_sdk_history_and_write_are_managed_persistence() -> None:
    brief = "Отправь заявку в amoCRM и покажи историю заявок.\n" + WIZARD_INFRASTRUCTURE
    assert max_source_completion_gap(brief, _crm_product_files()) is None


def test_crm_sdk_aliases_and_comments_between_call_tokens_are_supported() -> None:
    files = _crm_product_files()
    files["src/components/MyLeads.tsx"] = files["src/components/MyLeads.tsx"].replace(
        "import { getYleumLeads }", "import { getYleumLeads as loadLeads }"
    ).replace("await getYleumLeads()", "await loadLeads /* fetch current requests */ ()")
    assert max_source_completion_gap(
        "Отправь заявку в amoCRM и покажи историю заявок.", files
    ) is None


def test_crm_history_does_not_replace_an_explicitly_requested_profile() -> None:
    brief = "Нужны история заявок и профиль пользователя.\n" + WIZARD_INFRASTRUCTURE
    assert "профиль пользователя" in str(max_source_completion_gap(brief, _crm_product_files()))


@pytest.mark.parametrize("read_source", [
    'import { getYleumLeads } from "@/lib/omnia/integration-client";',
    'import { getYleumLeads } from "@/lib/omnia/integration-client"; // getYleumLeads()',
    'import { getYleumLeads } from "@/lib/omnia/integration-client"; '
    'const text = "getYleumLeads()";',
    'function getYleumLeads(){ return {items: []}; } getYleumLeads();',
    'import { getYleumLeads } from "./fake-crm"; getYleumLeads();',
    'import { getYleumLeads } from "@/lib/omnia/integration-client"; '
    'function MyLeads(getYleumLeads){ return getYleumLeads(); }',
    'import { getYleumLeads } from "@/lib/omnia/integration-client"; '
    'function MyLeads({getYleumLeads}){ return getYleumLeads(); }',
    'import { getYleumLeads } from "@/lib/omnia/integration-client"; '
    'const MyLeads = getYleumLeads => getYleumLeads();',
    'import { getYleumLeads } from "@/lib/omnia/integration-client"; '
    'const {getYleumLeads} = fake; getYleumLeads();',
    'import { getYleumLeads } from "@/lib/omnia/integration-client"; '
    'function MyLeads(){ function getYleumLeads(){return {items:[]}}; getYleumLeads(); }',
    'import { getYleumLeads } from "@/lib/omnia/integration-client"; '
    'const pattern = /getYleumLeads()/;',
    'import { getYleumLeads } from "@/lib/omnia/integration-client"; '
    'export function MyLeads(){ return <code>getYleumLeads()</code>; }',
])
def test_crm_sdk_history_needs_a_real_managed_call(read_source: str) -> None:
    files = _crm_product_files()
    files["src/components/MyLeads.tsx"] = read_source
    assert "история действий" in str(max_source_completion_gap("Покажи историю заявок.", files))
    portable_files = _portable_crm_files()
    portable_files["src/components/MyLeads.tsx"] = read_source
    assert "история действий" in str(max_source_completion_gap(
        "Покажи историю заявок.", portable_files, portable=True,
    ))


def test_crm_import_without_write_does_not_satisfy_persistence() -> None:
    files = _crm_product_files()
    files["src/components/CreateLead.tsx"] = (
        'import { createYleumLead } from "@/lib/omnia/integration-client";'
        'export function CreateLead(){ return <button>Отправить заявку</button>; }'
    )
    assert "authenticated write" in str(
        max_source_completion_gap("Отправь заявку в amoCRM и покажи историю заявок.", files)
    )


def test_crm_history_label_without_sdk_read_does_not_satisfy_persistence() -> None:
    files = _crm_product_files()
    files["src/components/MyLeads.tsx"] = (
        'import { getYleumLeads } from "@/lib/omnia/integration-client";'
        "export function MyLeads(){ return <section>История заявок</section>; }"
    )
    assert "authenticated read" in str(
        max_source_completion_gap("Отправь заявку в amoCRM и покажи историю заявок.", files)
    )


@pytest.mark.parametrize("brief, expected", [
    ("Склад: демонстрационные данные и интеграционные тесты.", []),
    ("Удаление товара без истории операций.", ["catalog"]),
    ("Не нужны история и питание. Нужен каталог.", ["catalog"]),
    ("История не нужна. Нужны поиск и фильтры.", ["search", "filters"]),
    ("Без истории, но с графиками.", ["statistics"]),
    ("Без истории, добавь каталог и поиск.", ["search", "catalog"]),
    ("Не нужны уведомления, нужен каталог.", ["catalog"]),
    ("Не только питание, но и история.", ["nutrition", "history"]),
    ("Нужны рацион питания и история приёмов пищи.", ["nutrition", "history"]),
])
def test_capabilities_match_explicit_words_and_respect_negation(brief, expected):
    assert [key for key, _, _ in requested_max_capabilities(brief)] == expected


@pytest.mark.parametrize("brief", [
    "Создай восстановление задач после перезапуска. Не создавай демо-записи.",
    "Не превращай приложение в фитнес или лояльность. Создай список задач.",
    "Не нужны:\n- профиль пользователя;\n- история действий;\n- лояльность.\n\n"
    "Сделай создание задач и сохранение статуса.",
    "Не превращай приложение в:\n- фитнес;\n- лояльность.\n\nСделай задачи.",
])
def test_task_brief_does_not_invent_excluded_or_technical_capabilities(brief):
    assert requested_max_capabilities(brief) == []


@pytest.mark.parametrize("brief, expected", [
    ("Не нужны:\n- история;\n- профиль.\n\nДобавь поиск.", ["search"]),
    ("Не нужны:\n- история.\n\nНо добавь историю задач.", ["history"]),
    ("Нужны:\n- история;\n- профиль пользователя.", ["history", "profile"]),
    ("Добавь сон и восстановление после тренировок.", ["workouts", "sleep"]),
    ("Добавь запись на приём и бронирование времени.", ["booking"]),
])
def test_excluded_lists_preserve_separate_positive_product_requirements(brief, expected):
    assert [key for key, _, _ in requested_max_capabilities(brief)] == expected


@pytest.mark.parametrize("brief, expected", [
    ("Сделай запись на маникюр.", ["booking"]),
    ("Нужна запись клиентов в салон.", ["booking"]),
    ("Добавь запись к психологу.", ["booking"]),
    ("Запись на диск и записи в базе данных.", []),
    ("Нужен интерфейс без лишнего шума:\n- профиль пользователя;\n- история действий.",
     ["history", "profile"]),
    ("Не нужны:\n\n- профиль;\n- история.\n\nДобавь поиск.", ["search"]),
])
def test_booking_intent_and_list_heading_boundaries(brief, expected):
    assert [key for key, _, _ in requested_max_capabilities(brief)] == expected


def test_english_appointment_surface_satisfies_explicit_booking_requirement():
    files = _complete_files()
    files["src/app/page.tsx"] = files["src/app/page.tsx"].replace("ИИ тренер", "Appointments")
    assert max_source_completion_gap("Show appointments", files) is None


@pytest.mark.parametrize("brief", [
    # Exact opening of the MAX restoration panel's adaptation request.
    "Верни экраны и функции выбранной исторической версии в новый черновик. "
    "Адаптируй её исходный код к текущей базе данных.",
    "Верни интерфейс и поведение исторической версии из приложенного системного источника.\n"
    "Это небольшое приложение личных задач. Сделай минимальное исправление текущего кода.\n"
    "Верни src/app/page.tsx точно из исторического источника, без изменения этого файла.\n"
    "Текущую реальную БД и права доступа сохрани: таблица public.tasks, id uuid, owner_id text,\n"
    "title text, done boolean, category text NOT NULL БЕЗ DEFAULT. Существующие id, владельцы,\n"
    "названия, done и категории нельзя менять или удалять. Старый интерфейс без поля категории.\n"
    "Для новых задач пользователь явно выбрал категорию «Личное»: передавай её в SQL INSERT\n"
    "как значение из серверной логики, не добавляй DEFAULT и не ослабляй NOT NULL.\n"
    "Сохрани текущий API контракт: GET /api/tasks -> {items}, POST -> {item}201,\n"
    "PATCH -> {item}200, DELETE ->204; id приходит как UUID от приложения, owner_id только\n"
    "из проверенной MAX-сессии. Сохрани настоящие чтение/запись PostgreSQL, изоляцию владельцев,\n"
    "каноническую MAX-сессию и проектный контракт данных с category. Не делай заглушек.\n"
    "Не публикуй приложение. Нужен новый проверенный черновик; исторические версии сохрани.\n",
], ids=["panel-opening", "adaptation-prompt"])
def test_historical_restoration_request_does_not_require_action_history(brief: str) -> None:
    assert "history" not in {key for key, _, _ in requested_max_capabilities(brief)}


@pytest.mark.parametrize("noun", [
    "история", "истории", "историю", "историей", "историй", "историями", "историях",
    "history", "timeline",
])
def test_explicit_history_nouns_remain_requested(noun: str) -> None:
    assert "history" in {key for key, _, _ in requested_max_capabilities(f"Добавь {noun} задач.")}


def test_historical_restore_with_explicit_task_history_keeps_requirement() -> None:
    brief = "Верни историческую версию приложения. Добавь историю задач."
    assert "history" in {key for key, _, _ in requested_max_capabilities(brief)}


COFFEE_NO_FABRICATION_BRIEF = (
    "Создай полноценный MAX mini app кофейни: каталог эспрессо 150, капучино 240 и "
    "латте 280 рублей, категории, поиск, корзина и оформление заявки без оплаты и "
    "внешних интеграций. Сохраняй корзину и заявки отдельно для каждого пользователя. "
    "Кремовый фон, тёмно-коричневый текст; мобильный интерфейс. "
    "Не выдумывай историю заказов."
)


@pytest.mark.parametrize("brief", [
    COFFEE_NO_FABRICATION_BRIEF,
    "Не выдумывай историю заказов.",
    "Не придумывай историю заявок.",
    "Do not fabricate order history.",
    "Do not invent a user history.",
])
def test_no_fabrication_instruction_does_not_require_history(brief: str) -> None:
    assert "history" not in {key for key, _, _ in requested_max_capabilities(brief)}


@pytest.mark.parametrize("brief", [
    "Покажи историю заявок.",
    "Покажи историю заявок. Не выдумывай записи.",
    "Не выдумывай историю заказов, но показывай настоящую историю заказов.",
])
def test_real_history_request_survives_no_fabrication_constraint(brief: str) -> None:
    assert "history" in {key for key, _, _ in requested_max_capabilities(brief)}


def test_portable_coffee_without_history_only_fails_when_history_is_requested() -> None:
    files = {
        ".omnia/cell.json": _portable_crm_files()[".omnia/cell.json"],
        "src/app/page.tsx": (
            "export default function Page(){ return <main><h1>Каталог кофе</h1>"
            "<input aria-label='Поиск кофе'/><button>Корзина</button></main>; }"
        ),
    }
    assert max_source_completion_gap(COFFEE_NO_FABRICATION_BRIEF, files, portable=True) is None
    assert "история действий" in str(max_source_completion_gap(
        COFFEE_NO_FABRICATION_BRIEF + " Покажи историю заявок.", files, portable=True,
    ))


def test_full_restoration_panel_prompt_does_not_invent_product_capabilities() -> None:
    panel = (
        Path(__file__).resolve().parents[2]
        / "web/src/components/max/MaxRestorationPanel.tsx"
    ).read_text(encoding="utf-8")
    prompt_array = re.search(r'const prompt = (\[[\s\S]*?\])\.join\("\\n\\n"\);', panel)
    assert prompt_array is not None
    parts = json.loads(re.sub(r",\s*]$", "]", prompt_array[1]))
    assert len(parts) == 3 and all(isinstance(part, str) for part in parts)
    assert requested_max_capabilities("\n\n".join(parts)) == []


def test_portable_completion_requires_real_service_and_runtime_with_or_without_tests():
    files = {
        ".omnia/cell.json": json.dumps(
            {
                "version": 1,
                "tasks": [{"name": "check", "role": "test", "argv": ["python3", "-m", "unittest"]}],
                "services": [{"name": "web", "argv": ["python3", "server.py"]}],
                "routes": [{"path": "/", "service": "web", "port": 8080}],
            }
        ),
        "server.py": ("from flask import Flask\napp = Flask(__name__)\n"
                      "@app.get('/')\ndef index(): return 'Python product'"),
    }
    assert max_source_completion_gap("A Python product", files, portable=True) is None
    assert "runtime_check" in max_completion_gap("A Python product", files, {}, portable=True)
    assert (
        max_completion_gap(
            "A Python product", files, {"runtime_check_after_write": 1}, portable=True
        )
        is None
    )
    assert max_source_completion_gap("A Python product", files) is not None
    manifest = json.loads(files[".omnia/cell.json"])
    manifest["tasks"] = []
    files[".omnia/cell.json"] = json.dumps(manifest)
    assert max_source_completion_gap("A Python product", files, portable=True) is None
    assert "runtime_check" in max_completion_gap("A Python product", files, {}, portable=True)
    manifest["routes"] = []
    files[".omnia/cell.json"] = json.dumps(manifest)
    assert "root HTTP route" in max_source_completion_gap("A Python product", files, portable=True)


def _complete_files() -> dict[str, str]:
    return {
        "src/app/page.tsx": (
            "import { requestYleumAI, createMaxAction, getMaxActions } "
            'from "@/lib/omnia/integration-client";\n'
            "async function load(){ return (await getMaxActions()).actions; }\n"
            'async function save(){ return createMaxAction("health_saved", {}); }\n'
            "export default function Page(){ return <main>ИИ тренер: тренировки, сон, "
            "питание, статистика, график, профиль, история, уведомления, loading, empty, "
            "error, retry</main>; }"
        ),
        "src/components/Coach.tsx": "export function Coach(){ return <button>Анализ</button>; }\n"
        + "// coach interaction state\n" * 10,
        "src/components/HealthLog.tsx": (
            "export function HealthLog(){ return <section>Сон и питание</section>; }\n"
        )
        + "// health log interaction state\n" * 10,
        "src/components/Stats.tsx": (
            "export function Stats(){ return <section>График тренировок</section>; }\n"
        )
        + "// statistics chart interaction\n" * 10,
        "src/components/Profile.tsx": (
            "export function Profile(){ return <section>Профиль и история</section>; }\n"
        )
        + "// profile history interaction\n" * 10,
    }


def test_contract_extracts_explicit_brief_and_forbids_fake_ai() -> None:
    labels = [label for _key, label, _needles in requested_max_capabilities(COMPLEX_BRIEF)]
    contract = build_max_product_contract(COMPLEX_BRIEF)

    assert "сон и восстановление" in labels
    assert "питание" in labels
    assert "уведомления" in labels
    assert "requestYleumAI" in contract
    assert "fake timers" in contract
    assert "loading, empty, error/retry" in contract
    assert "Never fabricate the current user's history" in contract
    assert "honest empty/onboarding state" in contract
    assert "getMaxActions({ limit, cursor })" in contract


def test_completion_rejects_untouched_canvas_and_thin_cosmetic_page() -> None:
    assert "no home page" in str(max_completion_gap(COMPLEX_BRIEF, {}, {})).lower()

    canvas = {"src/app/page.tsx": '<main data-testid="max-generation-canvas">Фитнес</main>'}
    assert "retired generation canvas" in str(max_completion_gap(COMPLEX_BRIEF, canvas, {}))

    thin = {
        "src/app/page.tsx": (
            "export default function Page(){return <main>ИИ тренер, тренировки, "
            "профиль, история</main>}"
        )
    }
    gap = max_completion_gap(COMPLEX_BRIEF, thin, {})
    assert gap is not None
    assert "missing" in gap.lower() or "thin" in gap.lower()


def test_css_imports_are_moved_before_tailwind_and_product_rules() -> None:
    broken = """@import "tailwindcss";

:root { color: black; }
@import url('https://fonts.example/family?a=1;2');
.card { display: grid; }
"""

    fixed = normalize_max_globals_css(broken)

    assert fixed.startswith(
        "@import url('https://fonts.example/family?a=1;2');\n@import \"tailwindcss\";"
    )
    assert fixed.index('@import "tailwindcss";') < fixed.index(":root")
    assert fixed.endswith("\n")


def test_safe_css_import_order_is_byte_stable() -> None:
    css = """@import url('https://fonts.example/family');
@import "tailwindcss";

:root { color: black; }
"""

    assert normalize_max_globals_css(css) == css


def test_legacy_tailwind_directives_activate_the_v4_compiler() -> None:
    css = """@tailwind base;
@tailwind components;
@tailwind utilities;

:root { --app-bg: white; }
.card { display: grid; }
"""

    fixed = normalize_max_globals_css(css)

    assert fixed.startswith('@import "tailwindcss";')
    assert "@tailwind " not in fixed
    assert ":root { --app-bg: white; }" in fixed
    assert ".card { display: grid; }" in fixed
    assert normalize_max_globals_css(fixed) == fixed


def test_mixed_tailwind_syntax_does_not_duplicate_the_v4_import() -> None:
    css = """@import "tailwindcss";
@tailwind utilities;
.card { display: grid; }
"""

    fixed = normalize_max_globals_css(css)

    assert fixed.count('@import "tailwindcss";') == 1
    assert "@tailwind utilities;" not in fixed
    assert ".card { display: grid; }" in fixed


def test_tailwind_examples_in_css_comments_are_preserved() -> None:
    css = """/* Previous syntax example:
@tailwind utilities;
*/
.card::before { content: "@tailwind base;"; }
"""

    assert normalize_max_globals_css(css) == css


def test_completion_rejects_fake_ai_even_when_feature_words_exist() -> None:
    files = _complete_files()
    files["src/app/page.tsx"] = files["src/app/page.tsx"].replace(
        "requestYleumAI, ",
        "",
    )

    gap = max_completion_gap(
        COMPLEX_BRIEF,
        files,
        {"runtime_check_after_write": 1, "see_after_write": 1, "see": 2, "probe": 1},
    )

    assert gap is not None
    assert "requestYleumAI" in gap


def test_completion_requires_only_max_compatible_runtime_proof() -> None:
    files = _complete_files()
    gap = max_completion_gap(COMPLEX_BRIEF, files, {})
    assert gap is not None
    assert "runtime_check" in gap

    evidence = {
        "build_after_write": 1,
        "runtime_check_after_write": 1,
    }
    assert max_completion_gap(COMPLEX_BRIEF, files, evidence) is None


def test_source_gap_is_independent_from_broken_max_preview_tooling() -> None:
    files = _complete_files()

    assert max_source_completion_gap(COMPLEX_BRIEF, files) is None
    assert (
        max_completion_gap(
            COMPLEX_BRIEF,
            files,
            {
                "runtime_check_after_write": 1,
                "see_after_write": 1,
                "probe_failed": 3,
                "see_failed": 3,
            },
        )
        is None
    )


def test_completion_rejects_product_db_bypass_but_allows_managed_routes() -> None:
    files = _complete_files()
    files["src/app/api/workouts/route.ts"] = (
        'import { db } from "@/lib/db";\n'
        'import { workouts } from "@/lib/db/schema";\n'
        "export async function POST() {\n"
        "  return db.insert(workouts).values({ title: 'x' });\n"
        "}"
    )
    files["src/app/api/omnia/actions/route.ts"] = (
        'import { db } from "@/lib/db";\nexport async function POST() { return db; }'
    )
    evidence = {
        "build_after_write": 1,
        "runtime_check_after_write": 1,
        "see_after_write": 1,
        "see": 2,
        "probe": 1,
    }

    gap = max_completion_gap(COMPLEX_BRIEF, files, evidence)

    assert "src/app/api/workouts/route.ts" in str(gap)
    assert "src/app/api/omnia/actions/route.ts" not in str(gap)
    assert "managed integration client" in str(gap)


def test_completion_rejects_direct_db_even_when_scope_strings_are_present() -> None:
    files = _complete_files()
    files["src/app/api/workouts/route.ts"] = (
        'import { db } from "@/lib/db";\n'
        'import { workouts } from "@/lib/db/schema";\n'
        'import { requireMaxUser } from "@/lib/max/session";\n'
        "export async function POST() {\n"
        "  const user = await requireMaxUser();\n"
        "  return db.insert(workouts).values({ maxUserId: user.id, title: 'x' });\n"
        "}"
    )

    evidence = {
        "build_after_write": 1,
        "runtime_check_after_write": 1,
        "see_after_write": 1,
    }

    gap = max_completion_gap(COMPLEX_BRIEF, files, evidence)

    assert "src/app/api/workouts/route.ts" in str(gap)
    assert "string check is not a security boundary" in str(gap)


def test_unsafe_backend_paths_flag_all_product_direct_db() -> None:
    files = {
        "src/app/api/workouts/route.ts": (
            'import { db } from "@/lib/db";\n'
            'import { workouts } from "@/lib/db/schema";\n'
            "export async function GET() {\n"
            "  return db.select().from(workouts);\n"
            "}"
        ),
        "src/app/api/safe/route.ts": (
            'import { db } from "@/lib/db";\n'
            'import { workouts } from "@/lib/db/schema";\n'
            'import { requireMaxUser } from "@/lib/max/session";\n'
            "export async function GET() {\n"
            "  const user = await requireMaxUser();\n"
            "  return db.select().from(workouts).where(eq(workouts.maxUserId, user.id));\n"
            "}"
        ),
    }

    assert unsafe_max_backend_paths(files) == [
        "src/app/api/safe/route.ts",
        "src/app/api/workouts/route.ts",
    ]


def test_unsafe_backend_paths_detect_direct_pg_import() -> None:
    files = {
        "src/app/api/report/route.ts": (
            'import { Pool } from "pg";\n'
            "const user = { id: 'dummy' };\n"
            "void user; void Pool;"
        )
    }

    assert unsafe_max_backend_paths(files) == ["src/app/api/report/route.ts"]


def test_unsafe_backend_paths_detect_javascript_route() -> None:
    files = {
        "src/app/api/report/route.js": (
            'const { db } = require("@/lib/db");\n'
            "export async function GET() { return db.query.users.findMany(); }"
        )
    }

    assert unsafe_max_backend_paths(files) == ["src/app/api/report/route.js"]


@pytest.mark.parametrize("suffix", ["js", "jsx", "mjs", "cjs", "ts", "tsx"])
def test_unsafe_backend_paths_detect_all_product_script_variants(suffix: str) -> None:
    path = f"src/app/api/report/route.{suffix}"
    files = {path: 'const db = require("@/lib/db");'}

    assert unsafe_max_backend_paths(files) == [path]


@pytest.mark.parametrize(
    "path",
    [
        "src/app/api/omnia/actions/route.js",
        "src/app/api/omnia/events/route.mjs",
        "src/app/api/max/session/route.jsx",
    ],
)
def test_unsafe_backend_paths_ignore_managed_route_script_variants(path: str) -> None:
    files = {path: 'const db = require("@/lib/db");'}

    assert unsafe_max_backend_paths(files) == []


def test_managed_scaffold_does_not_fake_product_persistence_usage() -> None:
    files = _complete_files()
    files["src/app/page.tsx"] = files["src/app/page.tsx"].replace(
        "import { requestYleumAI, createMaxAction, getMaxActions } "
        'from "@/lib/omnia/integration-client";\n',
        'import { requestYleumAI } from "@/lib/omnia/integration-client";\n',
    )
    files["src/app/page.tsx"] = files["src/app/page.tsx"].replace(
        "async function load(){ return (await getMaxActions()).actions; }\n"
        'async function save(){ return createMaxAction("health_saved", {}); }\n',
        "",
    )
    files["src/lib/omnia/integration-client.ts"] = (
        "export async function createMaxAction(){}\n"
        "export async function getMaxActions(){ return {actions: []}; }"
    )

    gap = max_source_completion_gap(COMPLEX_BRIEF + "\nСохранять результаты.", files)

    assert "createMaxAction" in str(gap)
    assert "getMaxActions" in str(gap)
    assert "scaffold definitions do not count" in str(gap)


def test_managed_scaffold_does_not_fake_product_ai_usage() -> None:
    files = _complete_files()
    files["src/app/page.tsx"] = files["src/app/page.tsx"].replace(
        "requestYleumAI, ",
        "",
    )
    files["src/lib/omnia/integration-client.ts"] = (
        "export async function requestYleumAI(){ return {answer: 'managed'}; }"
    )

    gap = max_source_completion_gap(COMPLEX_BRIEF, files)

    assert "requestYleumAI" in str(gap)


def test_completion_rejects_demo_or_hardcoded_personal_state() -> None:
    files = _complete_files()
    files["src/lib/fitness/data.ts"] = """
// Demo dataset for the fitness MAX mini app.
export const WORKOUTS = [{ id: "w-1", date: "Сегодня", volumeKg: 8420 }];
export const MEALS_TODAY = [{ title: "Овсянка", kcal: 520 }];
export const READINESS_CURRENT = 76;
"""

    gap = max_source_completion_gap(COMPLEX_BRIEF, files)

    assert "src/lib/fitness/data.ts" in str(gap)
    assert "demo/test or hardcoded personal user data" in str(gap)
    assert "honest empty/onboarding" in str(gap)


def test_completion_allows_static_immutable_reference_catalog() -> None:
    files = _complete_files()
    files["src/lib/fitness/reference-exercises.ts"] = """
export const REFERENCE_EXERCISES = [
  { id: "squat", name: "Приседания со штангой", group: "Ноги" },
  { id: "deadlift", name: "Становая тяга", group: "Спина / ноги" },
];
"""

    assert max_source_completion_gap(COMPLEX_BRIEF, files) is None


def test_completion_allows_labeled_sample_reference_catalog() -> None:
    files = _complete_files()
    files["src/lib/fitness/reference-exercises.ts"] = """
// Sample dataset for the immutable exercise taxonomy.
export const REFERENCE_EXERCISES = [
  { id: "squat", name: "Приседания со штангой", group: "Ноги" },
];
"""

    assert max_source_completion_gap(COMPLEX_BRIEF, files) is None


def test_completion_allows_generic_records_in_explicit_reference_file() -> None:
    files = _complete_files()
    files["src/lib/fitness/reference-sessions.ts"] = """
export const sessions = [{ id: "template-1", title: "Базовая силовая сессия" }];
"""

    assert max_source_completion_gap(COMPLEX_BRIEF, files) is None


def test_completion_rejects_hardcoded_personal_state_without_demo_label() -> None:
    files = _complete_files()
    files["src/lib/fitness/data.ts"] = """
export const WEEK_LOAD = [{ day: "Пн", load: 95 }];
export const READINESS_CURRENT = 76;
"""

    gap = max_source_completion_gap(COMPLEX_BRIEF, files)

    assert "hardcoded personal user data" in str(gap)


def test_completion_rejects_lowercase_hardcoded_workouts() -> None:
    files = _complete_files()
    files["src/lib/fitness/data.ts"] = """
export const workouts = [{ id: "w-1", kg: 1200 }];
"""

    gap = max_source_completion_gap(COMPLEX_BRIEF, files)

    assert "hardcoded personal user data" in str(gap)


def test_completion_rejects_generic_hardcoded_profile_and_history() -> None:
    files = _complete_files()
    files["src/lib/fitness/user-state.ts"] = """
export const profile = { name: "Alex" };
export const history = [{ id: "h-1", title: "Прошлая тренировка" }];
"""

    gap = max_source_completion_gap(COMPLEX_BRIEF, files)

    assert "hardcoded personal user data" in str(gap)


def test_read_only_user_data_requires_read_but_not_write() -> None:
    prompt = "Покажи профиль пользователя, историю действий и статистику."
    files = _complete_files()
    files["src/app/page.tsx"] = (
        files["src/app/page.tsx"]
        .replace(
            ", createMaxAction, getMaxActions",
            ", getMaxActions",
        )
        .replace(
            'async function save(){ return createMaxAction("health_saved", {}); }\n',
            "",
        )
    )

    assert max_source_completion_gap(prompt, files) is None


def test_mutating_user_data_requires_write() -> None:
    prompt = "Покажи историю тренировок и сохраняй новую тренировку."
    files = _complete_files()
    files["src/app/page.tsx"] = (
        files["src/app/page.tsx"]
        .replace(
            ", createMaxAction, getMaxActions",
            ", getMaxActions",
        )
        .replace(
            'async function save(){ return createMaxAction("health_saved", {}); }\n',
            "",
        )
    )

    gap = max_source_completion_gap(prompt, files)

    assert "createMaxAction" in str(gap)


@pytest.mark.parametrize("portable", [False, True])
@pytest.mark.parametrize("coordinator_handoff", [False, True])
@pytest.mark.parametrize("prompt", [
    "Платный помощник по питанию. Тарифы ещё не настроены; нужны анкета и история.",
    "Главное действие: Купить подписку на сервис. Работа по подписке, три тарифа; "
    "каталог пуст. Нужны анкета, рацион, дневник и навигация.",
    "Закрытый продукт: все персональные данные только для подписчиков.",
])
def test_ui_contract_separates_first_visit_setup_and_paid_authority_in_every_mode(
    portable: bool, coordinator_handoff: bool, prompt: str,
) -> None:
    contract = build_max_product_contract(
        prompt, portable=portable, coordinator_handoff=coordinator_handoff,
    )
    assert contract.count("Separate missing user context") == 1
    assert "Missing tariffs or an unavailable provider must not automatically replace" in contract
    assert "within their allowed access scope" in contract
    assert "primary 'Buy a subscription' CTA alone does not prohibit" in contract
    assert "completing the user's initial context before payment" in contract
    assert "requires an explicit owner condition or a verified existing server contract" in contract
    assert "Keep the purchase visually dominant" in contract
    assert "without making an unavailable tariff choice the only permitted step" in contract
    assert "Honor an explicit owner-wide access restriction" in contract
    assert "Paid operations must remain server-enforced" in contract
    assert "order creation, a redirect, client state or a UI-only check" in contract
    assert "Do not invent prices, plans, entitlements, records or provider success" in contract
    assert "complete requested journeys and applicable prepared screen plan" in contract
    assert "a working first screen is not completion of a multi-screen request" in contract
    assert "composition, clear visual hierarchy" in contract
    assert "Owner-specified content and visual choices remain authoritative" in contract


@pytest.mark.parametrize("portable", [False, True])
def test_api_only_contract_keeps_api_scope_without_adding_a_first_visit_ui(portable: bool) -> None:
    contract = build_max_product_contract(
        "Build an API-only service for a paid nutrition operation", portable=portable,
    )
    assert "API-ONLY PRODUCT ACCEPTANCE" in contract
    assert "authorization contracts" in contract
    assert "leave product UI outside this scope" in contract
    assert "Design the first visit" not in contract
    assert "onboarding" not in contract
