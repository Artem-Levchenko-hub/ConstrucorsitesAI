"""Characterize three real _process_prompt config/render consumers without AST."""

import builtins
import hashlib
import json
import re
import socket
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from yleum_api.core import config as core_config
from yleum_api.core.config import Settings
from yleum_api.models.generation_run import GenerationRun
from yleum_api.models.max_project_config import MaxProjectConfig
from yleum_api.models.message import Message
from yleum_api.models.project import Project
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services import (
    agent_native,
    integration_generation,
    max_data_evolution,
    max_project_kit,
    restoration_adaptation,
)
from yleum_api.services.generation import (
    acceptance,
    agent_generation,
    agent_pipeline,
    agent_preparation,
    agent_prompt,
    agent_publication,
    agent_recovery,
    agent_runtime,
    agent_seed,
    agent_verification,
    lifecycle,
    onboarding,
    progress,
    source_checkpoint,
)
from yleum_api.services.generation.recovery_requirements import frozen_requirements


class RenderBoundary(BaseException):
    pass


_LEGACY_DEPENDENCY_HASHES = {
    "package.json": "4cc5e3cd91a3e897d1f50a73b5e0d6599c4458ec1ff5933be1cc7b090ec6e80b",
    "pnpm-lock.yaml": "a91a9ccf05cbdcb8876256b780d24060b93f00c55f39557626b764d6b7866d94",
}

# Reviewed portable variant: only db:push/db:generate are removed. Keep an
# exact package pin, rather than exempting portable scripts or dependencies.
_PORTABLE_PACKAGE_HASH = "45181196afc31d10c92ec49543a529839ab8cc5ea1da07c0869419d89fe7c764"


_CHECKOUT_RECEIPT_HELPER = "src/lib/omnia/checkout-receipt.ts"
_CHECKOUT_RECEIPT_OVERRIDES = json.loads(
    (
        Path(__file__).parents[2]
        / "orchestrator/tests/fixtures/max_template_checkout_receipt_overrides.json"
    ).read_text(encoding="utf-8")
)
assert set(_CHECKOUT_RECEIPT_OVERRIDES) == {
    "src/app/api/omnia/integrations/[...path]/route.ts",
    "src/components/MaxAppProvider.tsx",
    _CHECKOUT_RECEIPT_HELPER,
    "src/lib/omnia/integration-client.ts",
}

_AITUNNEL_APP_AI_OVERRIDES = json.loads(
    (
        Path(__file__).parents[2]
        / "orchestrator/tests/fixtures/max_template_aitunnel_app_ai_overrides.json"
    ).read_text(encoding="utf-8")
)
assert set(_AITUNNEL_APP_AI_OVERRIDES) == {
    "src/app/api/omnia/integrations/[...path]/route.ts",
    "src/lib/omnia/integration-client.ts",
    "tests/starter.test.mjs",
}
_BOOKING_OVERRIDES = json.loads(
    (
        Path(__file__).parents[2]
        / "orchestrator/tests/fixtures/max_template_booking_overrides.json"
    ).read_text(encoding="utf-8")
)
assert set(_BOOKING_OVERRIDES) == {"src/app/api/omnia/integrations/[...path]/route.ts"}
_MODULE_INTEGRATION_OVERRIDES = json.loads(
    (
        Path(__file__).parents[2]
        / "orchestrator/tests/fixtures/max_template_module_integration_overrides.json"
    ).read_text(encoding="utf-8")
)
assert _MODULE_INTEGRATION_OVERRIDES.keys() == _BOOKING_OVERRIDES.keys() | {"src/app/layout.tsx"}


_LEGACY_PREVIEW_HASHES = {
    "src/app/api/max/session/route.ts": (
        "e7fa8b1280e174af0a31586a0cd81008dc3b42dd94bbad9999533f7d3a4161a3"
    ),
    "src/app/api/omnia/preview-session/route.ts": (
        "2b0413098b44e778c2d317d46895b7d4b5e9452a3a819dd733e8de32148ff507"
    ),
    "src/components/MaxAppProvider.tsx": (
        "c0cc8a4e4dd384e4074afc8b41e0ae70395264f28e3ae2841ab0ac37e2500333"
    ),
}


_LEGACY_ANALYTICS_HASHES = {
    "src/app/api/max/session/route.ts": (
        "8574fb957de0f9e98b7a81832f139670282eac029f9a643b361ea97e380badc7"
    ),
    "src/app/api/omnia/actions/route.ts": (
        "7a367d6f19e6bc53e1c6ca28b30c9c335f894f36a7d716af5479196103e83dda"
    ),
    "src/app/api/omnia/events/route.ts": (
        "28b7c7c84d10335b7f7bee5ba4726c362b24da2b5c7d050d39bd1e8b3de7341a"
    ),
}


def _consent_overrides():
    fixtures = Path(__file__).parents[2] / "orchestrator/tests/fixtures"
    overrides = json.loads(
        (fixtures / "max_template_consent_overrides.json").read_text(encoding="utf-8")
    )
    assert set(overrides) == {
        "src/app/api/omnia/consents/route.ts",
        "src/app/api/omnia/integrations/[...path]/route.ts",
        "src/lib/omnia/client.ts",
        "src/lib/omnia/consent.ts",
    }
    return overrides


