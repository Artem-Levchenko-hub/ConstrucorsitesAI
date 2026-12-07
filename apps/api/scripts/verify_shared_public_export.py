"""Verify mounted container-template exports from the installed API, without network."""

import argparse
import hashlib
import json
from pathlib import Path

from yleum_api.services import project_export

# Frozen API export omissions at 0dacd38f, independent of the current reader.
# Orchestrator seeds include these internal skills; downloaded projects do not.
_EXPORT_OMISSIONS = {
    "max-miniapp-nextjs": {".omnia/skills/INDEX.md", ".omnia/skills/max-ui-design.md"},
    "nextjs-entities": set(),
    "nextjs-postgres-drizzle": {
        ".omnia/skills/INDEX.md",
        ".omnia/skills/a11y.md",
        ".omnia/skills/perf.md",
        ".omnia/skills/security.md",
    },
    "nextjs-realtime": {".omnia/skills/INDEX.md", ".omnia/skills/realtime.md"},
}


# Only reviewed dependency/build files may replace the historical MAX golden.
# Separate reviewed action overrides pin the changed managed SDK/route bytes.
_DEPENDENCY_OVERRIDE_PATHS = {
    "scripts/first-use.mjs",
    "Dockerfile.dev",
    "package.json",
    "pnpm-lock.yaml",
    "tests/database-compatibility.test.mjs",
    "tests/dependency-install.test.mjs",
}


_ACTION_WRITE_OVERRIDE_PATHS = {
    "src/app/api/omnia/actions/route.ts",
    "src/app/api/omnia/actions/[id]/route.ts",
    "src/lib/omnia/integration-client.ts",
    "src/lib/omnia/client.ts",
    "tests/starter.test.mjs",
}


_PREVIEW_RENEWAL_OVERRIDE_PATHS = {
    "src/app/api/max/session/route.ts",
    "src/app/api/omnia/preview-session/route.ts",
    "src/components/MaxAppProvider.tsx",
    "src/lib/max/owner-preview-renewal.ts",
}


_ANALYTICS_OVERRIDE_PATHS = {
    "src/app/api/max/session/route.ts",
    "src/app/api/omnia/actions/route.ts",
    "src/app/api/omnia/events/route.ts",
    "src/lib/omnia/analytics.ts",
    "src/lib/omnia/activity.ts",
    "src/app/api/omnia/telemetry/route.ts",
}


_CONSENT_OVERRIDE_PATHS = {
    "src/app/api/omnia/consents/route.ts",
    "src/app/api/omnia/integrations/[...path]/route.ts",
    "src/lib/omnia/client.ts",
    "src/lib/omnia/consent.ts",
}

_CATALOG_OVERRIDE_PATHS = {
    "src/lib/omnia/catalog-server.ts", "src/lib/omnia/catalog-actions.ts",
    "src/lib/omnia/catalog-client.ts", "tests/catalog-config.test.mjs",
}


