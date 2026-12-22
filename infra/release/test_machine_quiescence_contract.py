"""Root filesystem/flock and typed controller-state contracts, no Docker daemon."""

import copy
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest
from dataclasses import asdict
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid5

AVAILABLE = importlib.util.find_spec("yleum_orchestrator") is not None
WORKSPACE = "11111111-1111-4111-8111-111111111111"
COMMAND = "22222222-2222-4222-8222-222222222222"
PAUSE = "33333333-3333-4333-8333-333333333333"


def _checker_module():
    spec = importlib.util.spec_from_file_location(
        "quiescence_contract",
        Path(__file__).with_name("generation-publication-drain.py"),
    )
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    return checker


def _pending_fast_check():
    request = {
        "kind": "request", "state": "running", "startup_role": "fast_check",
        "phase": "typecheck", "epoch": 7, "digest": "b" * 64, "log_bytes": 338,
        "started_at": "2026-11-12T11:50:39+00:00",
        "heartbeat_at": "2026-11-12T11:51:01+00:00",
        "deadline_at": "2026-11-12T11:58:39+00:00",
    }
    argv = ["pnpm", "exec", "tsc", "--noEmit"]
    child = {
        "kind": "command", "state": "starting", "epoch": 7, "log_bytes": 0,
        "started_at": "2026-11-12T11:51:01.984736+00:00",
        "heartbeat_at": "2026-11-12T11:51:01.984736+00:00",
        "digest": hashlib.sha256(json.dumps({
            "command": {"argv": argv, "cwd": "."},
            "epoch": request["epoch"], "request": request["digest"],
        }, sort_keys=True).encode()).hexdigest(),
    }
    child_id = str(uuid5(UUID(COMMAND), request["phase"]))
    return {
        "epoch": 7,
        "ready_epoch": 7,
        "manifest": {"tasks": [
            {"name": "typecheck", "role": "fast_check", "argv": argv, "cwd": "."},
        ]},
        "operations": {COMMAND: request, child_id: child},
    }, child_id


