import hashlib
import json
from uuid import UUID

import pytest

from yleum_api.schemas.max_module_apps import ModuleComposition, ModuleInterfaceDesign
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services.max_module_interface import DESIGN_PATH, design_overlay
from yleum_api.services.max_module_package import (
    MODULE_OWNER_CONTRACT,
    MODULE_OWNER_ROUTE,
    assemble_module_sources,
)
from yleum_api.services.max_module_update import composition_overlay, interface_overlay
from yleum_api.services.max_project_kit import render_max_starter_files

PROJECT = UUID("723e14ff-8d81-41e6-9762-4e8d36da8c39")
CONFIG = MaxProjectConfigPayload.default_for("Тестовая мастерская")
SELECTION = ModuleComposition(preset="retail", modules=["analytics"])
LINK_SCHEMAS = {
    "drizzle/0202_module_admin_links.sql",
    "drizzle/0203_module_admin_revocations.sql",
}
LINK_SOURCE = "src/lib/modular/live-management/"


@pytest.fixture
def upgrade():
    current = assemble_module_sources(PROJECT, CONFIG, SELECTION).files
    starter = render_max_starter_files(CONFIG, PROJECT, portable=True)
    assert MODULE_OWNER_CONTRACT not in starter
    # Exact unextended owner endpoint in the previous released minimal package.
    endpoint = starter[MODULE_OWNER_ROUTE]
    assert hashlib.sha256(endpoint.encode()).hexdigest() == (
        "0e57236889bcfcbc09a367fa7b56eee0405ad4e8f26b7b8f024b4ea6213bc721"
    )
    previous = {
        p: v
        for p, v in current.items()
        if not p.startswith(LINK_SOURCE) and p != MODULE_OWNER_CONTRACT and p not in LINK_SCHEMAS
    }
    previous[MODULE_OWNER_ROUTE] = endpoint
    return previous, current


def test_owned_files_and_business_contract_survive_publication_upgrade(upgrade):
    previous, current = upgrade
    saved = {
        DESIGN_PATH: '{"roles":{"customer":{"home_title":"Наш клуб"}}}',
        "src/components/CustomProfile.tsx": "export const CustomProfile = () => null;",
        "package.json": '{"name":"custom-owner-project"}',
    }
    previous.update(saved)
    auth = "src/lib/omnia/management-auth.ts"
    del previous[auth]
    delta = composition_overlay(previous, current)
    assert delta[auth] == current[auth]
    assert delta[MODULE_OWNER_ROUTE] == current[MODULE_OWNER_ROUTE]
    assert json.loads(delta[MODULE_OWNER_CONTRACT])["resources"] == []
    assert {p for p in delta if p.startswith("drizzle/")} == LINK_SCHEMAS
    assert not saved.keys() & delta.keys()
    assert composition_overlay(previous | delta, current) == {}
    with pytest.raises(ValueError, match="project schema"):
        interface_overlay(previous, current)
    design = ModuleInterfaceDesign.model_validate({"roles": {"customer": {"home_title": "Дом"}}})
    assert set(design_overlay(previous, design, SELECTION)) == {DESIGN_PATH}


@pytest.mark.parametrize("path", [MODULE_OWNER_ROUTE, "src/lib/omnia/management-auth.ts"])
def test_manual_owner_and_security_changes_are_not_overwritten(upgrade, path):
    previous, current = upgrade
    previous[path] += "\n// Local deployment customization"
    with pytest.raises(ValueError, match="изменён вручную"):
        composition_overlay(previous, current)