@pytest.mark.parametrize("portable", [False, True])
def test_render_includes_locked_reviewed_consent_dependency(portable):
    config = MaxProjectConfigPayload(app_name="Contract", app_type="custom", summary="Contract")
    files = max_project_kit.render_max_starter_files(config, UUID(int=1), portable=portable)
    helper = "src/lib/omnia/consent.ts"
    assert helper in files, "rendered routes must include their consent dependency"
    assert helper in max_project_kit.MAX_SECURITY_LOCKED_FILES
    assert (
        hashlib.sha256(files[helper].encode()).hexdigest() == _consent_overrides()[helper]["sha256"]
    )


def _normalize_reviewed_client(files):
    """Pin the new managed client, then keep every historical render golden exact."""
    path = "src/lib/omnia/client.ts"
    overrides = _consent_overrides()
    assert hashlib.sha256(files[path].encode()).hexdigest() == overrides[path]["sha256"], path
    legacy = json.loads(
        (Path(__file__).parent / "fixtures/max_config_render_legacy_client.json").read_text(
            encoding="utf-8"
        )
    )
    assert set(legacy) == {"revision", "path", "sha256", "source"}
    assert legacy["revision"] == "d9e4957c81424dbcd3b2ecbf19bce0ba9a692174"
    assert legacy["path"] == path
    assert legacy["sha256"] == ("b693c0330619fea290dce6dfb82e7e6b0bc36f8ed63460903ecb483f07d1697a")
    assert hashlib.sha256(legacy["source"].encode()).hexdigest() == legacy["sha256"], path
    normalized = dict(files)
    normalized[path] = legacy["source"]
    return normalized


def _normalize_managed_order_receipts(files):
    """Pin both reviewed files before projecting them onto the frozen render."""
    fixtures = Path(__file__).parents[2] / "orchestrator/tests/fixtures"
    reviewed = json.loads(
        (fixtures / "shared_public_readme_overrides.json").read_text(encoding="utf-8")
    )
    action = json.loads(
        (fixtures / "max_template_action_write_overrides.json").read_text(encoding="utf-8")
    )
    legacy = json.loads(
        (Path(__file__).parent / "fixtures/max_config_render_legacy_orders.json").read_text(
            encoding="utf-8"
        )
    )
    frozen = {
        "src/lib/omnia/integration-client.ts": (
            "b4eda845fe2b8d62e403a9e1f3f041940a5b2987a12c4a303b72eb3f206ba885"
        ),
        "src/app/api/omnia/integrations/[...path]/route.ts": (
            "78b2b20d6fe76e89ae3001ef7524ff9d9b36bbc24b35223ad7c9ca9aae2744cb"
        ),
    }
    assert legacy["revision"] == "a67b7cd7856326178ffea99e39aae90c6ee389a6"
    assert set(legacy["files"]) == set(frozen)
    current_entries = (
        _CHECKOUT_RECEIPT_OVERRIDES
        | _AITUNNEL_APP_AI_OVERRIDES
        | _BOOKING_OVERRIDES
        | _MODULE_INTEGRATION_OVERRIDES
    )
    normalized = dict(files)
    for path, baseline_hash in frozen.items():
        actual = files[path]
        entry = (
            _consent_overrides()[path]
            if path.endswith("route.ts")
            else reviewed[f"max-miniapp-nextjs/{path}"]
        )
        baseline = legacy["files"][path]
        assert baseline["sha256"] == baseline_hash
        assert hashlib.sha256(baseline["source"].encode()).hexdigest() == baseline_hash
        declaration = None
        if path.endswith("route.ts"):
            match = re.search(r'^const PROJECT_ID = ("[^"\n]*");$', actual, re.M)
            assert match is not None
            identity = json.loads(match.group(1))
            assert identity == "" or str(UUID(identity)) == identity
            declaration = match.group(0)
            actual = actual.replace(
                declaration, 'const PROJECT_ID = process.env.OMNIA_PROJECT_ID || "";', 1
            )
        else:
            assert entry["sha256"] == action[path]["sha256"]
        assert hashlib.sha256(actual.encode()).hexdigest() == current_entries[path]["sha256"], path
        normalized[path] = (
            baseline["source"].replace(
                'const PROJECT_ID = process.env.OMNIA_PROJECT_ID || "";', declaration, 1
            )
            if declaration
            else baseline["source"]
        )
    return normalized


def _normalize_consent(files):
    """Pin the current route/helper, then project only these onto historical bytes."""
    overrides = _consent_overrides()
    legacy = json.loads(
        (Path(__file__).parent / "fixtures/max_config_render_legacy_consent.json").read_text(
            encoding="utf-8"
        )
    )
    route = "src/app/api/omnia/consents/route.ts"
    helper = "src/lib/omnia/consent.ts"
    baseline_hash = "8231cbfbe1b1e23d5170d4304e3b7c9df985bbbe92835dbd496ea903c4f21a55"
    assert set(legacy) == {"revision", "path", "sha256", "source"}
    assert legacy["revision"] == "684e4a2e889624c71b7efd794bbd45f1a4760950"
    assert legacy["path"] == route and legacy["sha256"] == baseline_hash
    assert hashlib.sha256(legacy["source"].encode()).hexdigest() == baseline_hash
    for path in (route, helper):
        assert path in files, path
        assert hashlib.sha256(files[path].encode()).hexdigest() == overrides[path]["sha256"], path
    normalized = dict(files)
    normalized[route] = legacy["source"]
    normalized.pop(helper)
    return normalized