class PendingFastCheckTests(unittest.TestCase):
    def setUp(self):
        self.checker = _checker_module()
        self.sources = self.checker._PORTABLE_QUIESCENCE_SOURCE_GUARD_LEASE_SOURCES
        self.machine, self.child_id = _pending_fast_check()

    def test_interrupted_restore_requires_exact_completed_observations(self):
        from yleum_orchestrator.services.cell_state import CellOperationRecord

        def operation(number, kind, status, phase, state, request, checkpoint=None):
            digest = hashlib.sha256(json.dumps({
                "workspace_id": WORKSPACE, "generation_run_id": None, "kind": kind,
                "request": request,
            }, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            return CellOperationRecord(
                operation_id=UUID(int=number), kind=kind, status=status, phase=phase,
                request_digest=digest, fencing_epoch=number, bundle_state=state,
                checkpoint_ref=checkpoint,
            )

        checkpoint = "capacity-qa"
        pause = operation(8, "pause", "completed", "completed", "resources_paused",
                          {"checkpoint_ref": checkpoint}, checkpoint)
        restore = operation(9, "restore", "indeterminate", "completed", "degraded",
                            {"checkpoint_ref": checkpoint}, checkpoint)
        first = operation(10, "reconcile", "indeterminate", "indeterminate", "indeterminate",
                          {"indeterminate_operation_id": str(restore.operation_id)})
        clear_first = operation(11, "reconcile", "completed", "completed", "resources_paused",
                                {"indeterminate_operation_id": str(first.operation_id)})
        clear_restore = operation(12, "reconcile", "completed", "completed", "resources_paused",
                                  {"indeterminate_operation_id": str(restore.operation_id)})
        final = f"final-13-{UUID(int=13).hex}"
        destroy = operation(13, "destroy", "completed", "completed", "retained", {}, final)

        def verify(rows):
            last = rows[-1]
            cell = SimpleNamespace(
                workspace_id=UUID(WORKSPACE), project_id=UUID(WORKSPACE), owner_id=UUID(WORKSPACE),
                phase="completed", bundle_state=last.bundle_state, fencing_epoch=last.fencing_epoch,
                active_generation_run_id=None, active_generation_fencing_epoch=None,
                last_operation_id=last.operation_id, operation=lambda _: last, operations=tuple(rows),
            )
            return self.checker._retirement_operation(cell, WORKSPACE)

        self.assertEqual(verify([pause, restore, first, clear_first, clear_restore]), clear_restore)
        self.assertEqual(
            verify([pause, restore, first, clear_first, clear_restore, destroy]), destroy,
        )
        for rows in ([pause, restore, first, clear_restore], [pause, restore, clear_first],
                     [pause, restore, first, clear_restore, first, clear_first],
                     [pause, restore, clear_restore, clear_first],
                     [pause, restore, first, clear_restore, destroy],
                     [pause, restore, clear_first, destroy],
                     [pause, restore, first, clear_first, clear_restore,
                      operation(13, "destroy", "completed", "completed", "retained",
                                {"unexpected": True}, final)],
                     [pause, restore, first, clear_first, clear_restore,
                      operation(13, "destroy", "completed", "completed", "retained", {}, checkpoint)],
                     [pause, restore, first, clear_first, clear_restore,
                      operation(13, "destroy", "completed", "completed", "retained", {},
                                f"final-13-{UUID(int=12).hex}")]):
            with self.subTest(rows=[row.fencing_epoch for row in rows]), self.assertRaises(
                self.checker.PhysicalDrainError,
            ):
                verify(rows)

    def test_pending_wrapper_binds_its_exact_unacknowledged_child(self):
        before = copy.deepcopy(self.machine)
        covered = self.checker._pending_portable_commands(self.machine, sources=self.sources)
        self.assertEqual(covered, {
            key: self.checker._digest(record)
            for key, record in self.machine["operations"].items()
        })
        self.assertEqual(self.machine, before)

    def test_parent_and_child_must_match_the_manifest_and_reviewed_producer(self):
        for op, field, value in (
            (COMMAND, "startup_role", "restore_runtime"),
            (COMMAND, "phase", "other"),
            (COMMAND, "digest", "e" * 64),
            (COMMAND, "heartbeat_at", "2026-11-12T11:52:00+00:00"),
            (COMMAND, "result", {"exit_code": 1}),
            (self.child_id, "epoch", 8),
            (self.child_id, "digest", "f" * 64),
            (self.child_id, "exec_id", "c" * 64),
        ):
            with self.subTest(op=op, field=field):
                machine = copy.deepcopy(self.machine)
                machine["operations"][op][field] = value
                with self.assertRaises(self.checker.PhysicalDrainError):
                    self.checker._pending_portable_commands(machine, sources=self.sources)
        with self.assertRaises(self.checker.PhysicalDrainError):
            self.checker._pending_portable_commands(self.machine, sources=self.checker._PORTABLE_QUIESCENCE_SOURCES)
        del self.machine["operations"][self.child_id]
        with self.assertRaises(self.checker.PhysicalDrainError):
            self.checker._pending_portable_commands(self.machine, sources=self.sources)

    def test_successor_manifest_and_additional_unknown_intent_are_denied(self):
        for changes in ({"epoch": 8, "ready_epoch": 8}, {"ready_epoch": 0}):
            with self.subTest(changes=changes), self.assertRaises(self.checker.PhysicalDrainError):
                self.checker._pending_portable_commands({**self.machine, **changes}, sources=self.sources)
        self.machine["operations"][PAUSE] = copy.deepcopy(self.machine["operations"][self.child_id])
        with self.assertRaises(self.checker.PhysicalDrainError):
            self.checker._pending_portable_commands(self.machine, sources=self.sources)

    def test_fast_check_stopped_before_any_child_can_bind_current_retirement(self):
        del self.machine["operations"][self.child_id]
        request = self.machine["operations"][COMMAND]
        request.update(phase="fast_check", heartbeat_at=request["started_at"], log_bytes=0)
        before = copy.deepcopy(self.machine)
        for sources in (
            self.sources,
            self.checker._PORTABLE_QUIESCENCE_READER_WAIT_SOURCES,
            self.checker._PORTABLE_QUIESCENCE_MEAL_ACCEPTANCE_SOURCES,
            self.checker._PORTABLE_QUIESCENCE_RELEASE_ENVIRONMENT_SOURCES,
            self.checker._PORTABLE_QUIESCENCE_RESILIENT_RELEASE_SOURCES,
            self.checker._PORTABLE_QUIESCENCE_COMMAND_STATUS_SOURCES,
            self.checker._PORTABLE_QUIESCENCE_MIGRATION_INVENTORY_SOURCES,
            self.checker._PORTABLE_QUIESCENCE_REDACTED_COMMAND_OUTPUT_SOURCES,
            self.checker._PORTABLE_QUIESCENCE_DISK_TEMP_SOURCES,
            self.checker._PORTABLE_QUIESCENCE_CHECKPOINT_PREVIEW_SOURCES,
            self.checker._PORTABLE_QUIESCENCE_CHECKPOINT_MIGRATION_SOURCES,
            self.checker._PORTABLE_QUIESCENCE_NPM_BOOTSTRAP_SOURCES,
            self.checker._PORTABLE_QUIESCENCE_COMMAND_READER_WAIT_SOURCES,
            self.checker._PORTABLE_QUIESCENCE_COMMAND_DISPATCH_DEADLINE_SOURCES,
            *self.checker._SHELL_TIMEOUT_PRODUCERS,
        ):
            self.assertEqual(
                self.checker._pending_portable_commands(self.machine, sources=sources),
                {COMMAND: self.checker._digest(request)},
            )
        self.assertEqual(self.machine, before)
        for field, value in (
            ("phase", "typecheck"), ("startup_role", "full_build"), ("epoch", 6),
            ("log_bytes", 1), ("heartbeat_at", "2026-11-12T11:51:01+00:00"),
            ("heartbeat_at", request["started_at"].replace("+00:00", "Z")),
            ("deadline_at", request["started_at"]), ("transport_response", {}),
        ):
            with self.subTest(field=field), self.assertRaises(self.checker.PhysicalDrainError):
                machine = copy.deepcopy(self.machine)
                machine["operations"][COMMAND][field] = value
                self.checker._pending_portable_commands(machine, sources=self.sources)
        with self.assertRaises(self.checker.PhysicalDrainError):
            self.checker._pending_portable_commands(
                self.machine, sources=self.checker._PORTABLE_QUIESCENCE_SOURCES,
            )
        with self.assertRaises(self.checker.PhysicalDrainError):
            machine = copy.deepcopy(self.machine)
            machine["manifest"]["tasks"][0]["role"] = "test"
            self.checker._pending_portable_commands(machine, sources=self.sources)
        for phase in ("typecheck", "controller:react-effect-lifetime:v1"):
            with self.subTest(phase=phase), self.assertRaises(self.checker.PhysicalDrainError):
                machine = copy.deepcopy(self.machine)
                child_id = str(uuid5(UUID(COMMAND), phase))
                machine["operations"][child_id] = {"kind": "command", "state": "completed"}
                self.checker._pending_portable_commands(machine, sources=self.sources)


class PortableQuiescenceSourcesTests(unittest.TestCase):
    """Bundle authority is pure: no root, controller imports, or Docker needed."""

    def setUp(self):
        self.checker = _checker_module()
        # Historical authority is an independent fixture, not whatever the
        # newest production table happens to permit.
        self.old = {
            "services.project_machine": "c265481789481f8b4f3f486f4f44345cdf835759204f44b1c7d5667373f171b3",
            "services.docker_machine_backend": "8c963461e50b3bc3aa29d564a711ee5a656356d7f6fd65c739d9ae74288aa10a",
            "services.machine_adapter": "7a8fee13333fee8a79478bc9f64b895a67b1deed284335355158b8a95103d426",
            "routers.workspace": "4ad3af972da6e73af3e15eb407cff041f15321cf9af83466502c14c2f6dd0dc6",
            "services.cell_state": "c506c7071f9b067f7819745c104d207dc496209c576bce3179f505516f2a1d42",
            "services.cell_lock": "1bf272c831eec8446270adf098de101db2aac6e02b5f18ea86ff43c81bfb39b3",
            "services.workspace_provider_factory": "5fc8c2f122c00f9da29439467849b94bcf4eaf3dad11a7d7f04111cc592b7a9d",
            "services.generation_reader_inventory": "119a83b06d26c2936d1fdf6140c824cb53fee761d7f0d4fe5b8465f34ed04a6e",
            "services.docker_cell_resources": "6a7f931d4a17bc4517137de069186eb6bb4434e65ce32429de3ac46b3ff52710",
        }
        self.new = dict(self.old)
        self.new.update(
            {
                "services.machine_adapter": "944528d2805e971120b32336d42adc6544538043fc60ff4c6219de10aabc2611",
                "routers.workspace": "f82e0bb183f1258cccf393d58e9ee047a6b15cf74b2c3ffdb98fd9111c525e29",
            }
        )
        self.snapshot = {
            **self.new,
            "routers.workspace": "25a841e7d4b4f9535c0fe2f415bac0172874ad2bf1fce83b82b7c28792db5213",
        }
        self.catalog = {
            **self.old,
            "services.docker_machine_backend": "f97cc42908ac85602ffbd006d3aaad6845b4dbd1a74cf23c13b55fdb282a6a4e",
            "services.machine_adapter": "80b8a8033be6c314ffcd0bba93c027cce6b50b68a7197ed93078d115254cb661",
            "routers.workspace": "a32fedaf6bb0bca42950a8f1f777937314154ef6d93436b4a0d7610423dc769a",
            "services.app_business_config": "2e6a05f2b43773fbb8ae5b0fcdf9effdb1ace86782592fa74d2dba363cd85601",
        }
        self.owner = json.loads(
            (Path(__file__).parent / "fixtures/owner-management-quiescence-sources.json").read_text()
        )
        self.connect = json.loads(
            (Path(__file__).parent / "fixtures/connect-startup-quiescence-sources.json").read_text()
        )
        self.legacy_catalog = json.loads(
            (Path(__file__).parent / "fixtures/legacy-catalog-quiescence-sources.json").read_text()
        )
        self.native = json.loads(
            (Path(__file__).parent / "fixtures/native-startup-quiescence-sources.json").read_text()
        )
        self.full_build = {
            **self.native,
            "routers.workspace": "8eb9c5504c1bc85e694261a1289bfa1a03259e4473a903819240bb9ca4d95008",
            "services.machine_startup": "9b02eae20e5760f6735f9fb9dbf1f2c1150bc8291662baf71d31af630f85b794",
        }
        self.platform_bootstrap = json.loads(
            (Path(__file__).parent / "fixtures/platform-bootstrap-v2-quiescence-sources.json")
            .read_text()
        )
        self.reviewed = (
            self.old, self.new, self.snapshot, self.catalog, self.legacy_catalog, self.owner,
            self.connect,
        )

    def test_live_and_reviewed_successor_are_complete_supported_bundles(self):
        self.assertEqual(len(self.old), 9)
        self.assertEqual(self.checker._PORTABLE_QUIESCENCE_SOURCES, self.old)
        self.assertEqual(
            (
                self.old["services.machine_adapter"],
                self.old["routers.workspace"],
            ),
            (
                "7a8fee13333fee8a79478bc9f64b895a67b1deed284335355158b8a95103d426",
                "4ad3af972da6e73af3e15eb407cff041f15321cf9af83466502c14c2f6dd0dc6",
            ),
        )
        for sources in (self.old, self.new, self.snapshot):
            with self.subTest(sources=sources):
                before = copy.deepcopy(sources)
                self.checker._require_reviewed_portable_sources(sources)
                self.assertEqual(sources, before)
        # Receipts continue binding the actual observed bundle, not a common alias.
        self.assertNotEqual(self.checker._digest(self.old), self.checker._digest(self.new))
        self.assertNotEqual(self.checker._digest(self.new), self.checker._digest(self.snapshot))

    def test_reviewed_catalog_bundle_is_accepted_with_its_dependency(self):
        before = copy.deepcopy(self.catalog)
        self.checker._require_reviewed_portable_sources(self.catalog)
        self.assertEqual(self.catalog, before)
        self.assertEqual(len(self.catalog), 10)
        self.assertNotEqual(self.checker._digest(self.catalog), self.checker._digest(self.snapshot))

    def test_collector_binds_present_legacy_helpers_and_rejects_missing_tampered_or_mixed(self):
        # Pinned independently from e5adb011fd4e9a78629ef8c7caff60d582bc9b06.
        # CI has a shallow checkout: exercise real filesystem/spec discovery,
        # substituting only the digest boundary, not the collector or authority.
        self.assertEqual(len(self.legacy_catalog), 13)
        self.assertEqual(
            {name: self.legacy_catalog[name] for name in self.catalog}, self.catalog,
        )
        real_sha256 = hashlib.sha256
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            digests = {}
            paths = {}
            for name, digest in self.legacy_catalog.items():
                path = root.joinpath(*name.split(".")).with_suffix(".py")
                path.parent.mkdir(parents=True, exist_ok=True)
                content = f"# immutable e5 module fixture: {name}\n".encode()
                path.write_bytes(content)
                paths[name] = path
                digests[content] = digest

            def find_spec(name):
                relative = name.removeprefix("yleum_orchestrator.").split(".")
                parent = root.joinpath(*relative[:-1])
                return importlib.machinery.PathFinder.find_spec(name, [str(parent)])

            def digest_bytes(content):
                if content not in digests:
                    return real_sha256(content)
                return SimpleNamespace(hexdigest=lambda: digests[content])

            with (
                patch.object(importlib.util, "find_spec", side_effect=find_spec),
                patch.object(hashlib, "sha256", side_effect=digest_bytes),
            ):
                self.assertEqual(self.checker._portable_quiescence_sources(), self.legacy_catalog)
                for name, path in paths.items():
                    content = path.read_bytes()
                    path.unlink()
                    importlib.invalidate_caches()
                    with self.subTest(missing=name), self.assertRaisesRegex(
                        self.checker.PhysicalDrainError, "quiescence_unsupported_source",
                    ):
                        self.checker._portable_quiescence_sources()
                    path.write_bytes(content + b"# unknown edit\n")
                    importlib.invalidate_caches()
                    with self.subTest(tampered=name), self.assertRaisesRegex(
                        self.checker.PhysicalDrainError, "quiescence_unsupported_source",
                    ):
                        self.checker._portable_quiescence_sources()
                    path.write_bytes(content)
                    importlib.invalidate_caches()
                    if self.owner[name] != self.legacy_catalog[name]:
                        digests[content] = self.owner[name]
                        with self.subTest(mixed=name), self.assertRaisesRegex(
                            self.checker.PhysicalDrainError, "quiescence_unsupported_source",
                        ):
                            self.checker._portable_quiescence_sources()
                        digests[content] = self.legacy_catalog[name]
                extra = root / "services/owner_management_identity.py"
                extra.write_bytes(b"# unexpected owner identity helper\n")
                # WSL can preserve the same coarse directory mtime; fixture
                # mutation must not reuse FileFinder's old directory listing.
                importlib.invalidate_caches()
                with self.assertRaisesRegex(
                    self.checker.PhysicalDrainError, "quiescence_unsupported_source",
                ):
                    self.checker._portable_quiescence_sources()

    def test_owner_bundle_preserves_historical_trust_and_exact_dependency_closure(self):
        self.assertEqual(len(self.owner), 14)
        self.assertEqual(self.checker._PORTABLE_QUIESCENCE_OWNER_SOURCES, self.owner)
        self.checker._require_reviewed_portable_sources(self.owner)
        self.checker._require_reviewed_portable_sources(self.catalog)
        for changed in self.owner:
            mixed = dict(self.owner)
            if changed in self.catalog:
                mixed[changed] = self.catalog[changed]
            else:
                del mixed[changed]
            if mixed == self.owner:
                continue
            with self.assertRaisesRegex(self.checker.PhysicalDrainError, "quiescence_unsupported_source"):
                self.checker._require_reviewed_portable_sources(mixed)

    def test_connect_successor_preserves_historical_owner_and_changes_only_egress(self):
        self.assertEqual(len(self.connect), 14)
        self.assertEqual(self.checker._PORTABLE_QUIESCENCE_CONNECT_SOURCES, self.connect)
        self.assertEqual(set(self.connect), set(self.owner))
        self.assertEqual(
            {name for name in self.connect if self.connect[name] != self.owner[name]},
            {"services.machine_egress"},
        )
        self.checker._require_reviewed_portable_sources(self.connect)
        self.checker._require_reviewed_portable_sources(self.owner)

    def test_checkpoint_migration_keeps_the_complete_fde2_predecessor(self):
        previous = self.checker._PORTABLE_QUIESCENCE_CHECKPOINT_PREVIEW_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_CHECKPOINT_MIGRATION_SOURCES
        runtime = "services.checkpoint_preview_runtime"
        self.assertEqual(previous[runtime], "f012f2517c64a9449a5ef785ba701cf7855e20f42f1fe30f8a280b7131bf4b17")
        self.assertEqual(current.keys(), previous.keys())
        self.assertEqual({name for name in previous if current[name] != previous[name]}, {runtime})
        for cohort in (previous, current):
            self.checker._require_reviewed_portable_sources(cohort)
        with self.assertRaisesRegex(self.checker.PhysicalDrainError, "quiescence_unsupported_source"):
            self.checker._require_reviewed_portable_sources({**current, runtime: "0" * 64})

    def test_npm_bootstrap_requires_the_complete_backend_egress_and_helper_cohort(self):
        previous = self.checker._PORTABLE_QUIESCENCE_CHECKPOINT_MIGRATION_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_NPM_BOOTSTRAP_SOURCES
        changed = {"services.docker_machine_backend", "services.published_machine_backend", "services.machine_egress"}
        added = {"services.machine_npm_seed", "services.machine_pnpm_install"}
        self.assertEqual(set(current) - set(previous), added)
        self.assertEqual({name for name in previous if previous[name] != current[name]}, changed)
        for sources in (previous, current):
            self.checker._require_reviewed_portable_sources(sources)
        for name in changed:
            with self.subTest(mixed=name), self.assertRaisesRegex(
                self.checker.PhysicalDrainError, "quiescence_unsupported_source",
            ):
                self.checker._require_reviewed_portable_sources({**current, name: previous[name]})
        for name in added:
            with self.subTest(staged=name), self.assertRaisesRegex(
                self.checker.PhysicalDrainError, "quiescence_unsupported_source",
            ):
                self.checker._require_reviewed_portable_sources({**previous, name: current[name]})

    def assert_command_cohorts(self, before, after, changed):
        self.assertTrue(before.keys() <= after.keys())
        self.assertEqual({key for key in after if after[key] != before.get(key)}, set(changed))
        for sources in (before, after):
            self.checker._require_reviewed_portable_sources(sources)
            self.assertIn(sources, self.checker._PORTABLE_QUIESCENCE_FAST_CHECK_SOURCES)
        for choices in product((False, True), repeat=len(changed)):
            selected = [name for name, new in zip(changed, choices, strict=True) if new]
            if not selected or len(selected) == len(changed):
                continue
            mixed = {**before, **{name: after[name] for name in selected}}
            with self.subTest(mixed=selected), self.assertRaisesRegex(
                self.checker.PhysicalDrainError, "quiescence_unsupported_source",
            ):
                self.checker._require_reviewed_portable_sources(mixed)

    def test_command_reader_wait_accepts_only_complete_predecessor_or_successor(self):
        before = self.checker._PORTABLE_QUIESCENCE_NPM_BOOTSTRAP_SOURCES
        after = self.checker._PORTABLE_QUIESCENCE_COMMAND_READER_WAIT_SOURCES
        self.assertEqual(before.keys(), after.keys())
        self.assert_command_cohorts(
            before, after, ("routers.workspace", "services.generation_reader_inventory", "services.machine_adapter"),
        )

    def test_command_deadline_binds_dispatch_and_both_execution_backends_together(self):
        before = self.checker._PORTABLE_QUIESCENCE_COMMAND_READER_WAIT_SOURCES
        after = self.checker._PORTABLE_QUIESCENCE_COMMAND_DISPATCH_DEADLINE_SOURCES
        added = "services.docker_py_cell_backend"
        self.assertEqual(after.keys() - before.keys(), {added})
        self.assertIn(added, self.checker._PORTABLE_QUIESCENCE_CONDITIONAL_SOURCE_NAMES)
        self.assert_command_cohorts(before, after, (
            "routers.workspace", "services.generation_reader_inventory", "services.machine_adapter",
            "services.docker_machine_backend", "services.project_machine", added,
        ))

    def test_shell_dispatch_evidence_accepts_only_complete_predecessor_or_successor(self):
        before = self.checker._PORTABLE_QUIESCENCE_COMMAND_DISPATCH_DEADLINE_SOURCES
        after = self.checker._PORTABLE_QUIESCENCE_SHELL_DISPATCH_EVIDENCE_SOURCES
        self.assertEqual(before.keys(), after.keys())
        self.assert_command_cohorts(before, after, (
            "routers.workspace", "services.docker_cell_resources",
            "services.docker_py_cell_backend", "services.machine_adapter",
        ))

    def test_child_timeout_observer_pins_both_sides_of_docker_inspection(self):
        before = self.checker._PORTABLE_QUIESCENCE_SHELL_DISPATCH_EVIDENCE_SOURCES
        after = self.checker._PORTABLE_QUIESCENCE_SHELL_TIMEOUT_OBSERVER_SOURCES
        self.assertIn(before, self.checker._SHELL_TIMEOUT_PRODUCERS)
        self.assertIn(after, self.checker._SHELL_TIMEOUT_PRODUCERS)
        self.assert_command_cohorts(before, after, (
            "services.docker_machine_backend", "services.project_machine",
        ))

    def test_next_build_plan_requires_its_complete_manifest_commands_and_capture(self):
        before = self.checker._PORTABLE_QUIESCENCE_SHELL_TIMEOUT_OBSERVER_SOURCES
        after = self.checker._PORTABLE_QUIESCENCE_NEXT_BUILD_PLAN_SOURCES
        added = {
            "core.project_machine", "services.code_restoration_engine",
            "services.next_compilation_capture", "services.next_compilation_receipt",
        }
        self.assertEqual(after.keys() - before.keys(), added)
        self.assertTrue(added <= self.checker._PORTABLE_QUIESCENCE_CONDITIONAL_SOURCE_NAMES)
        self.assertIn(after, self.checker._SHELL_TIMEOUT_PRODUCERS)
        self.assert_command_cohorts(before, after, (
            "core.cell_resources", "services.docker_machine_backend", "services.machine_adapter",
            *sorted(added),
        ))

    def test_public_registry_requires_matching_dispatch_guest_and_relay(self):
        before = self.checker._PORTABLE_QUIESCENCE_NEXT_BUILD_PLAN_SOURCES
        after = self.checker._PORTABLE_QUIESCENCE_PNPM_REGISTRY_SOURCES
        self.assertEqual(before.keys(), after.keys())
        self.assertIn(after, self.checker._SHELL_TIMEOUT_PRODUCERS)
        self.assert_command_cohorts(before, after, (
            "services.docker_machine_backend", "services.machine_egress",
            "services.machine_pnpm_install",
        ))

    def test_preview_build_requires_both_reviewed_controller_modules(self):
        before = self.checker._PORTABLE_QUIESCENCE_PNPM_REGISTRY_SOURCES
        after = self.checker._PORTABLE_QUIESCENCE_PREVIEW_BUILD_SOURCES
        self.assertEqual(before.keys(), after.keys())
        self.assertIn(after, self.checker._SHELL_TIMEOUT_PRODUCERS)
        self.assert_command_cohorts(before, after, (
            "services.machine_adapter", "services.next_compilation_capture",
        ))

    def test_compile_only_preview_requires_the_matching_plan_response_and_journals(self):
        before = self.checker._PORTABLE_QUIESCENCE_PREVIEW_BUILD_SOURCES
        after = self.checker._PORTABLE_QUIESCENCE_PREVIEW_COMPILE_SOURCES
        self.assertEqual(before.keys(), after.keys())
        self.assertIn(after, self.checker._SHELL_TIMEOUT_PRODUCERS)
        self.assert_command_cohorts(before, after, (
            "core.project_machine", "routers.workspace", "schemas.workspace",
            "services.docker_cell_resources", "services.machine_adapter",
            "services.next_compilation_capture", "services.project_machine",
        ))

    def test_module_migration_replay_requires_matching_installer_startup_and_backend(self):
        before = self.checker._PORTABLE_QUIESCENCE_MODULE_RESUME_SOURCES
        after = self.checker._PORTABLE_QUIESCENCE_MODULE_MIGRATION_REPLAY_SOURCES
        self.assertIn(after, self.checker._SHELL_TIMEOUT_PRODUCERS)
        self.assert_command_cohorts(before, after, (
            "routers.module_install", "services.checkpoint_preview_runtime",
            "services.docker_machine_backend", "services.machine_startup",
        ))
        waiting = self.checker._PORTABLE_QUIESCENCE_MODULE_STARTUP_WAIT_SOURCES
        self.assertIn(waiting, self.checker._SHELL_TIMEOUT_PRODUCERS)
        self.assert_command_cohorts(after, waiting, ("services.checkpoint_preview_runtime",))
        build = self.checker._PORTABLE_QUIESCENCE_MODULE_BUILD_SOURCES
        self.assertIn(build, self.checker._SHELL_TIMEOUT_PRODUCERS)
        self.assert_command_cohorts(waiting, build, ("services.code_restoration_engine",))
        desktop = self.checker._PORTABLE_QUIESCENCE_DESKTOP_SOURCES
        self.assertIn(desktop, self.checker._SHELL_TIMEOUT_PRODUCERS)
        self.assert_command_cohorts(
            build, desktop, ("services.machine_adapter", "services.k8s_publication"),
        )

    def test_disk_temp_successor_changes_only_the_reviewed_backend_and_keeps_predecessor(self):
        previous = self.checker._PORTABLE_QUIESCENCE_REDACTED_COMMAND_OUTPUT_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_DISK_TEMP_SOURCES
        backend = "services.docker_machine_backend"
        self.assertEqual(
            previous[backend],
            "533772df280e9fd186cf97e7ce8eb631fb66e69d91557283f5dfb69ed86fd829",
        )
        self.assertEqual(
            current[backend],
            "439d0406c5a763c22958d31e2174280a5f6ec524620f60d4da796e446dd941c0",
        )
        self.assertEqual(len(current), 24)
        self.assertEqual(set(current), set(previous))
        self.assertEqual({name for name in current if current[name] != previous[name]}, {backend})
        for sources in (previous, current):
            before = copy.deepcopy(sources)
            self.checker._require_reviewed_portable_sources(sources)
            self.assertIn(sources, self.checker._PORTABLE_QUIESCENCE_FAST_CHECK_SOURCES)
            self.assertEqual(sources, before)
        self.assertNotEqual(self.checker._digest(previous), self.checker._digest(current))

    def test_disk_temp_bundle_rejects_every_unknown_missing_and_extra_source(self):
        current = self.checker._PORTABLE_QUIESCENCE_DISK_TEMP_SOURCES
        for name in current:
            for mode in ("missing", "unknown"):
                candidate = dict(current)
                if mode == "missing":
                    del candidate[name]
                else:
                    candidate[name] = "0" * 64
                with self.subTest(name=name, mode=mode), self.assertRaisesRegex(
                    self.checker.PhysicalDrainError, "quiescence_unsupported_source",
                ):
                    self.checker._require_reviewed_portable_sources(candidate)
        with self.assertRaisesRegex(
            self.checker.PhysicalDrainError, "quiescence_unsupported_source",
        ):
            self.checker._require_reviewed_portable_sources(
                {**current, "services.unreviewed_producer": "0" * 64},
            )

    def test_disk_temp_backend_cannot_be_mixed_into_an_older_controller_bundle(self):
        current = self.checker._PORTABLE_QUIESCENCE_DISK_TEMP_SOURCES
        backend = "services.docker_machine_backend"
        for previous in self.checker._PORTABLE_QUIESCENCE_SOURCE_BUNDLES:
            self.checker._require_reviewed_portable_sources(previous)
            candidate = {**previous, backend: current[backend]}
            if candidate == current or candidate == previous:
                self.checker._require_reviewed_portable_sources(candidate)
            else:
                with self.subTest(previous=previous), self.assertRaisesRegex(
                    self.checker.PhysicalDrainError, "quiescence_unsupported_source",
                ):
                    self.checker._require_reviewed_portable_sources(candidate)

    def test_disk_temp_pending_fast_check_keeps_exact_existing_journal_contract(self):
        machine, _child_id = _pending_fast_check()
        before = copy.deepcopy(machine)
        previous = self.checker._PORTABLE_QUIESCENCE_REDACTED_COMMAND_OUTPUT_SOURCES
        current = self.checker._PORTABLE_QUIESCENCE_DISK_TEMP_SOURCES
        expected = self.checker._pending_portable_commands(machine, sources=previous)
        self.assertEqual(
            self.checker._pending_portable_commands(machine, sources=current), expected,
        )
        self.assertEqual(machine, before)
        machine["operations"][COMMAND]["digest"] = "0" * 64
        with self.assertRaises(self.checker.PhysicalDrainError):
            self.checker._pending_portable_commands(machine, sources=current)

    def test_native_historical_bundle_remains_supported(self):
        self.assertEqual(self.checker._PORTABLE_QUIESCENCE_NATIVE_STARTUP_SOURCES, self.native)
        self.assertEqual(len(self.native), 19)
        self.checker._require_reviewed_portable_sources(self.native)

    def test_full_build_historical_bundle_remains_supported(self):
        self.assertEqual(self.checker._PORTABLE_QUIESCENCE_FULL_BUILD_STARTUP_SOURCES, self.full_build)
        self.assertEqual(len(self.full_build), 19)
        self.assertEqual(set(self.full_build), set(self.native))
        self.assertEqual(
            {name for name in self.full_build if self.full_build[name] != self.native[name]},
            {"routers.workspace", "services.machine_startup"},
        )
        self.checker._require_reviewed_portable_sources(self.full_build)

    def test_platform_bootstrap_v2_historical_bundle_remains_supported(self):
        self.assertEqual(
            self.checker._PORTABLE_QUIESCENCE_PLATFORM_BOOTSTRAP_V2_SOURCES,
            self.platform_bootstrap,
        )
        self.assertEqual(len(self.platform_bootstrap), 20)
        self.assertEqual(
            set(self.platform_bootstrap) - set(self.full_build), {"services.project_migrations"},
        )
        self.assertEqual(
            {name for name in self.full_build
             if self.full_build[name] != self.platform_bootstrap[name]},
            {"routers.workspace", "services.machine_adapter"},
        )
        self.assertIn(
            "services.project_migrations",
            self.checker._PORTABLE_QUIESCENCE_CONDITIONAL_SOURCE_NAMES,
        )
        self.checker._require_reviewed_portable_sources(self.platform_bootstrap)
        # Exact current Linux source is checked against the complete Next21
        # successor in test_next_type_quiescence_contract. This older bundle
        # retains its immutable hashes and historical admission coverage.

    def test_platform_bootstrap_mixed_missing_unknown_or_extra_sources_are_denied(self):
        changed = ("routers.workspace", "services.machine_adapter", "services.project_migrations")
        for selected in product((False, True), repeat=len(changed)):
            value = dict(self.full_build)
            for name, use_new in zip(changed, selected, strict=True):
                if use_new:
                    value[name] = self.platform_bootstrap[name]
            with self.subTest(selected=selected):
                if value in (self.full_build, self.platform_bootstrap):
                    self.checker._require_reviewed_portable_sources(value)
                else:
                    with self.assertRaisesRegex(
                        self.checker.PhysicalDrainError, "quiescence_unsupported_source",
                    ):
                        self.checker._require_reviewed_portable_sources(value)
        for name in self.platform_bootstrap:
            for mode in ("missing", "unknown"):
                value = dict(self.platform_bootstrap)
                if mode == "missing":
                    del value[name]
                else:
                    value[name] = "0" * 64
                with self.subTest(name=name, mode=mode), self.assertRaisesRegex(
                    self.checker.PhysicalDrainError, "quiescence_unsupported_source",
                ):
                    self.checker._require_reviewed_portable_sources(value)
        with self.assertRaisesRegex(
            self.checker.PhysicalDrainError, "quiescence_unsupported_source",
        ):
            self.checker._require_reviewed_portable_sources(
                {**self.platform_bootstrap, "services.unreviewed_producer": "0" * 64}
            )

    def test_historical_full_build_collection_ignores_existing_bootstrap_dependency(self):
        # The SQL helper already exists in historical releases. Its new contract
        # is selected only by the exact new producer; never change old authority
        # merely because the expanded collector knows another dependency name.
        real_sha256 = hashlib.sha256
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            origins, digests = {}, {}
            for name, digest in self.full_build.items():
                content = f"# immutable historical FULL_BUILD fixture: {name}\n".encode()
                path = root / (name + ".py")
                path.write_bytes(content)
                origins["yleum_orchestrator." + name] = SimpleNamespace(origin=str(path))
                digests[content] = digest
            helper_name = "yleum_orchestrator.services.project_migrations"
            helper = root / "existing-project-migrations.py"
            helper.write_bytes(b"# historical SQL helper is not new bootstrap authority\n")
            origins[helper_name] = SimpleNamespace(origin=str(helper))
            probes = []

            def find_spec(name):
                probes.append(name)
                return origins.get(name)

            def digest_bytes(content):
                if content not in digests:
                    return real_sha256(content)
                return SimpleNamespace(hexdigest=lambda: digests[content])

            with (
                patch.object(importlib.util, "find_spec", side_effect=find_spec),
                patch.object(hashlib, "sha256", side_effect=digest_bytes),
            ):
                self.assertEqual(self.checker._portable_quiescence_sources(), self.full_build)
            self.assertNotIn(helper_name, probes)

    def test_full_build_mixed_or_partial_bundle_never_inherits_native_authority(self):
        changed = ("routers.workspace", "services.machine_startup")
        for selected in product((False, True), repeat=len(changed)):
            value = dict(self.native)
            for name, use_new in zip(changed, selected, strict=True):
                if use_new:
                    value[name] = self.full_build[name]
            with self.subTest(selected=selected):
                if value in (self.native, self.full_build):
                    self.checker._require_reviewed_portable_sources(value)
                else:
                    with self.assertRaises(self.checker.PhysicalDrainError):
                        self.checker._require_reviewed_portable_sources(value)
        for name in self.full_build:
            for mode in ("missing", "unknown"):
                value = dict(self.full_build)
                if mode == "missing":
                    del value[name]
                else:
                    value[name] = "0" * 64
                with self.subTest(name=name, mode=mode):
                    with self.assertRaises(self.checker.PhysicalDrainError):
                        self.checker._require_reviewed_portable_sources(value)

    def test_native_mixed_or_partial_successor_never_inherits_legacy_authority(self):
        changes = sorted(name for name in self.native if self.connect.get(name) != self.native[name])
        self.assertEqual(len(changes), 11)
        # Keep the exhaustive historical cross-product unchanged; separately
        # cover every partial transition of the complete Native successor.
        for selection in product((False, True), repeat=len(changes)):
            value = dict(self.connect)
            for name, selected in zip(changes, selection, strict=True):
                if selected:
                    value[name] = self.native[name]
            with self.subTest(selection=selection):
                if value in (self.connect, self.native):
                    self.checker._require_reviewed_portable_sources(value)
                else:
                    with self.assertRaises(self.checker.PhysicalDrainError):
                        self.checker._require_reviewed_portable_sources(value)

    def test_mixed_live_and_successor_modules_are_never_reviewed(self):
        for successor in (self.new, self.snapshot):
            for changed in ("services.machine_adapter", "routers.workspace"):
                sources = dict(self.old)
                sources[changed] = successor[changed]
                with self.subTest(changed=changed, successor=successor):
                    with self.assertRaisesRegex(
                        self.checker.PhysicalDrainError, "quiescence_unsupported_source"
                    ):
                        self.checker._require_reviewed_portable_sources(sources)

    def test_every_unknown_source_hash_is_denied_for_both_bundles(self):
        for original in self.reviewed:
            for changed in original:
                sources = dict(original)
                sources[changed] = "0" * 64
                with self.subTest(changed=changed, original=original):
                    with self.assertRaisesRegex(
                        self.checker.PhysicalDrainError, "quiescence_unsupported_source"
                    ):
                        self.checker._require_reviewed_portable_sources(sources)

    def test_missing_or_extra_source_cannot_be_an_accepted_bundle(self):
        for original in self.reviewed:
            for changed in original:
                sources = dict(original)
                del sources[changed]
                with self.subTest(missing=changed, original=original):
                    with self.assertRaisesRegex(
                        self.checker.PhysicalDrainError, "quiescence_unsupported_source"
                    ):
                        self.checker._require_reviewed_portable_sources(sources)
        sources = {**self.new, "services.unreviewed_producer": "0" * 64}
        with self.assertRaisesRegex(
            self.checker.PhysicalDrainError, "quiescence_unsupported_source"
        ):
            self.checker._require_reviewed_portable_sources(sources)

    def test_dependency_absence_is_allowed_only_for_exact_historical_bundles(self):
        name = "services.app_business_config"
        for original in (self.old, self.new, self.snapshot):
            self.checker._require_reviewed_portable_sources(original)
            with self.assertRaisesRegex(
                self.checker.PhysicalDrainError, "quiescence_unsupported_source"
            ):
                self.checker._require_reviewed_portable_sources({**original, name: self.catalog[name]})
        missing = {key: value for key, value in self.catalog.items() if key != name}
        with self.assertRaisesRegex(
            self.checker.PhysicalDrainError, "quiescence_unsupported_source"
        ):
            self.checker._require_reviewed_portable_sources(missing)

    def test_every_unreviewed_cross_product_of_known_hashes_is_denied(self):
        names = sorted({name for bundle in self.reviewed for name in bundle})
        choices = [tuple(dict.fromkeys(bundle.get(name) for bundle in self.reviewed)) for name in names]
        accepted = []
        for values in product(*choices):
            sources = {name: value for name, value in zip(names, values, strict=True) if value is not None}
            if sources in self.reviewed:
                self.checker._require_reviewed_portable_sources(sources)
                accepted.append(sources)
            else:
                with self.subTest(sources=sources), self.assertRaisesRegex(
                    self.checker.PhysicalDrainError, "quiescence_unsupported_source"
                ):
                    self.checker._require_reviewed_portable_sources(sources)
        self.assertEqual(len(accepted), len(self.reviewed))

    def test_collection_binds_current_source_guard_bytes_and_rejects_absence_or_tamper(self):
        root = Path(__file__).resolve().parents[2] / "apps/orchestrator/src/yleum_orchestrator"
        previous = json.loads(
            (Path(__file__).parent / "fixtures/source-guard-retry-quiescence-sources.json")
            .read_text()
        )
        previous_lease = json.loads(
            (Path(__file__).parent / "fixtures/source-guard-lease-quiescence-sources.json")
            .read_text()
        )
        current = self.checker._PORTABLE_QUIESCENCE_SOURCE_BUNDLES[-1]
        self.checker._require_reviewed_portable_sources(previous)
        self.checker._require_reviewed_portable_sources(previous_lease)
        baseline = json.loads(
            (Path(__file__).parent / "fixtures/bootstrap-recheck-quiescence-sources.json")
            .read_text()
        )
        mixed = {name: digest for name, digest in previous_lease.items()
                 if digest != current[name]}
        mixed["services.docker_cell_resources"] = baseline["services.docker_cell_resources"]
        for name, digest in mixed.items():
            with self.subTest(mixed=name), self.assertRaisesRegex(
                self.checker.PhysicalDrainError, "quiescence_unsupported_source"
            ):
                self.checker._require_reviewed_portable_sources({**current, name: digest})
        with tempfile.TemporaryDirectory() as temporary:
            origins = {}
            for name in current:
                source = root.joinpath(*name.split(".")).with_suffix(".py").read_bytes()
                path = Path(temporary) / (name + ".py")
                path.write_bytes(source.replace(b"\r\n", b"\n"))
                origins["yleum_orchestrator." + name] = SimpleNamespace(origin=str(path))
            with patch.object(importlib.util, "find_spec", side_effect=origins.get):
                self.assertEqual(
                    self.checker._portable_quiescence_sources(), current,
                )
                for name in current:
                    with self.subTest(helper=name):
                        key = "yleum_orchestrator." + name
                        helper = origins.pop(key)
                        with self.assertRaisesRegex(
                            self.checker.PhysicalDrainError, "quiescence_unsupported_source"
                        ):
                            self.checker._portable_quiescence_sources()
                        origins[key] = helper
                        path = Path(helper.origin)
                        before = path.read_bytes()
                        path.write_bytes(b"# unreviewed helper\n")
                        with self.assertRaisesRegex(
                            self.checker.PhysicalDrainError, "quiescence_unsupported_source"
                        ):
                            self.checker._portable_quiescence_sources()
                        path.write_bytes(before)


class ProcessObservationRetryTests(unittest.TestCase):
    """A disappearing task invalidates its whole sample, never a single row."""

    def setUp(self):
        self.checker = _checker_module()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.proc, self.groups = self.root / "proc", self.root / "groups"
        self.proc.mkdir()
        self.groups.mkdir()
        for filename in ("cgroup.procs", "cgroup.threads"):
            (self.groups / filename).write_text("")
        (self.proc / "sys/kernel/random").mkdir(parents=True)
        (self.proc / "sys/kernel/random/boot_id").write_text(WORKSPACE)
        for name, value in (("_PROC_ROOT", self.proc), ("_CGROUP_ROOT", self.groups)):
            patcher = patch.object(self.checker, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.process(1)
        self.process(42)

    def process(self, pid, membership="init.scope"):
        directory = self.proc / str(pid)
        task = directory / "task" / str(pid)
        task.mkdir(parents=True)
        for member in (directory, task):
            (member / "cgroup").write_text("0::/" + membership + "\n")
            (member / "stat").write_text(f"{pid} (fixture) S " + "0 " * 18 + "100\n")
        return directory

    def observe(self):
        with patch.object(self.checker, "_quiescent_roster", return_value={}), patch.object(
            self.checker, "_quiescence_binding", return_value=({}, None)
        ):
            return self.checker._quiescence_physical(None, WORKSPACE, 0, None, {}, None)

    def test_disappearing_process_restarts_a_complete_cgroup_and_process_sample(self):
        original_iterdir = Path.iterdir
        original_ids = self.checker._kernel_ids
        group_observations = []

        def read_ids(path):
            group_observations.append(path)
            return original_ids(path)

        def exiting_process(path):
            if path == self.proc / "42/task":
                (self.proc / "42").rename(self.root / "retired")
            return original_iterdir(path)

        with patch.object(Path, "iterdir", exiting_process), patch.object(
            self.checker, "_kernel_ids", read_ids
        ):
            result = self.observe()
        self.assertTrue(result["no_orphan_docker_membership"])
        self.assertEqual(group_observations.count(self.groups / "cgroup.procs"), 3)

    def test_restarted_sample_detects_a_new_orphan_instead_of_skipping_lost_row(self):
        original = Path.iterdir

        def replace_process(path):
            if path == self.proc / "42/task":
                (self.proc / "42").rename(self.root / "retired")
                self.process(99, "system.slice/docker-" + "f" * 64 + ".scope")
            return original(path)

        with patch.object(Path, "iterdir", replace_process), self.assertRaisesRegex(
            self.checker.PhysicalDrainError, "quiescence_orphan_process"
        ):
            self.observe()

    def test_continuously_racing_sample_is_bounded_and_never_accepted(self):
        original = Path.iterdir
        attempts = []

        def racing_process(path):
            if path == self.proc:
                if not (self.proc / "42").exists():
                    self.process(42)
            elif path == self.proc / "42/task":
                attempts.append(path)
                (self.proc / "42").rename(self.root / f"retired-{len(attempts)}")
            return original(path)

        with patch.object(Path, "iterdir", racing_process), self.assertRaises(
            self.checker.ProcessDisappeared
        ):
            self.observe()
        self.assertEqual(len(attempts), 5)

    def test_permission_denial_is_not_a_retryable_process_exit(self):
        original = Path.iterdir
        attempts = []

        def inaccessible_process(path):
            if path == self.proc / "42/task":
                attempts.append(path)
                raise PermissionError(13, "denied", str(path))
            return original(path)

        with patch.object(Path, "iterdir", inaccessible_process), self.assertRaises(PermissionError):
            self.observe()
        self.assertEqual(len(attempts), 1)

    def test_second_scan_race_discards_the_first_successful_scan_too(self):
        original = Path.iterdir
        task_observations = []
        group_observations = []
        original_ids = self.checker._kernel_ids

        def read_ids(path):
            group_observations.append(path)
            return original_ids(path)

        def exiting_process(path):
            if path == self.proc / "42/task":
                task_observations.append(path)
                if len(task_observations) == 2:
                    (self.proc / "42").rename(self.root / "retired")
            return original(path)

        with patch.object(Path, "iterdir", exiting_process), patch.object(
            self.checker, "_kernel_ids", read_ids
        ):
            self.observe()
        self.assertEqual(group_observations.count(self.groups / "cgroup.procs"), 4)

    def test_missing_membership_of_live_process_is_not_retried(self):
        original = self.checker._kernel_read
        attempts = []

        def missing_file(path):
            if path == self.proc / "42/cgroup":
                attempts.append(path)
                raise FileNotFoundError(2, "membership missing", str(path))
            return original(path)

        with patch.object(self.checker, "_kernel_read", missing_file), self.assertRaises(FileNotFoundError):
            self.observe()
        self.assertEqual(len(attempts), 1)

    def test_reused_process_identity_fails_closed(self):
        original = self.checker._kernel_read

        def reuse_pid(path):
            result = original(path)
            if path == self.proc / "42/cgroup":
                (self.proc / "42/stat").write_text("42 (replacement) S " + "0 " * 18 + "200\n")
            return result

        with patch.object(self.checker, "_kernel_read", reuse_pid), self.assertRaisesRegex(
            self.checker.PhysicalDrainError, "process_identity_changed"
        ):
            self.observe()

    def test_stat_parser_accepts_embedded_delimiter_and_non_ascii_comm(self):
        path = self.proc / "42"
        (path / "stat").write_bytes(b"42 (name ) \xff) S " + b"0 " * 18 + b"0\n")
        self.assertEqual(self.checker._process_start(path), 0)

    def test_task_exit_restarts_the_entire_sample(self):
        task = self.proc / "42/task/77"
        task.mkdir()
        (task / "stat").write_bytes(b"77 (fixture) S " + b"0 " * 18 + b"100\n")
        (task / "cgroup").write_text("0::/init.scope\n")
        original = self.checker._kernel_read

        def exit_task(path):
            if path == task / "cgroup":
                task.rename(self.root / "retired-thread")
            return original(path)

        with patch.object(self.checker, "_kernel_read", exit_task):
            self.assertTrue(self.observe()["no_orphan_docker_membership"])

    def test_task_pid_reuse_is_denied(self):
        task = self.proc / "42/task/77"
        task.mkdir()
        (task / "stat").write_bytes(b"77 (fixture) S " + b"0 " * 18 + b"100\n")
        (task / "cgroup").write_text("0::/init.scope\n")
        original = self.checker._kernel_read

        def reused_task(path):
            result = original(path)
            if path == task / "cgroup":
                (task / "stat").write_bytes(b"77 (replacement) S " + b"0 " * 18 + b"200\n")
            return result

        with patch.object(self.checker, "_kernel_read", reused_task), self.assertRaisesRegex(
            self.checker.PhysicalDrainError, "process_identity_changed"
        ):
            self.observe()

    def test_stat_parser_rejects_truncated_header_wrong_pid_and_unknown_state(self):
        path = self.proc / "42"
        for raw in (
            b"42 (fixture S " + b"0 " * 18 + b"100\n",
            b"41 (fixture) S " + b"0 " * 18 + b"100\n",
            b"42 (fixture) ? " + b"0 " * 18 + b"100\n",
        ):
            with self.subTest(raw=raw):
                (path / "stat").write_bytes(raw)
                with self.assertRaisesRegex(self.checker.PhysicalDrainError, "process_stat"):
                    self.checker._process_start(path)


class StoppedProcessObservationRetryTests(unittest.TestCase):
    """Portable real /proc fixture; Docker sample boundary remains independently checked."""

    setUp = ProcessObservationRetryTests.setUp
    process = ProcessObservationRetryTests.process

    def observe(self):
        self.samples = []

        def sample(*_):
            self.samples.append(True)
            return self.checker._stopped_kernel_absence("a" * 64)

        with patch.object(self.checker, "_command_absence_sample", sample):
            self.checker._require_current_command_absence(self.root, None, [None])

    def race(self, *, task=False, second=False):
        original_iterdir, original_read = Path.iterdir, self.checker._kernel_read
        scans = []
        victim = self.proc / ("42/task/77" if task else "42")
        if task:
            victim.mkdir()
            (victim / "stat").write_text("77 (fixture) S " + "0 " * 18 + "100\n")
            (victim / "cgroup").write_text("0::/init.scope\n")
        failing_sample = 2 if second else 1

        def scan(path):
            if path == self.groups:
                scans.append(True)
            if not task and path == victim / "task" and len(self.samples) == failing_sample:
                victim.rename(self.root / "retired")
            return original_iterdir(path)

        def read(path):
            if task and path == victim / "cgroup" and len(self.samples) == failing_sample:
                victim.rename(self.root / "retired")
            return original_read(path)

        with patch.object(Path, "iterdir", scan), patch.object(self.checker, "_kernel_read", read):
            self.observe()
        self.assertEqual(len(self.samples), failing_sample + 2)
        self.assertEqual(len(scans), failing_sample + 2)

    def test_gone_process_restarts_complete_pair(self):
        self.race()

    def test_second_sample_process_exit_discards_first_sample(self):
        self.race(second=True)

    def test_gone_task_restarts_complete_pair(self):
        self.race(task=True)

    def test_second_sample_task_exit_discards_first_sample(self):
        self.race(task=True, second=True)

    def test_live_membership_missing_is_not_retried(self):
        (self.proc / "42/cgroup").unlink()
        with self.assertRaises(self.checker.PhysicalDrainError) as caught:
            self.observe()
        self.assertIsInstance(caught.exception.__cause__, FileNotFoundError)
        self.assertEqual(len(self.samples), 1)

    def test_start_identity_change_is_not_retried(self):
        original = self.checker._kernel_read

        def read(path):
            result = original(path)
            if path == self.proc / "42/cgroup":
                (self.proc / "42/stat").write_text("42 (new) S " + "0 " * 18 + "999\n")
            return result

        with patch.object(self.checker, "_kernel_read", read), self.assertRaisesRegex(
            self.checker.PhysicalDrainError, "process_identity_changed"
        ):
            self.observe()
        self.assertEqual(len(self.samples), 1)

    def test_repeated_process_exit_stops_after_five_complete_attempts(self):
        original = Path.iterdir

        def scan(path):
            if path == self.proc and not (self.proc / "42").exists():
                self.process(42)
            elif path == self.proc / "42/task":
                (self.proc / "42").rename(self.root / f"retired-{len(self.samples)}")
            return original(path)

        with patch.object(Path, "iterdir", scan), self.assertRaises(self.checker.ProcessDisappeared):
            self.observe()
        self.assertEqual(len(self.samples), 5)

    def test_permission_and_missing_cgroup_directory_are_not_retried(self):
        original = Path.iterdir
        for failure in (PermissionError("denied"), FileNotFoundError("missing cgroup")):
            def scan(path):
                if path == self.groups:
                    raise failure
                return original(path)

            with patch.object(Path, "iterdir", scan), self.assertRaises(
                self.checker.PhysicalDrainError
            ) as caught:
                self.observe()
            self.assertIs(caught.exception.__cause__, failure)
            self.assertEqual(len(self.samples), 1)

    def test_unknown_process_and_docker_timeout_do_not_retry_sample(self):
        for failure in (self.checker.PhysicalDrainError("unknown_process"), TimeoutError("Docker")):
            with patch.object(self.checker, "_command_absence_sample", side_effect=failure) as sample:
                with self.assertRaises(self.checker.PhysicalDrainError) as caught:
                    self.checker._require_current_command_absence(self.root, None, [None])
            self.assertEqual(sample.call_count, 1)
            if isinstance(failure, self.checker.PhysicalDrainError):
                self.assertIs(caught.exception, failure)
            else:
                self.assertIs(caught.exception.__cause__, failure)

    def test_restart_observes_new_residual_instead_of_skipping_lost_process(self):
        original = Path.iterdir

        def scan(path):
            if path == self.proc / "42/task":
                (self.proc / "42").rename(self.root / "retired")
                (self.groups / ("docker-" + "a" * 64 + ".scope")).mkdir()
            return original(path)

        with patch.object(Path, "iterdir", scan), self.assertRaisesRegex(
            self.checker.PhysicalDrainError, "stopped_cgroup_present"
        ):
            self.observe()
        self.assertEqual(len(self.samples), 2)

    def test_missing_task_membership_in_live_task_and_task_reuse_are_not_retried(self):
        member = self.proc / "42/task/42"
        original = self.checker._kernel_read
        for reuse in (False, True):
            def read(path):
                if path == member / "cgroup":
                    if not reuse:
                        raise FileNotFoundError("live task membership missing")
                    (member / "stat").write_text("42 (new) S " + "0 " * 18 + "999\n")
                return original(path)

            with patch.object(self.checker, "_kernel_read", read), self.assertRaises(
                self.checker.PhysicalDrainError
            ) as caught:
                self.observe()
            if reuse:
                self.assertEqual(str(caught.exception), "quiescence_process_identity_changed")
            else:
                self.assertIsInstance(caught.exception.__cause__, FileNotFoundError)
            self.assertEqual(len(self.samples), 1)


@unittest.skipUnless(
    AVAILABLE and os.name == "posix" and os.geteuid() == 0,
    "requires root Linux fixture and cached orchestrator dependencies",
)
class MachineQuiescenceTests(unittest.TestCase):
    def setUp(self):
        from yleum_orchestrator.core.cell_resources import CellResourceNames
        from yleum_orchestrator.services.cell_state import CellOperationRecord

        self.checker = _checker_module()
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        self.state, self.proc, self.groups = (
            root / "state",
            root / "proc",
            root / "groups",
        )
        self.receipts = root / "receipts"
        for name, value in (
            ("_PROC_ROOT", self.proc),
            ("_CGROUP_ROOT", self.groups),
            ("_QUIESCENCE_ROOT", self.receipts),
        ):
            patcher = patch.object(self.checker, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.group("init.scope")
        self.process(1, "init.scope")
        (self.proc / "sys/kernel/random").mkdir(parents=True)
        (self.proc / "sys/kernel/random/boot_id").write_text(WORKSPACE)
        self.names = CellResourceNames.for_workspace(UUID(WORKSPACE))
        pause = CellOperationRecord(
            operation_id=UUID(PAUSE),
            kind="pause",
            status="completed",
            phase="completed",
            request_digest="a" * 64,
            fencing_epoch=8,
            bundle_state="resources_paused",
        )
        self.cell = {
            "workspace_id": WORKSPACE,
            "project_id": WORKSPACE,
            "owner_id": WORKSPACE,
            "profile_version": "docker-owner-cell-resources-v2",
            "phase": "completed",
            "bundle_state": "resources_paused",
            "fencing_epoch": 8,
            "active_generation_run_id": None,
            "active_generation_fencing_epoch": None,
            "last_operation_id": PAUSE,
            "provider_ref": "docker:" + WORKSPACE,
            "resource_names": asdict(self.names),
            "operations": [pause.to_dict()],
        }
        self.cell_path = self.state / "project-cells" / (WORKSPACE + ".json")
        self.write(self.cell_path, {"version": 1, "workspace": self.cell})
        self.machine_path = self.state / "project-machines" / WORKSPACE / "machine.json"
        self.machine = {
            "workspace_id": WORKSPACE,
            "epoch": 7,
            "ready_epoch": 7,
            "cancelled_epoch": 0,
            "operations": {
                COMMAND: {
                    "digest": "b" * 64,
                    "state": "starting",
                    "epoch": 7,
                    "kind": "command",
                    "started_at": "2026-10-18T06:07:56+00:00",
                    "heartbeat_at": "2026-10-18T06:07:56+00:00",
                    "log_bytes": 0,
                }
            },
        }
        self.write(self.machine_path, self.machine)
        self.write(self.machine_path.with_name("docker.json"), {"epoch": 7})
        self.lock_path = self.state / "locks" / ("workspace-" + WORKSPACE + ".lock")
        self.lock_path.parent.mkdir(parents=True)
        self.lock_path.write_text("0")
        self.lock_path.chmod(0o600)
        self.containers = []
        self.info = {
            "ID": "fixture-daemon",
            "CgroupDriver": "systemd",
            "CgroupVersion": "2",
        }
        self.client = SimpleNamespace(
            info=lambda: copy.deepcopy(self.info),
            containers=SimpleNamespace(list=lambda **kwargs: list(self.containers)),
            api=SimpleNamespace(
                exec_inspect=lambda _: (_ for _ in ()).throw(
                    AssertionError("unexpected exec")
                )
            ),
        )

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, default=str))
        path.chmod(0o600)

    def save_cell(self):
        self.write(self.cell_path, {"version": 1, "workspace": self.cell})

    def group(self, group):
        directory = self.groups / group
        directory.mkdir(parents=True, exist_ok=True)
        for item in [
            self.groups,
            *directory.relative_to(self.groups).parents,
            directory,
        ]:
            item = item if item.is_absolute() else self.groups / item
            item.mkdir(parents=True, exist_ok=True)
            for name in ("cgroup.procs", "cgroup.threads"):
                (item / name).write_text("")

    def process(self, pid, group, *, tid=None):
        directory = self.proc / str(pid)
        thread = directory / "task" / str(tid or pid)
        thread.mkdir(parents=True, exist_ok=True)
        (directory / "cgroup").write_text("0::/" + group + "\n")
        (thread / "cgroup").write_text("0::/" + group + "\n")
        (directory / "stat").write_text(f"{pid} (fixture) S " + "0 " * 18 + "100\n")
        (thread / "stat").write_text(f"{tid or pid} (fixture) S " + "0 " * 18 + "100\n")

    def record(self):
        return self.checker.machine_quiescence(
            self.state, self.client, WORKSPACE, record=True
        )

    def validate(self):
        return self.checker.machine_quiescence(self.state, self.client, WORKSPACE)

    def startup(self, state="completed"):
        from test_startup_prepare_drain_contract import StartupPrepareDrainTests

        return StartupPrepareDrainTests.record(self.state, state)

    def test_pending_startup_prevents_recording_current_quiescence(self):
        for state in ("intent", "dispatched"):
            with self.subTest(state=state), patch.object(
                self.checker, "_portable_quiescence_sources", return_value={}
            ):
                self.startup(state)
                with self.assertRaises(self.checker.PhysicalDrainError):
                    self.record()
                self.assertFalse(self.receipts.exists())

    def test_pending_startup_invalidates_existing_attestation(self):
        with patch.object(self.checker, "_portable_quiescence_sources", return_value={}):
            self.record()
            self.startup("intent")
            with self.assertRaises(self.checker.PhysicalDrainError):
                self.validate()

    def test_terminal_startup_content_binds_current_attestation(self):
        with patch.object(self.checker, "_portable_quiescence_sources", return_value={}):
            path, value = self.startup()
            self.record()
            receipt = json.loads(next(self.receipts.glob("*/*.json")).read_bytes())
            self.assertEqual(
                receipt["binding"]["startup_prepares_sha256"],
                {str(path.relative_to(self.state)): hashlib.sha256(path.read_bytes()).hexdigest()},
            )
            value["incarnation"] = "0" * 64
            path.write_text(json.dumps(value))
            # The changed binding selects a different content-addressed proof;
            # the old receipt cannot authorize this new terminal history.
            with self.assertRaises(FileNotFoundError):
                self.validate()

    def test_terminal_startup_change_during_attestation_is_not_published(self):
        with patch.object(self.checker, "_portable_quiescence_sources", return_value={}):
            path, value = self.startup()

            def inventory(**kwargs):
                value["incarnation"] = "0" * 64
                path.write_text(json.dumps(value))
                return []

            with patch.object(self.client.containers, "list", side_effect=inventory):
                with self.assertRaises(self.checker.PhysicalDrainError):
                    self.record()
            self.assertFalse(list(self.receipts.glob("*/*.json")))

    def test_other_workspace_pending_startup_does_not_authorize_or_block_this_receipt(self):
        with patch.object(self.checker, "_portable_quiescence_sources", return_value={}):
            path, value = self.startup("intent")
            path.unlink()
            other = self.state / "project-machines" / PAUSE / "startup-prepares" / path.name
            value["binding"]["workspace_id"] = PAUSE
            self.write(other, value)
            self.record()
            self.validate()
            with self.assertRaises(self.checker.PhysicalDrainError):
                self.checker.require_physical_writers_drained(self.state, self.client)

    def test_gate_requires_separate_attestation_and_never_rewrites_unknown(self):
        before = self.machine_path.read_bytes()
        with self.assertRaises(self.checker.PhysicalDrainError):
            self.checker.require_physical_writers_drained(self.state, self.client)
        self.assertEqual(set(self.record()), {COMMAND})
        result = self.checker.require_physical_writers_drained(self.state, self.client)
        self.assertEqual(result["physical_journals"], 1)
        self.assertEqual(self.machine_path.read_bytes(), before)
        receipts = list(self.receipts.glob("*/*.json"))
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0].stat().st_mode & 0o777, 0o600)
        self.record()
        self.assertEqual(len(list(self.receipts.glob("*/*.json"))), 1)

    def test_fast_check_wrapper_and_child_require_one_retirement_receipt(self):
        pending, child_id = _pending_fast_check()
        self.machine.update(pending)
        self.write(self.machine_path, self.machine)
        before = self.machine_path.read_bytes()
        with self.assertRaises(self.checker.PhysicalDrainError):
            self.checker.require_physical_writers_drained(self.state, self.client)
        self.assertEqual(set(self.record()), {COMMAND, child_id})
        self.assertEqual(self.checker.require_physical_writers_drained(
            self.state, self.client
        )["physical_journals"], 1)
        self.assertEqual(self.machine_path.read_bytes(), before)

    def test_missing_receipt_namespace_is_created_private_without_reowning_parents(
        self,
    ):
        self.receipts = self.receipts / "not-yet-installed" / "quiescence"
        with patch.object(self.checker, "_QUIESCENCE_ROOT", self.receipts):
            self.record()
            self.validate()
        self.assertEqual(self.receipts.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.receipts.stat().st_mode & 0o777, 0o700)

    def set_destroyed(self):
        self.cell["bundle_state"] = "retained"
        self.cell["operations"][-1].update(kind="destroy", bundle_state="retained")
        self.save_cell()

    def test_completed_destroy_attests_current_retirement_without_rewriting_command(self):
        self.set_destroyed()
        before = self.machine_path.read_bytes()
        self.assertEqual(set(self.record()), {COMMAND})
        self.validate()
        result = self.checker.require_physical_writers_drained(self.state, self.client)
        self.assertEqual(result["physical_journals"], 1)
        self.assertEqual(self.machine_path.read_bytes(), before)
        receipt = json.loads(next(self.receipts.glob("*/*.json")).read_bytes())
        self.assertEqual(receipt["binding"]["destroy_operation_id"], PAUSE)
        self.assertNotIn("pause_operation_id", receipt["binding"])

    def test_retirement_kind_and_bundle_must_be_an_exact_pair(self):
        for kind, bundle in (
            ("destroy", "resources_paused"),
            ("pause", "retained"),
            ("ensure", "retained"),
            ("release", "retained"),
        ):
            with self.subTest(kind=kind, bundle=bundle):
                self.cell["bundle_state"] = bundle
                self.cell["operations"][-1].update(kind=kind, bundle_state=bundle)
                self.save_cell()
                with self.assertRaises(self.checker.PhysicalDrainError):
                    self.record()

    def test_destroy_does_not_allow_auxiliary_containers_or_fresh_wake(self):
        self.set_destroyed()
        self.record()
        self.cell["bundle_state"] = "resources_ready"
        self.save_cell()
        with self.assertRaises(self.checker.PhysicalDrainError):
            self.validate()
        self.set_destroyed()
        labels = {
            "omnia.project_cell": "true",
            "omnia.resource_kind": "postgres",
            **{
                "omnia." + key: WORKSPACE
                for key in ("workspace_id", "project_id", "owner_id")
            },
        }
        self.containers.append(
            SimpleNamespace(
                id="d" * 64,
                name=self.names.postgres_container,
                reload=lambda: None,
                attrs={"Id": "d" * 64, "Config": {"Labels": labels}, "ExecIDs": []},
            )
        )
        with self.assertRaisesRegex(
            self.checker.PhysicalDrainError, "workspace_writer_present"
        ):
            self.validate()

    def test_destroy_still_requires_generation_absence_and_higher_terminal_fence(self):
        self.set_destroyed()
        original = copy.deepcopy(self.cell)
        for field, value in (
            ("active_generation_run_id", COMMAND),
            ("active_generation_fencing_epoch", 7),
            ("fencing_epoch", 7),
            ("phase", "planned"),
        ):
            with self.subTest(field=field):
                self.cell = {**original, field: value}
                self.save_cell()
                with self.assertRaises(self.checker.PhysicalDrainError):
                    self.record()
        self.cell = copy.deepcopy(original)
        self.cell["operations"][0]["status"] = "indeterminate"
        self.save_cell()
        with self.assertRaises(self.checker.PhysicalDrainError):
            self.record()
        self.cell = copy.deepcopy(original)
        self.cell["fencing_epoch"] = 7
        self.cell["operations"][0]["fencing_epoch"] = 7
        self.save_cell()
        with self.assertRaisesRegex(
            self.checker.PhysicalDrainError, "quiescence_retirement_fence"
        ):
            self.record()
        self.assertFalse(self.receipts.exists())

    def test_destroy_rejects_canonical_cell_names_with_missing_or_wrong_labels(self):
        self.set_destroyed()
        for name in (
            self.names.postgres_container,
            self.names.redis_container,
            self.names.draft_container_name(),
        ):
            for labels in ({}, {"omnia.workspace_id": COMMAND}):
                with self.subTest(name=name, labels=labels):
                    self.containers[:] = [SimpleNamespace(
                        id="d" * 64,
                        name=name,
                        reload=lambda: None,
                        attrs={"Id": "d" * 64, "Config": {"Labels": labels}},
                    )]
                    with self.assertRaisesRegex(
                        self.checker.PhysicalDrainError, "workspace_writer_present"
                    ):
                        self.record()
        self.assertFalse(self.receipts.exists())

    def test_pause_without_empty_generation_authority_or_higher_fence_is_denied(self):
        original = copy.deepcopy(self.cell)
        for field, value in (
            ("active_generation_run_id", COMMAND),
            ("active_generation_fencing_epoch", 7),
            ("fencing_epoch", 7),
            ("bundle_state", "resources_ready"),
            ("phase", "planned"),
        ):
            with self.subTest(field=field):
                self.cell = {**original, field: value}
                self.save_cell()
                with self.assertRaises(self.checker.PhysicalDrainError):
                    self.record()
        self.assertFalse(self.receipts.exists())

    def test_nonterminal_or_wrong_lifecycle_receipt_is_denied(self):
        original = copy.deepcopy(self.cell)
        for field, value in (
            ("kind", "reconcile"),
            ("status", "indeterminate"),
            ("request_digest", "bad"),
            ("generation_run_id", COMMAND),
        ):
            with self.subTest(field=field):
                self.cell = copy.deepcopy(original)
                self.cell["operations"][0][field] = value
                self.save_cell()
                with self.assertRaises(self.checker.PhysicalDrainError):
                    self.record()

    def test_receipt_invalidated_by_state_journal_backend_owner_or_boot_change(self):
        self.record()
        cases = [
            self.cell_path,
            self.machine_path,
            self.machine_path.with_name("docker.json"),
            self.proc / "sys/kernel/random/boot_id",
        ]
        for path in cases:
            old = path.read_bytes()
            with self.subTest(path=path.name):
                if path.name == "boot_id":
                    path.write_text(COMMAND)
                else:
                    path.write_bytes(old + b" ")
                with self.assertRaises(FileNotFoundError):
                    self.validate()
                path.write_bytes(old)
        self.cell["owner_id"] = COMMAND
        self.save_cell()
        with self.assertRaises(FileNotFoundError):
            self.validate()

    def test_no_attestation_for_request_adaptation_running_or_incomplete_scope(self):
        original = copy.deepcopy(self.machine)
        for field, value in (
            ("kind", "request"),
            ("kind", "adaptation_recovery"),
            ("state", "running"),
            ("exec_id", "d" * 64),
            ("epoch", True),
            ("result", {"exit_code": 0}),
        ):
            with self.subTest(field=field, value=value):
                machine = copy.deepcopy(original)
                machine["operations"][COMMAND][field] = value
                self.write(self.machine_path, machine)
                with self.assertRaises(self.checker.PhysicalDrainError):
                    self.record()

    def test_noncanonical_daemon_and_daemon_identity_change_are_denied(self):
        self.record()
        self.info["ID"] = "another-daemon"
        with self.assertRaises(FileNotFoundError):
            self.validate()
        self.info["CgroupDriver"] = "cgroupfs"
        with self.assertRaises(self.checker.PhysicalDrainError):
            self.record()

    def test_unsupported_producer_source_cannot_create_attestation(self):
        original = importlib.util.find_spec
        changed = self.state / "changed-producer.py"
        changed.write_text("# not the reviewed producer contract\n")

        def lookup(name):
            if name == "yleum_orchestrator.services.project_machine":
                return SimpleNamespace(origin=str(changed))
            return original(name)

        with patch.object(importlib.util, "find_spec", lookup):
            with self.assertRaisesRegex(
                self.checker.PhysicalDrainError, "unsupported_source"
            ):
                self.record()
        self.assertFalse(self.receipts.exists())

    def test_saved_receipt_does_not_hide_fresh_orphan_or_helper(self):
        self.record()
        scope = "system.slice/docker-" + "f" * 64 + ".scope"
        self.group(scope)
        with self.assertRaisesRegex(self.checker.PhysicalDrainError, "orphan_cgroup"):
            self.validate()
        import shutil

        shutil.rmtree(self.groups / "system.slice")
        self.containers.append(
            SimpleNamespace(
                id="d" * 64,
                name="unexpected-helper",
                reload=lambda: None,
                attrs={
                    "Id": "d" * 64,
                    "Config": {
                        "Labels": {
                            "omnia.workspace_id": WORKSPACE,
                            "omnia.helper": "true",
                        }
                    },
                },
            )
        )
        with self.assertRaisesRegex(
            self.checker.PhysicalDrainError, "workspace_writer_present"
        ):
            self.validate()

    def test_binding_change_during_physical_observation_is_denied(self):
        original = self.checker._require_no_orphan_docker_processes

        def mutate(known):
            result = original(known)
            self.machine_path.with_name("docker.json").write_text(
                '{"epoch":7,"changed":true}'
            )
            return result

        with patch.object(self.checker, "_require_no_orphan_docker_processes", mutate):
            with self.assertRaisesRegex(
                self.checker.PhysicalDrainError, "binding_changed"
            ):
                self.record()
        self.assertFalse(self.receipts.exists())

    def test_saved_proof_does_not_cover_other_pending_journals(self):
        self.record()
        for family in ("source-write-operations", "command-operations"):
            path = self.state / family / WORKSPACE / (PAUSE + ".json")
            self.write(
                path,
                {"workspace_id": WORKSPACE, "binding": {"workspace_id": WORKSPACE}},
            )
            with (
                self.subTest(family=family),
                self.assertRaises(self.checker.PhysicalDrainError),
            ):
                self.checker.require_physical_writers_drained(self.state, self.client)
            path.unlink()
        machine = copy.deepcopy(self.machine)
        machine["operations"][PAUSE] = {"kind": "request", "state": "starting"}
        self.write(self.machine_path, machine)
        with self.assertRaises(self.checker.PhysicalDrainError):
            self.checker.require_physical_writers_drained(self.state, self.client)

    def test_receipt_link_or_fsync_failure_never_publishes_partial_final_json(self):
        for operation in ("link", "fsync"):
            with self.subTest(operation=operation):
                with patch.object(
                    os, operation, side_effect=OSError("fixture failure")
                ):
                    with self.assertRaises(OSError):
                        self.record()
                self.assertFalse(list(self.receipts.glob("*/*.json")))

    def test_list_404_repeats_both_kernel_scans_before_recording_or_checking(self):
        from docker.errors import NotFound
        from requests import Response

        missing = Response()
        missing.status_code = 404
        cycle = [[], NotFound("private container identity", response=missing), [], []]
        original = self.machine_path.read_bytes()
        with (
            patch.object(
                self.client.containers, "list", side_effect=cycle + [[], *cycle, []]
            ),
            patch.object(
                self.checker, "_require_no_orphan_docker_processes",
                wraps=self.checker._require_no_orphan_docker_processes,
            ) as scans,
            patch.object(os, "link", wraps=os.link) as publish,
        ):
            self.assertEqual(set(self.record()), {COMMAND})
            self.assertEqual(scans.call_count, 4)
            receipt = next(self.receipts.glob("*/*.json"))
            saved = receipt.read_bytes()
            self.assertEqual(
                self.checker.require_physical_writers_drained(self.state, self.client),
                {"affected_containers": 0, "physical_journals": 1},
            )
            self.assertEqual(scans.call_count, 8)
            self.assertEqual(publish.call_count, 1)
        self.assertEqual(self.machine_path.read_bytes(), original)
        self.assertEqual(receipt.read_bytes(), saved)

    def test_orphan_scope_and_nested_task_membership_are_denied(self):
        scope = "system.slice/docker-" + "f" * 64 + ".scope"
        self.group(scope + "/nested")
        with self.assertRaisesRegex(self.checker.PhysicalDrainError, "orphan_cgroup"):
            self.record()
        import shutil

        shutil.rmtree(self.groups / "system.slice")
        self.process(99, "init.scope")
        self.process(99, "init.scope", tid=100)
        (self.proc / "99/task/100/cgroup").write_text("0::/" + scope + "/nested\n")
        with self.assertRaisesRegex(self.checker.PhysicalDrainError, "orphan_process"):
            self.record()

    def test_kernel_read_failure_is_not_an_empty_host(self):
        (self.proc / "1/task/1/cgroup").unlink()
        with self.assertRaises(FileNotFoundError):
            self.record()

    def test_locked_workspace_and_unsafe_state_or_receipt_are_denied(self):
        import fcntl

        fd = os.open(self.lock_path, os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                self.record()
        finally:
            os.close(fd)
        self.cell_path.chmod(0o644)
        with self.assertRaises(self.checker.PhysicalDrainError):
            self.record()
        self.cell_path.chmod(0o600)
        self.record()
        receipt = next(self.receipts.glob("*/*.json"))
        receipt.chmod(0o666)
        with self.assertRaises(self.checker.PhysicalDrainError):
            self.validate()

    def test_target_portable_container_even_with_missing_labels_is_denied(self):
        container = SimpleNamespace(
            id="d" * 64,
            name="omnia-machine-" + WORKSPACE.replace("-", "") + "-dev",
            reload=lambda: None,
            attrs={"Id": "d" * 64, "Config": {"Labels": {}}},
        )
        self.containers.append(container)
        with self.assertRaisesRegex(self.checker.PhysicalDrainError, "machine_present"):
            self.record()

    def test_known_auxiliary_cell_database_does_not_hide_an_orphan(self):
        identity = "d" * 64
        labels = {
            "omnia.project_cell": "true",
            "omnia.resource_kind": "postgres",
            **{
                "omnia." + key: WORKSPACE
                for key in ("workspace_id", "project_id", "owner_id")
            },
        }
        self.containers.append(
            SimpleNamespace(
                id=identity,
                name=self.names.postgres_container,
                reload=lambda: None,
                attrs={"Id": identity, "Config": {"Labels": labels}, "ExecIDs": []},
            )
        )
        self.group("system.slice/docker-" + identity + ".scope")
        self.process(99, "system.slice/docker-" + identity + ".scope")
        self.record()
        self.validate()

    def test_changing_roster_and_tampered_receipt_do_not_pass(self):
        self.record()
        receipt = next(self.receipts.glob("*/*.json"))
        payload = json.loads(receipt.read_bytes())
        payload["binding"]["commands"][COMMAND] = "f" * 64
        self.write(receipt, payload)
        with self.assertRaises(self.checker.PhysicalDrainError):
            self.validate()
        self.client.containers.list = lambda **kwargs: (
            [] if not self.containers else self.containers.pop()
        )
        self.containers.extend(
            [[], [SimpleNamespace(id="bad", reload=lambda: None, attrs={})]]
        )
        with self.assertRaises(self.checker.PhysicalDrainError):
            self.record()


if __name__ == "__main__":
    unittest.main()
