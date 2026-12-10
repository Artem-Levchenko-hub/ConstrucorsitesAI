import json
import os
from itertools import combinations
from pathlib import Path
from subprocess import run
from typing import get_args
from uuid import UUID

import pytest
from pydantic import ValidationError

from yleum_api.core.errors import ApiError
from yleum_api.schemas.max_module_apps import (
    IntegrationId,
    ModuleComposition,
    ModuleId,
    ModuleTheme,
    PresetId,
)
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services import repo
from yleum_api.services.max_module_composition import compile_module_project
from yleum_api.services.max_module_package import assemble_module_sources

CORE_MODULES = ("catalog", "cart", "orders", "booking", "payments", "analytics", "assistant")


def subsets(values, minimum=0):
    return [
        subset
        for count in range(minimum, len(values) + 1)
        for subset in combinations(values, count)
    ]


@pytest.mark.parametrize("preset", get_args(PresetId))
def test_entire_selection_matrix(preset):
    valid = rejected = 0
    for selected in subsets(CORE_MODULES, minimum=1):
        for integrations in subsets(get_args(IntegrationId)):
            payload = {"preset": preset, "modules": selected, "integrations": integrations}
            selection = ModuleComposition.model_validate(payload)
            has_checkout = any(name in selected for name in ("cart", "orders", "booking"))
            payment_selected = "payments" in selected or "yookassa" in integrations
            if (payment_selected or "max-notifications" in integrations) and not has_checkout:
                with pytest.raises(ApiError) as error:
                    compile_module_project(selection)
                assert error.value.status_code == 422
                rejected += 1
                continue

            plan = compile_module_project(selection)
            reverse_selection = ModuleComposition.model_validate(
                {
                    **payload,
                    "modules": selected[::-1],
                    "integrations": integrations[::-1],
                }
            )
            assert compile_module_project(reverse_selection) == plan
            assert compile_module_project(plan.composition) == plan
            assert plan.roles == ("customer", "staff", "admin")
            assert set(plan.install_order) == set(plan.composition.modules)
            assert len(plan.install_order) == len(set(plan.install_order))
            assert set(plan.composition.integrations) == set(integrations)
            assert set(selected).issubset(plan.install_order)
            if "cart" in plan.install_order:
                assert plan.install_order.index("catalog") < plan.install_order.index("cart")
            if "orders" in plan.install_order:
                assert plan.install_order.index("cart") < plan.install_order.index("orders")
            if "moysklad" in integrations:
                assert "catalog" in plan.install_order
            if "iiko" in integrations:
                assert "catalog" in plan.install_order
            if "yookassa" in integrations:
                assert "payments" in plan.install_order
            valid += 1
    assert valid + rejected == 127 * 16
    assert valid > 0 and rejected > 0


@pytest.mark.parametrize(
    ("modules", "integrations", "expected"),
    [
        (["forms"], [], ("forms",)),
        (
            ["calculator", "requests", "documents"], [],
            ("forms", "calculator", "requests", "documents"),
        ),
        (["ai_tasks"], [], ("assistant", "forms", "ai_tasks")),
        (["resources", "reminders"], ["max-notifications"], ("resources", "reminders")),
        (["booking", "reminders"], ["max-notifications"], ("booking", "reminders")),
    ],
)
def test_addons_resolve_only_their_dependencies(modules, integrations, expected):
    selection = ModuleComposition(preset="retail", modules=modules, integrations=integrations)
    plan = compile_module_project(selection)
    assert plan.install_order == expected
    assert compile_module_project(plan.composition) == plan


@pytest.mark.parametrize(
    ("modules", "integrations", "message"),
    [
        (["reminders"], [], "запись или бронь ресурсов"),
        (["resources", "reminders"], [], "уведомления MAX"),
    ],
)
def test_reminders_require_reservation_and_max_notifications(modules, integrations, message):
    with pytest.raises(ApiError, match=message):
        compile_module_project(ModuleComposition(
            preset="retail", modules=modules, integrations=integrations,
        ))


@pytest.mark.parametrize(
    "payload",
    [
        {"preset": "retail", "modules": []},
        {"preset": "retail", "modules": ["catalog", "catalog"]},
        {"preset": "retail", "modules": ["unknown"]},
        {"preset": "retail", "modules": ["catalog"], "integrations": ["iiko", "iiko"]},
        {"preset": "retail", "modules": ["catalog"], "target_host": "another-vps"},
        {"preset": "retail", "modules": ["catalog"], "role": "admin"},
    ],
)
def test_invalid_or_privileged_project_input_is_rejected(payload):
    with pytest.raises(ValidationError):
        ModuleComposition.model_validate(payload)


def test_style_payload_cannot_replace_modules_or_supply_executable_values():
    style = {"accent": "#164b40", "surface": "#e9f2ee", "radius": 12, "font": "system"}
    assert ModuleTheme.model_validate(style).model_dump(exclude_none=True) == style
    with pytest.raises(ValidationError):
        ModuleTheme.model_validate({**style, "modules": ["payments"]})
    with pytest.raises(ValidationError):
        ModuleTheme.model_validate({**style, "accent": "url(https://example.test/a)"})


