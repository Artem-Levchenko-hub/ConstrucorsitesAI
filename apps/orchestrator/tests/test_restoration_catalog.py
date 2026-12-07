"""Catalog evidence is observed; historical declarations cannot invent live semantics."""

import json
import re
from pathlib import Path

import pytest

from yleum_orchestrator.services.restoration_catalog import normalize_type


@pytest.mark.parametrize("self_reference", [False, True])
def test_foreign_key_cycles_are_ordinary_compatible_schema(self_reference):
    from yleum_orchestrator.services.restoration_data_contract import (
        DataContract,
        assess_contract,
    )

    names = ["a"] if self_reference else ["a", "b"]
    tables = [
        {
            "name": name,
            "columns": [{"name": "id", "type": "uuid"}, {"name": "parent_id", "type": "uuid"}],
            "foreign_keys": [
                {"column": "parent_id", "table": names[(index + 1) % len(names)], "target": "id"}
            ],
        }
        for index, name in enumerate(names)
    ]
    contract = DataContract(version=1, tables=tables)
    assert assess_contract(contract, contract).blockers == []


@pytest.mark.parametrize(
    "alias,canonical",
    [
        ("int", "integer"),
        ("int4", "integer"),
        ("bool", "boolean"),
        ("timestamp", "timestamp without time zone"),
        ("timestamptz", "timestamp with time zone"),
        ("varchar(80)", "character varying(80)"),
        ("numeric(12, 2)", "numeric(12,2)"),
        ("numeric (12,2)", "numeric(12,2)"),
        ("timestamp (3) with time zone", "timestamp(3) with time zone"),
        ("uuid", "uuid"),
        ("text", "text"),
    ],
)
def test_postgresql_aliases_are_normalized_exactly(alias, canonical):
    assert normalize_type(alias) == canonical


def test_table_without_owner_column_is_an_ordinary_compatible_table():
    from yleum_orchestrator.services.restoration_catalog import (
        contract_from_catalog,
        infer_ownership,
    )
    from yleum_orchestrator.services.restoration_data_contract import assess_contract

    tables = infer_ownership([{"name": "prices", "columns": [{"name": "note", "type": "text"}]}])
    assert "owner_column" not in tables[0] and "owner_reference" not in tables[0]
    data = catalog_payload()
    data["tables"].append(
        {
            **data["tables"][0],
            "name": "price_list",
            "columns": [{"name": "id", "type": "uuid"}, {"name": "title", "type": "text"}],
        }
    )
    live, blockers = contract_from_catalog(data)
    assert blockers == []
    assert [table.name for table in live.tables] == ["contacts", "price_list"]
    assert live.tables[1].owner_column is None and live.tables[1].owner_reference is None
    ordinary = type(live)(version=1, tables=[live.tables[1]])
    assert assess_contract(ordinary, live).blockers == []


def test_schema_changes_compare_primary_unique_and_fk_update():
    from yleum_orchestrator.services.restoration_data_contract import DataContract, assess_contract

    base = {
        "version": 1,
        "tables": [
            {
                "name": "contacts",
                "owner_column": "owner_id",
                "columns": [{"name": "id", "type": "uuid"}, {"name": "owner_id", "type": "text"}],
                "primary_key": ["id"],
                "unique_keys": [],
                "foreign_keys": [],
            }
        ],
    }
    old = DataContract.model_validate(base)
    for change in (
        {"primary_key": []},
        {"unique_keys": [["owner_id"]]},
        {
            "foreign_keys": [
                {"column": "id", "table": "contacts", "target": "id", "on_update": "CASCADE"}
            ]
        },
    ):
        current = {**base, "tables": [{**base["tables"][0], **change}]}
        assert (
            "constraints_changed:contacts"
            in assess_contract(old, DataContract.model_validate(current)).blockers
        )


def catalog_payload():
    return {
        "event_triggers": False,
        "tables": [
            {
                "name": "contacts",
                "columns": [
                    {"name": "id", "type": "uuid"},
                    {"name": "owner_id", "type": "text"},
                    {"name": "profile", "type": "jsonb"},
                ],
                "triggers": [],
                "primary_key": ["id"],
                "unique_keys": [],
                "checks": [],
                "foreign_keys": [],
                "custom_indexes": False,
                "custom_constraints": False,
                "composite_foreign_keys": False,
            }
        ],
    }


@pytest.mark.parametrize("flag", ["custom_indexes", "custom_constraints", "composite_foreign_keys"])
def test_unmodeled_catalog_constraints_are_blockers(flag):
    from yleum_orchestrator.services.restoration_catalog import contract_from_catalog

    data = catalog_payload()
    data["tables"][0][flag] = True
    _, blockers = contract_from_catalog(data)
    assert flag + ":contacts" in blockers


def test_enabled_event_trigger_blocks_even_empty_database():
    from yleum_orchestrator.services.restoration_catalog import contract_from_catalog

    _, blockers = contract_from_catalog({"tables": [], "event_triggers": True})
    assert blockers == ["enabled_event_triggers"]


