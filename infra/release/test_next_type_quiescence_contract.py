"""The new command helper needs complete, explicit source authority."""

import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


class NextTypeSourceClosureTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(__file__).resolve().parent
        spec = importlib.util.spec_from_file_location(
            "next_type_drain", self.directory / "generation-publication-drain.py",
        )
        self.checker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.checker)
        self.old = self.checker._PORTABLE_QUIESCENCE_PLATFORM_BOOTSTRAP_V2_SOURCES
        self.next_type = self.checker._PORTABLE_QUIESCENCE_NEXT_TYPE_PREPARATION_SOURCES
        self.bootstrap_recheck = self.checker._PORTABLE_QUIESCENCE_BOOTSTRAP_RECHECK_SOURCES
        self.guard_retry = self.checker._PORTABLE_QUIESCENCE_SOURCE_GUARD_RETRY_SOURCES
        self.guard_recovery = self.checker._PORTABLE_QUIESCENCE_SOURCE_GUARD_RECOVERY_SOURCES
        self.guard_lease = self.checker._PORTABLE_QUIESCENCE_SOURCE_GUARD_LEASE_SOURCES
        self.reader_wait = self.checker._PORTABLE_QUIESCENCE_READER_WAIT_SOURCES
        self.meal = self.checker._PORTABLE_QUIESCENCE_MEAL_ACCEPTANCE_SOURCES
        self.release_environment = self.checker._PORTABLE_QUIESCENCE_RELEASE_ENVIRONMENT_SOURCES
        self.resilient_release = self.checker._PORTABLE_QUIESCENCE_RESILIENT_RELEASE_SOURCES
        self.command_status = self.checker._PORTABLE_QUIESCENCE_COMMAND_STATUS_SOURCES
        self.migration_inventory = self.checker._PORTABLE_QUIESCENCE_MIGRATION_INVENTORY_SOURCES
        self.current = self.checker._PORTABLE_QUIESCENCE_REDACTED_COMMAND_OUTPUT_SOURCES

    def test_historical_complete_bundle_is_preserved_and_still_supported(self):
        old_fixture = json.loads((self.directory / "fixtures/platform-bootstrap-v2-quiescence-sources.json").read_bytes())
        self.assertEqual(self.old, old_fixture)
        self.assertEqual(len(self.old), 20)
        for fixture in (self.directory / "fixtures").glob("*quiescence-sources.json"):
            with self.subTest(fixture=fixture.name):
                self.checker._require_reviewed_portable_sources(json.loads(fixture.read_bytes()))

    def test_new_bundle_adds_only_the_reviewed_helper_and_adapter(self):
        fixture = json.loads((self.directory / "fixtures/next-type-preparation-quiescence-sources.json").read_bytes())
        self.assertEqual(self.next_type, fixture)
        self.assertEqual(len(self.next_type), 21)
        self.assertEqual(set(self.next_type), set(self.old) | {"services.next_type_preparation"})
        self.assertEqual(
            {key: value for key, value in self.next_type.items() if key not in {"services.machine_adapter", "services.next_type_preparation"}},
            {key: value for key, value in self.old.items() if key != "services.machine_adapter"},
        )
        self.assertIn("services.next_type_preparation", self.checker._PORTABLE_QUIESCENCE_SOURCE_NAMES)
        self.assertNotIn("services.next_type_preparation", self.checker._PORTABLE_QUIESCENCE_CONDITIONAL_SOURCE_NAMES)

    def test_bootstrap_recheck_changes_only_the_adapter_in_the_complete_bundle(self):
        fixture = json.loads((self.directory / "fixtures/bootstrap-recheck-quiescence-sources.json").read_bytes())
        self.assertEqual(self.bootstrap_recheck, fixture)
        self.assertEqual(set(self.bootstrap_recheck), set(self.next_type))
        self.assertEqual(
            {key for key in self.bootstrap_recheck if self.bootstrap_recheck[key] != self.next_type[key]},
            {"services.machine_adapter"},
        )

    def test_guard_retry_updates_only_the_adapter_and_resource_manager(self):
        fixture = self.directory / "fixtures/source-guard-retry-quiescence-sources.json"
        self.assertEqual(self.guard_retry, json.loads(fixture.read_bytes()))
        self.assertEqual(set(self.guard_retry), set(self.bootstrap_recheck))
        self.assertEqual(
            {key for key in self.guard_retry if self.guard_retry[key] != self.bootstrap_recheck[key]},
            {"services.machine_adapter", "services.docker_cell_resources"},
        )

    def test_guard_recovery_updates_only_the_startup_checker(self):
        fixture = self.directory / "fixtures/source-guard-recovery-quiescence-sources.json"
        self.assertEqual(self.guard_recovery, json.loads(fixture.read_bytes()))
        self.assertEqual(set(self.guard_recovery), set(self.guard_retry))
        self.assertEqual(
            {key for key in self.guard_recovery if self.guard_recovery[key] != self.guard_retry[key]},
            {"services.machine_startup"},
        )

    def test_guard_lease_observation_updates_only_the_adapter(self):
        fixture = self.directory / "fixtures/source-guard-lease-quiescence-sources.json"
        self.assertEqual(self.guard_lease, json.loads(fixture.read_bytes()))
        self.assertEqual(set(self.guard_lease), set(self.guard_recovery))
        self.assertEqual(
            {key for key in self.guard_lease if self.guard_lease[key] != self.guard_recovery[key]},
            {"services.machine_adapter"},
        )

    def test_reader_wait_changes_only_the_fenced_command_and_dispatch_sources(self):
        self.assertEqual(set(self.reader_wait), set(self.guard_lease))
        changed = {key for key in self.reader_wait if self.reader_wait[key] != self.guard_lease[key]}
        self.assertEqual(changed, {"services.generation_reader_inventory",
                                   "services.machine_adapter", "routers.workspace"})
        for key in changed:
            with self.subTest(module=key), self.assertRaises(self.checker.PhysicalDrainError):
                self.checker._require_reviewed_portable_sources(
                    {**self.reader_wait, key: self.guard_lease[key]},
                )

    def test_meal_acceptance_pins_exact_successor_of_reader_wait(self):
        self.checker._require_reviewed_portable_sources(self.reader_wait)
        self.assertEqual(set(self.meal), set(self.reader_wait))
        changed = {key for key in self.meal if self.meal[key] != self.reader_wait[key]}
        self.assertEqual(changed, {"routers.workspace", "schemas.workspace",
                                   "services.generation_reader_inventory"})
        for key in changed:
            with self.subTest(module=key), self.assertRaises(self.checker.PhysicalDrainError):
                self.checker._require_reviewed_portable_sources(
                    {**self.meal, key: self.reader_wait[key]},
                )

    def test_release_environment_binds_the_new_helper_and_exact_predecessor(self):
        self.checker._require_reviewed_portable_sources(self.meal)
        helper = "services.machine_recovery_environment"
        self.assertEqual(set(self.release_environment), set(self.meal) | {helper})
        self.assertIn(helper, self.checker._PORTABLE_QUIESCENCE_SOURCE_NAMES)
        changed = {key for key, digest in self.meal.items() if self.release_environment[key] != digest}
        self.assertEqual(changed, {"routers.workspace", "services.docker_cell_resources",
                                   "services.docker_machine_backend", "services.machine_adapter"})
        for key in changed:
            with self.subTest(module=key), self.assertRaises(self.checker.PhysicalDrainError):
                self.checker._require_reviewed_portable_sources(
                    {**self.release_environment, key: self.meal[key]},
                )

    def test_resilient_release_requires_complete_successor_bundle(self):
        previous = self.release_environment
        successor = self.resilient_release
        self.checker._require_reviewed_portable_sources(previous)
        self.assertEqual(set(successor) - set(previous), {
            "core.workspace_provider", "services.docker_owner_canary_provider",
        })
        changed = {key for key, digest in previous.items() if successor[key] != digest}
        for key in changed:
            with self.subTest(module=key), self.assertRaises(self.checker.PhysicalDrainError):
                self.checker._require_reviewed_portable_sources({**successor, key: previous[key]})

    def test_command_status_keeps_the_complete_incumbent_bundle_and_changes_only_workspace(self):
        self.checker._require_reviewed_portable_sources(self.resilient_release)
        self.checker._require_reviewed_portable_sources(self.command_status)
        self.assertEqual(set(self.command_status), set(self.resilient_release))
        self.assertEqual(
            {name for name in self.command_status if self.command_status[name] != self.resilient_release[name]},
            {"routers.workspace"},
        )

    def test_migration_inventory_requires_the_router_and_schema_as_a_pair(self):
        self.checker._require_reviewed_portable_sources(self.migration_inventory)
        self.assertEqual(set(self.migration_inventory), set(self.command_status))
        changed = {name for name in self.migration_inventory
                   if self.migration_inventory[name] != self.command_status[name]}
        self.assertEqual(changed, {"routers.workspace", "schemas.workspace"})
        for name in changed:
            with self.subTest(historical_module=name), self.assertRaisesRegex(
                self.checker.PhysicalDrainError, "quiescence_unsupported_source"
            ):
                self.checker._require_reviewed_portable_sources(
                    {**self.migration_inventory, name: self.command_status[name]},
                )

    def test_redacted_output_successor_changes_only_workspace_and_retains_complete_predecessor(self):
        self.assertEqual(self.migration_inventory["routers.workspace"],
                         "ac3c84971e20fcfd78de9eeef47bc73de5d6bf3ff6e6e9f7fc68620f47bc461e")
        self.assertEqual(self.current["routers.workspace"],
                         "cebf3ac346b7394874958af143597922f8bc764543ed3c78061982a748759ed9")
        self.assertEqual(set(self.current), set(self.migration_inventory))
        self.assertEqual({name for name in self.current
                          if self.current[name] != self.migration_inventory[name]},
                         {"routers.workspace"})
        for sources in (self.migration_inventory, self.current):
            self.checker._require_reviewed_portable_sources(sources)
            self.assertIn(sources, self.checker._PORTABLE_QUIESCENCE_FAST_CHECK_SOURCES)
        # The old router plus its complete old bundle is still reviewed. Mixing
        # this new router with any partial earlier transition grants no authority.
        for previous in (self.command_status, self.resilient_release, self.guard_lease):
            candidate = {**previous, "routers.workspace": self.current["routers.workspace"]}
            with self.subTest(previous=previous), self.assertRaisesRegex(
                self.checker.PhysicalDrainError, "quiescence_unsupported_source"
            ):
                self.checker._require_reviewed_portable_sources(candidate)

    def test_current_committed_source_closure_matches_linux_git_bytes(self):
        root = self.directory.parents[1] / "apps/orchestrator/src/yleum_orchestrator"
        current = self.checker._PORTABLE_QUIESCENCE_SOURCE_BUNDLES[-1]
        for name, expected in current.items():
            path = root / (name.replace(".", "/") + ".py")
            with self.subTest(module=name):
                # Windows checkout line endings are not live Linux source bytes.
                raw = path.read_bytes().replace(b"\r\n", b"\n")
                self.assertEqual(hashlib.sha256(raw).hexdigest(), expected)

    def test_module_install_status_keeps_exact_historical_source_sets(self):
        previous = self.checker._PORTABLE_QUIESCENCE_MODULE_ADDITIONS_JOURNAL_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_MODULE_INSTALL_STATUS_SOURCES
        router = "routers.module_install"
        self.assertEqual(set(current), set(previous))
        self.assertEqual({name for name in current if current[name] != previous[name]}, {router})
        for sources in (previous, current):
            self.checker._require_reviewed_portable_sources(sources)
            self.assertIn(sources, self.checker._SHELL_TIMEOUT_PRODUCERS)
        historical_install = self.checker._PORTABLE_QUIESCENCE_MODULE_INSTALL_SOURCES
        with self.assertRaisesRegex(
            self.checker.PhysicalDrainError, "quiescence_unsupported_source",
        ):
            self.checker._require_reviewed_portable_sources({**historical_install, router: current[router]})

    def test_module_catalog_preview_preserves_the_previous_complete_source_set(self):
        previous = self.checker._PORTABLE_QUIESCENCE_MODULE_INSTALL_STATUS_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_MODULE_CATALOG_PREVIEW_SOURCES
        catalog_sources = {"routers.module_catalog", "services.module_catalog_preview"}
        self.assertEqual(set(current) - set(previous), catalog_sources)
        self.assertEqual({name for name in previous if current[name] != previous[name]}, {"main"})
        for sources in (previous, current):
            self.checker._require_reviewed_portable_sources(sources)
            self.assertIn(sources, self.checker._SHELL_TIMEOUT_PRODUCERS)
        for name in catalog_sources:
            with self.subTest(name=name), self.assertRaisesRegex(
                self.checker.PhysicalDrainError, "quiescence_unsupported_source",
            ):
                self.checker._require_reviewed_portable_sources(
                    {key: value for key, value in current.items() if key != name}
                )

    def test_cafe_upgrade_requires_the_complete_reviewed_package(self):
        previous = self.checker._PORTABLE_QUIESCENCE_MODULE_CATALOG_PREVIEW_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_CAFE_WORKFLOWS_SOURCES
        self.assertEqual(set(current) - set(previous), {
            "services.module_packages", "services.publication_module_migrations",
        })
        self.assertIn("services.module_packages", self.checker._PORTABLE_QUIESCENCE_SOURCE_NAMES)
        self.assertNotIn(
            "services.publication_module_migrations", self.checker._PORTABLE_QUIESCENCE_SOURCE_NAMES,
        )
        for sources in (previous, current):
            self.checker._require_reviewed_portable_sources(sources)
            self.assertIn(sources, self.checker._SHELL_TIMEOUT_PRODUCERS)
        for name, digest in current.items():
            if previous.get(name) == digest:
                continue
            for replacement in (None, previous.get(name, "0" * 64)):
                mixed = dict(current)
                if replacement is None:
                    del mixed[name]
                else:
                    mixed[name] = replacement
                with self.subTest(name=name, replacement=replacement), self.assertRaisesRegex(
                    self.checker.PhysicalDrainError, "quiescence_unsupported_source",
                ):
                    self.checker._require_reviewed_portable_sources(mixed)

    def test_permanent_deletion_binds_the_complete_fence_and_storage_implementation(self):
        previous = self.checker._PORTABLE_QUIESCENCE_CAFE_WORKFLOWS_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_PROJECT_PURGE_SOURCES
        new = {"services.project_purge", "services.project_purge_resources",
               "services.project_purge_secondary"}
        existing = {"services.build_retention", "services.build_retention_inventory",
                    "services.cell_deletion", "services.k8s_publication"}
        probes = set(self.checker._PORTABLE_QUIESCENCE_SOURCE_NAMES)
        self.assertEqual(set(current) - set(previous), new | existing)
        self.assertTrue(new <= probes)
        self.assertFalse(existing & probes)
        self.assertEqual({key for key in previous if previous[key] != current[key]},
                         {"routers.workspace", "services.cell_publication"})
        for sources in (previous, current):
            self.checker._require_reviewed_portable_sources(sources)
            self.assertIn(sources, self.checker._SHELL_TIMEOUT_PRODUCERS)
        for name in current:
            if previous.get(name) == current[name]:
                continue
            for replacement in (None, previous.get(name, "0" * 64)):
                mixed = dict(current)
                if replacement is None:
                    del mixed[name]
                else:
                    mixed[name] = replacement
                with self.subTest(name=name, replacement=replacement), self.assertRaisesRegex(
                    self.checker.PhysicalDrainError, "quiescence_unsupported_source",
                ):
                    self.checker._require_reviewed_portable_sources(mixed)

    def test_module_retry_preserves_the_previous_bundle_and_rejects_partial_upgrades(self):
        previous = self.checker._PORTABLE_QUIESCENCE_ADMIN_LINK_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_MODULE_RESUME_SOURCES
        changed = {
            "routers.module_install", "services.checkpoint_preview_runtime", "services.machine_adapter",
        }
        self.assertEqual(set(current), set(previous))
        self.assertEqual({key for key in current if current[key] != previous[key]}, changed)
        for bundle in (previous, current):
            self.checker._require_reviewed_portable_sources(bundle)
            self.assertIn(bundle, self.checker._SHELL_TIMEOUT_PRODUCERS)
        for name in changed:
            with self.subTest(name=name), self.assertRaisesRegex(
                self.checker.PhysicalDrainError, "quiescence_unsupported_source",
            ):
                self.checker._require_reviewed_portable_sources({**current, name: previous[name]})

    def test_admin_link_migrations_and_index_projection_upgrade_together(self):
        previous = self.checker._PORTABLE_QUIESCENCE_MODULE_TRIAL_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_ADMIN_LINK_SOURCES
        changed = {"services.module_packages", "services.restoration_catalog"}
        self.assertEqual(set(current), set(previous))
        self.assertEqual({name for name in current if current[name] != previous[name]}, changed)
        for bundle in (previous, current):
            self.checker._require_reviewed_portable_sources(bundle)
            self.assertIn(bundle, self.checker._SHELL_TIMEOUT_PRODUCERS)
        for name in changed:
            with self.subTest(name=name), self.assertRaisesRegex(
                self.checker.PhysicalDrainError, "quiescence_unsupported_source",
            ):
                self.checker._require_reviewed_portable_sources({**current, name: previous[name]})

    def test_fixed_business_admission_relay_preserves_exact_source_bundles(self):
        previous = self.checker._PORTABLE_QUIESCENCE_BUSINESS_MODULE_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_MODULE_TRIAL_SOURCES
        self.assertEqual(set(current), set(previous))
        changed = {key for key in current if current[key] != previous[key]}
        self.assertEqual(changed, {"services.machine_egress"})
        for bundle in (previous, current):
            self.checker._require_reviewed_portable_sources(bundle)
            self.assertIn(bundle, self.checker._SHELL_TIMEOUT_PRODUCERS)
        mixed = {**self.checker._PORTABLE_QUIESCENCE_TEAM_SCHEDULE_SOURCES,
                 "services.machine_egress": current["services.machine_egress"]}
        with self.assertRaisesRegex(self.checker.PhysicalDrainError, "quiescence_unsupported_source"):
            self.checker._require_reviewed_portable_sources(mixed)

    def test_business_module_registry_preserves_the_previous_complete_bundle(self):
        previous = self.checker._PORTABLE_QUIESCENCE_TEAM_SCHEDULE_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_BUSINESS_MODULE_SOURCES
        self.assertEqual(set(current), set(previous))
        self.assertEqual({key for key in current if current[key] != previous[key]}, {"services.module_packages"})
        for bundle in (previous, current):
            self.checker._require_reviewed_portable_sources(bundle)
            self.assertIn(bundle, self.checker._SHELL_TIMEOUT_PRODUCERS)
        with self.assertRaisesRegex(self.checker.PhysicalDrainError, "quiescence_unsupported_source"):
            self.checker._require_reviewed_portable_sources({**current, "services.module_packages": "0" * 64})

    def test_team_schedule_registry_keeps_both_complete_reader_versions(self):
        previous = self.checker._PORTABLE_QUIESCENCE_RESOURCE_INDEX_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_TEAM_SCHEDULE_SOURCES
        self.assertEqual(set(current), set(previous))
        self.assertEqual({key for key in current if current[key] != previous[key]}, {"services.module_packages"})
        for bundle in (previous, current):
            self.checker._require_reviewed_portable_sources(bundle)
            self.assertIn(bundle, self.checker._SHELL_TIMEOUT_PRODUCERS)
        with self.assertRaisesRegex(self.checker.PhysicalDrainError, "quiescence_unsupported_source"):
            self.checker._require_reviewed_portable_sources({**current, "services.module_packages": "0" * 64})

    def test_resource_index_reader_preserves_the_writer_fences(self):
        previous = self.checker._PORTABLE_QUIESCENCE_CATALOG_KIND_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_RESOURCE_INDEX_SOURCES
        self.assertEqual(set(current), set(previous))
        self.assertEqual(
            {key for key in current if current[key] != previous[key]}, {"services.restoration_catalog"},
        )
        self.checker._require_reviewed_portable_sources(current)
        self.assertIn(current, self.checker._SHELL_TIMEOUT_PRODUCERS)

    def test_catalog_kind_requires_the_complete_reviewed_pair(self):
        previous = self.checker._PORTABLE_QUIESCENCE_STORAGE_READY_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_CATALOG_KIND_SOURCES
        changed = {"services.module_catalog_preview", "services.module_packages"}
        self.assertEqual(set(current), set(previous))
        self.assertEqual({key for key in current if current[key] != previous[key]}, changed)
        for bundle in (previous, current):
            self.checker._require_reviewed_portable_sources(bundle)
            self.assertIn(bundle, self.checker._SHELL_TIMEOUT_PRODUCERS)
        for key in changed:
            with self.assertRaisesRegex(
                self.checker.PhysicalDrainError, "quiescence_unsupported_source",
            ):
                self.checker._require_reviewed_portable_sources({**previous, key: current[key]})

    def test_runtime_probes_preserve_writer_fences_and_reject_mixed_producers(self):
        previous = self.checker._PORTABLE_QUIESCENCE_MODULE_BUILD_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_RUNTIME_PROBES_SOURCES
        placement = "services.k8s_publication"
        self.assertEqual(set(current), set(previous))
        self.assertEqual({key for key in current if current[key] != previous[key]}, {placement})
        for bundle in (previous, current):
            self.checker._require_reviewed_portable_sources(bundle)
            self.assertIn(bundle, self.checker._SHELL_TIMEOUT_PRODUCERS)
        earlier = self.checker._PORTABLE_QUIESCENCE_MODULE_STARTUP_WAIT_SOURCES
        with self.assertRaisesRegex(self.checker.PhysicalDrainError, "quiescence_unsupported_source"):
            self.checker._require_reviewed_portable_sources({**earlier, placement: current[placement]})

    def test_storage_readiness_only_changes_placement(self):
        previous = self.checker._PORTABLE_QUIESCENCE_PUBLICATION_READINESS_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_STORAGE_READY_SOURCES
        self.assertEqual(set(current), set(previous))
        self.assertEqual(
            {key for key in current if current[key] != previous[key]}, {"services.k8s_publication"},
        )
        self.checker._require_reviewed_portable_sources(current)
        self.assertIn(current, self.checker._SHELL_TIMEOUT_PRODUCERS)

    def test_publication_readiness_preserves_existing_writer_fences(self):
        previous = self.checker._PORTABLE_QUIESCENCE_CHECKPOINT_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_PUBLICATION_READINESS_SOURCES
        self.assertEqual(set(current), set(previous))
        self.assertEqual(
            {key for key in current if current[key] != previous[key]},
            {"services.cell_publication", "services.k8s_publication"},
        )
        for bundle in (previous, current):
            self.checker._require_reviewed_portable_sources(bundle)
            self.assertIn(bundle, self.checker._SHELL_TIMEOUT_PRODUCERS)

    def test_checkpoint_writer_preserves_predecessor_and_dispatch_fences(self):
        previous = self.checker._PORTABLE_QUIESCENCE_OPTIONAL_MODULES_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_CHECKPOINT_SOURCES
        self.assertEqual(set(current), set(previous))
        self.assertEqual(
            {key for key in current if current[key] != previous[key]},
            {"services.docker_py_cell_backend"},
        )
        for bundle in (previous, current):
            self.checker._require_reviewed_portable_sources(bundle)
            self.assertIn(bundle, self.checker._SHELL_TIMEOUT_PRODUCERS)

    def test_optional_modules_pin_the_reviewed_registry_with_the_existing_writer_fences(self):
        previous = self.checker._PORTABLE_QUIESCENCE_PROJECT_PURGE_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_OPTIONAL_MODULES_SOURCES
        registry = "services.module_packages"
        self.assertEqual(set(current), set(previous))
        self.assertEqual({name for name in current if current[name] != previous[name]}, {registry})
        for bundle in (previous, current):
            self.checker._require_reviewed_portable_sources(bundle)
            self.assertIn(bundle, self.checker._SHELL_TIMEOUT_PRODUCERS)
        cafe = self.checker._PORTABLE_QUIESCENCE_CAFE_WORKFLOWS_SOURCES
        for mixed in (
            {**cafe, registry: current[registry]},
            {**current, registry: "0" * 64},
            {name: digest for name, digest in current.items() if name != registry},
        ):
            with self.assertRaisesRegex(
                self.checker.PhysicalDrainError, "quiescence_unsupported_source",
            ):
                self.checker._require_reviewed_portable_sources(mixed)

    def test_partial_unknown_and_mixed_successors_do_not_inherit_authority(self):
        for key in self.current:
            for change in ("missing", "foreign"):
                candidate = dict(self.current)
                if change == "missing":
                    del candidate[key]
                else:
                    candidate[key] = "0" * 64
                with self.subTest(module=key, change=change):
                    with self.assertRaises(self.checker.PhysicalDrainError):
                        self.checker._require_reviewed_portable_sources(candidate)
        mixed = {**self.current, "services.machine_adapter": self.old["services.machine_adapter"]}
        with self.assertRaises(self.checker.PhysicalDrainError):
            self.checker._require_reviewed_portable_sources(mixed)

    def test_new_helper_presence_prevents_old_producer_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = {}
            for label in ("old", "new", "helper"):
                path = Path(directory) / (label + ".py")
                path.write_bytes(label.encode())
                paths[label] = path
            def digest(label):
                return hashlib.sha256(paths[label].read_bytes()).hexdigest()
            old = {"services.machine_adapter": digest("old")}
            new = {"services.machine_adapter": digest("new"), "services.next_type_preparation": digest("helper")}

            def collect(adapter, helper):
                origins = {"yleum_orchestrator.services.machine_adapter": SimpleNamespace(origin=str(paths[adapter]))}
                if helper:
                    origins["yleum_orchestrator.services.next_type_preparation"] = SimpleNamespace(origin=str(paths["helper"]))
                with (
                    patch.object(self.checker, "_PORTABLE_QUIESCENCE_SOURCE_BUNDLES", (old, new)),
                    patch.object(self.checker, "_PORTABLE_QUIESCENCE_SOURCE_NAMES", tuple(new)),
                    patch.object(importlib.util, "find_spec", side_effect=origins.get),
                ):
                    return self.checker._portable_quiescence_sources()

            self.assertEqual(collect("old", False), old)
            self.assertEqual(collect("new", True), new)
            for adapter, helper in (("old", True), ("new", False)):
                with self.subTest(adapter=adapter, helper=helper):
                    with self.assertRaises(self.checker.PhysicalDrainError):
                        collect(adapter, helper)


if __name__ == "__main__":
    unittest.main()