def test_catalog_package_is_reproducible_and_identity_is_bound_to_each_project():
    one = UUID("6f47503f-b093-43ad-84cb-14d0db4dd6d7")
    two = UUID("58b95081-e02d-4c94-b886-1814fc8d9668")
    config = MaxProjectConfigPayload.default_for("Склад")
    selection = ModuleComposition(preset="retail", modules=["catalog"])

    first = assemble_module_sources(one, config, selection)
    assert first == assemble_module_sources(one, config, selection)
    other = assemble_module_sources(two, config, selection)
    assert first.plan == other.plan
    assert str(one) in first.files["src/lib/max/session.ts"]
    assert str(one) not in other.files["src/lib/max/session.ts"]
    assert str(two) in other.files["src/lib/max/session.ts"]
    assert "drizzle/0100_module_team.sql" in first.files
    assert "drizzle/0110_module_catalog.sql" in first.files
    assert json.loads(first.files[".omnia/cell.json"])["app_config_protocol"] == 1
    assert json.loads(first.files["src/lib/modular/composition.json"]) == first.plan.model_dump(
        mode="json"
    )


def test_module_package_combines_real_files_without_writing_unselected_modules():
    project = UUID("6f47503f-b093-43ad-84cb-14d0db4dd6d7")
    config = MaxProjectConfigPayload.default_for("Склад")
    package = assemble_module_sources(
        project,
        config,
        ModuleComposition(preset="cafe", modules=["booking", "orders", "analytics"]),
    )
    views = package.files["src/lib/modular/views.tsx"]
    assert 'from "./cart/view"' in views and "CartButton={CatalogCartButton}" in views
    assert "loadBookingTimes={loadCatalogBookingTimes}" in views
    assert 'customerTitle="Меню" page={props.catalogPage}' in views
    assert "hasOrderHistory" in views
    assert "hasOrders hasBookings loadInventory={catalogTotals}" in views
    module_sql = {n for n in package.files if n.startswith("drizzle/") and "_module_" in n}
    assert module_sql == {
        "drizzle/0100_module_team.sql",
        "drizzle/0202_module_admin_links.sql",
        "drizzle/0203_module_admin_revocations.sql",
        "drizzle/0110_module_catalog.sql",
        "drizzle/0120_module_cart.sql",
        "drizzle/0121_module_order_cancellations.sql",
        "drizzle/0140_module_booking.sql",
        "drizzle/0160_module_cafe_details.sql",
        "drizzle/0161_module_booking_guests.sql",
        "drizzle/0162_module_pickup_notes.sql",
        "drizzle/0163_module_cafe_profile.sql",
        "drizzle/0164_module_stock_access.sql",
        "drizzle/0169_module_catalog_kind.sql",
        "drizzle/0170_module_team_profiles.sql",
        "drizzle/0171_module_booking_closures.sql",
        "drizzle/0172_module_booking_waitlist.sql",
        "drizzle/0173_module_booking_offers.sql",
        "drizzle/0174_module_booking_absences.sql",
        "drizzle/0176_module_pickup_windows.sql",
        "drizzle/0177_module_order_fulfillment.sql",
        "drizzle/0178_module_order_substitutions.sql",
        "drizzle/0179_module_pickup_policy.sql",
        "drizzle/0180_module_catalog_display.sql",
        "drizzle/0181_module_catalog_extras.sql",
        "drizzle/0183_module_team_invites.sql",
        "drizzle/0184_module_team_log.sql",
        "drizzle/0185_module_staff_limits.sql",
        "drizzle/0201_module_customer_notes.sql",
    }
    booking = assemble_module_sources(
        project, config, ModuleComposition(preset="beauty", modules=["booking"])
    )
    isolated_views = booking.files["src/lib/modular/views.tsx"]
    assert 'from "./booking/view"' in isolated_views
    assert "loadCatalogBookingTimes" not in isolated_views
    assert "page={props.catalogPage}" not in isolated_views
    assert 'from "./catalog/view"' not in isolated_views
    assert "drizzle/0110_module_catalog.sql" not in booking.files
    assert "drizzle/0121_module_order_cancellations.sql" not in booking.files


def test_source_package_matrix_has_no_imports_to_disabled_module_code():
    project = UUID("6f47503f-b093-43ad-84cb-14d0db4dd6d7")
    config = MaxProjectConfigPayload.default_for("Склад")
    available = ("catalog", "cart", "orders", "booking", "analytics")
    canonical = set()
    for selected in subsets(available, minimum=1):
        package = assemble_module_sources(
            project, config, ModuleComposition(preset="retail", modules=list(selected))
        )
        canonical.add(tuple(package.plan.composition.modules))
        views = package.files["src/lib/modular/views.tsx"]
        plan_modules = package.plan.install_order
        assert ("loadBookingTimes={loadCatalogBookingTimes}" in views) == {
            "catalog", "booking",
        }.issubset(plan_modules)
        for module in available:
            enabled = module in plan_modules
            assert (f'from "./{module}/view"' in views) == enabled
            assert (f'case "{module}":' in views) == enabled
            assert (f"src/lib/modular/{module}/view.tsx" in package.files) == enabled
    assert len(canonical) == 15