def test_module_guards_are_bound_to_the_exact_observed_catalog():
    from yleum_orchestrator.services.restoration_catalog import (
        _OWNER_GUARD_TRIGGER,
        describe_catalog,
        same_guard_declarations,
    )

    migration_path = "drizzle/0003_owner_management.sql"
    managed_sql = (
        Path(__file__).resolve().parents[1] / "templates/max-miniapp-nextjs" / migration_path
    ).read_text(encoding="utf-8")
    function = re.search(r"max_guard_managed_snapshot\(\).*?\$\$(.*?)\$\$", managed_sql, re.S)
    assert function is not None
    index = "module_booking_single_reservation"
    data = catalog_payload()
    table = data["tables"][0]
    table.update(name="module_bookings", custom_indexes=[index], known_partial_indexes={
        index: f"CREATE UNIQUE INDEX {index} ON public.module_bookings USING btree"
        " (slot_id) WHERE (status <> 'cancelled'::text)",
    })
    guard = {**_OWNER_GUARD_TRIGGER, "source": function[1]}
    data["tables"].append({
        **catalog_payload()["tables"][0], "name": "max_business_actions", "triggers": [guard],
    })

    live, blockers, unsupported = describe_catalog(data)
    assert blockers == unsupported == []
    assert set(live.tables[0].observed_guard_digests) == {index}
    assert set(live.tables[1].observed_guard_digests) == {guard["name"]}
    guard["enabled"] = "D"
    table["known_partial_indexes"][index] += " AND true"
    changed, blockers, _ = describe_catalog(data)
    assert changed != live
    assert blockers == ["custom_indexes:module_bookings", "custom_triggers:max_business_actions"]
    assert same_guard_declarations({migration_path: managed_sql}, {
        migration_path: managed_sql, "src/app/page.tsx": "new interface",
    })
    assert not same_guard_declarations({migration_path: managed_sql}, {})


def test_live_catalog_never_invents_json_semantics():
    from yleum_orchestrator.services.restoration_catalog import contract_from_catalog

    live, _ = contract_from_catalog(catalog_payload())
    assert live.tables[0].columns[2].json_keys is None
    assert live.tables[0].columns[2].meaning is None


def test_historical_read_only_claim_cannot_green_unknown_live_json_writes():
    from yleum_orchestrator.services.restoration_catalog import (
        candidate_contract,
        contract_from_catalog,
    )
    from yleum_orchestrator.services.restoration_data_contract import assess_contract

    live, _ = contract_from_catalog(catalog_payload())
    historical = candidate_contract(
        object(),
        {
            ".omnia/data-contract.json": json.dumps(
                {
                    "version": 1,
                    "tables": [
                        {
                            "name": "contacts",
                            "owner_column": "owner_id",
                            "read_only": True,
                            "columns": [
                                {"name": "id", "type": "uuid"},
                                {"name": "owner_id", "type": "text"},
                                {"name": "profile", "type": "jsonb"},
                            ],
                            "primary_key": ["id"],
                        }
                    ],
                }
            )
        },
    )

    assert assess_contract(historical, live).blockers == [
        "json_write_contract_unknown:contacts.profile"
    ]


def test_json_named_user_trigger_is_not_controller_proof():
    from yleum_orchestrator.services.restoration_catalog import contract_from_catalog

    data = catalog_payload()
    data["tables"][0]["triggers"] = [{"name": "json_legitimate_looking"}]
    _, blockers = contract_from_catalog(data)
    assert blockers == ["custom_triggers:contacts"]


def test_startup_sql_is_rejected_before_candidate_execution():
    from yleum_orchestrator.services.restoration_catalog import candidate_contract

    with pytest.raises(ValueError, match="startup"):
        candidate_contract(
            object(), {"package.json": '{"scripts":{"prestart":"psql -f reset.sql"}}'}
        )


@pytest.mark.parametrize("schema", ["", "public."])
@pytest.mark.parametrize("suffix, columns", [
    ("availability", "resource_id, ends_on, starts_on"), ("return_date", "ends_on"),
])
def test_resource_indexes_require_the_exact_planner_definition(schema, suffix, columns):
    from yleum_orchestrator.services.restoration_catalog import CATALOG_SQL, describe_catalog

    relation = "module_resource_reservations"
    index = f"{relation}_{suffix}_idx"
    assert index in CATALOG_SQL
    definition = (
        f"CREATE INDEX {index} ON {schema}{relation} USING btree ({columns})"
        " WHERE (status = 'booked'::text)"
    )
    data = catalog_payload()
    table = data["tables"][0]
    table.update(name=relation, custom_indexes=[index], known_partial_indexes={index: definition})
    live, blockers, unsupported = describe_catalog(data)
    assert blockers == unsupported == []
    assert set(live.tables[0].observed_guard_digests) == {index}
    for changed in (
        definition.replace("booked", "cancelled"),
        definition.replace("ends_on", "starts_on"),
        definition.replace("CREATE INDEX", "CREATE UNIQUE INDEX"),
        definition.replace("public.", "").replace(" ON ", " ON other."),
    ):
        table["known_partial_indexes"] = {index: changed}
        observed, blockers, unsupported = describe_catalog(data)
        assert observed != live
        assert blockers == [f"custom_indexes:{relation}"]
        assert unsupported
