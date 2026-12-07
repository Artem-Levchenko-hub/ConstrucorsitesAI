"""The owner preview must work before and after a draft package upgrade."""

import json
from uuid import uuid4

import pytest

from yleum_orchestrator.services import module_catalog_preview as preview


@pytest.mark.parametrize("details,capabilities", [
    (False, None), (True, [False, False]), (True, [True, False]), (True, [True, True]),
    (True, [True, True, True]), (True, [False, False, True]),
])
def test_catalog_projection_follows_installed_tables(monkeypatch, details, capabilities):
    cursor = uuid4()
    item = dict(id=str(uuid4()), name="Кофе", description="", price_minor=25000, in_stock=3)
    calls = []

    def query(_backend, sql, **_kwargs):
        calls.append(sql)
        assert "BEGIN READ ONLY" in sql and "SET LOCAL ROLE" in sql
        if "to_regclass" in sql:
            return json.dumps(capabilities).encode()
        assert cursor.hex in sql and "WHERE visible" in sql
        has_details = bool(capabilities and capabilities[0])
        assert ("JOIN public.module_catalog_details" in sql) == has_details
        assert ("public.module_booking_slots" in sql) == bool(capabilities and capabilities[1])
        if capabilities and capabilities[0]:
            item.update(category="Напитки", photo="https://example.org/coffee.jpg")
        if capabilities and capabilities[1]:
            assert "other.id <> item.id" in sql
            item.update(bookable=True)
        has_kind = bool(capabilities and len(capabilities) > 2 and capabilities[2])
        assert ("public.module_catalog_kind" in sql) == has_kind
        if has_kind:
            item.update(kind="product")
        return json.dumps([item]).encode()

    monkeypatch.setattr(preview, "admin_sql", query)
    page = preview.read_module_catalog(object(), cursor, details=details)
    assert page.items[0].model_dump(mode="json", exclude_unset=True) == item
    assert len(calls) == (2 if details else 1)
