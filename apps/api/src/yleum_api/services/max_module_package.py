"""Assemble the first source snapshot for a project without running a model."""

import json
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from yleum_api.core.errors import ApiError
from yleum_api.schemas.max_module_apps import ModuleComposition, ModuleId, ModuleInstallPlan
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services.max_module_composition import THEMES, compile_module_project
from yleum_api.services.max_module_interface import DESIGN_PATH
from yleum_api.services.max_project_kit import _template_file, render_max_starter_files

COFFEE_ILLUSTRATION = "public/module-coffee.svg"
_PACKAGE_ROOT = Path(__file__).resolve().parent.parent / "templates" / "max-modular" / "v1"
# Install and upgrade the page together with its render dependencies.
APP_VIEW_FILES = (
    COFFEE_ILLUSTRATION,
    "src/app/ModuleSheet.tsx",
    "src/app/module-sheet.module.css",
    "src/app/page.tsx",
    "src/app/module-app.module.css",
)
_BASE_FILES = (
    ".omnia/cell.json",
    "drizzle/0100_module_team.sql",
    *APP_VIEW_FILES,
    "src/lib/modular/navigation.ts",
    "src/lib/modular/interface.ts",
    "src/lib/modular/actor.ts",
    "src/lib/modular/controls.tsx",
    "src/lib/modular/controls.module.css",
    "src/lib/modular/team.tsx",
    "src/lib/modular/cafe-place.tsx",
    "src/lib/modular/money.ts",
    "src/lib/modular/transaction.ts",
    "src/lib/modular/workflow.tsx",
)
_MODULE_FILES: dict[ModuleId, tuple[str, ...]] = {
    "catalog": (
        "drizzle/0110_module_catalog.sql",
        "drizzle/0160_module_cafe_details.sql",
        "drizzle/0164_module_stock_access.sql",
        "src/lib/modular/catalog/photo.tsx",
        "src/lib/modular/catalog/store.ts",
        "src/lib/modular/catalog/view.tsx",
        "src/lib/modular/catalog/commerce.module.css",
    ),
    "cart": (
        "drizzle/0120_module_cart.sql",
        "drizzle/0121_module_order_cancellations.sql",
        "drizzle/0162_module_pickup_notes.sql",
        "src/lib/modular/cart/store.ts",
        "src/lib/modular/cart/view.tsx",
    ),
    "orders": ("src/lib/modular/orders/view.tsx",),
    "booking": (
        "drizzle/0140_module_booking.sql",
        "drizzle/0161_module_booking_guests.sql",
        "src/lib/modular/booking/store.ts",
        "src/lib/modular/booking/time-input.tsx",
        "src/lib/modular/booking/view.tsx",
        "src/lib/modular/booking/booking-form.tsx",
        "src/lib/modular/booking/booking.module.css",
    ),
    "analytics": (
        "src/lib/modular/analytics/store.ts",
        "src/lib/modular/analytics/view.tsx",
    ),
    "assistant": (
        "src/lib/modular/assistant/chat.tsx",
        "src/lib/modular/assistant/view.tsx",
    ),
    "payments": (
        "drizzle/0150_module_payments.sql",
        "src/lib/modular/payments/store.ts",
        "src/lib/modular/payments/view.tsx",
    ),
}
_CATALOG_INTEGRATIONS = frozenset({"moysklad", "iiko"})
_TRANSACTION_INTEGRATIONS = frozenset({"yookassa", "max-notifications"})
_CATALOG_ADAPTER_FILES = (
    "src/app/api/modules/catalog/import/route.ts",
    "src/lib/modular/catalog/import.tsx",
)
_INTEGRATION_RPC = "src/lib/modular/integration-rpc.ts"
_INTEGRATION_CONTROLS = "src/lib/modular/integration-controls.tsx"


@dataclass(frozen=True, slots=True)
class MaxModuleSourcePackage:
    plan: ModuleInstallPlan
    files: dict[str, str]


