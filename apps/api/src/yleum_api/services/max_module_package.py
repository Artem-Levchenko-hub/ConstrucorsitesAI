"""Assemble the first source snapshot for a project without running a model."""

import json
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from yleum_api.core.errors import ApiError
from yleum_api.schemas.max_module_apps import (
    ModuleComposition,
    ModuleId,
    ModuleInstallPlan,
    ModuleInterfaceDesign,
    ModuleProjectAppearance,
    decode_module_theme,
)
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services.max_module_appearance import (
    APP_FONT_ROOT,
    appearance_catalog,
    packaged_font_assets,
)
from yleum_api.services.max_module_composition import THEMES, compile_module_project
from yleum_api.services.max_module_interface import DESIGN_PATH, LAYOUT_FILES
from yleum_api.services.max_project_kit import _template_file, render_max_starter_files

COFFEE_ILLUSTRATION = "public/module-coffee.svg"
MODULE_DOCUMENT_ROUTE = "src/app/api/modules/documents/route.ts"
MODULE_OWNER_CONTRACT = ".omnia/management.json"
MODULE_OWNER_ROUTE = "src/app/api/omnia/owner/route.ts"
APPEARANCE_CATALOG_PATH = "src/lib/modular/appearance-catalog.json"
COMPOSITION_PATH = "src/lib/modular/composition.json"
INITIAL_APPEARANCE_PATH = ".omnia/initial-module-appearance.json"
_PACKAGE_ROOT = Path(__file__).resolve().parent.parent / "templates" / "max-modular" / "v1"
# Install and upgrade the page together with its render dependencies.
APP_VIEW_FILES = (
    *LAYOUT_FILES,
    COFFEE_ILLUSTRATION,
    "src/app/ModuleSheet.tsx",
    "src/app/module-sheet.module.css",
    "src/app/page.tsx",
    "src/app/module-app.module.css",
    "src/app/module-fonts/[file]/route.ts",
    "src/lib/modular/appearance.ts",
    "src/lib/modular/interface-visual.tsx",
    "src/lib/modular/interface-image.tsx",
    "src/lib/modular/interface-visual.module.css",
    "src/lib/modular/form-design-context.tsx",
)
_BASE_FILES = (
    ".omnia/cell.json",
    "drizzle/0100_module_team.sql",
    "drizzle/0170_module_team_profiles.sql",
    "drizzle/0201_module_customer_notes.sql",
    "drizzle/0202_module_admin_links.sql",
    "drizzle/0203_module_admin_revocations.sql",
    "src/lib/modular/live-management/admin-access.ts",
    "src/lib/modular/live-management/overview.ts",
    "src/lib/modular/live-management/desktop.ts",
    "src/lib/modular/live-management/store.ts",
    "src/lib/modular/live-management/action.ts",
    "src/lib/modular/live-management/rpc.ts",
    "src/lib/modular/business-trial.ts",
    "src/lib/modular/clients.tsx",
    "drizzle/0183_module_team_invites.sql",
    "drizzle/0184_module_team_log.sql",
    "drizzle/0185_module_staff_limits.sql",
    "src/lib/modular/access.ts",
    "src/lib/modular/invitations.tsx",
    "src/lib/modular/team-actions.ts",
    *APP_VIEW_FILES,
    "src/lib/modular/navigation.ts",
    "src/lib/modular/section-search.ts",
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
        "drizzle/0180_module_catalog_display.sql",
        "drizzle/0181_module_catalog_extras.sql",
        "src/lib/modular/catalog/edits.tsx",
        "drizzle/0110_module_catalog.sql",
        "drizzle/0160_module_cafe_details.sql",
        "drizzle/0164_module_stock_access.sql",
        "drizzle/0169_module_catalog_kind.sql",
        "src/lib/modular/catalog/kind.ts",
        "src/lib/modular/catalog/sheet-editor.tsx",
        "src/lib/modular/catalog/sheet.ts",
        "src/lib/modular/catalog/sale-fields.tsx",
        "src/lib/modular/catalog/photo.tsx",
        "src/lib/modular/catalog/store.ts",
        "src/lib/modular/catalog/view.tsx",
        "src/lib/modular/catalog/commerce.module.css",
    ),
    "cart": (
        "src/lib/modular/cart/queue.module.css",
        "src/lib/modular/cart/queue.tsx",
        "drizzle/0176_module_pickup_windows.sql",
        "drizzle/0177_module_order_fulfillment.sql",
        "drizzle/0178_module_order_substitutions.sql",
        "drizzle/0179_module_pickup_policy.sql",
        "src/lib/modular/cart/fulfillment.ts",
        "src/lib/modular/cart/pickup.ts",
        "drizzle/0120_module_cart.sql",
        "drizzle/0121_module_order_cancellations.sql",
        "drizzle/0162_module_pickup_notes.sql",
        "src/lib/modular/cart/checkout.tsx",
        "src/lib/modular/cart/store.ts",
        "src/lib/modular/cart/view.tsx",
    ),
    "orders": ("src/lib/modular/orders/view.tsx",),
    "booking": (
        "drizzle/0172_module_booking_waitlist.sql",
        "drizzle/0173_module_booking_offers.sql",
        "drizzle/0174_module_booking_absences.sql",
        "drizzle/0140_module_booking.sql",
        "drizzle/0161_module_booking_guests.sql",
        "drizzle/0171_module_booking_closures.sql",
        "src/lib/modular/booking/store.ts",
        "src/lib/modular/booking/time-input.tsx",
        "src/lib/modular/booking/view.tsx",
        "src/lib/modular/booking/booking-form.tsx",
        "src/lib/modular/booking/booking.module.css",
    ),
    "analytics": (
        "src/lib/modular/analytics/report.module.css",
        "src/lib/modular/analytics/store.ts",
        "src/lib/modular/analytics/view.tsx",
    ),
    "assistant": (
        "src/lib/modular/assistant/controls.tsx",
        "src/lib/modular/assistant/rpc.ts",
        "src/lib/modular/assistant/store.ts",
        "drizzle/0195_module_chat_turns.sql",
        "drizzle/0196_module_chat_usage.sql",
        "drizzle/0194_module_chat_policy.sql",
        "src/lib/modular/assistant/chat.tsx",
        "src/lib/modular/assistant/view.tsx",
    ),
    "payments": (
        "drizzle/0186_module_refunds.sql",
        "drizzle/0150_module_payments.sql",
        "src/lib/modular/payments/export.tsx",
        "src/lib/modular/payments/store.ts",
        "src/lib/modular/payments/view.tsx",
    ),
    "forms": (
        "src/lib/modular/forms/workflow-ui.tsx",
        "src/lib/modular/forms/workflow.ts",
        "drizzle/0190_module_form_policy.sql",
        "drizzle/0191_module_form_drafts.sql",
        "drizzle/0192_module_form_receipts.sql",
        "drizzle/0193_module_request_events.sql",
        "src/lib/modular/forms/policy.ts",
        "drizzle/0165_module_forms.sql",
        "src/lib/modular/forms/model.ts",
        "src/lib/modular/forms/store.ts",
        "src/lib/modular/forms/view.tsx",
        "src/lib/modular/forms/editor.tsx",
        "src/lib/modular/forms/respond.tsx",
        "src/lib/modular/forms/forms.module.css",
    ),
    "calculator": ("src/lib/modular/calculator/view.tsx",),
    "requests": ("src/lib/modular/requests/view.tsx",),
    "documents": (
        MODULE_DOCUMENT_ROUTE,
        "src/lib/modular/documents/font.ts",
        "src/lib/modular/documents/font-license.txt",
        "src/lib/modular/documents/pdf.ts",
        "src/lib/modular/documents/view.tsx",
    ),
    "resources": (
        "drizzle/0187_module_resource_terms.sql",
        "drizzle/0188_module_resource_handover.sql",
        "drizzle/0189_module_resource_extensions.sql",
        "drizzle/0167_module_resources.sql",
        "src/lib/modular/resources/store.ts",
        "src/lib/modular/resources/view.tsx",
        "src/lib/modular/resources/resource-form.tsx",
        "src/lib/modular/resources/resources.module.css",
    ),
    "ai_tasks": (
        "drizzle/0197_module_task_versions.sql",
        "drizzle/0166_module_ai_tasks.sql",
        "src/lib/modular/ai_tasks/store.ts",
        "src/lib/modular/ai_tasks/view.tsx",
        "src/lib/modular/ai_tasks/run.tsx",
        "src/lib/modular/ai_tasks/rpc.ts",
    ),
    "reminders": (
        "drizzle/0198_module_status_consent.sql",
        "drizzle/0199_module_status_events.sql",
        "drizzle/0200_module_delivery_errors.sql",
        "drizzle/0168_module_reminders.sql",
        "src/lib/modular/reminders/store.ts",
        "src/lib/modular/reminders/view.tsx",
        "src/lib/modular/reminders/rpc.ts",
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
_OWNER_HANDLERS = {
    "assistant": ("assistant/rpc", "handleModuleAssistant"),
    "ai_tasks": ("ai_tasks/rpc", "handleModuleAiTask"),
    "reminders": ("reminders/rpc", "handleModuleReminder"),
}


@dataclass(frozen=True, slots=True)
class MaxModuleSourcePackage:
    plan: ModuleInstallPlan
    files: dict[str, str]


def _form_targets(modules: set[str]) -> str:
    booking = (
        "export { insertReservation as book, listBookingSlots } from '../booking/store';"
        if "booking" in modules
        else "export const book = null; export const listBookingSlots = null;"
    )
    cart = (
        "export { orderFromRequest } from '../cart/store';\n"
        "export { sellingSql } from '../catalog/kind';\n"
        "export { pickupSchedule } from '../cart/pickup';"
        if "cart" in modules else
        "export const orderFromRequest = null;\n"
        "export const sellingSql = 'false';\n"
        "export const pickupSchedule = null;"
    )
    return f"{booking}\n{cart}\n"


def assemble_module_sources(
    project_id: UUID,
    config: MaxProjectConfigPayload,
    selection: ModuleComposition,
    *,
    design: ModuleInterfaceDesign | None = None,
) -> MaxModuleSourcePackage:
    plan = compile_module_project(selection)
    unavailable = set(plan.install_order).difference(_MODULE_FILES)
    installed_integrations = set(plan.composition.integrations)
    unavailable_integrations = installed_integrations - (
        _CATALOG_INTEGRATIONS | _TRANSACTION_INTEGRATIONS
    )
    if unavailable or unavailable_integrations:
        raise ApiError("unsupported", "Для этого набора ещё нет пакета установки", 409)

    # Every modular publication has an owner, including a project with no integrations.
    if config.management_modules is None:
        config = config.model_copy(update={"management_modules": []})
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
    integration_source = _PACKAGE_ROOT / "integrations" / "transactions"
    if installed_integrations:
        sources.append((integration_source, (_INTEGRATION_RPC,)))
    if "yookassa" in installed_integrations:
        sources.append((integration_source, ("src/lib/modular/refund-rpc.ts",)))
    if MODULE_OWNER_CONTRACT not in files:
        raise RuntimeError("Module owner handlers require a management contract")
    files[MODULE_OWNER_ROUTE] = render_module_owner_route(
        files[MODULE_OWNER_ROUTE], owner_rpc_handlers(plan),
    )
    if installed_integrations & _TRANSACTION_INTEGRATIONS:
        sources.append((_PACKAGE_ROOT / "integrations" / "transactions", (_INTEGRATION_CONTROLS,)))
    if "yookassa" in installed_integrations:
        sources.append((integration_source, ("drizzle/0151_module_online_payments.sql",)))
    for package, paths in sources:
        for path in paths:
            if path in files:
                raise RuntimeError(f"Module source collision: {path}")
            files[path] = (package / path).read_text(encoding="utf-8")
    files[COMPOSITION_PATH] = _json_source(plan.model_dump(mode="json"))
    if "forms" in plan.install_order:
        files["src/lib/modular/forms/targets.ts"] = _form_targets(set(plan.install_order))
    files[DESIGN_PATH] = _json_source(
        design.model_dump(mode="json", exclude_defaults=True) if design is not None else {},
    )
    files["src/lib/modular/views.tsx"] = _render_views(plan)
    files["src/lib/modular/theme.json"] = _json_source(
        THEMES[plan.composition.preset].model_dump(mode="json", exclude_none=True)
    )
    files[APPEARANCE_CATALOG_PATH] = _json_source(appearance_catalog(APP_FONT_ROOT))
    files["src/lib/modular/appearance-font-assets.json"] = packaged_font_assets()
    initial_theme = decode_module_theme(config.brand_colors)
    if initial_theme is not None:
        appearance = ModuleProjectAppearance.from_theme(initial_theme)
        if appearance.uses_catalog or appearance.custom_colors is not None:
            files[INITIAL_APPEARANCE_PATH] = _json_source(appearance.model_dump(exclude_none=True))
    return MaxModuleSourcePackage(plan=plan, files=dict(sorted(files.items())))


def read_module_composition(files: dict[str, str]) -> ModuleComposition:
    return ModuleInstallPlan.model_validate_json(files[COMPOSITION_PATH]).composition


def _json_source(data: dict[str, object]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def owner_rpc_handlers(plan: ModuleInstallPlan) -> list[tuple[str, str]]:
    handlers = [
        _OWNER_HANDLERS[module] for module in plan.install_order if module in _OWNER_HANDLERS
    ]
    if plan.composition.integrations:
        handlers.append(("integration-rpc", "handleModuleIntegration"))
    if "yookassa" in plan.composition.integrations:
        handlers.append(("refund-rpc", "handleRefundSync"))
    return handlers


def render_module_owner_route(source: str, handlers: list[tuple[str, str]]) -> str:
    anchor = "    const value = object(parseManagementBody(raw), ["
    auth = "    const identity = verifyOwnerAssertion(request, raw, contract);"
    if (
        source.count(anchor) != 1 or source.count(auth) != 1
        or source.index(auth) >= source.index(anchor)
    ):
        raise RuntimeError("Module owner bridge no longer matches platform route")
    dispatch = (
        "    const moduleRequest = parseManagementBody(raw);\n"
        '    const { handleModuleAdminLink } = await import("@/lib/modular/live-management/rpc");\n'
        "    const adminLink = await handleModuleAdminLink(moduleRequest, identity);\n"
        "    if (adminLink) return adminLink;\n"
    ) + "".join(
        "    {\n"
        f'      const {{ {handler} }} = await import("@/lib/modular/{path}");\n'
        f"      const reply = await {handler}(moduleRequest);\n"
        "      if (reply) return reply;\n"
        "    }\n"
        for path, handler in handlers
    )
    return source.replace(anchor, dispatch + "    const value = object(moduleRequest, [")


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
        name = "".join(part.title() for part in module.split("_")) + "Section"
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
                    ("cart", "hasOrders"),
                    ("booking", "hasBookings"),
                    ("payments", "hasPayments"),
                )
                if dependency in modules
            )
            if "catalog" in modules:
                imports.append('import { catalogTotals } from "./catalog/store";')
                extra += " loadInventory={catalogTotals}"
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