def _normalize_analytics(files):
    fixtures = Path(__file__).parents[2] / "orchestrator/tests/fixtures"
    overrides = json.loads(
        (fixtures / "max_template_analytics_overrides.json").read_text(encoding="utf-8")
    )
    legacy = json.loads(
        (Path(__file__).parent / "fixtures/max_config_render_legacy_analytics.json").read_text(
            encoding="utf-8"
        )
    )
    helper = "src/lib/omnia/analytics.ts"
    added = {helper, "src/lib/omnia/activity.ts", "src/app/api/omnia/telemetry/route.ts"}
    assert legacy["revision"] == "20382350beccf2da361db1f6c9e9425a91b9267c"
    assert set(overrides) == set(_LEGACY_ANALYTICS_HASHES) | added
    overrides[helper] = _owner_overrides()[helper]
    assert set(legacy["files"]) == set(_LEGACY_ANALYTICS_HASHES)
    normalized = dict(files)
    for path, entry in overrides.items():
        actual = files[path]
        if path == helper:
            match = re.search(r'^  const project = ("[^"\n]*");$', actual, re.M)
            assert match is not None
            identity = json.loads(match.group(1))
            assert identity == "" or str(UUID(identity)) == identity
            actual = actual.replace(
                match.group(0),
                ('  const project = process.env.OMNIA_PROJECT_ID || '
                 'process.env.YLEUM_OWNER_PROJECT_ID || "";'),
                1,
            )
        assert hashlib.sha256(actual.encode()).hexdigest() == entry["sha256"], path
        if path in added:
            normalized.pop(path)
        else:
            baseline = legacy["files"][path]["source"]
            assert hashlib.sha256(baseline.encode()).hexdigest() == _LEGACY_ANALYTICS_HASHES[path]
            normalized[path] = baseline
    return normalized


def _normalize_preview_renewal(files):
    fixtures = Path(__file__).parents[2] / "orchestrator/tests/fixtures"
    overrides = json.loads(
        (fixtures / "max_template_preview_renewal_overrides.json").read_text(encoding="utf-8")
    )
    added = "src/lib/max/owner-preview-renewal.ts"
    assert set(overrides) == set(_LEGACY_PREVIEW_HASHES) | {added}
    legacy = json.loads(
        (
            Path(__file__).parent / "fixtures/max_config_render_legacy_preview_renewal.json"
        ).read_text(encoding="utf-8")
    )
    assert legacy["revision"] == "de9800fc2dccaf614cb9ca97c530629f3f0485c2"
    assert set(legacy["files"]) == set(_LEGACY_PREVIEW_HASHES)
    normalized = dict(files)
    preview_path = "src/app/api/omnia/preview-session/route.ts"
    sentinel = 'const MANAGED_PROJECT_ID: string = "__OMNIA_PROJECT_ID__";'
    for path, entry in overrides.items():
        actual = files[path]
        declaration = None
        if path == preview_path:
            match = re.search(r'^const MANAGED_PROJECT_ID: string = ("[^"\n]*");$', actual, re.M)
            assert match is not None
            literal = match.group(1)
            identity = json.loads(literal)
            assert identity == "" or str(UUID(identity)) == identity
            declaration = match.group(0)
            actual = actual.replace(declaration, sentinel, 1)
        reviewed_entry = _CHECKOUT_RECEIPT_OVERRIDES.get(path, entry)
        assert hashlib.sha256(actual.encode("utf-8")).hexdigest() == reviewed_entry["sha256"], path
        if path == added:
            normalized.pop(path)
        else:
            baseline = legacy["files"][path]["source"]
            assert (
                hashlib.sha256(baseline.encode("utf-8")).hexdigest()
                == (_LEGACY_PREVIEW_HASHES[path])
            ), path
            normalized[path] = (
                baseline.replace(sentinel, declaration, 1) if declaration else baseline
            )
    return normalized


def _normalize_compliance(files):
    """Require the reviewed footer bytes before projecting the unchanged historical golden."""
    path = "src/components/YleumCompliance.tsx"
    fixtures = Path(__file__).parents[2] / "orchestrator/tests/fixtures"
    reviewed = json.loads(
        (fixtures / "max_template_compliance_overrides.json").read_text(encoding="utf-8")
    )
    assert set(reviewed) == {path}
    assert hashlib.sha256(files[path].encode()).hexdigest() == reviewed[path]["sha256"], path
    legacy = json.loads(
        (Path(__file__).parent / "fixtures/max_config_render_legacy_compliance.json").read_text(
            encoding="utf-8"
        )
    )
    assert set(legacy) == {"revision", "path", "sha256", "source"}
    assert legacy["revision"] == "5d7f281f3534f7218ca292cea029cd1eeeda4b4e"
    assert legacy["path"] == path
    assert legacy["sha256"] == "1663ed0ad3873d762518f9c7644e5ec7b7fff3007c9df73979b761c6e6193e20"
    assert hashlib.sha256(legacy["source"].encode()).hexdigest() == legacy["sha256"], path
    return files | {path: legacy["source"]}