@pytest.mark.parametrize("preset", get_args(PresetId))
def test_published_admin_link_is_in_common_package_behind_the_owner_assertion(preset):
    files = assemble_module_sources(
        UUID(int=1), MaxProjectConfigPayload.default_for("Пример"),
        ModuleComposition(preset=preset, modules=["catalog"]),
    ).files
    rpc = files["src/app/api/omnia/owner/route.ts"]
    assert 0 < rpc.index("verifyOwnerAssertion(request, raw, contract)") < rpc.index(
        "handleModuleAdminLink(moduleRequest, identity)"
    )
    assert ".omnia/management.json" in files
    assert "drizzle/0202_module_admin_links.sql" in files
    profile = files["src/lib/modular/live-management/action.ts"]
    assert "getMaxUser()" in profile and "issueLinkCode(signed.id)" in profile
    assert "confirmLink" not in profile
    assert '"use server"' not in files["src/lib/modular/live-management/rpc.ts"]
    assert '"use server"' not in files["src/lib/modular/live-management/store.ts"]


@pytest.mark.parametrize(
    "selection",
    [
        ModuleComposition(preset="cafe", modules=list(CORE_MODULES)),
        ModuleComposition(
            preset="cafe", modules=list(CORE_MODULES), integrations=["yookassa"],
        ),
        ModuleComposition(
            preset="cafe", modules=["orders", "payments", "analytics"],
            integrations=["max-notifications"],
        ),
        ModuleComposition(preset="beauty", modules=["booking"]),
        ModuleComposition(
            preset="retail", modules=list(get_args(ModuleId)), integrations=["max-notifications"],
        ),
    ],
    ids=["offline", "online-payment", "without-booking", "booking-only", "all-addons"],
)
def test_complete_module_package_typechecks_for_optional_integrations(
    tmp_path, selection,
):
    template = Path(__file__).resolve().parents[2] / "orchestrator/templates/max-miniapp-nextjs"
    dependencies = Path(os.environ.get(
        "QA_MAX_MODULE_NODE_MODULES", str(template / "node_modules"),
    )).resolve()
    compiler = dependencies / "typescript/lib/tsc.js"
    if not compiler.is_file():
        pytest.skip("The locked MAX template dependencies are not installed")
    package = assemble_module_sources(
        UUID(int=1),
        MaxProjectConfigPayload.default_for("Модульное кафе"),
        selection,
    )
    for path, content in package.files.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    run(
        [
            "node", "-e",
            "require('node:fs').symlinkSync(process.argv[1], process.argv[2], 'junction')",
            str(dependencies), str(tmp_path / "node_modules"),
        ],
        check=True, timeout=15,
    )
    result = run(
        ["node", str(compiler), "--noEmit", "--pretty", "false"],
        cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_module_sources_round_trip_in_separate_project_repositories():
    one = UUID("6f47503f-b093-43ad-84cb-14d0db4dd6d7")
    two = UUID("58b95081-e02d-4c94-b886-1814fc8d9668")
    config = MaxProjectConfigPayload.default_for("Тестовое приложение")
    catalog = assemble_module_sources(
        one, config, ModuleComposition(preset="retail", modules=["catalog"])
    )
    booking = assemble_module_sources(
        two, config, ModuleComposition(preset="beauty", modules=["booking"])
    )

    first = repo.init_from_files(one, catalog.files, "Assemble MAX module app")
    second = repo.init_from_files(two, booking.files, "Assemble MAX module app")

    assert repo.read_files(one, first) == catalog.files
    assert repo.read_files(two, second) == booking.files
    with pytest.raises(ValueError, match=r"commit .* not found"):
        repo.read_files(one, second)


@pytest.mark.parametrize(
    "selection",
    [
        ModuleComposition(preset="retail", modules=["cart", "payments", "assistant"]),
        ModuleComposition(preset="beauty", modules=["booking"], integrations=["yookassa"]),
        ModuleComposition(preset="retail", modules=["catalog"], integrations=["moysklad"]),
        ModuleComposition(
            preset="cafe",
            modules=["orders", "booking", "analytics", "assistant"],
            integrations=list(get_args(IntegrationId)),
        ),
    ],
)
def test_optional_adapters_are_installed_only_when_selected(selection):
    package = assemble_module_sources(
        UUID("6f47503f-b093-43ad-84cb-14d0db4dd6d7"),
        MaxProjectConfigPayload.default_for("Склад"),
        selection,
    )
    providers = set(selection.integrations)
    paths = package.files
    relay = paths["src/app/api/omnia/owner/route.ts"]
    assert ("handleModuleIntegration" in relay) == bool(providers)
    if providers:
        assert relay.index("const identity = verifyOwnerAssertion(") < relay.index(
            "await handleModuleIntegration("
        )
    assert ("drizzle/0151_module_online_payments.sql" in paths) == ("yookassa" in providers)
    assert ("src/lib/modular/catalog/import.tsx" in paths) == bool(providers & {"moysklad", "iiko"})
    assert ("src/lib/modular/assistant/view.tsx" in paths) == ("assistant" in selection.modules)