def assemble_module_sources(
    project_id: UUID,
    config: MaxProjectConfigPayload,
    selection: ModuleComposition,
) -> MaxModuleSourcePackage:
    plan = compile_module_project(selection)
    unavailable = set(plan.install_order).difference(_MODULE_FILES)
    installed_integrations = set(plan.composition.integrations)
    unavailable_integrations = installed_integrations - (
        _CATALOG_INTEGRATIONS | _TRANSACTION_INTEGRATIONS
    )
    if unavailable or unavailable_integrations:
        raise ApiError("unsupported", "Для этого набора ещё нет пакета установки", 409)

    files = render_max_starter_files(config, project_id, portable=True)
    for path in ("tsconfig.json", "next-env.d.ts"):
        files[path] = _template_file(path)
    base = _PACKAGE_ROOT / "common"
    sources: list[tuple[Path, tuple[str, ...]]] = [(base, _BASE_FILES)]
    if plan.composition.preset == "cafe":
        sources.append((base, ("drizzle/0163_module_cafe_profile.sql",)))
    sources.extend(
        (_PACKAGE_ROOT / "modules" / module, _MODULE_FILES[module]) for module in plan.install_order
    )
    if installed_integrations & _CATALOG_INTEGRATIONS:
        sources.append((_PACKAGE_ROOT / "integrations" / "catalog", _CATALOG_ADAPTER_FILES))
    if installed_integrations:
        integration_source = _PACKAGE_ROOT / "integrations" / "transactions"
        sources.append((integration_source, (_INTEGRATION_RPC,)))
        owner_route = "src/app/api/omnia/owner/route.ts"
        anchor = "    const value = object(parseManagementBody(raw), ["
        source = files[owner_route]
        if source.count(anchor) != 1:
            raise RuntimeError("Module owner bridge no longer matches platform route")
        files[owner_route] = source.replace(anchor, (
            "    const { handleModuleIntegration } =\n"
            '      await import("@/lib/modular/integration-rpc");\n'
            '    const moduleReply = await handleModuleIntegration(parseManagementBody(raw));\n'
            '    if (moduleReply) return moduleReply;\n' + anchor
        ))
    if installed_integrations & _TRANSACTION_INTEGRATIONS:
        sources.append((_PACKAGE_ROOT / "integrations" / "transactions", (_INTEGRATION_CONTROLS,)))
    if "yookassa" in installed_integrations:
        sources.append((integration_source, ("drizzle/0151_module_online_payments.sql",)))
    for package, paths in sources:
        for path in paths:
            if path in files:
                raise RuntimeError(f"Module source collision: {path}")
            files[path] = (package / path).read_text(encoding="utf-8")
    files["src/lib/modular/composition.json"] = _json_source(plan.model_dump(mode="json"))
    files[DESIGN_PATH] = _json_source({})
    files["src/lib/modular/views.tsx"] = _render_views(plan)
    files["src/lib/modular/theme.json"] = _json_source(
        THEMES[plan.composition.preset].model_dump(mode="json")
    )
    return MaxModuleSourcePackage(plan=plan, files=dict(sorted(files.items())))


def _json_source(data: dict[str, object]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _render_views(plan: ModuleInstallPlan) -> str:
    modules = plan.install_order
    catalog_booking = "catalog" in modules and "booking" in modules
    imports = []
    components = []
    tasks = []
    if "catalog" in modules:
        tasks.append('  if (props.actor.role === "admin") return <CatalogReadiness {...props} />;')
    if "cart" in modules:
        queue = "orders" if "orders" in modules else "cart"
        tasks.extend([
            '  if (props.actor.role === "customer") return <ActiveOrders {...props} />;',
            '  if (props.actor.role === "staff") return '
            f'<ModuleViews {{...props}} section="{queue}" />;',
        ])
    for module in modules:
        name = f"{module.title()}Section"
        exports = name
        if module == "catalog":
            exports += ", CatalogReadiness"
        if module == "cart":
            exports += ", ActiveOrders, CatalogCartButton"
        if module == "booking" and catalog_booking:
            exports += ", loadCatalogBookingTimes"
        imports.append(f'import {{ {exports} }} from "./{module}/view";')
        extra = ""
        if module == "catalog" and "cart" in modules:
            imports.append('import { loadCart } from "./cart/store";')
            extra = " CartButton={CatalogCartButton} loadCart={loadCart}"
        if module == "catalog" and set(plan.composition.integrations) & _CATALOG_INTEGRATIONS:
            imports.append('import { CatalogImport } from "./catalog/import";')
            extra += " SourceControl={CatalogImport}"
        if module == "catalog" and catalog_booking:
            extra += " loadBookingTimes={loadCatalogBookingTimes}"
        if module == "catalog" and plan.composition.preset == "cafe":
            extra += ' customerTitle="Меню"'
        if module == "catalog":
            extra += " page={props.catalogPage}"
        if module == "cart":
            extra = (" hasOrderHistory" if "orders" in modules else "") + (
                " hasPayments" if "payments" in modules else ""
            )
        if module == "booking" and catalog_booking:
            extra = " hasCatalog"
        if module == "analytics":
            extra = "".join(
                f" {prop}"
                for dependency, prop in (
                    ("catalog", "hasCatalog"),
                    ("cart", "hasOrders"),
                    ("booking", "hasBookings"),
                    ("payments", "hasPayments"),
                )
                if dependency in modules
            )
        if module == "payments":
            extra = (" hasOrders" if "cart" in modules else "") + (
                " hasBookings" if "booking" in modules else ""
            )
            if "yookassa" in plan.composition.integrations:
                imports.append('import { OnlinePayment } from "./integration-controls";')
                extra += " OnlineControl={OnlinePayment}"
        if (
            (module in {"orders", "booking"} or (module == "cart" and "orders" not in modules))
            and "max-notifications" in plan.composition.integrations
        ):
            if 'import { MaxReceipt } from "./integration-controls";' not in imports:
                imports.append('import { MaxReceipt } from "./integration-controls";')
            extra += " Notification={MaxReceipt}"
        components.append(
            f'    case "{module}": return <{name} actor={{actor}} query={{query}}{extra} />;'
        )
    return "\n".join(
        [
            'import type { ModuleViewProps } from "./actor";',
            'import type { ScreenDesign } from "./interface";',
            *imports,
            "",
            "export function CafeTasks(props: ModuleViewProps) {"
            if tasks else "export function CafeTasks(_props: ModuleViewProps) {",
            *tasks,
            "  return null;",
            "}",
            "",
            "export function ModuleViews(",
            "  props: ModuleViewProps & { section: string; catalogPage?: ScreenDesign },",
            ") {",
            "  const { actor, query, section } = props;",
            "  switch (section) {",
            *components,
            "    default: return null;",
            "  }",
            "}",
            "",
        ]
    )