def _normalize_catalog(files):
    fixtures = Path(__file__).parents[2] / "orchestrator/tests/fixtures"
    reviewed = json.loads(
        (fixtures / "max_template_catalog_overrides.json").read_text(encoding="utf-8")
    )
    added = {
        "src/lib/omnia/catalog-server.ts", "src/lib/omnia/catalog-actions.ts",
        "src/lib/omnia/catalog-client.ts",
    }
    assert set(reviewed) == added | {"tests/catalog-config.test.mjs"}
    normalized = dict(files)
    for path in added:
        assert hashlib.sha256(files[path].encode()).hexdigest() == reviewed[path]["sha256"], path
        normalized.pop(path)
    return normalized


def _owner_overrides():
    fixtures = Path(__file__).parents[2] / "orchestrator/tests/fixtures"
    reviewed = json.loads(
        (fixtures / "max_template_owner_management_overrides.json").read_text(encoding="utf-8")
    )
    assert set(reviewed) == {
    'compat/legacy-orders-owner-mirror.sql.template',
    'src/lib/omnia/management-config.ts',
    'src/lib/omnia/management-auth.ts',
    'src/lib/omnia/management-store.ts',
    'src/lib/omnia/management-resources.ts',
    'src/lib/omnia/business-client.ts',
    'src/lib/omnia/identity-scope.ts',
    'src/lib/omnia/business-server.ts',
    'src/app/api/omnia/owner/route.ts',
    'src/app/api/omnia/business/[resource]/route.ts',
    'src/lib/omnia/app-profile-client.ts',
    'src/lib/omnia/app-profile-actions.ts',
    'drizzle/0003_owner_management.sql',
    'next.config.ts',
    'src/lib/omnia/analytics.ts',
}
    return reviewed


def _normalize_owner_management(files):
    reviewed = _owner_overrides()
    normalized = dict(files)
    for path, entry in reviewed.items():
        if path == "compat/legacy-orders-owner-mirror.sql.template":
            # The packaged recipe is not an automatically rendered migration.
            assert path not in files
            assert hashlib.sha256(
                max_project_kit._template_file(path).encode()
            ).hexdigest() == entry["sha256"], path
            continue
        if path == "src/lib/omnia/analytics.ts":
            continue  # Has a project literal; checked by _normalize_analytics.
        if path == "drizzle/0003_owner_management.sql" and path not in files:
            continue  # Legacy configs must not acquire this migration.
        assert hashlib.sha256(files[path].encode()).hexdigest() == entry["sha256"], path
        # These are newly delivered managed files, including next.config.ts.
        # The historical managed-render golden did not include that build file.
        normalized.pop(path)
    return normalized


def _normalize_checkout_receipt(files):
    source = files[_CHECKOUT_RECEIPT_HELPER]
    assert _CHECKOUT_RECEIPT_HELPER in max_project_kit.MAX_SECURITY_LOCKED_FILES
    for name, marker in (
        ("realKey", "__YLEUM_CHECKOUT_RECEIPT_PUBLIC_KEY__"),
        ("fixtureKey", "__YLEUM_MEAL_FIXTURE_PUBLIC_KEY__"),
    ):
        declarations = re.findall(rf'^const {name} = ("[^"\n]*");$', source, re.M)
        assert len(declarations) == 1
        key = json.loads(declarations[0])
        # An unconfigured issuer renders an empty pin to fail verification closed.
        if key:
            assert isinstance(load_pem_public_key(key.encode("ascii")), Ed25519PublicKey)
        source = source.replace(
            f"const {name} = {declarations[0]};", f'const {name} = "{marker}";', 1,
        )
    assert hashlib.sha256(source.encode()).hexdigest() == (
        _CHECKOUT_RECEIPT_OVERRIDES[_CHECKOUT_RECEIPT_HELPER]["sha256"]
    ), _CHECKOUT_RECEIPT_HELPER
    normalized = dict(files)
    normalized.pop(_CHECKOUT_RECEIPT_HELPER)
    return normalized


def _normalize_aitunnel_starter_test(files):
    path = "tests/starter.test.mjs"
    if path not in files:  # Only the starter renderer owns this file.
        return files
    legacy = json.loads(
        (Path(__file__).parent / "fixtures/max_config_render_legacy_aitunnel_starter_test.json")
        .read_text(encoding="utf-8")
    )
    assert legacy["revision"] == "31900de72c29b4883bfc60b43169ec32aef9eebf"
    assert legacy["path"] == path
    assert legacy["sha256"] == "eb2a65147905244ae36eb4a51c4540f38c918c04d9c832e403c886855e68bdd6"
    assert hashlib.sha256(legacy["source"].encode()).hexdigest() == legacy["sha256"]
    assert hashlib.sha256(files[path].encode()).hexdigest() == (
        _AITUNNEL_APP_AI_OVERRIDES[path]["sha256"]
    ), path
    return {**files, path: legacy["source"]}