_OWNER_MANAGEMENT_OVERRIDE_PATHS = {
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


_CHECKOUT_RECEIPT_PREDECESSOR_HASHES = {
    "src/app/api/omnia/integrations/[...path]/route.ts": (
        "da97b4817ed5238bc6f183f43b6f02d6b265e3db9e474db2aa2210a559ce699e"
    ),
    "src/components/MaxAppProvider.tsx": (
        "af61352a0ff2b5154f5c8b45140243ec1079f90b9eff16369af6e830bfe0fa5c"
    ),
    "src/lib/omnia/integration-client.ts": (
        "b96f0a90ee28a53dbdc79ff284ee3a3ae9836b80669881e16fde1e4b91e6ff1f"
    ),
}
_CHECKOUT_RECEIPT_HELPER = "src/lib/omnia/checkout-receipt.ts"

_AITUNNEL_APP_AI_PREDECESSOR_HASHES = {
    "src/app/api/omnia/integrations/[...path]/route.ts": (
        "2dc780aa4490a43be9648b200756bb648fab124e4cd81725fc410bc863865121"
    ),
    "src/lib/omnia/integration-client.ts": (
        "5dc0407f27b4bf6c1a6324b38750587a371e6266330f2845521b8fd13a52994b"
    ),
    "tests/starter.test.mjs": (
        "eb2a65147905244ae36eb4a51c4540f38c918c04d9c832e403c886855e68bdd6"
    ),
}
_BOOKING_ROUTE = "src/app/api/omnia/integrations/[...path]/route.ts"
_BOOKING_PREDECESSOR_HASH = "4a37903fcb8b061082e4dd97d55dfbaa2669f2b21cecf6aee2d5d75b532e6b76"
_MODULE_INTEGRATION_PREDECESSOR = "babf3d6703e014aa9a3c31b1632c81818214b2e8a58bce7f81af1b34fa33aae6"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("golden", type=Path)
    parser.add_argument("readme_overrides", type=Path)
    parser.add_argument("dependency_overrides", type=Path)
    parser.add_argument("action_write_overrides", type=Path)
    parser.add_argument("support_overrides", type=Path)
    parser.add_argument("preview_renewal_overrides", type=Path)
    parser.add_argument("analytics_overrides", type=Path)
    parser.add_argument("consent_overrides", type=Path)
    parser.add_argument("--compliance-overrides", type=Path)
    parser.add_argument("--catalog-overrides", type=Path)
    parser.add_argument("--owner-management-overrides", type=Path)
    parser.add_argument("--checkout-receipt-overrides", type=Path)
    parser.add_argument("--aitunnel-app-ai-overrides", type=Path)
    parser.add_argument("--booking-overrides", type=Path)
    parser.add_argument("--module-integration-overrides", type=Path)
    args = parser.parse_args()
    golden = json.loads(args.golden.read_text(encoding="utf-8"))["templates"]
    overrides = json.loads(args.readme_overrides.read_text(encoding="utf-8"))
    dependency_overrides = json.loads(args.dependency_overrides.read_text(encoding="utf-8"))
    assert set(dependency_overrides) == _DEPENDENCY_OVERRIDE_PATHS, (
        "unexpected MAX dependency override paths"
    )
    action_write_overrides = json.loads(args.action_write_overrides.read_text(encoding="utf-8"))
    assert set(action_write_overrides) == _ACTION_WRITE_OVERRIDE_PATHS, (
        "unexpected MAX action write override paths"
    )
    support_overrides = json.loads(args.support_overrides.read_text(encoding="utf-8"))
    assert set(support_overrides) == {"src/app/support/page.tsx"}, (
        "unexpected support override paths"
    )
    preview_renewal_overrides = json.loads(
        args.preview_renewal_overrides.read_text(encoding="utf-8")
    )
    assert set(preview_renewal_overrides) == _PREVIEW_RENEWAL_OVERRIDE_PATHS, (
        "unexpected MAX preview renewal override paths"
    )
    analytics_overrides = json.loads(args.analytics_overrides.read_text(encoding="utf-8"))
    assert set(analytics_overrides) == _ANALYTICS_OVERRIDE_PATHS, (
        "unexpected MAX analytics override paths"
    )
    consent_overrides = json.loads(args.consent_overrides.read_text(encoding="utf-8"))
    assert set(consent_overrides) == _CONSENT_OVERRIDE_PATHS, (
        "unexpected MAX consent override paths"
    )
    # Omission preserves the historical CLI/golden contract, never trusts current bytes.
    compliance_overrides = {}
    if args.compliance_overrides is not None:
        compliance_overrides = json.loads(args.compliance_overrides.read_text(encoding="utf-8"))
        assert set(compliance_overrides) == {"src/components/YleumCompliance.tsx"}, (
            "unexpected MAX compliance override paths"
        )
    catalog_overrides = {}
    if args.catalog_overrides is not None:
        catalog_overrides = json.loads(args.catalog_overrides.read_text(encoding="utf-8"))
        assert set(catalog_overrides) == _CATALOG_OVERRIDE_PATHS, (
            "unexpected MAX catalog override paths"
        )
    owner_overrides = {}
    if args.owner_management_overrides is not None:
        owner_overrides = json.loads(args.owner_management_overrides.read_text(encoding="utf-8"))
        assert set(owner_overrides) == _OWNER_MANAGEMENT_OVERRIDE_PATHS, (
            "unexpected MAX owner management override paths"
        )
    if owner_overrides:
        # The successor overrides only this reviewed predecessor, never an
        # arbitrary analytics manifest supplied alongside it.
        assert analytics_overrides["src/lib/omnia/analytics.ts"]["sha256"] == (
            "760cf529cc3ec4872eb1ce2418fdebe6421932e56f9932b4f33a9adb93993a14"
        ), "max-miniapp-nextjs/src/lib/omnia/analytics.ts"
    checkout_overrides = {}
    if args.checkout_receipt_overrides is not None:
        checkout_overrides = json.loads(args.checkout_receipt_overrides.read_text(encoding="utf-8"))
        assert set(checkout_overrides) == {
            *_CHECKOUT_RECEIPT_PREDECESSOR_HASHES, _CHECKOUT_RECEIPT_HELPER,
        }, "unexpected MAX checkout receipt override paths"
        predecessors = preview_renewal_overrides | action_write_overrides | consent_overrides
        for path, sha256 in _CHECKOUT_RECEIPT_PREDECESSOR_HASHES.items():
            assert predecessors[path]["sha256"] == sha256, (
                f"unexpected checkout predecessor: {path}"
            )
    aitunnel_app_ai_overrides = {}
    if args.aitunnel_app_ai_overrides is not None:
        aitunnel_app_ai_overrides = json.loads(
            args.aitunnel_app_ai_overrides.read_text(encoding="utf-8")
        )
        assert set(aitunnel_app_ai_overrides) == set(_AITUNNEL_APP_AI_PREDECESSOR_HASHES), (
            "unexpected MAX AITunnel AI override paths"
        )
    booking_overrides = {}
    if args.booking_overrides is not None:
        booking_overrides = json.loads(args.booking_overrides.read_text(encoding="utf-8"))
        assert set(booking_overrides) == {_BOOKING_ROUTE}, "unexpected MAX booking override paths"
        assert aitunnel_app_ai_overrides[_BOOKING_ROUTE]["sha256"] == _BOOKING_PREDECESSOR_HASH, (
            "unexpected MAX booking predecessor"
        )
    module_overrides = {}
    if args.module_integration_overrides is not None:
        module_overrides = json.loads(
            args.module_integration_overrides.read_text(encoding="utf-8")
        )
        assert set(module_overrides) == {_BOOKING_ROUTE, "src/app/layout.tsx"}, (
            "unexpected MAX module override paths"
        )
        assert golden["max-miniapp-nextjs"]["src/app/layout.tsx"]["sha256"] == (
            "a138893ed4a6400ec073a565496b41ea964acfad37d5c25a22005d83a4c3f142"
        ), "unexpected MAX layout predecessor"
        assert booking_overrides[_BOOKING_ROUTE]["sha256"] == _MODULE_INTEGRATION_PREDECESSOR, (
            "unexpected MAX module integration predecessor"
        )
    for name, complete_tree in golden.items():
        if name == "max-miniapp-nextjs":
            complete_tree = (
                complete_tree
                | dependency_overrides
                | preview_renewal_overrides
                | analytics_overrides
                | consent_overrides
                | catalog_overrides
                | owner_overrides
                | checkout_overrides
                | aitunnel_app_ai_overrides
                | booking_overrides
                | module_overrides
            )
        omissions = _EXPORT_OMISSIONS[name]
        assert omissions <= complete_tree.keys(), f"unknown frozen export omissions: {name}"
        expected = {path: entry for path, entry in complete_tree.items() if path not in omissions}
        exported = project_export.build_runnable_export(name, {})
        exported.pop("README.omnia.md", None)
        assert exported.keys() == expected.keys(), f"incomplete standalone export: {name}"
        if name == "max-miniapp-nextjs" and aitunnel_app_ai_overrides:
            predecessors = action_write_overrides | checkout_overrides
            for path, sha256 in _AITUNNEL_APP_AI_PREDECESSOR_HASHES.items():
                assert predecessors[path]["sha256"] == sha256, (
                    f"unexpected AITunnel AI predecessor: {path}"
                )
        for relative, entry in expected.items():
            entry = overrides.get(f"{name}/{relative}", entry)
            if name == "max-miniapp-nextjs":
                entry = action_write_overrides.get(relative, entry)
                entry = support_overrides.get(relative, entry)
                entry = analytics_overrides.get(relative, entry)
                entry = consent_overrides.get(relative, entry)
                entry = compliance_overrides.get(relative, entry)
                entry = catalog_overrides.get(relative, entry)
                entry = owner_overrides.get(relative, entry)
                entry = checkout_overrides.get(relative, entry)
                entry = aitunnel_app_ai_overrides.get(relative, entry)
                entry = booking_overrides.get(relative, entry)
                entry = module_overrides.get(relative, entry)
            content = exported[relative]
            data = content.encode("utf-8") if isinstance(content, str) else content
            assert hashlib.sha256(data).hexdigest() == entry["sha256"], f"{name}/{relative}"
        customized = project_export.build_runnable_export(name, {"public/omnia-inspector.js": ""})
        assert customized["public/omnia-inspector.js"] == ""
        print(f"{name}: complete export hashes and generated override passed")


if __name__ == "__main__":
    main()
