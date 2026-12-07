"""Dependency resolution for deterministic packages installed into ordinary MAX projects."""

from yleum_api.core.errors import ApiError
from yleum_api.schemas.max_module_apps import (
    IntegrationId,
    ModuleComposition,
    ModuleId,
    ModuleInstallPlan,
    ModuleTheme,
    PresetId,
)

REQUIRES: dict[ModuleId, tuple[ModuleId, ...]] = {
    "catalog": (),
    "cart": ("catalog",),
    "orders": ("cart",),
    "booking": (),
    "payments": (),
    "analytics": (),
    "assistant": (),
    "forms": (),
    "calculator": ("forms",),
    "requests": ("forms",),
    "documents": ("forms",),
    "resources": (),
    "ai_tasks": ("forms", "assistant"),
    "reminders": (),
}
INTEGRATIONS: dict[IntegrationId, tuple[ModuleId, ...]] = {
    "max-notifications": (),
    "yookassa": ("payments",),
    "moysklad": ("catalog",),
    "iiko": ("catalog",),
}
THEMES: dict[PresetId, ModuleTheme] = {
    "retail": ModuleTheme(accent="#164b40", surface="#e9f2ee", radius=12, font="system"),
    "beauty": ModuleTheme(accent="#59385d", surface="#f1e8f2", radius=16, font="system"),
    "cafe": ModuleTheme(accent="#65432f", surface="#faf7f1", radius=12, font="serif"),
}


def _selected_modules(
    composition: ModuleComposition, integrations: list[IntegrationId]
) -> set[ModuleId]:
    pending = list(composition.modules)
    for integration in integrations:
        pending.extend(INTEGRATIONS[integration])
    selected: set[ModuleId] = set()
    while pending:
        module = pending.pop()
        if module not in selected:
            selected.add(module)
            pending.extend(REQUIRES[module])
    return selected


def _install_order(selected: frozenset[ModuleId]) -> tuple[ModuleId, ...]:
    pending = [module for module in REQUIRES if module in selected]
    order: list[ModuleId] = []
    while pending:
        ready = [module for module in pending if all(dep in order for dep in REQUIRES[module])]
        if not ready:
            raise RuntimeError("Module package dependencies contain a cycle")
        order.extend(ready)
        pending = [module for module in pending if module not in ready]
    return tuple(order)


def compile_module_project(selection: ModuleComposition) -> ModuleInstallPlan:
    integrations = [name for name in INTEGRATIONS if name in selection.integrations]
    selected = _selected_modules(selection, integrations)
    has_estimates = "yookassa" in integrations and {"calculator", "requests"} <= selected
    if "payments" in selected and not (has_estimates or selected.intersection(("cart", "booking"))):
        raise ApiError(
            "validation_failed",
            "Для оплаты добавьте корзину, бронирование или расчёт цены с заявками и ЮKassa",
            422,
        )
    has_reservations = bool(selected.intersection(("booking", "resources")))
    if "max-notifications" in integrations and "cart" not in selected and not has_reservations:
        raise ApiError(
            "validation_failed", "Для уведомлений добавьте корзину или бронирование", 422
        )
    if "reminders" in selected and not has_reservations:
        raise ApiError(
            "validation_failed", "Для напоминаний добавьте запись или бронь ресурсов", 422,
        )
    if "reminders" in selected and "max-notifications" not in integrations:
        raise ApiError("validation_failed", "Для напоминаний добавьте уведомления MAX", 422)
    installed = _install_order(frozenset(selected))
    return ModuleInstallPlan(
        composition=ModuleComposition(
            preset=selection.preset,
            modules=[name for name in REQUIRES if name in selected],
            integrations=integrations,
        ),
        install_order=installed,
    )