def _normalize_module_layout(files):
    path = "src/app/layout.tsx"
    if path not in files:
        return files
    reviewed = _MODULE_INTEGRATION_OVERRIDES[path]["sha256"]
    assert hashlib.sha256(files[path].encode()).hexdigest() == reviewed, path
    fixture = Path(__file__).parent / "fixtures/max_config_render_legacy_layout.json"
    original = json.loads(fixture.read_text(encoding="utf-8"))["source"]
    assert hashlib.sha256(original.encode()).hexdigest() == (
        "a138893ed4a6400ec073a565496b41ea964acfad37d5c25a22005d83a4c3f142"
    )
    return files | {path: original}


def _reviewed_render_signature(files, *, portable=False):
    """Validate reviewed overrides before fingerprinting the historical SDK view."""
    fixture = Path(__file__).parent / "fixtures/max_portable_app_starter.json"
    starter_overrides = json.loads(fixture.read_text(encoding="utf-8"))
    assert set(starter_overrides) == set(max_project_kit.MAX_APP_STARTER_FILES)
    if portable and "tests/starter.test.mjs" in files:
        files = dict(files)
        for path, sha256 in starter_overrides.items():
            assert hashlib.sha256(files.pop(path).encode()).hexdigest() == sha256, path
    else:
        assert not set(starter_overrides).intersection(files)
    files = _normalize_module_layout(files)
    files = _normalize_aitunnel_starter_test(
        _normalize_checkout_receipt(_normalize_catalog(_normalize_owner_management(files)))
    )
    fixture_root = Path(__file__).parent / "fixtures"
    legacy = json.loads(
        (fixture_root / "max_config_render_legacy_dependencies.json").read_text(encoding="utf-8")
    )
    assert legacy["revision"] == "49b071162a5017374b96a193c23b9d48e4cf0995"
    assert set(legacy["files"]) == set(_LEGACY_DEPENDENCY_HASHES)
    overrides_path = (
        Path(__file__).parents[2]
        / "orchestrator/tests/fixtures/max_template_dependency_overrides.json"
    )
    overrides = json.loads(overrides_path.read_text(encoding="utf-8"))
    # Project only these two verified dependency blobs back to the old baseline;
    # all other rendered bytes must still match the unchanged original golden.
    original_dependencies = _normalize_compliance(
        _normalize_preview_renewal(
            _normalize_analytics(
                _normalize_reviewed_client(_normalize_managed_order_receipts(_normalize_consent(files)))
            )
        )
    )
    # This test tool was added after the historical render fixture.
    # Verify its exact released bytes before comparing the older files.
    helper = "scripts/first-use.mjs"
    assert hashlib.sha256(original_dependencies.pop(helper).encode()).hexdigest() == (
        overrides[helper]["sha256"]
    )
    for path, frozen_hash in _LEGACY_DEPENDENCY_HASHES.items():
        reviewed_hash = (
            _PORTABLE_PACKAGE_HASH
            if portable and path == "package.json"
            else overrides[path]["sha256"]
        )
        assert hashlib.sha256(files[path].encode()).hexdigest() == reviewed_hash, path
        baseline = legacy["files"][path]
        assert hashlib.sha256(baseline.encode()).hexdigest() == frozen_hash, path
        original_dependencies[path] = baseline
    support_path = "src/app/support/page.tsx"
    support_override = json.loads(
        (overrides_path.parent / "max_template_support_overrides.json").read_text(encoding="utf-8")
    )
    assert set(support_override) == {support_path}
    assert (
        hashlib.sha256(files[support_path].encode()).hexdigest()
        == (support_override[support_path]["sha256"])
    ), support_path
    legacy_support = json.loads(
        (fixture_root / "max_config_render_legacy_support.json").read_text(encoding="utf-8")
    )
    assert legacy_support["revision"] == "65322513e1a4eeee42a9195bb5747d14179928e1"
    assert legacy_support["path"] == support_path
    assert hashlib.sha256(legacy_support["source"].encode()).hexdigest() == (
        "c532e2fd9be3327afefa8f380ad7cdbe18231362b499241a75e785e8f55f5706"
    )
    original_dependencies[support_path] = legacy_support["source"]
    digest = hashlib.sha256(
        json.dumps(original_dependencies, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    return {"files": len(original_dependencies), "sha256": digest}


def _assert_render_golden(files, expected, *, portable=False):
    actual = _reviewed_render_signature(files, portable=portable)
    assert actual == expected
    return actual["sha256"]


@pytest.mark.parametrize("portable", [False, True])
@pytest.mark.parametrize("fallback", ["long", "empty", "named"])
def test_neutral_fallback_render_changes_only_public_summary(fallback, portable):
    prompt = "" if fallback == "empty" else "Создай сервис " + "я" * 1050
    app_name = "Named fallback" if fallback == "named" else "MAX Mini App"
    legacy = MaxProjectConfigPayload(
        app_name=app_name,
        app_type="custom",
        summary=prompt[:1000] or "Сервис внутри MAX",
    )
    neutral = MaxProjectConfigPayload.default_for(app_name)
    legacy_payload, neutral_payload = legacy.model_dump(), neutral.model_dump()
    assert neutral.summary == "Мини-приложение для пользователей MAX"
    assert {key for key in legacy_payload if legacy_payload[key] != neutral_payload[key]} == {
        "summary",
    }
    before = max_project_kit.render_max_starter_files(legacy, UUID(int=1), portable=portable)
    after = max_project_kit.render_max_starter_files(neutral, UUID(int=1), portable=portable)
    assert before.keys() == after.keys()
    config_path = "src/lib/omnia/max-config.ts"
    assert {path for path in before if before[path] != after[path]} == {config_path}
    marker = "export const omniaMaxConfig: YleumMaxConfig = "
    public_configs = []
    for files in (before, after):
        assert files[config_path].count(marker) == 1
        body = files[config_path].split(marker, 1)[1]
        assert body.endswith(";\n")
        public_configs.append(json.loads(body[:-2]))
    old_public, new_public = public_configs
    assert old_public.pop("summary") == legacy.summary
    assert new_public.pop("summary") == neutral.summary
    assert old_public == new_public
    if prompt:
        assert not any(prompt[:64] in content for content in after.values())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "caller,stored,portable,fallback,fault",
    [
        (caller, stored, portable, "long", None)
        for caller in ["seed", "aborted_rollback", "verification_rollback"]
        for stored in [False, True]
        for portable in [False, True]
    ]
    + [
        (caller, False, False, fallback, None)
        for caller in ["seed", "aborted_rollback", "verification_rollback"]
        for fallback in ["empty", "named"]
    ]
    + [
        (caller, True, False, "long", fault)
        for caller in ["seed", "aborted_rollback", "verification_rollback"]
        for fault in ["read", "validation", "render"]
    ],
)
async def test_real_process_config_render(caller, stored, portable, fallback, fault, monkeypatch):
    pid, uid, mid, rid = (UUID(int=i) for i in range(1, 5))
    state = {"model_ran": False, "runtime_probed": False, "config_reads": 0}
    rendered = []
    # Snapshot is the full staged tree, including seed; export is only the model diff.
    workspace_files: dict[str, str] = {}
    prompt = "Создай сервис " + "я" * 1050
    if fallback == "empty":
        prompt = ""
    # Empty synthesized render context is valid here, but normal admission has
    # a nonempty original user turn. Preserve its real owned Message/run link.
    original_prompt = prompt or "Создай сервис внутри MAX"
    user_message = Message(id=UUID(int=6), project_id=pid, role="user", content=original_prompt)
    assistant_message = Message(
        id=mid, project_id=pid, role="assistant", content="", agent_steps=None,
    )
    run = GenerationRun(id=rid, project_id=pid, user_id=uid, status="running", agent_state={},
                        idempotency_key="config-render-contract",
                        prompt_hash=hashlib.sha256(original_prompt.encode()).hexdigest(),
                        user_message_id=user_message.id, assistant_message_id=mid)
    project = Project(
        id=pid, owner_id=uid,
        template="max_miniapp",
        slug="isolated-config-baseline",
        name="",
        design_preset_id="retail",
        image_gen_enabled=False,
        discovery_spec=None,
        language="ru",
        source="native",
    )
    if fallback == "named":
        project.name = "Named fallback"
    settings = Settings(
        _env_file=None,
        database_url="postgresql://test:test@127.0.0.1:1/unused",
        jwt_secret="baseline-only-unused-signing-secret",
    ).model_copy(
        update={
            "use_project_memory": False,
            "use_agentic_builder": True,
            "agentic_builder_canary_users": "",
            "use_design_intelligence_plugin": False,
            "use_design_mood": False,
            "use_skill_injection": False,
            "max_project_shell_enabled": False,
            "use_max_finalization_coordinator": False,
            "use_native_agent": True,
        }
    )

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def get(self, model, ident, **_kwargs):
            if model is Project:
                return project if ident == pid else None
            if model is GenerationRun:
                return run if ident == rid else None
            if model is Message:
                return {user_message.id: user_message, assistant_message.id: assistant_message}.get(
                    ident
                )
            if model is MaxProjectConfig:
                state["config_reads"] += 1
                target = (caller == "seed" and state["config_reads"] == 2) or state["model_ran"]
                if target and fault == "read":
                    raise RuntimeError("baseline-read-failure")
                if target and fault == "validation":
                    return SimpleNamespace(owner_id=uid, config_version=7, config={"app_name": []})
                if stored:
                    return SimpleNamespace(
                        owner_id=uid, config_version=7,
                        config=MaxProjectConfigPayload(
                            app_name="Changed after agent"
                            if state["model_ran"]
                            else "Initial config",
                            app_type="custom",
                            summary="Persisted summary",
                        ).model_dump(mode="json")
                    )
            return None

        async def execute(self, stmt):
            return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))

        async def scalar(self, stmt):
            return 0

        async def commit(self):
            pass

        async def refresh(self, value):
            pass

        def expunge(self, value):
            pass

    fixture_session = Session()
    assert await fixture_session.get(Message, run.user_message_id) is user_message
    assert await fixture_session.get(Message, run.assistant_message_id) is assistant_message
    assert await fixture_session.get(Message, UUID(int=99)) is None
    assert assistant_message.id != user_message.id and assistant_message.project_id == pid

    def no_network(*args, **kwargs):
        raise AssertionError("network forbidden")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    for owner in (
        acceptance,
        agent_generation,
        agent_pipeline,
        agent_preparation,
        agent_prompt,
        agent_publication,
        agent_recovery,
        agent_runtime,
        agent_verification,
        lifecycle,
        onboarding,
    ):
        monkeypatch.setattr(owner, "get_settings", lambda: settings)
    monkeypatch.setattr(core_config, "get_settings", lambda: settings)
    monkeypatch.setattr(lifecycle, "get_engine", lambda: object())
    monkeypatch.setattr(lifecycle, "async_sessionmaker", lambda *a, **k: Session)
    monkeypatch.setattr(
        restoration_adaptation, "append_adaptation_context", AsyncMock(return_value="")
    )
    monkeypatch.setattr(lifecycle, "clear_stream_state", AsyncMock())
    monkeypatch.setattr(lifecycle, "publish_event", AsyncMock())
    event_sequence = 0

    async def append_event(_session, **kwargs):
        nonlocal event_sequence
        event_sequence += 1
        return SimpleNamespace(
            id=UUID(int=100 + event_sequence), generation_run_id=kwargs["run_id"],
            project_id=kwargs["project_id"], message_id=kwargs["message_id"],
            event_type=kwargs["event_type"], seq=event_sequence, payload=dict(kwargs["payload"]),
        )

    monkeypatch.setattr(progress, "append_generation_event", append_event)
    monkeypatch.setattr(progress, "generation_event_envelope", lambda event: {})
    monkeypatch.setattr(lifecycle, "set_generation_run_status", AsyncMock())
    monkeypatch.setattr(agent_preparation, "_build_agent_seed_parts", AsyncMock(return_value=[]))

    async def apply_files(*, files, **kwargs):
        for path, content in files.items():
            if content == "":
                workspace_files.pop(path, None)
            else:
                workspace_files[path] = content

    monkeypatch.setattr(agent_seed, "_apply_project_cell_preview_files", apply_files)
    monkeypatch.setattr(agent_recovery, "_apply_project_cell_preview_files", apply_files)
    monkeypatch.setattr(integration_generation, "generation_context", AsyncMock(return_value=""))
    monkeypatch.setattr(max_data_evolution, "build_max_agent_guide", AsyncMock(return_value=""))

    product = {"src/app/page.tsx": "export default function Page(){return <main>Service</main>}"}
    # Ячейка есть у КАЖДОГО проекта — запасного контейнера больше нет, и
    # «не переносимая» ячейка отличается от переносимой только возможностями.
    handle = SimpleNamespace(
        seed_business_config=AsyncMock(),
        capabilities={"portable_machine": portable},
        is_portable=lambda: portable,
        snapshot_files=AsyncMock(side_effect=lambda: dict(workspace_files)),
        export_files=AsyncMock(return_value=product),
        release=AsyncMock(),
    )
    monkeypatch.setattr(
        agent_runtime,
        "_prepare_max_runtime_context",
        AsyncMock(
            return_value={
                "project_cell_handle": handle,
                "base_agent_executor": AsyncMock(),
                "max_shell_enabled": False,
                "active_max_locked_files": max_project_kit.MAX_SECURITY_LOCKED_FILES,
                "agent_result": None,
            }
        ),
    )
    monkeypatch.setattr(agent_runtime, "_project_cell_build", AsyncMock(return_value={"ok": True}))

    async def model(**kwargs):
        state["model_ran"] = True
        workspace_files.update(product)
        return lifecycle.agent_builder.AgentResult(
            done=caller == "verification_rollback",
            summary="Baseline result",
            files=dict(product),
            steps=1,
            stop_reason="done" if caller == "verification_rollback" else "max_steps_red",
        )

    monkeypatch.setattr(agent_native, "run_native_build", model)

    async def runtime_status(*args, **kwargs):
        state["runtime_probed"] = True
        return {"ok": False, "status_code": 500, "error": "baseline-runtime-red"}

    monkeypatch.setattr(agent_runtime, "_project_cell_runtime_check", runtime_status)

    real_render = max_project_kit.render_max_starter_files

    def render(config, project_id, *, portable=False):
        target = caller == "seed" or state["model_ran"]
        if target and fault == "render":
            raise RuntimeError("baseline-render-failure")
        files = real_render(config, project_id, portable=portable)
        rendered.append((config.model_dump(mode="json"), project_id, portable, files))
        if target:
            raise RenderBoundary()
        return files

    monkeypatch.setattr(max_project_kit, "render_max_starter_files", render)

    handled = []
    if fault:
        handler_prefix = {
            "seed": "[PP] MAX starter preparation skipped:",
            "aborted_rollback": "[PP] first-MAX safe fallback failed:",
            "verification_rollback": "[PP] native final verification rollback failed:",
        }[caller]
        real_print = builtins.print

        def observe_handler(*args, **kwargs):
            value = " ".join(map(str, args))
            if value.startswith(handler_prefix):
                assert (
                    "validation errors for MaxProjectConfigPayload"
                    if fault == "validation"
                    else f"baseline-{fault}-failure"
                ) in value
                handled.append(handler_prefix)
                raise RenderBoundary()
            real_print(*args, **kwargs)

        monkeypatch.setattr(builtins, "print", observe_handler)

    with pytest.raises(RenderBoundary):
        await lifecycle._process_prompt(
            rid,
            pid,
            uid,
            UUID(int=6),
            mid,
            None,
            prompt,
            "test-model",
            orchestrate=True,
        )
    requirements = frozen_requirements(run)
    assert run.prompt_hash == hashlib.sha256(original_prompt.encode()).hexdigest()
    assert any(not requirement.required and requirement.text == original_prompt
               for requirement in requirements)
    assert any(requirement.required and requirement.check_kind == "manual"
               and requirement.text == original_prompt for requirement in requirements)
    if caller != "seed":
        checkpoint = run.agent_state["source_checkpoint"]
        assert checkpoint["baseline_sha"] is None
        data = source_checkpoint._get_checkpoint(pid, rid, checkpoint["digest"])
        assert data is not None
        saved = source_checkpoint.decode_checkpoint(
            data, project_id=pid, user_id=uid, run_id=rid, baseline_sha=None,
        )
        assert saved is not None
        assert saved["files"]["src/app/page.tsx"] == product["src/app/page.tsx"]
    if fault:
        assert handled == [handler_prefix]
        assert len(rendered) == (0 if caller == "seed" else 1)
        assert state["model_ran"] == (caller != "seed")
        assert state["runtime_probed"] == (caller == "verification_rollback")
        return
    assert len(rendered) == (1 if caller == "seed" else 2)
    assert state["model_ran"] == (caller != "seed")
    assert state["runtime_probed"] == (caller == "verification_rollback")
    assert state["config_reads"] == (2 if caller == "seed" else 3)
    config, actual_pid, actual_portable, files = rendered[-1]
    assert actual_pid == pid and actual_portable is portable
    assert config["app_name"] == (
        ("Initial config" if caller == "seed" else "Changed after agent")
        if stored
        else project.name or "MAX Mini App"
    )
    assert config["summary"] == (
        "Persisted summary" if stored else "Мини-приложение для пользователей MAX"
    )
    assert "src/app/api/omnia/actions/[id]/route.ts" in files
    golden = json.loads(
        (Path(__file__).parent / "fixtures/max_config_render_golden.json").read_text(
            encoding="utf-8"
        )
    )
    key = f"{caller}:{stored}:{portable}" + (f":{fallback}" if fallback != "long" else "")
    digest = _assert_render_golden(files, golden[key], portable=portable)
    print(f"BASELINE {key} files={len(files)} sha256={digest}")


@pytest.mark.parametrize(
    "changed",
    [
        "src/lib/omnia/client.ts",
        "src/lib/omnia/business-client.ts",
        "src/lib/omnia/management-store.ts",
        "next.config.ts",
        "src/lib/max/session.ts",
        "package.json",
        "package scripts",
        "pnpm-lock.yaml",
        "src/app/support/page.tsx",
        "src/components/YleumCompliance.tsx",
        "src/lib/max/owner-preview-renewal.ts",
        "src/components/MaxAppProvider.tsx",
        "src/app/api/max/session/route.ts",
        "src/app/api/omnia/preview-session/route.ts",
        "src/app/api/omnia/actions/route.ts",
        "src/app/api/omnia/events/route.ts",
        "src/lib/omnia/analytics.ts",
        "src/lib/omnia/consent.ts",
        "src/app/api/omnia/consents/route.ts",
        _CHECKOUT_RECEIPT_HELPER,
        "src/app/layout.tsx",
        "src/lib/omnia/integration-client.ts",
        "tests/starter.test.mjs",
        "src/app/api/omnia/integrations/[...path]/route.ts",
    ],
)
@pytest.mark.parametrize("portable", [False, True])
def test_config_render_golden_rejects_sdk_or_unreviewed_dependency_drift(changed, portable):
    config = MaxProjectConfigPayload(
        app_name="Initial config",
        app_type="custom",
        summary="Persisted summary",
    )
    files = max_project_kit.render_max_starter_files(config, UUID(int=1), portable=portable)
    golden = json.loads(
        (Path(__file__).parent / "fixtures/max_config_render_golden.json").read_text(
            encoding="utf-8"
        )
    )
    expected = golden[f"seed:True:{portable}"]
    _assert_render_golden(files, expected, portable=portable)
    if changed == "package.json":
        package = json.loads(files[changed])
        package["dependencies"]["unexpected-dependency"] = "1.0.0"
        files[changed] = json.dumps(package, indent=2) + "\n"
    elif changed == "pnpm-lock.yaml":
        files[changed] += "\n# Unexpected lockfile drift\n"
    elif changed == "package scripts":
        package = json.loads(files["package.json"])
        package["scripts"]["build"] = "echo skipped"
        files["package.json"] = json.dumps(package, indent=2) + "\n"
    else:
        files[changed] += "\n// Unexpected SDK drift\n"
    with pytest.raises(AssertionError):
        _assert_render_golden(files, expected, portable=portable)


def test_portable_render_package_delta_is_only_legacy_migration_scripts():
    config = MaxProjectConfigPayload(app_name="Contract", app_type="custom", summary="Contract")
    legacy = max_project_kit.render_max_starter_files(config, UUID(int=1))
    portable = max_project_kit.render_max_starter_files(config, UUID(int=1), portable=True)
    expected = json.loads(legacy["package.json"])
    assert expected["scripts"].pop("db:push") == "drizzle-kit push"
    assert expected["scripts"].pop("db:generate") == "drizzle-kit generate"
    assert json.loads(portable["package.json"]) == expected
    assert portable["pnpm-lock.yaml"] == legacy["pnpm-lock.yaml"]
