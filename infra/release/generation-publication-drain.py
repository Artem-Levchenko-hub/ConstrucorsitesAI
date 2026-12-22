#!/usr/bin/env python3
"""Read-only publication quiescence gate using the live controller's settings."""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid5


class PhysicalDrainError(RuntimeError):
    """Only fixed structural reasons, never Docker exception bodies."""


class ProcessDisappeared(PhysicalDrainError):
    """An incomplete sample, only after the exact proc directory is absent."""


class ContainerDisappeared(PhysicalDrainError):
    """An incomplete sample after an exact Docker 404 during listing."""


_MACHINE_HELPERS = frozenset(
    {
        "project-postgres-prepare",
        "project-postgres-init",
        "project-postgres-restore",
        "retained-proof",
        "restore-check",
        "archive",
        "core-database-bootstrap",
    }
)
_MACHINE_SERVICES = frozenset(
    {
        "development",
        "project-postgres",
        "namespace-guard",
        "egress-proxy",
        "managed-max-core",
        "max-gateway",
    }
)


_PROC_ROOT = Path("/proc")
_CGROUP_ROOT = Path("/sys/fs/cgroup")
_QUIESCENCE_ROOT = Path("/var/lib/yleum/machine-quiescence")
# Reviewed portable-child producer/lock contract, as shipped in 8e8f7d94.
# New source must be reviewed and explicitly added; a hash in a receipt alone
# cannot establish that an unknown implementation never creates containers.
_PORTABLE_QUIESCENCE_SOURCES = {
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
# The initial reviewed producer contract remains valid on live b781. The
# reviewed successor (6e5fa4f7) adds a pre-effect missing-draft rejection and its
# typed route response. The 641c6eed successor adds only a fenced read-only
# source snapshot route, with no new producer or lock semantics.
# These two modules must come from the SAME bundle; an
# independently allowed hash per module would also trust unreviewed mixed code.
_PORTABLE_QUIESCENCE_PAIRED_SOURCES = ("services.machine_adapter", "routers.workspace")
_PORTABLE_QUIESCENCE_SOURCE_PAIRS = (
    (
        "7a8fee13333fee8a79478bc9f64b895a67b1deed284335355158b8a95103d426",
        "4ad3af972da6e73af3e15eb407cff041f15321cf9af83466502c14c2f6dd0dc6",
    ),
    (
        "944528d2805e971120b32336d42adc6544538043fc60ff4c6219de10aabc2611",
        "f82e0bb183f1258cccf393d58e9ee047a6b15cf74b2c3ffdb98fd9111c525e29",
    ),
    (
        "944528d2805e971120b32336d42adc6544538043fc60ff4c6219de10aabc2611",
        "25a841e7d4b4f9535c0fe2f415bac0172874ad2bf1fce83b82b7c28792db5213",
    ),
)
# d30c7bae9e21e7b783bc439ee7a2c313de6ebd04: the catalog file projection and
# generation seed retain the existing operation lock, fencing, reader_dispatch,
# and cancellation-drained machine_effect boundaries. Status only reads Docker
# archives/HTTP; app_business_config writes public data atomically, never starts
# containers, execs, or processes. Pin that new transitive dependency as part of
# this complete bundle, not as an independently interchangeable helper hash.
_PORTABLE_QUIESCENCE_CATALOG_SOURCES = {
    **_PORTABLE_QUIESCENCE_SOURCES,
    "services.docker_machine_backend": "f97cc42908ac85602ffbd006d3aaad6845b4dbd1a74cf23c13b55fdb282a6a4e",
    "services.machine_adapter": "80b8a8033be6c314ffcd0bba93c027cce6b50b68a7197ed93078d115254cb661",
    "routers.workspace": "a32fedaf6bb0bca42950a8f1f777937314154ef6d93436b4a0d7610423dc769a",
    "services.app_business_config": "2e6a05f2b43773fbb8ae5b0fcdf9effdb1ace86782592fa74d2dba363cd85601",
}
# e5adb011fd4e9a78629ef8c7caff60d582bc9b06 runtime observed by the expanded
# collector: the catalog producer is unchanged, but these pre-existing helpers
# are present too. Egress/origin helpers do not create Docker work; the adapter
# uses the published backend only for its schema inspector under machine_effect.
# Preserve the historical catalog10 and admit only this complete legacy13 set.
_PORTABLE_QUIESCENCE_LEGACY_CATALOG_SOURCES = {
    **_PORTABLE_QUIESCENCE_CATALOG_SOURCES,
    "services.machine_egress": "52004eefcde30d95978d02d8cf977820cce60c789adf6e6f634fc62f28d531af",
    "services.published_machine_backend": "ed0cfb033757f04f48a4d87e154ad2f05d49e5cd40809f64df9677565ce633be",
    "services.studio_origins": "2f6a5f03ede22d8e72f453f5ebde2c7a0e28f7b31a5037565d88beab38cb3a45",
}
# Owner-management successor: public config remains atomic; published recovery
# quiesces/recreates only accepted compute and retains volumes. The stateless
# receipt proxy runs controller bytes, keeps its enforced internal address on
# upgrade, and uses the existing reader_dispatch boundary. Pin its new helper
# and identity/origin dependencies together with the production lifecycle.
_PORTABLE_QUIESCENCE_OWNER_SOURCES = {
    **_PORTABLE_QUIESCENCE_CATALOG_SOURCES,
    "services.docker_machine_backend": "74caba16187c229a257e66ccedf18c4ee17c07ed2612411b8eef68f19b697138",
    "services.published_machine_backend": "3316b751db9d424cd139758b3c0784c052fb32f1db67fe52c5710b25948e1805",
    "services.owner_management_identity": "589baa7e32e61432e36cfab21efd69602170cb79a1bf24471af4a375a50a8104",
    "services.machine_egress": "78dceaba28d412f9dbb2c590ec955d51a9b7c47df0d4a342fdcc0e6111ad8db1",
    "services.studio_origins": "2f6a5f03ede22d8e72f453f5ebde2c7a0e28f7b31a5037565d88beab38cb3a45",
}
# CONNECT startup successor: only opaque proxy stream pacing changes. It adds no
# Docker/process producer or dependency, preserves pins/denials and cancellation
# boundaries, and bounds its per-connection pacing and per-write deadline. Keep
# historical owner14 authority intact; admit this complete successor, not mixed
# per-module alternatives.
_PORTABLE_QUIESCENCE_CONNECT_SOURCES = {
    **_PORTABLE_QUIESCENCE_OWNER_SOURCES,
    "services.machine_egress": "60ed890167ed85c5e326dfdc09cf10a139be0cd74bf90ed027470b2f38adf627",
}
# Independently reviewed Native startup successor (frozen ordinary V2). GET never
# starts compute; the explicit fenced prepare persists intent before container
# creation. Pending startup-prepares are NOT portable child-command retirement:
# both global drain and scoped root attestation reject them. Bind the new typed
# journal and its existing schema/receipt dependencies as one complete bundle.
_PORTABLE_QUIESCENCE_NATIVE_STARTUP_SOURCES = {
    **_PORTABLE_QUIESCENCE_CONNECT_SOURCES,
    "core.cell_resources": "f05851b80fb9d13a0f69c75d7dbb098ec1082562c13eccff0e93df7ad659c3c4",
    "routers.workspace": "7d53afffcceab86d89f39ddbc6063de9d70c41cc78e27063b75bffa176e970ac",
    "schemas.workspace": "d7d281648481df4fcde770828948e3580224dba33729015bbf40c6c28c49b1ff",
    "services.cell_state": "08fb69ff2eae48aaa778da24f495de21f6e0403a0ba7e4f1c2518bc90efba9a5",
    "services.command_receipts": "44dd8cd1706e55eb46b10c7c05b4ff19dac0b642326cb5697e235c8a1f9e03e4",
    "services.docker_cell_resources": "cadc34e78fb96da273098be7320541a55e1183bbc8483c5f7312423e7f87312d",
    "services.docker_machine_backend": "d3495ddfa05e15564394bd5b8dacc69e41f2e8ee202e3f6926a6d25ff839121c",
    "services.machine_adapter": "22d05923dd63b9e5aeae4994d3d0d988f6876e868a667eaa61a1448665d759d6",
    "services.machine_startup": "0220a5d7f2be0da6c97012a9ca53272bd19331f40d282d576462a9445d64e71a",
    "services.project_machine": "8ff389bd8194c3f7c043e62c7403ded15cea5c0deaedd11c9c90e9142960faa6",
    "services.source_write_journal": "dcb5593846c3c75b277f62cd8310406f19564208cd5a0678bea13840671d6c21",
}
# FULL_BUILD startup successor: the existing fenced command captures and binds
# a same-content process transition to its compilation and migration receipts.
# The helper only constructs metadata; routing keeps the same reader_dispatch,
# machine_effect and command lock boundaries. Admit the complete reviewed pair
# over Native19, never either new module mixed with its historical counterpart.
_PORTABLE_QUIESCENCE_FULL_BUILD_STARTUP_SOURCES = {
    **_PORTABLE_QUIESCENCE_NATIVE_STARTUP_SOURCES,
    "routers.workspace": "8eb9c5504c1bc85e694261a1289bfa1a03259e4473a903819240bb9ca4d95008",
    "services.machine_startup": "9b02eae20e5760f6735f9fb9dbf1f2c1150bc8291662baf71d31af630f85b794",
}
# Reviewed platform-bootstrap v2 successor: the existing fenced BOOTSTRAP role
# may apply only the controller-owned management migration. The route retains
# its operation/command locks and machine_effect/reader_dispatch boundaries;
# project_migrations supplies the exact SQL selection/execution contract. Bind
# that helper only after matching this complete producer, never as a substitute
# for historical FULL_BUILD19 or as independently interchangeable source hashes.
_PORTABLE_QUIESCENCE_PLATFORM_BOOTSTRAP_V2_SOURCES = {
    **_PORTABLE_QUIESCENCE_FULL_BUILD_STARTUP_SOURCES,
    "routers.workspace": "607857f5c390cfc45450bb6d4cb1f82ab44fa3828b45e5e75f16379d8579f2a5",
    "services.machine_adapter": "bac93a863ee7eb73ad023f21cc53c08f2ecc039c38a2895ff6778a053ba5cc30",
    "services.project_migrations": (
        "3f68b1cd69a260aad7afee8d5069cf43218a896ec993d8ae157e7ec36b0db0eb"
    ),
}
# Next route declarations are refreshed inside the existing fenced command
# child, after install and before unchanged compiler/tests. This helper adds no
# container/startup/lock authority. Bind it together with its adapter, preserving
# the complete historical platform-bootstrap bundle without substitutions.
_PORTABLE_QUIESCENCE_NEXT_TYPE_PREPARATION_SOURCES = {
    **_PORTABLE_QUIESCENCE_PLATFORM_BOOTSTRAP_V2_SOURCES,
    "services.machine_adapter": "e1624a7d0944e087b4656f2c96881cf15cdd43346cf35b5164d282b67f3700d1",
    "services.next_type_preparation": (
        "df56b577a9739c17b61ec9939d63dfc1c21a5bdaefe26a891089ce786011ac0d"
    ),
}
# A repeated BOOTSTRAP verifies journaled platform SQL without stopping the
# product. Bind the adapter change to the same complete controller closure.
_PORTABLE_QUIESCENCE_BOOTSTRAP_RECHECK_SOURCES = {
    **_PORTABLE_QUIESCENCE_NEXT_TYPE_PREPARATION_SOURCES,
    "services.machine_adapter": "22f53409ddc90d47572ad5bb4e7e26d1d7c37a79023fc30e9cd371ca87b6686a",
}
# A reader gap retries the migration post-check under the existing workspace
# lock. A protected-source startup rejection remains pre-effect. Neither
# change admits a new physical writer or loosens the historical source proof.
_PORTABLE_QUIESCENCE_SOURCE_GUARD_RETRY_SOURCES = {
    **_PORTABLE_QUIESCENCE_BOOTSTRAP_RECHECK_SOURCES,
    "services.machine_adapter": "4c1d390e6519f8a95291308c6f0c5eabeaa552a5446067bd80b9e491c3ff806c",
    "services.docker_cell_resources": "bc59357b8c73c356303399e5a35f8f1c0c09a96f5917f0cd93a2bde4d2d173cc",
}
# The startup checker recognizes a receipt for one terminal fast_check only.
# Operator proof uses the existing workspace lock and never writes guest state.
_PORTABLE_QUIESCENCE_SOURCE_GUARD_RECOVERY_SOURCES = {
    **_PORTABLE_QUIESCENCE_SOURCE_GUARD_RETRY_SOURCES,
    "services.machine_startup": "fd2c1034948bd967907aee922862ac4f91ec2b3bd08ac040f61f21449489206b",
}
# Lease observation uses the same receipt check before sampling physical writers.
_PORTABLE_QUIESCENCE_SOURCE_GUARD_LEASE_SOURCES = {
    **_PORTABLE_QUIESCENCE_SOURCE_GUARD_RECOVERY_SOURCES,
    "services.machine_adapter": "441c57fc35eaf1d4e7037c6b62687e8d680fe55969b518abaf84a89b496bd94d",
}
# Build-role dispatch now waits within the existing lock and rechecks authority
# before calling Docker. The controller journals and child UUIDs are unchanged.
_PORTABLE_QUIESCENCE_READER_WAIT_SOURCES = {
    **_PORTABLE_QUIESCENCE_SOURCE_GUARD_LEASE_SOURCES,
    "services.generation_reader_inventory": "094423193b883820e3360d6db54ca9bc3c03c2c48347c9ab0f8eeaedfd0f3c0c",
    "services.machine_adapter": "98fd7d44428611fdcdd36f1fbf51735e494d16fee759322e7d772e780bdd2b89",
    "routers.workspace": "25e167c1832959ecafd47f970735a113d56e1ae7630b557f773209d9a270c742",
}
# The Meal probe mints a draft session under the existing workspace lock and
# generation fence. It reuses the ready-preview path and its process inventory.
_PORTABLE_QUIESCENCE_MEAL_ACCEPTANCE_SOURCES = {
    **_PORTABLE_QUIESCENCE_READER_WAIT_SOURCES,
    "routers.workspace": "9cb7dd32a7ce10a3772fd001afb4279e7cd4ad7189e877bbf045ae0100f262f0",
    "schemas.workspace": "6bf206e34d5d35717d2e518be87944915df876e666fdbc7219ad5e037e5c6db1",
    "services.generation_reader_inventory": (
        "230b53167ab847a4fdb9ce23460a1d3da6d5cde7c0c754a81a70221da9bb0161"
    ),
}
# Generation release seals its environment and the fenced reader verifies it after
# startup. Keep the old bundle available for the drain before controller rollout.
_PORTABLE_QUIESCENCE_RELEASE_ENVIRONMENT_SOURCES = {
    **_PORTABLE_QUIESCENCE_MEAL_ACCEPTANCE_SOURCES,
    "services.docker_machine_backend": "533772df280e9fd186cf97e7ce8eb631fb66e69d91557283f5dfb69ed86fd829",
    "services.machine_adapter": "686f7bf79ad750e0e5c42ec63d4c0e0123a75a27d1a7417a011a456f51b279ac",
    "routers.workspace": "a762e1426d8bc52e88ab8f0cf3e62c48cb83b154c9c22bc2a221e0c955e5b30c",
    "services.docker_cell_resources": "eaec1570e7b09616d6ee1461737a2dada016799e7bedb967e24f8b19cf60971a",
    "services.machine_recovery_environment": "28808c4a701a1e62cea1f3e8561573f429a3b588e20540e9164c61cca3bfba1a",
}
# Strict release retains the exact pre-stop intent and can finish that same
# operation after worker or controller restart. Keep the predecessor for the
# pre-rollout drain and bind request/adapter/backend changes as one bundle.
_PORTABLE_QUIESCENCE_RESILIENT_RELEASE_SOURCES = {
    **_PORTABLE_QUIESCENCE_RELEASE_ENVIRONMENT_SOURCES,
    "core.workspace_provider": "ed9d72297920d23ef741472380ed0a8c5a3bf9a00fa6aa224814c34484b0216d",
    "routers.workspace": "436974b304ee4a07dd4782bea63f8e398283f325a703573dc1d69a29c344b2a9",
    "schemas.workspace": "06d2434103c99af0a68165a9cb6ee228371336db2cee1f18fa09af1f4afae63b",
    "services.docker_cell_resources": "1dac2ae1e66ecd483a442165154867109e5333b10a6803c3855d3a9564ace4bd",
    "services.docker_owner_canary_provider": "8c9d1d78d0b95ee8e4b79e4e297765eb422c7d77d40d373b4801c4861204dd20",
    "services.machine_adapter": "a0c2c48c8ba44666e1221501f284e870a0151913dd5120332db5efbdbb78a7d9",
    "services.machine_recovery_environment": "208956cd465fd20cc846ba7f72ac339ea9847823ef0506b78d0f6a6d01a4609f",
}
# Command status can read running progress without the writer lock. Terminal
# status still requires a clear source journal. Keep the same producer proofs.
_PORTABLE_QUIESCENCE_COMMAND_STATUS_SOURCES = {
    **_PORTABLE_QUIESCENCE_RESILIENT_RELEASE_SOURCES,
    "routers.workspace": "5fde41535169cc18d5c1b8497e04d2f416fa1594d892bcf1eea9d168f9d1eff1",
}
# The opt-in migration inventory checks protected source provenance under
# the existing workspace lock without waking the project database. Review the
# snapshot router and response schema as one successor to command status.
_PORTABLE_QUIESCENCE_MIGRATION_INVENTORY_SOURCES = {
    **_PORTABLE_QUIESCENCE_COMMAND_STATUS_SOURCES,
    "routers.workspace": "ac3c84971e20fcfd78de9eeef47bc73de5d6bf3ff6e6e9f7fc68620f47bc461e",
    "schemas.workspace": "bcfa4ea78b749842de52a99406a963da385d1394851976f3fc845de174e9bb16",
}
# Reviewed command diagnostics only: two existing response callers use bounded,
# redacted output. No producer, lock or lifecycle behavior changes. Keep the
# complete migration-inventory predecessor and admit this whole successor.
_PORTABLE_QUIESCENCE_REDACTED_COMMAND_OUTPUT_SOURCES = {
    **_PORTABLE_QUIESCENCE_MIGRATION_INVENTORY_SOURCES,
    "routers.workspace": "cebf3ac346b7394874958af143597922f8bc764543ed3c78061982a748759ed9",
}
# Reviewed disk-backed temporary-file successor (e10f5490): command/service
# wrappers prepare their project-owned home cache before the existing child.
# Explicit temporary environment overrides remain unchanged. No Docker producer,
# dispatch/lock/fence boundary, lifecycle or pending-command contract changes.
# Retain the full predecessor and admit this exact complete successor only.
_PORTABLE_QUIESCENCE_DISK_TEMP_SOURCES = {
    **_PORTABLE_QUIESCENCE_REDACTED_COMMAND_OUTPUT_SOURCES,
    "services.docker_machine_backend": (
        "439d0406c5a763c22958d31e2174280a5f6ec524620f60d4da796e446dd941c0"
    ),
}
# The owner-preview producer/retirer runs in a separate Project Cell. Bind its
# dispatch, background sweep and lifecycle together with the named lock probe.
_PORTABLE_QUIESCENCE_CHECKPOINT_PREVIEW_SOURCES = {
    **_PORTABLE_QUIESCENCE_DISK_TEMP_SOURCES,
    "routers.workspace": "264786b1899b3a0e7b1eb540265e8283bfc723294583fe0bbaef8c4f388d4b0d",
    "schemas.workspace": "cb6e1136d80d60c85f04ed63b767d52070bf37fa60949055eb024cc7f1a7aaf3",
    "services.docker_cell_resources": "a6769ca0e6653626c886a3c91bea32ef46d564b7a866c4e8d44e9270694d3a42",
    "services.machine_adapter": "01304a2fe555c01c6ddf6e312be032a4568fb2eae23f642569c31999e627ca16",
    "services.checkpoint_preview": "29e331cbf57be34ce78c1355802d123e5dabc53d720f54560788d92187618e73",
    "services.checkpoint_preview_runtime": "f012f2517c64a9449a5ef785ba701cf7855e20f42f1fe30f8a280b7131bf4b17",
    "services.hibernate": "756fc8ee9b207839f76f9f3725cef1f37626b294cff22847f5296315ece6e31c",
    "main": "920c872b4b77b56bf0a26e0bbd1484fe8813848e50eafbc5d3924fe2923520ea",
}
# The isolated migration parent now records the native shell role. Its lock,
# command identity, fencing and retirement protocol remain those of fde2.
_PORTABLE_QUIESCENCE_CHECKPOINT_MIGRATION_SOURCES = {
    **_PORTABLE_QUIESCENCE_CHECKPOINT_PREVIEW_SOURCES,
    "services.checkpoint_preview_runtime": "80114bc367084efbfd8eb250efe612b33269d207538eb197c4e969b7170c5d4d",
}
# Frozen dependency installation still runs under the owned command wrapper and
# its reader lease. Bind both helpers alongside the egress and backend producers.
_PORTABLE_QUIESCENCE_NPM_BOOTSTRAP_SOURCES = {
    **_PORTABLE_QUIESCENCE_CHECKPOINT_MIGRATION_SOURCES,
    "services.docker_machine_backend": "6c4e4d8814a93fca9778792beaea16042afe6c3e2e234734011a45720bdd0c31",
    "services.published_machine_backend": "f758e3160c89b8a0d244a7c90a2d50595f05210327404eb7e85e019da5f885a8",
    "services.machine_egress": "162b4e4ce36c618a7c5a1005f8df672d59cc005d253cb735c28b6783517635c2",
    "services.machine_npm_seed": "59f73bde51d96771720afb82027add18bc16b7a20c1a1789557792924f26fda1",
    "services.machine_pnpm_install": "467a30c26ceb03063e15ff6fa5be4f5a402e06d2a114d37901706a4485ecead9",
}
# Shell commands now wait for reader readiness under the same lock as builds.
# Keep the dispatch guard, router and command adapter bound to one revision.
_PORTABLE_QUIESCENCE_COMMAND_READER_WAIT_SOURCES = {
    **_PORTABLE_QUIESCENCE_NPM_BOOTSTRAP_SOURCES,
    "routers.workspace": "0c6271bccf33f4f28f195b4c13b30066f276722395ce6a80b91a5724acafa311",
    "services.generation_reader_inventory": "cf99110cfc53cf88016f40fe1af7b50fbc1ad71785e2dbeb37e9ce505ff33749",
    "services.machine_adapter": "edd28997ef26149988f5c07fc7be94a7acf5276db0110ea367f22177933e0bc5",
}
# The command deadline is checked at physical dispatch in both backends; bind
# the owning route and machine journal to those exact implementations.
_PORTABLE_QUIESCENCE_COMMAND_DISPATCH_DEADLINE_SOURCES = {
    **_PORTABLE_QUIESCENCE_COMMAND_READER_WAIT_SOURCES,
    "routers.workspace": "5e997952a5f33b34d2b7befab96876034f9d9577dff9f04408cca3716f61170b",
    "services.docker_machine_backend": "d423d701e5df58b801103bc56f1e5e7ce261b87ad7eee0326ea9e76827369397",
    "services.docker_py_cell_backend": "a85097123c6709ec724f84785c81e18b336f0e64edd60692eb9c285e19ad9eba",
    "services.generation_reader_inventory": "fbb6b0134b875b701bc2b7b6e5d0ab734825299a2e9ffe4da68d35402752d99e",
    "services.machine_adapter": "00a52e53646ba0fb283267347564989856d674f269109d19c06628b8c1279fd3",
    "services.project_machine": "3eed3f62d8df074d3479904e998a38e5007414248edcbadb7ede884f0645848e",
}
# Dispatch evidence travels in the shell response header. The closed command
# result, lock, deadline and journal protocols still require the full bundle.
_PORTABLE_QUIESCENCE_SHELL_DISPATCH_EVIDENCE_SOURCES = {
    **_PORTABLE_QUIESCENCE_COMMAND_DISPATCH_DEADLINE_SOURCES,
    "routers.workspace": "a76ebeb6df4a62321526a86a7e28d0f55fc41e48fff88148dc1ca701b66ab8f8",
    "services.docker_cell_resources": "4feaade6d239dc81a4b7aad1a5c1de41b9d685148d0307e4b4acb49c1b07339e",
    "services.docker_py_cell_backend": "5cc742b1529bfc9489627a481cdac66d85af9d768319b17aaf4cf70d5ddb9c23",
    "services.machine_adapter": "35012589071ba3d0d3c7660b9370d1f013a4da9259fe6567568f5ee3029a0ffb",
}
# The successor observes the owned Docker exec after persisting the timeout.
# Both versions can still carry historical children without a terminal result.
_PORTABLE_QUIESCENCE_SHELL_TIMEOUT_OBSERVER_SOURCES = {
    **_PORTABLE_QUIESCENCE_SHELL_DISPATCH_EVIDENCE_SOURCES,
    "services.docker_machine_backend": "6cf1433ffe5dd1411c561c5fe3f12dfeb19eb6746512f22ef8861d2bd28458ba",
    "services.project_machine": "ac921568520a3cbfc65bacc1ab192741b59c4a783e806c6ad1713def9465ce54",
}
# Full builds and restorations derive their test stages from the same package
# inventory. The effective plan enters the request digest. Commands retain
# the existing writer fence, per-phase child identity and terminal receipts.
_PORTABLE_QUIESCENCE_NEXT_BUILD_PLAN_SOURCES = {
    **_PORTABLE_QUIESCENCE_SHELL_TIMEOUT_OBSERVER_SOURCES,
    "core.cell_resources": "7d30d59cbb5c727f207cf1b0bf0229938179efd210453d519f6bd6d7a8005218",
    "core.project_machine": "027bdb5702e570eeb9d3d0fe90709f9d0a3156948bc6ff9dd7b727f1ace5763f",
    "services.code_restoration_engine": "debe254bacac223d22db682241f22ee7f575c4e5fc69277b516d4baa1b1f006a",
    "services.docker_machine_backend": "a15b93d60a1606faad2cd640f6d4279d2c9528448cc6b966f4fc198993ed3627",
    "services.machine_adapter": "2fb19e0785b8fda231fff8b28928ff058d74639fcba378c954736b28faf69c53",
    "services.next_compilation_capture": "f8c6e5d84c7d7d635ba3a62098ea56233b81479339815baf39d976601c1eedea",
    "services.next_compilation_receipt": "41f29604614e6c7bb291bdd6f9696b01a47722441e76a71b66fe0ee6c5d84bfb",
}
# Public npm resolution uses the same owned command and retirement records.
# Verify the dispatch wrapper, guest environment and registry relay together.
_PORTABLE_QUIESCENCE_PNPM_REGISTRY_SOURCES = {
    **_PORTABLE_QUIESCENCE_NEXT_BUILD_PLAN_SOURCES,
    "services.docker_machine_backend": "1f33023d5423f12285bf311507343651129aed6514701867658495111184270c",
    "services.machine_egress": "3462ade65527dfe18531448af6a13bc436528aef88fa47a1f46e16a6ec5f2317",
    "services.machine_pnpm_install": "4994bb122c39b1fb2075d5f26604ea5cf84b070e020a37af2b97e60062c561c0",
}
# The preview build records a failed product test only after the command settles.
# Compile, startup and the owned child/parent command journals retain their binding.
_PORTABLE_QUIESCENCE_PREVIEW_BUILD_SOURCES = {
    **_PORTABLE_QUIESCENCE_PNPM_REGISTRY_SOURCES,
    "services.machine_adapter": "827ca847b5ccbb35321330d4a4b71aacea147d990a8344313ae00ebe092139e9",
    "services.next_compilation_capture": "a538872e47528cd30c8a17ec302dc693c0d22f027d714bcc88de71fe8d71c303",
}
# The preview omits test-only stages while retaining fenced compile, startup
# and terminal journals. Its result flag is valid only on the preview parent.
_PORTABLE_QUIESCENCE_PREVIEW_COMPILE_SOURCES = {
    **_PORTABLE_QUIESCENCE_PREVIEW_BUILD_SOURCES,
    "core.project_machine": "66078b528a9f99292c79c832cf6c83cafdc795df093dc104a8a098946c75173d",
    "routers.workspace": "74bfd22f259e29b94229ab2d8175d02b171d817acd6e4c297fe7415d4b801c73",
    "schemas.workspace": "b339d598be5e3ecc4e4fb51ce271b2a049a402602ed7aeb80e1ec0f65892e76c",
    "services.docker_cell_resources": "4dc55512e0a21158a544d3e7ead0e1f7346b5f642ba2770beca1abcaad565288",
    "services.machine_adapter": "73776cda6449c7d166d83e6e4a3dfe3b14cb945306230e35de1ad3184cc5a6c3",
    "services.next_compilation_capture": "bb086f6be024f7577375f54654448084546f64924af8d09342086a757b03cbb6",
    "services.project_machine": "833a1f19ef9cbd454719325c33efda14dfe6186c77d69a360c85f7aec3e552ae",
}
# Deterministic installs reuse the owner-preview lifetime lock and the existing
# fenced machine commands. Bind installation and publication as one successor.
_PORTABLE_QUIESCENCE_MODULE_INSTALL_SOURCES = {
    **_PORTABLE_QUIESCENCE_PREVIEW_COMPILE_SOURCES,
    "main": "07121beea5571e1a02fea7b1d2247a54c815b990aa65a445b232d7bf85687375",
    "routers.module_install": "44834de598f744dd7d69c3d5609e5a0c5e813521d6b11250948464a80757a14f",
    "schemas.cell_publication": "fa9250b7f6e02e970b1217d71756afb92c8f5704502609589f51ddc1cdcaafe7",
    "services.cell_publication": "2418a6c7f0a92ce4d5673078246616889b3f6b32f8398549ee6c6748575b2ed1",
    "services.checkpoint_preview_runtime": "0ab6a3df436ff26d48703d6a6bc0060fcace6a8116dba4e8e6fb4b7f0aadab63",
    "services.publication_identity": "646dc21244a9b26c84cc71ef4f105e3c7166737242a72b9cdcddf1336404ae7c",
}
# Exact module updates bind verified database guards without changing command
# dispatch, fencing or terminal evidence. Keep the prior producer readable.
_PORTABLE_QUIESCENCE_MODULE_INTERFACE_UPDATE_SOURCES = {
    **_PORTABLE_QUIESCENCE_MODULE_INSTALL_SOURCES,
    "services.code_restoration_engine": "31935a1e5ef1c1c88d141b7d13f434784fe11028d5a18345bbc784a605827ca2",
}
# Module schema additions run inside the restoration operation lock and the
# same terminal journal. Include the exact verifier and writer dependencies.
_PORTABLE_QUIESCENCE_MODULE_ADDITIONS_SOURCES = {
    **_PORTABLE_QUIESCENCE_MODULE_INTERFACE_UPDATE_SOURCES,
    "services.code_restoration_engine": "9655ab63ea595ae86c763d119de629a4004c6fcfead133020004fc80f159d670",
    "schemas.code_restoration": "643e1b5dcb2bc5148606fae1b7200129e9824e25a109cd9fddb50c56d3dd8651",
    "services.restoration_catalog": "635ffa974199e1179ddf0f07c0651189cffdbe5eb1424d275e13edabef0fa614",
    "services.module_additions": "d16badb92ec29306ef9372f2328a770a7ef0c799986cfdef94b4db9059e399fa",
}
# The additive copy proof reconciles appended SQL journal entries independently.
_PORTABLE_QUIESCENCE_MODULE_ADDITIONS_JOURNAL_SOURCES = {
    **_PORTABLE_QUIESCENCE_MODULE_ADDITIONS_SOURCES,
    "services.code_restoration_engine": "e3d212691ecaee843d3d5263c3384446b6629182ec69963ee549315e4caf3e25",
    "services.module_additions": "9242d2fac3ed8d5189607dde11bd1733b2982c0478f323ce7a84c942333be3b2",
}
# Installation status also observes controller-local jobs. The durable receipt,
# owner binding and operation lock used by the writer are the same.
_PORTABLE_QUIESCENCE_MODULE_INSTALL_STATUS_SOURCES = {
    **_PORTABLE_QUIESCENCE_MODULE_ADDITIONS_JOURNAL_SOURCES,
    "routers.module_install": "0d7289b9fdf36680127b944d9dd8f437b5d1aadea4033863406e9713e72505ad",
}
# The new route takes the existing workspace lock and issues one bounded,
# read-only query under the project runtime role. The writer sources are unchanged.
_PORTABLE_QUIESCENCE_MODULE_CATALOG_PREVIEW_SOURCES = {
    **_PORTABLE_QUIESCENCE_MODULE_INSTALL_STATUS_SOURCES,
    "main": "78e6ac9f14a0efc489fb5ae23e8fe0dec7fb9e3b851e81eb14335fdd89bfd535",
    "routers.module_catalog": "f619f228889fd2705206c36e975cd6ac08a8aab0a31547f2d9c9ad4f758e3af4",
    "services.module_catalog_preview": "50b40d819da6052b1897c6fcf0e7a5646d5a4bb478b9d567193e5f91c816cc19",
}
# Draft and publication upgrades share the new package registry. Pin both consumers.
_PORTABLE_QUIESCENCE_CAFE_WORKFLOWS_SOURCES = {
    **_PORTABLE_QUIESCENCE_MODULE_CATALOG_PREVIEW_SOURCES,
    "routers.module_catalog": "af7837ca302370b62f57f92e9a908d344c51223ef7d846e6ee4075baa7557651",
    "services.module_additions": "0d6acc88d82a8306a2c7c4596fb59cb1f8c8bc932830c6d7dbcbb83a2116be98",
    "services.module_catalog_preview": "e040e8b0a91b3580e9f5ae33406476b46164e582b2f3771e0301074c2857a60d",
    "services.module_packages": "c2f19c978828906cd3aeec1da7d0f9713317db26a20be453954b6b60663d7565",
    "services.publication_module_migrations": "3ec9d7afc98686f1227ff550eea2d6d2beeda9731d250b1a872fcf59a26cdcc7",
}
# Permanent deletion takes the workspace and publication locks, verifies the
# terminal destroy fence and retires owned storage. Pin that decision as a unit.
_PORTABLE_QUIESCENCE_PROJECT_PURGE_SOURCES = {
    **_PORTABLE_QUIESCENCE_CAFE_WORKFLOWS_SOURCES,
    "routers.workspace": "0046dc05f2ea98a30d7de2b0346e5fbb9c3361f2e98beea95d110f03c5ae7547",
    "services.build_retention": "ff4b949ed031d197b22329ace67878fca892f8e9444481dc7736a73af9cd0353",
    "services.build_retention_inventory": "157262d6fbb525b64e521b1c3cc76dda323b8133c1e8637c1fff4e9d6a0d5b91",
    "services.cell_deletion": "dd201dba97af6899e3f32cdeac2d42feeceed45318c6766ce48fbcf0b6602926",
    "services.cell_lock": "1bf272c831eec8446270adf098de101db2aac6e02b5f18ea86ff43c81bfb39b3",
    "services.cell_publication": "81873ef66dcf08e43261daa145a1ce7b6af04291aa885e4daeb69a61c551dac0",
    "services.k8s_publication": "9c013784112ba2c7a4aa2656ec3ac005f60e37c24e92492a28bea5ca43023925",
    "services.project_purge": "f0ca791d01264c4640bcd4738b33a889a2e2835847bbde4139192627f35c39ff",
    "services.project_purge_resources": "cc04856be5f65c077575e1e53a3f7af7e4e3efe74c394c9e399e3cdd644cdaa8",
    "services.project_purge_secondary": "cea68f021649053b98f520e67bffdefa09da675fe6bf0912cb324c6800b81ae7",
}
# Optional MAX packages add reviewed DDL. Keep the existing writer and deletion fences.
_PORTABLE_QUIESCENCE_OPTIONAL_MODULES_SOURCES = {
    **_PORTABLE_QUIESCENCE_PROJECT_PURGE_SOURCES,
    "services.module_packages": "a8aa188a0987e1b6ecef56e2d89b100d379edf1a56c633aad0957f5cc5817d09",
}
# Private checkpoint batches keep the same dispatch, helper ownership and retirement fences.
_PORTABLE_QUIESCENCE_CHECKPOINT_SOURCES = {
    **_PORTABLE_QUIESCENCE_OPTIONAL_MODULES_SOURCES,
    "services.docker_py_cell_backend": "21e5bcf45cbc88da4405cbaaadf4313183fcd2343fba388271cbe51955842a9e",
}
_PORTABLE_QUIESCENCE_PUBLICATION_READINESS_SOURCES = {
    **_PORTABLE_QUIESCENCE_CHECKPOINT_SOURCES,
    "services.cell_publication": "86cc07f98493cd0b47f788c20d5b8d5fbba21c5d68a8549099733c1009f06bf5",
    "services.k8s_publication": "0c2215dbfa9175ade40ce98dcd7081182c6f47392a840a6d0efe7308c20b803c",
}
_PORTABLE_QUIESCENCE_STORAGE_READY_SOURCES = {
    **_PORTABLE_QUIESCENCE_PUBLICATION_READINESS_SOURCES,
    "services.k8s_publication": "820bd176e4b4f274237d8abd101de064efa5882e78c4ffcad7c8beb65ec237be",
}
# The owner catalog projection reads the optional kind in the same bounded
# read-only transaction. The registry adds only the reviewed item-kind table.
_PORTABLE_QUIESCENCE_CATALOG_KIND_SOURCES = {
    **_PORTABLE_QUIESCENCE_STORAGE_READY_SOURCES,
    "services.module_catalog_preview": "17abd1850cd7c0f1f7f733861a92ec224866bf1fcc710519494a6ff1f6cf4414",
    "services.module_packages": "fe232863b4440d7ce6ff752ac2bbdf1837f8e77a13b678588e09061aa89cf717",
}
# Only the read-only schema projection changes. The two packaged resource
# indexes must match the PostgreSQL definitions and remain bound to the proof.
_PORTABLE_QUIESCENCE_RESOURCE_INDEX_SOURCES = {
    **_PORTABLE_QUIESCENCE_CATALOG_KIND_SOURCES,
    "services.restoration_catalog": "f0df18e4eb5f2dd375453eb5b649c0a9f87fd312f19c467ece7de470a661b717",
}
# Only the additive package registry changes. Preserve the previous complete
# bundle for readers that are still serving while the new version is staged.
_PORTABLE_QUIESCENCE_TEAM_SCHEDULE_SOURCES = {
    **_PORTABLE_QUIESCENCE_RESOURCE_INDEX_SOURCES,
    "services.module_packages": "a8fa1b96b2063158a8b9924db6115b30b19a051b6a7ca14480abd1e43869961d",
}
# Upgrade both sides of the reader pair without discarding the approved
# pre-upgrade bundle. Only the exact additive migration registry changes.
_PORTABLE_QUIESCENCE_BUSINESS_MODULE_SOURCES = {
    **_PORTABLE_QUIESCENCE_TEAM_SCHEDULE_SOURCES,
    "services.module_packages": "368384b89681d618ec0ebddd15ee9b9e70d5210159f5e68d1ec5eac57979afef",
}
# The existing project-scoped relay can also admit an order or booking against
# the owner's subscription. Its fixed TLS destination and process model are unchanged.
_PORTABLE_QUIESCENCE_MODULE_TRIAL_SOURCES = {
    **_PORTABLE_QUIESCENCE_BUSINESS_MODULE_SOURCES,
    "services.machine_egress": "2d4bc39e93def76a6947a40036bf39fdeb1128e19076377b787035a9a3e44bb9",
}
# Admin-link support adds two DDL packages and two read-only index definitions.
# The writer, workspace lock, and retirement paths are unchanged. Keep both
# exact bundles for a rolling upgrade without accepting mixed modules.
_PORTABLE_QUIESCENCE_ADMIN_LINK_SOURCES = {
    **_PORTABLE_QUIESCENCE_MODULE_TRIAL_SOURCES,
    "services.restoration_catalog": "e3c17c41623ec5127dfb382d68203dfef30e41297d63870e8cea869ee6f938b0",
    "services.module_packages": "71912dce9c0c7bf64b244bcc95b9587d0ac2c14b658cf32e132a6aa4788fe2bc",
}
# Retried module installations keep the original checkpoint-preview lock,
# lease, command IDs and release envelope. Accept only the reviewed bundle.
_PORTABLE_QUIESCENCE_MODULE_RESUME_SOURCES = {
    **_PORTABLE_QUIESCENCE_ADMIN_LINK_SOURCES,
    "routers.module_install": "e853e4c5ad3b4d29862522894538c2f489a4ff3f9a1048fa1eb2ceeabc3640de",
    "services.checkpoint_preview_runtime": "9f0f3b56622cba3a3cd3c630474c90e23fdd31c44a21e639225bacc9f60618c4",
    "services.machine_adapter": "ae2fc27b7e1858d3e21abcffbc4db225afa14bfba5adfd2149d4cfb1904e1ddd",
}
# Recovery stays under the checkpoint-preview and workspace locks. The only
# replayable writer is the same lease's checksum-journalled SQL transaction.
# Physical drain still inspects the original, unfiltered operation history.
_PORTABLE_QUIESCENCE_MODULE_MIGRATION_REPLAY_SOURCES = {
    **_PORTABLE_QUIESCENCE_MODULE_RESUME_SOURCES,
    "routers.module_install": "80cd6151c888eba20285d0e769832f61853f06fdb40de4c078a5cfbc622bb087",
    "services.checkpoint_preview_runtime": "d1204fe3515dbd2b59ac49be9d5119192174d9f1558277d85eb0238b8e985b9d",
    "services.docker_machine_backend": "fd7e541c7bee442c5e191c1f729b06e8d5b5ca193b1fb1649110a61ae1b3e9d4",
    "services.machine_startup": "eed1ed22da4d8d084c99c8207364e7ddbc95db50f97e2c4ca006a500cf0f88a6",
}
# Wait inside an existing module startup dispatch. Its immutable preparation
# record, resource ownership checks and the unknown-effect barrier are unchanged.
_PORTABLE_QUIESCENCE_MODULE_STARTUP_WAIT_SOURCES = {
    **_PORTABLE_QUIESCENCE_MODULE_MIGRATION_REPLAY_SOURCES,
    "services.checkpoint_preview_runtime": "78eae9a9e9c6c28080448ea009ad30c6861dd34b78f2d6e75af46d6af3736f4a",
}
# Module builds use the same fenced producer and exact attempt receipt.
# Only CPU allocation within the existing gate and build worker counts change.
_PORTABLE_QUIESCENCE_MODULE_BUILD_SOURCES = {
    **_PORTABLE_QUIESCENCE_MODULE_STARTUP_WAIT_SOURCES,
    "services.code_restoration_engine": "760c8390a130ba11791246d4aab3069a06f1b8d5ccc88d9b23e8f794a307df69",
}
# Both placements now pass the Studio origin list to the public boundary.
# No dispatch, writer inventory, lock or retirement behavior changed.
_PORTABLE_QUIESCENCE_DESKTOP_SOURCES = {
    **_PORTABLE_QUIESCENCE_MODULE_BUILD_SOURCES,
    "services.machine_adapter": "3ffd1990105232f72e0b3273e8f71f699501797e10aa946cd89ce0b47bc73b35",
    "services.k8s_publication": "9a7d1e0e041ec36d30b7d35465f1f291d302bbc24cdf4f754576e84a95903b80",
}
_SHELL_TIMEOUT_PRODUCERS = (
    _PORTABLE_QUIESCENCE_SHELL_DISPATCH_EVIDENCE_SOURCES,
    _PORTABLE_QUIESCENCE_SHELL_TIMEOUT_OBSERVER_SOURCES,
    _PORTABLE_QUIESCENCE_NEXT_BUILD_PLAN_SOURCES,
    _PORTABLE_QUIESCENCE_PNPM_REGISTRY_SOURCES,
    _PORTABLE_QUIESCENCE_PREVIEW_BUILD_SOURCES,
    _PORTABLE_QUIESCENCE_PREVIEW_COMPILE_SOURCES,
    _PORTABLE_QUIESCENCE_MODULE_INSTALL_SOURCES,
    _PORTABLE_QUIESCENCE_MODULE_INTERFACE_UPDATE_SOURCES,
    _PORTABLE_QUIESCENCE_MODULE_ADDITIONS_SOURCES,
    _PORTABLE_QUIESCENCE_MODULE_ADDITIONS_JOURNAL_SOURCES,
    _PORTABLE_QUIESCENCE_MODULE_INSTALL_STATUS_SOURCES,
    _PORTABLE_QUIESCENCE_MODULE_CATALOG_PREVIEW_SOURCES,
    _PORTABLE_QUIESCENCE_CAFE_WORKFLOWS_SOURCES,
    _PORTABLE_QUIESCENCE_PROJECT_PURGE_SOURCES,
    _PORTABLE_QUIESCENCE_OPTIONAL_MODULES_SOURCES,
    _PORTABLE_QUIESCENCE_CHECKPOINT_SOURCES,
    _PORTABLE_QUIESCENCE_PUBLICATION_READINESS_SOURCES,
    _PORTABLE_QUIESCENCE_STORAGE_READY_SOURCES,
    _PORTABLE_QUIESCENCE_CATALOG_KIND_SOURCES,
    _PORTABLE_QUIESCENCE_RESOURCE_INDEX_SOURCES,
    _PORTABLE_QUIESCENCE_TEAM_SCHEDULE_SOURCES,
    _PORTABLE_QUIESCENCE_BUSINESS_MODULE_SOURCES,
    _PORTABLE_QUIESCENCE_MODULE_TRIAL_SOURCES,
    _PORTABLE_QUIESCENCE_ADMIN_LINK_SOURCES,
    _PORTABLE_QUIESCENCE_MODULE_RESUME_SOURCES,
    _PORTABLE_QUIESCENCE_MODULE_MIGRATION_REPLAY_SOURCES,
    _PORTABLE_QUIESCENCE_MODULE_STARTUP_WAIT_SOURCES,
    _PORTABLE_QUIESCENCE_MODULE_BUILD_SOURCES,
    _PORTABLE_QUIESCENCE_DESKTOP_SOURCES,
)
_PORTABLE_QUIESCENCE_SOURCE_BUNDLES = tuple(
    {
        **_PORTABLE_QUIESCENCE_SOURCES,
        **dict(zip(_PORTABLE_QUIESCENCE_PAIRED_SOURCES, pair, strict=True)),
    }
    for pair in _PORTABLE_QUIESCENCE_SOURCE_PAIRS
) + (
    _PORTABLE_QUIESCENCE_CATALOG_SOURCES,
    _PORTABLE_QUIESCENCE_LEGACY_CATALOG_SOURCES,
    _PORTABLE_QUIESCENCE_OWNER_SOURCES,
    _PORTABLE_QUIESCENCE_CONNECT_SOURCES,
    _PORTABLE_QUIESCENCE_NATIVE_STARTUP_SOURCES,
    _PORTABLE_QUIESCENCE_FULL_BUILD_STARTUP_SOURCES,
    _PORTABLE_QUIESCENCE_PLATFORM_BOOTSTRAP_V2_SOURCES,
    _PORTABLE_QUIESCENCE_NEXT_TYPE_PREPARATION_SOURCES,
    _PORTABLE_QUIESCENCE_BOOTSTRAP_RECHECK_SOURCES,
    _PORTABLE_QUIESCENCE_SOURCE_GUARD_RETRY_SOURCES,
    _PORTABLE_QUIESCENCE_SOURCE_GUARD_RECOVERY_SOURCES,
    _PORTABLE_QUIESCENCE_SOURCE_GUARD_LEASE_SOURCES,
    _PORTABLE_QUIESCENCE_READER_WAIT_SOURCES,
    _PORTABLE_QUIESCENCE_MEAL_ACCEPTANCE_SOURCES,
    _PORTABLE_QUIESCENCE_RELEASE_ENVIRONMENT_SOURCES,
    _PORTABLE_QUIESCENCE_RESILIENT_RELEASE_SOURCES,
    _PORTABLE_QUIESCENCE_COMMAND_STATUS_SOURCES,
    _PORTABLE_QUIESCENCE_MIGRATION_INVENTORY_SOURCES,
    _PORTABLE_QUIESCENCE_REDACTED_COMMAND_OUTPUT_SOURCES,
    _PORTABLE_QUIESCENCE_DISK_TEMP_SOURCES,
    _PORTABLE_QUIESCENCE_CHECKPOINT_PREVIEW_SOURCES,
    _PORTABLE_QUIESCENCE_CHECKPOINT_MIGRATION_SOURCES,
    _PORTABLE_QUIESCENCE_NPM_BOOTSTRAP_SOURCES,
    _PORTABLE_QUIESCENCE_COMMAND_READER_WAIT_SOURCES,
    _PORTABLE_QUIESCENCE_COMMAND_DISPATCH_DEADLINE_SOURCES,
    *_SHELL_TIMEOUT_PRODUCERS,
)
# Only these reviewed producers may attest a pending fast_check wrapper.
_PORTABLE_QUIESCENCE_FAST_CHECK_SOURCES = (
    _PORTABLE_QUIESCENCE_SOURCE_GUARD_LEASE_SOURCES,
    _PORTABLE_QUIESCENCE_READER_WAIT_SOURCES,
    _PORTABLE_QUIESCENCE_MEAL_ACCEPTANCE_SOURCES,
    _PORTABLE_QUIESCENCE_RELEASE_ENVIRONMENT_SOURCES,
    _PORTABLE_QUIESCENCE_RESILIENT_RELEASE_SOURCES,
    _PORTABLE_QUIESCENCE_COMMAND_STATUS_SOURCES,
    _PORTABLE_QUIESCENCE_MIGRATION_INVENTORY_SOURCES,
    _PORTABLE_QUIESCENCE_REDACTED_COMMAND_OUTPUT_SOURCES,
    _PORTABLE_QUIESCENCE_DISK_TEMP_SOURCES,
    _PORTABLE_QUIESCENCE_CHECKPOINT_PREVIEW_SOURCES,
    _PORTABLE_QUIESCENCE_CHECKPOINT_MIGRATION_SOURCES,
    _PORTABLE_QUIESCENCE_NPM_BOOTSTRAP_SOURCES,
    _PORTABLE_QUIESCENCE_COMMAND_READER_WAIT_SOURCES,
    _PORTABLE_QUIESCENCE_COMMAND_DISPATCH_DEADLINE_SOURCES,
    *_SHELL_TIMEOUT_PRODUCERS,
)
# These modules already exist in old releases, but their new startup/bootstrap contracts
# are authority only for a complete successor producer bundle.
_PORTABLE_QUIESCENCE_CONDITIONAL_SOURCE_NAMES = frozenset(
    {
        "schemas.cell_publication",
        "schemas.code_restoration",
        "schemas.workspace",
        "core.cell_resources",
        "core.project_machine",
        "core.workspace_provider",
        "services.source_write_journal",
        "services.command_receipts",
        "services.cell_publication",
        "services.docker_owner_canary_provider",
        "services.docker_py_cell_backend",
        "services.project_migrations",
        "services.checkpoint_preview",
        "services.checkpoint_preview_runtime",
        "services.code_restoration_engine",
        "services.restoration_catalog",
        "services.next_compilation_capture",
        "services.next_compilation_receipt",
        "services.publication_identity",
        "services.hibernate",
        "main",
        "routers.module_catalog",
        "services.module_catalog_preview",
        "services.publication_module_migrations",
        "services.build_retention",
        "services.build_retention_inventory",
        "services.cell_deletion",
        "services.k8s_publication",
    }
)
_PORTABLE_QUIESCENCE_SOURCE_NAMES = tuple(
    sorted(
        (
            {name for bundle in _PORTABLE_QUIESCENCE_SOURCE_BUNDLES for name in bundle}
            | {"services.machine_startup"}
        )
        - _PORTABLE_QUIESCENCE_CONDITIONAL_SOURCE_NAMES
    )
)


def _require_reviewed_portable_sources(sources: dict[str, str]) -> None:
    """Accept complete reviewed bundles, never hash-by-hash cross-products."""
    _kernel_need(
        type(sources) is dict
        and any(sources == bundle for bundle in _PORTABLE_QUIESCENCE_SOURCE_BUNDLES),
        "quiescence_unsupported_source",
    )


def _portable_quiescence_sources() -> dict[str, str]:
    """Match a producer first, then bind its complete conditional dependency set."""
    sources = {}

    def collect(names):
        for name in names:
            spec = importlib.util.find_spec("yleum_orchestrator." + name)
            if spec is None:
                continue
            _kernel_need(spec.origin is not None, "quiescence_source")
            sources[name] = hashlib.sha256(Path(spec.origin).read_bytes()).hexdigest()

    collect(_PORTABLE_QUIESCENCE_SOURCE_NAMES)
    candidates = [
        bundle
        for bundle in _PORTABLE_QUIESCENCE_SOURCE_BUNDLES
        if {
            name: digest
            for name, digest in bundle.items()
            if name in _PORTABLE_QUIESCENCE_SOURCE_NAMES
        } == sources
    ]
    _kernel_need(bool(candidates), "quiescence_unsupported_source")
    # Existing schemas may predate the new producer. They become authority only
    # for the exact producer bundle that actually uses that dependency contract.
    collect(sorted({name for bundle in candidates for name in bundle} - sources.keys()))
    _require_reviewed_portable_sources(sources)
    return sources


def _digest(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _secure_bytes(path: Path, uid: int, mode: int) -> bytes:
    """Root reads controller-owned state without changing its ownership."""
    _kernel_need(path.is_absolute(), "quiescence_path")
    for parent in [path.parent, *path.parents]:
        info = parent.lstat()
        _kernel_need(stat.S_ISDIR(info.st_mode), "quiescence_path")
        _kernel_need(info.st_uid in {0, uid}, "quiescence_owner")
        _kernel_need(
            not info.st_mode & 0o022
            or info.st_uid == 0
            and bool(info.st_mode & stat.S_ISVTX),
            "quiescence_path_mode",
        )
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        _kernel_need(
            stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and info.st_uid == uid
            and stat.S_IMODE(info.st_mode) == mode,
            "quiescence_file_authority",
        )
        value = stream.read(8 * 1024 * 1024 + 1)
    _kernel_need(len(value) <= 8 * 1024 * 1024, "quiescence_file_bound")
    return value


@contextmanager
def _quiescence_lock(state_parent: Path, workspace_id: str):
    """The existing controller lock; never create/replace it as root."""
    import fcntl

    path = state_parent / "locks" / ("workspace-" + workspace_id + ".lock")
    owner = (state_parent / "project-cells" / (workspace_id + ".json")).lstat().st_uid
    _secure_bytes(path, owner, 0o600)
    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        expected = path.lstat()
        actual = os.fstat(fd)
        _kernel_need(
            (expected.st_dev, expected.st_ino) == (actual.st_dev, actual.st_ino)
            and actual.st_uid == owner
            and stat.S_ISREG(actual.st_mode)
            and actual.st_nlink == 1
            and stat.S_IMODE(actual.st_mode) == 0o600,
            "quiescence_lock_authority",
        )
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield owner
    finally:
        os.close(fd)


def _bind_pending_fast_check(
    machine: dict, request_id: str, record: dict, child: dict | None,
) -> None:
    """Verify the reviewed fast check before dispatch or at its typecheck child."""
    _kernel_need(
        set(record) == {
            "digest", "state", "epoch", "kind", "started_at", "heartbeat_at",
            "log_bytes", "phase", "startup_role", "deadline_at",
        }
        and record["state"] == "running"
        and record["startup_role"] == "fast_check"
        and str(UUID(request_id)) == request_id
        and type(record["epoch"]) is int
        and type(machine.get("epoch")) is int
        and type(machine.get("ready_epoch")) is int
        and record["epoch"] == machine["epoch"] == machine["ready_epoch"]
        and type(record["log_bytes"]) is int
        and record["log_bytes"] >= 0
        and type(record["digest"]) is str
        and re.fullmatch(r"[0-9a-f]{64}", record["digest"]),
        "quiescence_command_scope",
    )
    start, heartbeat, deadline = (
        datetime.fromisoformat(value) for value in (
            record["started_at"], record["heartbeat_at"], record["deadline_at"],
        )
    )
    _kernel_need(
        all(value.utcoffset() is not None for value in (start, heartbeat, deadline))
        and start <= heartbeat <= deadline
        and start < deadline,
        "quiescence_command_scope",
    )
    if child is None:
        # The reviewed adapter creates this request before the read-only
        # migration dependency check. It changes the phase before any child.
        _kernel_need(
            record["phase"] == "fast_check" and record["heartbeat_at"] == record["started_at"]
            and record["log_bytes"] == 0
            and type(machine.get("manifest")) is dict
            and type(machine["manifest"].get("tasks")) is list,
            "quiescence_command_scope",
        )
        return
    child_start = datetime.fromisoformat(child["started_at"])
    _kernel_need(
        record["phase"] == "typecheck" and child["epoch"] == record["epoch"]
        and child_start.utcoffset() is not None and heartbeat <= child_start <= deadline,
        "quiescence_command_scope",
    )
    manifest = machine.get("manifest")
    tasks = manifest.get("tasks") if type(manifest) is dict else None
    _kernel_need(type(tasks) is list, "quiescence_command_scope")
    matches = [
        task for task in tasks if type(task) is dict
        and task.get("name") == record["phase"] and task.get("role") == record["startup_role"]
    ]
    _kernel_need(len(matches) == 1, "quiescence_command_scope")
    task = matches[0]
    # The stored manifest has already passed the controller's command schema.
    # Reproduce the digest of the persisted child using those exact fields.
    argv, cwd = task.get("argv"), task.get("cwd")
    _kernel_need(
        type(argv) is list and bool(argv) and all(type(arg) is str for arg in argv)
        and type(cwd) is str and bool(cwd),
        "quiescence_command_scope",
    )
    digest = hashlib.sha256(json.dumps({
        "command": {"argv": argv, "cwd": cwd},
        "request": record["digest"],
        "epoch": record["epoch"],
    }, sort_keys=True).encode()).hexdigest()
    _kernel_need(child["digest"] == digest, "quiescence_command_scope")


def _pending_portable_commands(machine: dict, *, sources: dict[str, str]) -> dict[str, str]:
    """Bind exec intents and a reviewed wrapper on a retired development machine."""
    operations = machine.get("operations")
    _kernel_need(type(operations) is dict, "quiescence_command_journal")
    pending = {}
    requests = {}
    for operation_id, record in operations.items():
        _kernel_need(type(record) is dict, "quiescence_command_journal")
        if record.get("state") in {"completed", "failed", "timed_out"}:
            continue
        if record.get("kind") == "request":
            requests[operation_id] = record
            continue
        _kernel_need(
            set(record)
            == {
                "digest",
                "state",
                "epoch",
                "kind",
                "started_at",
                "heartbeat_at",
                "log_bytes",
            }
            and record["kind"] == "command"
            and record["state"] == "starting"
            and str(UUID(operation_id)) == operation_id
            and type(record["epoch"]) is int
            and record["epoch"] > 0
            and type(record["log_bytes"]) is int
            and record["log_bytes"] == 0
            and type(record["digest"]) is str
            and re.fullmatch(r"[0-9a-f]{64}", record["digest"]),
            "quiescence_command_scope",
        )
        start = datetime.fromisoformat(record["started_at"])
        heartbeat = datetime.fromisoformat(record["heartbeat_at"])
        _kernel_need(
            start.utcoffset() is not None and heartbeat == start,
            "quiescence_command_scope",
        )
        pending[operation_id] = _digest(record)
    if requests:
        _kernel_need(
            sources in _PORTABLE_QUIESCENCE_FAST_CHECK_SOURCES
            and len(requests) == 1 and len(pending) <= 1,
            "quiescence_command_scope",
        )
        ((request_id, request),) = requests.items()
        child = None
        if pending:
            (child_id,) = pending
            _kernel_need(
                type(request.get("phase")) is str
                and str(uuid5(UUID(request_id), request["phase"])) == child_id,
                "quiescence_command_scope",
            )
            child = operations[child_id]
        _bind_pending_fast_check(machine, request_id, request, child)
        if child is None:
            # The pinned producer derives child IDs from manifest tasks or
            # these reserved preflights. Check even already-terminal children.
            names = {"controller:next-type-preparation:v1", "controller:react-effect-lifetime:v1"}
            tasks = machine["manifest"]["tasks"]
            _kernel_need(
                0 < len(tasks) <= 1000 and all(
                    type(task) is dict and type(task.get("name")) is str
                    and re.fullmatch(r"[a-z][a-z0-9_-]{0,62}", task["name"])
                    for task in tasks
                ) and any(task.get("role") == "fast_check" for task in tasks),
                "quiescence_command_scope",
            )
            names.update(task["name"] for task in tasks)
            _kernel_need(
                not any(str(uuid5(UUID(request_id), name)) in operations for name in names),
                "quiescence_command_scope",
            )
        pending[request_id] = _digest(request)
    _kernel_need(bool(pending), "quiescence_command_scope")
    return pending


def _daemon_identity(client) -> dict:
    info = client.info()
    _kernel_need(
        type(info.get("ID")) is str
        and bool(info["ID"])
        and info.get("CgroupDriver") == "systemd"
        and info.get("CgroupVersion") == "2",
        "quiescence_daemon_contract",
    )
    return {key: info[key] for key in ("ID", "CgroupDriver", "CgroupVersion")}


def _reconciliation_digest(workspace_id: str, target_id: UUID) -> str:
    # Match the platform's canonical ownerless Project Cell operation envelope.
    return _digest({
        "workspace_id": workspace_id, "generation_run_id": None, "kind": "reconcile",
        "request": {"indeterminate_operation_id": str(target_id)},
    })


def _reconciled_restore_retirement(rows, operation, workspace_id: str) -> bool:
    """Allow current physical proof after an interrupted idle restore was observed."""
    if operation.kind != "reconcile" or operation.bundle_state != "resources_paused":
        return False
    if len(rows) < 3:
        return False
    # Preserve the preceding canonical pause, and require one exact newer
    # observation for every uncertain restore/observation in this tail.
    pauses = [i for i, row in enumerate(rows[:-1]) if row.kind == "pause"]
    if not pauses:
        return False
    pause_index = pauses[-1]
    pause = rows[pause_index]
    if (
        pause.status != "completed" or pause.phase != "completed"
        or pause.bundle_state != "resources_paused" or pause.generation_run_id is not None
        or not pause.checkpoint_ref
        or pause.request_digest != _digest({
            "workspace_id": workspace_id, "generation_run_id": None, "kind": "pause",
            "request": {"checkpoint_ref": pause.checkpoint_ref},
        })
        or any(row.status not in {"completed", "failed", "cancelled"}
               or row.fencing_epoch > pause.fencing_epoch for row in rows[:pause_index])
    ):
        return False
    tail = rows[pause_index + 1:]
    restore = tail[0]
    if (
        restore.kind != "restore" or restore.status != "indeterminate"
        or restore.phase != "completed" or restore.bundle_state != "degraded"
        or restore.checkpoint_ref != pause.checkpoint_ref
        or restore.request_digest != _digest({
            "workspace_id": workspace_id, "generation_run_id": None, "kind": "restore",
            "request": {"checkpoint_ref": pause.checkpoint_ref},
        })
        or any(row.generation_run_id is not None for row in tail)
        or any(prev.fencing_epoch >= row.fencing_epoch
               for prev, row in zip((pause, *tail[:-1]), tail, strict=True))
        or len({row.operation_id for row in rows}) != len(rows)
    ):
        return False
    unresolved = {_reconciliation_digest(workspace_id, restore.operation_id)}
    for row in tail[1:]:
        if row.kind != "reconcile" or row.checkpoint_ref is not None:
            return False
        if row.request_digest not in unresolved:
            return False
        if row.status == "indeterminate":
            if (row.phase, row.bundle_state) != ("indeterminate", "indeterminate"):
                return False
            unresolved.add(_reconciliation_digest(workspace_id, row.operation_id))
        elif (row.status, row.phase, row.bundle_state) == (
            "completed", "completed", "resources_paused",
        ):
            unresolved.remove(row.request_digest)
        else:
            return False
    return not unresolved


def _retirement_operation(cell, workspace_id: str):
    """Bind a canonical pause/destroy or a fully observed idle restore tail."""
    operation = cell.operation(cell.last_operation_id)
    _kernel_need(
        str(cell.workspace_id) == workspace_id
        and cell.project_id is not None
        and cell.owner_id is not None
        and cell.phase == "completed"
        and cell.active_generation_run_id is None
        and cell.active_generation_fencing_epoch is None
        and operation is not None
        and operation.status == "completed"
        and operation.phase == "completed"
        and operation.bundle_state == cell.bundle_state
        and operation.fencing_epoch == cell.fencing_epoch
        and operation.generation_run_id is None
        and cell.operations[-1] == operation
        and re.fullmatch(r"[0-9a-f]{64}", operation.request_digest),
        "quiescence_retirement_authority",
    )
    rows = cell.operations
    completed_retirement = (
        (operation.kind, cell.bundle_state) in {("pause", "resources_paused"), ("destroy", "retained")}
        and all(item.status in {"completed", "failed", "cancelled"}
                and item.fencing_epoch <= cell.fencing_epoch for item in rows)
    )
    destroyed_after_reconciliation = (
        operation.kind == "destroy"
        and cell.bundle_state == "retained"
        and len(rows) >= 4
        and rows[-2].fencing_epoch < operation.fencing_epoch
        and operation.operation_id not in {item.operation_id for item in rows[:-1]}
        # Owner-canary destroy writes a new checkpoint bound to this mutation.
        and operation.checkpoint_ref == f"final-{operation.fencing_epoch}-{operation.operation_id.hex}"
        and operation.request_digest == _digest({
            "workspace_id": workspace_id, "generation_run_id": None, "kind": "destroy",
            "request": {},
        })
        and _reconciled_restore_retirement(rows[:-1], rows[-2], workspace_id)
    )
    _kernel_need(
        completed_retirement or destroyed_after_reconciliation
        or _reconciled_restore_retirement(rows, operation, workspace_id),
        "quiescence_retirement_authority",
    )
    return operation


def _quiescence_binding(state_parent: Path, workspace_id: str, uid: int, client):
    from yleum_orchestrator.services.cell_state import CellWorkspaceState

    cell_raw = _secure_bytes(
        state_parent / "project-cells" / (workspace_id + ".json"), uid, 0o600
    )
    envelope = json.loads(cell_raw)
    _kernel_need(
        set(envelope) == {"version", "workspace"}
        and type(envelope["version"]) is int
        and envelope["version"] == 1,
        "quiescence_cell_schema",
    )
    cell = CellWorkspaceState.from_dict(envelope["workspace"])
    operation = _retirement_operation(cell, workspace_id)
    directory = state_parent / "project-machines" / workspace_id
    machine_raw = _secure_bytes(directory / "machine.json", uid, 0o600)
    backend_raw = _secure_bytes(directory / "docker.json", uid, 0o600)
    machine = json.loads(machine_raw)
    backend = json.loads(backend_raw)
    sources = _portable_quiescence_sources()
    pending = _pending_portable_commands(machine, sources=sources)
    _kernel_need(
        machine.get("workspace_id") == workspace_id
        and type(machine.get("epoch")) is int
        and 0 < machine["epoch"] < cell.fencing_epoch
        and type(backend.get("epoch")) is int
        and backend["epoch"] == machine["epoch"]
        and all(
            machine["operations"][key]["epoch"] <= machine["epoch"] for key in pending
        ),
        "quiescence_retirement_fence",
    )
    binding = {
        "protocol": "portable-child-command-quiescence",
        "version": 1,
        "state_parent": str(state_parent.resolve()),
        "workspace_id": workspace_id,
        "project_id": str(cell.project_id),
        "owner_id": str(cell.owner_id),
        operation.kind + "_operation_id": str(operation.operation_id),
        "request_digest": operation.request_digest,
        "fencing_epoch": cell.fencing_epoch,
        "cell_sha256": hashlib.sha256(cell_raw).hexdigest(),
        "machine_sha256": hashlib.sha256(machine_raw).hexdigest(),
        "backend_sha256": hashlib.sha256(backend_raw).hexdigest(),
        "commands": pending,
        "boot_id": _kernel_boot_id(),
        "daemon": _daemon_identity(client),
        "sources_sha256": sources,
    }
    startup_prepares = _startup_prepare_journals(state_parent, workspace_id)
    if startup_prepares:
        # Preserve historical empty bindings. New terminal history is an exact
        # immutable input, rechecked under this same lock before publication.
        binding["startup_prepares_sha256"] = startup_prepares
    return binding, cell


def _docker_cgroup_id(parts) -> str | None:
    found = []
    for part in parts:
        match = re.fullmatch(r"docker-([0-9a-f]{64})\.scope", part)
        if match:
            found.append(match[1])
        elif (
            part.startswith("docker-")
            or part == "docker"
            or re.fullmatch(r"[0-9a-f]{64}", part)
        ):
            raise PhysicalDrainError("quiescence_cgroup_contract")
    _kernel_need(len(found) <= 1, "quiescence_nested_container")
    return found[0] if found else None


def _process_memberships(process: Path, inventory_reason: str):
    """Read every member under exact PID/start proof; never skip a disappearing row."""
    _kernel_need(not process.is_symlink(), "process_path")
    with _observed_process(process):
        start = _process_start(process)
        tasks = list((process / "task").iterdir())
    _kernel_need(any(task.name == process.name for task in tasks), inventory_reason)
    for member in [process, *tasks]:
        _kernel_need(member.name.isdecimal() and not member.is_symlink(), "process_path")
        with _observed_process(member):
            member_start = _process_start(member)
            membership = _kernel_read(member / "cgroup").decode("ascii").strip()
            _kernel_need(
                _process_start(member) == member_start, "quiescence_process_identity_changed"
            )
        _kernel_need(
            membership.startswith("0::/") and "\n" not in membership, "cgroup_v2_required"
        )
        yield membership
    with _observed_process(process):
        _kernel_need(_process_start(process) == start, "quiescence_process_identity_changed")


def _require_no_orphan_docker_processes(known_ids: set[str]) -> dict:
    """Complete host scope, including tasks and nested membership; root only."""
    boot = _kernel_boot_id()
    _kernel_need(_CGROUP_ROOT.is_dir() and not _CGROUP_ROOT.is_symlink(), "cgroup_root")
    pending = [_CGROUP_ROOT]
    while pending:
        directory = pending.pop()
        identity = _docker_cgroup_id(directory.relative_to(_CGROUP_ROOT).parts)
        _kernel_need(
            identity is None or identity in known_ids, "quiescence_orphan_cgroup"
        )
        # Read all membership, including empty/non-Docker groups: unreadable or
        # disappearing paths cannot establish a complete host observation.
        _kernel_ids(directory / "cgroup.procs")
        _kernel_ids(directory / "cgroup.threads")
        for entry in directory.iterdir():
            _kernel_need(not entry.is_symlink(), "cgroup_symlink")
            if entry.is_dir():
                pending.append(entry)
    for process in _PROC_ROOT.iterdir():
        if not process.name.isdecimal():
            continue
        for membership in _process_memberships(process, "quiescence_task_inventory"):
            identity = _docker_cgroup_id(Path(membership[3:]).parts)
            _kernel_need(
                identity is None or identity in known_ids, "quiescence_orphan_process"
            )
    _kernel_need(_kernel_boot_id() == boot, "host_boot_changed")
    return {"boot_id": boot, "no_orphan_docker_membership": True}


@contextmanager
def _observed_process(directory: Path):
    """Missing membership in a live directory is not evidence of process exit."""
    try:
        yield
    except FileNotFoundError:
        try:
            directory.lstat()
        except FileNotFoundError:
            raise ProcessDisappeared("quiescence_process_disappeared") from None
        raise


def _process_start(directory: Path) -> int:
    raw = _kernel_read(directory / "stat")
    pid, separator, rest = raw.partition(b" (")
    _comm, closing, suffix = rest.rpartition(b") ")
    fields = suffix.split()
    _kernel_need(
        separator and closing and pid == directory.name.encode("ascii") and len(fields) >= 20
        and fields[0] in (b"R", b"S", b"D", b"Z", b"T", b"t", b"X", b"x", b"K", b"W", b"P", b"I")
        and fields[19].isdigit(),
        "quiescence_process_stat",
    )
    return int(fields[19])


def _physical_container_list(client):
    try:
        return client.containers.list(all=True)
    except Exception as exc:
        # The Docker SDK inspects every list row and can race its removal.
        # The SDK is already loaded for real clients and optional for fixtures.
        not_found = getattr(sys.modules.get("docker.errors"), "NotFound", None)
        if type(exc) is not_found and exc.status_code == 404:
            raise ContainerDisappeared("physical container listing returned Docker 404") from exc
        raise


def _quiescent_roster(client, binding, cell) -> dict:
    containers = _physical_container_list(client)
    roster = {}
    auxiliary = (
        {
            cell.resource_names.postgres_container: "postgres",
            cell.resource_names.redis_container: "redis",
        }
        if cell.resource_names is not None and cell.bundle_state == "resources_paused"
        else {}
    )
    destroyed_names = (
        {
            cell.resource_names.postgres_container,
            cell.resource_names.redis_container,
            cell.resource_names.draft_container_name(),
        }
        if cell.resource_names is not None and cell.bundle_state == "retained"
        else set()
    )
    for container in containers:
        container.reload()
        attrs = container.attrs
        _kernel_need(
            re.fullmatch(r"[0-9a-f]{64}", container.id)
            and attrs.get("Id") == container.id,
            "quiescence_container_id",
        )
        labels = attrs.get("Config", {}).get("Labels") or {}
        _kernel_need(
            container.name not in destroyed_names,
            "quiescence_workspace_writer_present",
        )
        # A corrupt/missing identity must not hide a machine with its canonical name.
        target = labels.get("omnia.workspace_id") == binding["workspace_id"]
        named = (
            "omnia-machine-" + binding["workspace_id"].replace("-", "")
        ) in container.name
        _kernel_need(not named, "quiescence_machine_present")
        if target:
            _kernel_need(
                container.name in auxiliary
                and labels.get("omnia.project_cell") == "true"
                and labels.get("omnia.resource_kind") == auxiliary[container.name]
                and labels.get("omnia.project_machine") != "true"
                and labels.get("omnia.helper") != "true"
                and all(
                    labels.get("omnia." + key) == binding[key]
                    for key in ("workspace_id", "project_id", "owner_id")
                ),
                "quiescence_workspace_writer_present",
            )
            exec_ids = attrs.get("ExecIDs")
            _kernel_need(
                exec_ids is None or type(exec_ids) is list,
                "quiescence_auxiliary_exec_inventory",
            )
            for exec_id in exec_ids or []:
                _kernel_need(
                    type(exec_id) is str and re.fullmatch(r"[0-9a-f]{64}", exec_id),
                    "quiescence_auxiliary_exec_identity",
                )
                execution = client.api.exec_inspect(exec_id)
                _kernel_need(
                    execution.get("ContainerID") == container.id
                    and execution.get("Running") is False
                    and type(execution.get("ExitCode")) is int,
                    "quiescence_auxiliary_exec",
                )
        roster[container.id] = {"name": container.name, "labels": labels}
    return roster


def _quiescence_physical(state_parent, workspace_id, uid, client, binding, cell):
    # Discard the entire attempt, including the first successful scan and its
    # Docker roster. Never retain partial evidence or retry an unknown live file.
    for attempt in range(5):
        try:
            return _quiescence_physical_attempt(
                state_parent, workspace_id, uid, client, binding, cell
            )
        except (ProcessDisappeared, ContainerDisappeared):
            if attempt == 4:
                raise
    raise AssertionError("unreachable")


def _quiescence_physical_attempt(state_parent, workspace_id, uid, client, binding, cell):
    roster = _quiescent_roster(client, binding, cell)
    # Two affirmative complete scans, not equality of unrelated host process
    # topology. Both independently reject every orphan Docker membership.
    first = _require_no_orphan_docker_processes(set(roster))
    second = _require_no_orphan_docker_processes(set(roster))
    _kernel_need(
        first["boot_id"] == second["boot_id"]
        and roster == _quiescent_roster(client, binding, cell),
        "quiescence_inventory_changed",
    )
    current, _ = _quiescence_binding(state_parent, workspace_id, uid, client)
    _kernel_need(current == binding, "quiescence_binding_changed")
    return {**first, "roster_sha256": _digest(roster)}


def _quiescence_receipt_path(binding):
    return _QUIESCENCE_ROOT / binding["workspace_id"] / (_digest(binding) + ".json")


def _ensure_root_quiescence_directory(path: Path) -> None:
    """Initialize missing storage without chmod/chown of existing paths."""
    for directory in reversed([path, *path.parents]):
        try:
            info = directory.lstat()
        except FileNotFoundError:
            directory.mkdir(mode=0o700)
            fd = os.open(directory.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            info = directory.lstat()
        private = directory in {path, _QUIESCENCE_ROOT}
        _kernel_need(
            stat.S_ISDIR(info.st_mode)
            and info.st_uid == 0
            and (
                stat.S_IMODE(info.st_mode) == 0o700
                if private
                else not info.st_mode & 0o022 or bool(info.st_mode & stat.S_ISVTX)
            ),
            "quiescence_receipt_directory",
        )


def machine_quiescence(state_parent, client, workspace_id, *, record=False):
    """A separate root attestation of current retirement, never a command result.

    Admission closure must span this operation and reader capture. The exact
    retired state is mandatory on EVERY use; wake/ensure invalidates this proof.
    """
    _kernel_need(os.geteuid() == 0, "quiescence_requires_root")
    _kernel_need(str(UUID(workspace_id)) == workspace_id, "quiescence_workspace_id")
    with _quiescence_lock(state_parent, workspace_id) as uid:
        binding, cell = _quiescence_binding(state_parent, workspace_id, uid, client)
        path = _quiescence_receipt_path(binding)
        if not record:
            payload = json.loads(_secure_bytes(path, 0, 0o600))
            _kernel_need(
                set(payload) == {"binding", "observed_at", "physical"}
                and payload["binding"] == binding
                and set(payload["physical"])
                == {"boot_id", "no_orphan_docker_membership", "roster_sha256"}
                and payload["physical"]["boot_id"] == binding["boot_id"]
                and payload["physical"]["no_orphan_docker_membership"] is True
                and re.fullmatch(r"[0-9a-f]{64}", payload["physical"]["roster_sha256"])
                and datetime.fromisoformat(payload["observed_at"]).utcoffset()
                is not None,
                "quiescence_receipt_invalid",
            )
        physical = _quiescence_physical(
            state_parent, workspace_id, uid, client, binding, cell
        )
        if record:
            _ensure_root_quiescence_directory(path.parent)
            payload = {
                "binding": binding,
                "observed_at": datetime.now(UTC).isoformat(),
                "physical": physical,
            }
            if path.exists():
                existing = json.loads(_secure_bytes(path, 0, 0o600))
                _kernel_need(
                    existing.get("binding") == binding, "quiescence_receipt_collision"
                )
            else:
                fd, temporary = tempfile.mkstemp(prefix=".quiescence-", dir=path.parent)
                try:
                    with os.fdopen(fd, "w") as stream:
                        json.dump(
                            payload, stream, sort_keys=True, separators=(",", ":")
                        )
                        stream.flush()
                        os.fsync(stream.fileno())
                    # Publish once, without replacing a prior attestation. A
                    # crash before this point leaves no partial final receipt.
                    os.link(temporary, path, follow_symlinks=False)
                finally:
                    os.unlink(temporary)
                for directory in (path.parent, _QUIESCENCE_ROOT):
                    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)
        return binding["commands"]


def _kernel_need(condition, reason):
    if not condition:
        raise PhysicalDrainError(reason)


def _kernel_read(path: Path) -> bytes:
    with path.open("rb") as handle:
        value = handle.read(1048577)
    _kernel_need(len(value) <= 1048576, "kernel_read_bound")
    return value


def _kernel_ids(path: Path) -> set[int]:
    values = _kernel_read(path).decode("ascii").split()
    _kernel_need(all(v.isdecimal() and int(v) > 0 for v in values), "kernel_id_shape")
    return {int(v) for v in values}


def _kernel_status(path: Path) -> dict[str, str]:
    rows = _kernel_read(path).decode("ascii").splitlines()
    return dict(row.split(":", 1) for row in rows if ":" in row)


def _kernel_boot_id() -> str:
    value = (
        _kernel_read(_PROC_ROOT / "sys/kernel/random/boot_id").decode("ascii").strip()
    )
    _kernel_need(str(UUID(value)) == value, "host_boot_identity")
    return value


def _kernel_row(proc: Path, tid: int, group: str, namespace: int, allowed_caps: int):
    root = proc / str(tid)
    raw = _kernel_read(root / "stat").decode("ascii")
    fields = raw.rsplit(")", 1)[1].split()
    info = _kernel_status(root / "status")
    _kernel_need(fields[0] not in {"Z", "X", "x"}, "process_not_live")
    _kernel_need(int(info["Pid"]) == tid and int(fields[19]) > 0, "process_identity")
    _kernel_need(
        _kernel_read(root / "cgroup").decode("ascii").strip() == "0::" + group,
        "process_cgroup",
    )
    _kernel_need((root / "ns/pid").stat().st_ino == namespace, "process_namespace")
    _kernel_need(int(info["NoNewPrivs"]) == 1, "process_privileges")
    for key in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
        _kernel_need(
            int(info[key].strip(), 16) & ~allowed_caps == 0, "process_capabilities"
        )
    nspid = tuple(map(int, info["NSpid"].split()))
    _kernel_need(nspid and nspid[0] == tid and nspid[-1] > 0, "process_namespace_pid")
    return {
        "pid": tid,
        "parent": int(fields[1]),
        "start": int(fields[19]),
        "tgid": int(info["Tgid"]),
        "nspid": nspid,
        "cmd": hashlib.sha256(_kernel_read(root / "cmdline")).hexdigest(),
        "exe": str((root / "exe").readlink()),
        "namespace": namespace,
        "group": group,
    }


def _kernel_snapshot(pid: int, *, proc=Path("/proc"), cgroups=Path("/sys/fs/cgroup")):
    group_line = _kernel_read(proc / str(pid) / "cgroup").decode("ascii").strip()
    _kernel_need(
        group_line.startswith("0::/") and "\n" not in group_line, "cgroup_v2_required"
    )
    group = group_line[3:]
    _kernel_need(
        group != "/" and ".." not in Path(group).parts, "container_cgroup_required"
    )
    root = cgroups / group.lstrip("/")
    _kernel_need(root.resolve() == root and root.is_dir(), "cgroup_path")
    # Unknown nested delegation is not treated as an empty container.
    _kernel_need(not any(p.is_dir() for p in root.iterdir()), "nested_cgroup_unknown")
    processes, threads = (
        _kernel_ids(root / "cgroup.procs"),
        _kernel_ids(root / "cgroup.threads"),
    )
    _kernel_need(pid in processes and processes <= threads, "init_cgroup_membership")
    namespace = (proc / str(pid) / "ns/pid").stat().st_ino
    _kernel_need(
        namespace != (proc / "1/ns/pid").stat().st_ino, "host_namespace_denied"
    )
    # Exact capabilities from DockerMachineBackend._USERLAND_CAPS.
    allowed_caps = sum(1 << bit for bit in (0, 1, 3, 4, 6, 7, 31, 5, 10, 18))
    rows = {}
    for process in sorted(processes):
        task_ids = {int(p.name) for p in (proc / str(process) / "task").iterdir()}
        _kernel_need(process in task_ids and task_ids <= threads, "task_inventory")
        _kernel_need(process != pid or task_ids == {pid}, "idle_init_tasks")
        for tid in sorted(task_ids):
            _kernel_need(tid not in rows, "duplicate_task")
            item = _kernel_row(proc, tid, group, namespace, allowed_caps)
            _kernel_need(item["tgid"] == process, "task_group")
            rows[tid] = item
    _kernel_need(set(rows) == threads, "unaccounted_thread")
    _kernel_need(rows[pid]["nspid"][-1] == 1, "container_init_pid")
    _kernel_need(
        processes == _kernel_ids(root / "cgroup.procs")
        and threads == _kernel_ids(root / "cgroup.threads"),
        "kernel_inventory_changed",
    )
    return {
        "boot": _kernel_boot_id(),
        "group": group,
        "namespace": namespace,
        "processes": sorted(processes),
        "rows": rows,
    }


def _service_forest(snapshot, roots: set[int], init: int):
    processes = set(snapshot["processes"])
    _kernel_need(roots <= processes and init not in roots, "service_root_missing")
    for pid in processes - {init}:
        seen, parent = set(), pid
        while parent not in roots:
            _kernel_need(
                parent in processes and parent != init and parent not in seen,
                "unknown_process",
            )
            seen.add(parent)
            parent = snapshot["rows"][parent]["parent"]


def _stopped_kernel_absence(container_id: str):
    """Default Docker cgroup namespace only; any matching residual denies.

    Read every cgroup directory and process membership, including nested groups.
    Only a proven process disappearance permits a fresh complete attempt.
    Other failed/racing reads cannot establish absence. No process is signalled.
    """
    boot = _kernel_boot_id()
    names = {container_id, "docker-" + container_id + ".scope"}
    _kernel_need(_CGROUP_ROOT.is_dir() and not _CGROUP_ROOT.is_symlink(), "cgroup_root")
    pending = [_CGROUP_ROOT]
    while pending:
        directory = pending.pop()
        _kernel_need(directory.name not in names, "stopped_cgroup_present")
        for entry in directory.iterdir():
            _kernel_need(not entry.is_symlink(), "cgroup_symlink")
            if entry.is_dir():
                pending.append(entry)
    for process in _PROC_ROOT.iterdir():
        if not process.name.isdecimal():
            continue
        for membership in _process_memberships(process, "stopped_task_inventory"):
            _kernel_need(
                not (set(Path(membership[3:]).parts) & names), "stopped_process_present"
            )
    _kernel_need(_kernel_boot_id() == boot, "host_boot_changed")
    return {"boot": boot, "stopped_absent": True}


def _missing_service_execs(client, services: set[str]) -> tuple[str, ...]:
    """Current exact Docker404 only; never infer a service's historical outcome."""
    from docker.errors import NotFound

    _kernel_need(
        all(type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) for value in services),
        "service_exec_id",
    )
    missing = tuple(sorted(services))
    for exec_id in missing:
        try:
            client.api.exec_inspect(exec_id)
        except Exception as exc:
            _kernel_need(
                type(exc) is NotFound and exc.status_code == 404,
                "service_exec_absence_unconfirmed",
            )
        else:
            raise PhysicalDrainError("service_exec_absence_unconfirmed")
    return missing


def _service_wrapper_supported(wrapper: object, current: str) -> bool:
    """Recognize the exact supervisor already running before a rolling update.

    The disk-temp update changed only the supervisor's child environment. Its
    predecessor (backend source 533772df280e9fd186cf97e7ce8eb631fb66e69d91557283f5dfb69ed86fd829)
    can remain alive in an otherwise unchanged development container. All
    manifest, process, namespace and service-forest checks still apply below.
    """
    return isinstance(wrapper, str) and (
        wrapper == current
        or hashlib.sha256(wrapper.encode()).hexdigest()
        == "7cfa441715cb1aab5738e6ad07fc70f2b444e8d3b4275547cac9921e5967fd06"
    )


def _command_absence_sample(client, state_parent, container):
    from yleum_orchestrator.services.docker_machine_backend import (
        _SERVICE_WRAPPER,
        _USERLAND_CAPS,
    )

    container.reload()
    attrs = copy.deepcopy(container.attrs)
    labels = attrs.get("Config", {}).get("Labels") or {}
    _kernel_need(
        labels.get("omnia.managed") == "true"
        and labels.get("omnia.project_machine") == "true"
        and labels.get("omnia.resource_kind") == "development",
        "container_owner_labels",
    )
    for key in ("workspace_id", "project_id", "owner_id"):
        value = labels.get("omnia." + key)
        _kernel_need(
            type(value) is str and str(UUID(value)) == value, "container_owner_identity"
        )
    config, host, state = attrs["Config"], attrs["HostConfig"], attrs["State"]
    _kernel_need(
        re.fullmatch(r"[0-9a-f]{64}", container.id) and attrs["Id"] == container.id,
        "container_id",
    )
    _kernel_need(
        state.get("Paused") is False
        and state.get("Dead") is False
        and state.get("Restarting") is False
        and type(state.get("Pid")) is int
        and bool(state.get("StartedAt")),
        "container_state",
    )
    _kernel_need(
        host.get("Privileged") is False
        and host.get("PidMode") in ("", None)
        and host.get("UsernsMode") in ("", None)
        and host.get("CgroupnsMode") == "private"
        and set(host.get("CapDrop") or []) == {"ALL"}
        and set(host.get("CapAdd") or []) == set(_USERLAND_CAPS)
        and host.get("SecurityOpt") == ["no-new-privileges:true"],
        "container_security",
    )
    idle = "import signal,sys; signal.signal(signal.SIGTERM, lambda *_: sys.exit(0)); signal.pause()"
    _kernel_need(
        config.get("Entrypoint") == ["python3", "-c"]
        and config.get("Cmd") == [idle]
        and config.get("User") == "0:0"
        and host.get("Init") in (None, False),
        "idle_init_config",
    )
    common = {
        "id": container.id,
        "created": attrs.get("Created"),
        "state": state,
        "exec_ids": attrs.get("ExecIDs"),
        "config": hashlib.sha256(
            json.dumps({"config": config, "host": host}, sort_keys=True).encode()
        ).hexdigest(),
    }
    services, _ = _machine_execs(state_parent, labels)
    fresh_exec_ids = attrs.get("ExecIDs")
    # Docker serializes an empty exec store as null. A running container must
    # still prove every recorded service missing and have only its idle init;
    # no result is inferred for historical execs. Preserve raw null for comparison.
    _kernel_need(
        "ExecIDs" in attrs
        and (
            type(fresh_exec_ids) is list
            or fresh_exec_ids is None
            and state.get("Status") in {"exited", "running"}
        ),
        "fresh_exec_inventory",
    )
    fresh_execs = {}
    for exec_id in fresh_exec_ids or []:
        _kernel_need(
            type(exec_id) is str and re.fullmatch(r"[0-9a-f]{64}", exec_id),
            "fresh_exec_identity",
        )
        execution = client.api.exec_inspect(exec_id)
        terminal = (
            execution.get("Running") is False and type(execution.get("ExitCode")) is int
        )
        live_service = (
            state.get("Status") == "running"
            and exec_id in services
            and execution.get("Running") is True
            and execution.get("ExitCode") is None
        )
        _kernel_need(
            execution.get("ContainerID") == container.id and (terminal or live_service),
            "fresh_exec_unresolved",
        )
        fresh_execs[exec_id] = {
            key: execution.get(key)
            for key in ("ContainerID", "Running", "ExitCode", "Pid")
        }
    common["fresh_execs"] = fresh_execs
    if state.get("Status") == "exited":
        _kernel_need(
            state.get("Running") is False
            and state["Pid"] == 0
            and host.get("RestartPolicy", {}).get("Name") == "no"
            and host.get("CgroupParent") == "",
            "stopped_container_state",
        )
        return {**common, "kernel": _stopped_kernel_absence(container.id)}
    _kernel_need(
        state.get("Status") == "running"
        and state.get("Running") is True
        and state["Pid"] > 0,
        "container_state",
    )
    pid = state["Pid"]
    _kernel_need(
        _kernel_read(_PROC_ROOT / str(pid) / "cmdline").split(b"\0")[:-1]
        == [b"python3", b"-c", idle.encode()],
        "idle_init_process",
    )
    metadata = _journal(
        state_parent / "project-machines" / labels["omnia.workspace_id"] / "docker.json"
    )
    declared = {item["name"]: item for item in metadata["manifest"]["services"]}
    expected_arguments = {
        record["exec_id"]: [
            declared[name]["argv"],
            "/workspace/" + declared[name]["cwd"],
            record["log"],
            declared[name]["restart"],
        ]
        for name, record in metadata["services"].items()
    }
    live_services = services
    missing_services = ()
    if fresh_exec_ids is None and services:
        common["daemon"] = _daemon_identity(client)
        missing_services = _missing_service_execs(client, services)
        common["missing_service_execs"] = missing_services
        live_services = set()
    execs, roots = {}, set()
    for exec_id in live_services:
        _kernel_need(re.fullmatch(r"[0-9a-f]{64}", exec_id), "service_exec_id")
        execution = client.api.exec_inspect(exec_id)
        process = execution.get("ProcessConfig") or {}
        arguments = process.get("arguments")
        _kernel_need(
            execution.get("ContainerID") == container.id
            and execution.get("Running") is True
            and execution.get("ExitCode") is None
            and type(execution.get("Pid")) is int
            and execution["Pid"] > 0
            and process.get("entrypoint") == "python3"
            and isinstance(arguments, list)
            and len(arguments) == 3
            and arguments[0] == "-c"
            and _service_wrapper_supported(arguments[1], _SERVICE_WRAPPER),
            "live_service_binding",
        )
        _kernel_need(
            json.loads(arguments[2]) == expected_arguments[exec_id],
            "service_manifest_binding",
        )
        root = execution["Pid"]
        _kernel_need(root not in roots, "duplicate_service_root")
        roots.add(root)
        _kernel_need(
            _kernel_read(_PROC_ROOT / str(root) / "cmdline").split(b"\0")[:-1]
            == [b"python3", *[v.encode() for v in arguments]],
            "live_service_process",
        )
        execs[exec_id] = {
            k: execution.get(k)
            for k in ("ContainerID", "Running", "ExitCode", "Pid", "ProcessConfig")
        }
    snapshot = _kernel_snapshot(pid, proc=_PROC_ROOT, cgroups=_CGROUP_ROOT)
    _kernel_need(
        bool(
            set(Path(snapshot["group"]).parts)
            & {container.id, "docker-" + container.id + ".scope"}
        ),
        "container_cgroup_identity",
    )
    _service_forest(snapshot, roots, pid)
    if missing_services:
        _kernel_need(
            _missing_service_execs(client, services) == missing_services
            and _daemon_identity(client) == common["daemon"],
            "service_absence_binding_changed",
        )
    return {**common, "metadata": metadata, "execs": execs, "kernel": snapshot}


def _require_current_command_absence(
    state_parent: Path, client: object, containers: list, *,
    created_after: datetime | None = None,
) -> None:
    """Current sampled absence only, never evidence of an old exec outcome.

    Called solely after strict terminal journal validation and exact Docker404.
    External admission/ingress closure must span this read-only sample.
    """
    for attempt in range(5):
        try:
            # Retry only a proven exit, discarding BOTH samples and every Docker/
            # cgroup observation. A missing live entry or PID reuse is not an exit.
            first = [_command_absence_sample(client, state_parent, c) for c in containers]
            second = [_command_absence_sample(client, state_parent, c) for c in containers]
            _kernel_need(first == second, "current command absence sample changed")
            if created_after is not None:
                _kernel_need(
                    len(first) == 1
                    and datetime.fromisoformat(first[0]["created"]) > created_after,
                    "shell timeout container retirement is unconfirmed",
                )
            return
        except ProcessDisappeared:
            if attempt == 4:
                raise
        except PhysicalDrainError:
            raise
        except Exception as exc:
            raise PhysicalDrainError("current command absence is unknown") from exc


def _journal(path: Path) -> dict | None:
    if path.is_symlink() or path.parent.is_symlink() or path.parent.parent.is_symlink():
        raise PhysicalDrainError("physical journal path is unsafe")
    try:
        value = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    if not isinstance(value, dict):
        raise PhysicalDrainError("physical journal shape is unknown")
    return value


def _machine_execs(state_parent: Path, labels: dict) -> tuple[set[str], set[str]]:
    """Only persisted declared runtime services are outside generation drain."""
    root = state_parent / "project-machines" / labels["omnia.workspace_id"]
    machine = _journal(root / "machine.json") or {}
    commands = {
        record["exec_id"]
        for record in machine.get("operations", {}).values()
        if isinstance(record, dict)
        and record.get("kind") == "command"
        and record.get("exec_id")
    }
    if labels.get("omnia.resource_kind") != "development":
        return set(), commands
    metadata = _journal(root / "docker.json")
    if metadata is None:
        return set(), commands
    epoch = metadata.get("epoch")
    if type(epoch) is not int or labels.get("omnia.fencing_epoch") != str(epoch):
        raise PhysicalDrainError("physical service epoch is unknown")
    declared = {
        item["name"] for item in metadata.get("manifest", {}).get("services", [])
    }
    services = set()
    for name, record in metadata.get("services", {}).items():
        if name not in declared or record.get("epoch") != epoch:
            raise PhysicalDrainError("physical service binding is unknown")
        services.add(record["exec_id"])
    if services & (commands | set(metadata.get("exec_logs", {}))):
        raise PhysicalDrainError("physical service conflicts with command journal")
    return services, commands


def _terminal_record(value: dict, family: str, path: Path) -> None:
    """Reuse real typed journal contracts, without their mutating load/fsync paths."""
    try:
        if not isinstance(value.get("receipt"), dict):
            raise ValueError("pending")
        raw = json.dumps(value, sort_keys=True, separators=(",", ":"))
        if family == "source-write-operations":
            from yleum_orchestrator.services.source_write_journal import (
                SourceWriteRecord,
            )

            record = SourceWriteRecord.model_validate_json(raw, strict=True)
            binding = record
            if (
                record.receipt is None
                or record.receipt.model_dump(
                    exclude={"after_revision", "written", "deleted"}
                )
                != record.binding()
            ):
                raise ValueError("binding")
        else:
            from yleum_orchestrator.services.command_receipts import (
                CommandJournal,
                CommandRecord,
            )

            record = CommandRecord.model_validate_json(raw, strict=True)
            binding = record.binding
            response = record.response
            if (
                response is None
                or record.receipt != CommandJournal._receipt(binding, response)
                or response.operation_id != binding.operation_id
                or response.before_identity.workspace_revision
                != binding.before_revision
                or response.after_identity.workspace_revision
                != response.workspace_revision
            ):
                raise ValueError("binding")
        if (
            str(binding.workspace_id) != path.parent.name
            or str(binding.operation_id) != path.stem
            or json.dumps(
                record.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
            )
            != raw
        ):
            raise ValueError("canonical identity")
    except Exception as exc:
        raise PhysicalDrainError(
            "typed physical terminal receipt is unresolved"
        ) from exc


def _command_terminal(record: dict, operation_id: str) -> str:
    try:
        from yleum_orchestrator.services.project_machine import MachineOperationResult

        result = MachineOperationResult.model_validate_json(
            json.dumps(record["result"]), strict=True
        )
        if (
            str(UUID(operation_id)) != operation_id
            or result.operation_id != operation_id
            or result.state != record["state"]
            or getattr(result, "product_test_deferred", False)
            or type(result.exit_code) is not int
            or not re.fullmatch(r"[0-9a-f]{64}", record["exec_id"])
        ):
            raise ValueError("command")
        return record["exec_id"]
    except Exception as exc:
        raise PhysicalDrainError(
            "typed machine command terminal is unresolved"
        ) from exc


_SHELL_TIMEOUT_OUTPUT = "\nshell timed out; command process terminated"


def _shell_timeout_children(operations: dict) -> dict[str, tuple[str, datetime]]:
    """Find acknowledged children whose exact parent recorded a shell termination."""
    from yleum_orchestrator.schemas.workspace import WorkspaceAgentExecResponse
    from yleum_orchestrator.services.project_machine import MachineOperationResult

    children = {}
    for parent_id, parent in operations.items():
        if (
            not isinstance(parent, dict)
            or parent.get("kind") != "request"
            or parent.get("state") != "timed_out"
            or parent.get("phase") != "shell"
            or parent.get("startup_role") != "shell"
        ):
            continue
        try:
            parent_uuid = UUID(parent_id)
            child_id = str(uuid5(parent_uuid, "shell"))
            child = operations.get(child_id)
            if (
                str(parent_uuid) != parent_id or not isinstance(child, dict)
                or child.get("kind") != "command" or child.get("state") != "running"
                or set(parent) != {
                    "kind", "digest", "state", "epoch", "phase", "startup_role", "started_at",
                    "deadline_at", "heartbeat_at", "log_bytes", "result", "transport_response",
                }
                or set(child) != {
                    "digest", "state", "epoch", "kind", "started_at", "heartbeat_at",
                    "log_bytes", "exec_id",
                }
                or type(parent["epoch"]) is not int or parent["epoch"] <= 0
                or type(child["epoch"]) is not int or child["epoch"] != parent["epoch"]
                or type(parent["log_bytes"]) is not int
                or parent["log_bytes"] != len(_SHELL_TIMEOUT_OUTPUT.encode())
                or type(child["log_bytes"]) is not int or child["log_bytes"] < 0
                or not all(re.fullmatch(r"[0-9a-f]{64}", value) for value in (
                    parent["digest"], child["digest"], child["exec_id"],
                ))
            ):
                continue
            result = MachineOperationResult.model_validate_json(
                json.dumps(parent["result"]), strict=True,
            )
            response = WorkspaceAgentExecResponse.model_validate_json(
                json.dumps(parent["transport_response"]), strict=True,
            )
            if (
                result.model_dump(mode="json") != parent["result"]
                or result.operation_id != parent_id or result.state != "completed"
                or result.exit_code != 124 or not result.timed_out
                or result.output != _SHELL_TIMEOUT_OUTPUT
                or getattr(result, "product_test_deferred", False)
                or getattr(response, "product_test_deferred", False)
                or response.model_dump(mode="json") != parent["transport_response"]
                or response.operation_id != parent_uuid or response.ok
                or response.exit_code != result.exit_code or not response.timed_out
                or response.detail != result.output
                or response.workspace_revision != response.after_identity.workspace_revision
                or response.environment_mutated != (response.before_identity != response.after_identity)
                or response.project_migration_receipt is not None
                or response.compiled_asset_receipt is not None
            ):
                continue
            started, child_started, deadline, child_seen, finished = (
                datetime.fromisoformat(value) for value in (
                    parent["started_at"], child["started_at"], parent["deadline_at"],
                    child["heartbeat_at"], parent["heartbeat_at"],
                )
            )
            if started < child_started < deadline < child_seen < finished and finished.utcoffset() is not None:
                children[child_id] = child["exec_id"], finished
        except (TypeError, ValueError, OverflowError):
            continue
    return children


def _machine_command_exec_ids(value, path, state_parent, client):
    """Classify journal authority separately from physical exec inspection."""
    operations = value.get("operations")
    if not isinstance(operations, dict):
        raise PhysicalDrainError("physical command journal is unknown")
    quiesced = None
    commands = []
    shell_timeouts = _shell_timeout_children(operations)
    for operation_id, record in operations.items():
        terminal = (
            isinstance(record, dict)
            and record.get("kind")
            in {"request", "command", "adaptation_recovery", "adaptation_cleanup"}
            and record.get("state") in {"completed", "failed", "timed_out"}
        )
        if not terminal:
            if operation_id in shell_timeouts:
                continue  # Pending until the caller completes independent physical checks.
            if quiesced is None:
                try:
                    quiesced = machine_quiescence(
                        state_parent, client, path.parent.name
                    )
                except Exception as exc:
                    raise PhysicalDrainError(
                        "physical command outcome is unresolved"
                    ) from exc
            if quiesced.get(operation_id) != _digest(record):
                raise PhysicalDrainError("physical command outcome is unresolved")
            # Attested current retirement is distinct from a command result.
            # No exec ID/exit code is invented and no journal record is changed.
            continue
        if record["kind"] == "command":
            commands.append(_command_terminal(record, operation_id))
    return commands, tuple(shell_timeouts.values())


def _require_shell_timeout_no_orphans(client, containers) -> None:
    """Confirm the full host roster has no orphan Docker membership, twice."""
    known_ids = {container.id for container in containers}
    _kernel_need(
        len(known_ids) == len(containers)
        and all(re.fullmatch(r"[0-9a-f]{64}", value) for value in known_ids),
        "shell timeout Docker inventory is unknown",
    )
    for attempt in range(5):
        try:
            daemon = _daemon_identity(client)
            first = _require_no_orphan_docker_processes(known_ids)
            second = _require_no_orphan_docker_processes(known_ids)
            _kernel_need(
                first == second and daemon == _daemon_identity(client),
                "shell timeout host identity changed",
            )
            return
        except ProcessDisappeared:
            if attempt == 4:
                raise
        except PhysicalDrainError:
            raise
        except Exception as exc:
            raise PhysicalDrainError("shell timeout physical absence is unknown") from exc


def _startup_file_identity(info):
    # Reading can update atime; only mutation/identity fields fence this sample.
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_uid,
        info.st_gid,
        info.st_nlink,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def _startup_prepare_journals(
    state_parent: Path, workspace_id: str | None = None
) -> dict[str, str]:
    """A pending create is a writer even when no Docker object exists yet."""
    machines = state_parent / "project-machines"
    observed = {}
    producer_reviewed = False
    try:
        if workspace_id is not None and str(UUID(workspace_id)) != workspace_id:
            raise ValueError("startup workspace scope")
        if not machines.exists() and not machines.is_symlink():
            return observed
        if machines.is_symlink() or not machines.is_dir():
            raise ValueError("machine root")
        workspaces = (
            machines.iterdir() if workspace_id is None else (machines / workspace_id,)
        )
        for workspace in workspaces:
            if workspace.is_symlink():
                raise ValueError("workspace path")
            directory = workspace / "startup-prepares"
            if not directory.exists() and not directory.is_symlink():
                continue
            if (
                str(UUID(workspace.name)) != workspace.name
                or directory.is_symlink()
                or not directory.is_dir()
            ):
                raise ValueError("startup directory")
            if not producer_reviewed:
                _portable_quiescence_sources()
                producer_reviewed = True
            for path in directory.iterdir():
                before = path.lstat()
                if (
                    path.suffix != ".json"
                    or not stat.S_ISREG(before.st_mode)
                    or before.st_nlink != 1
                    or before.st_size > 32768
                ):
                    raise ValueError("startup file")
                flags = (
                    os.O_RDONLY
                    | getattr(os, "O_NOFOLLOW", 0)
                    | getattr(os, "O_NONBLOCK", 0)
                )
                with os.fdopen(os.open(path, flags), "rb") as source:
                    opened = os.fstat(source.fileno())
                    if _startup_file_identity(opened) != _startup_file_identity(before):
                        raise ValueError("startup file changed")
                    raw = source.read(32769)
                if len(raw) > 32768 or _startup_file_identity(
                    path.lstat()
                ) != _startup_file_identity(before):
                    raise ValueError("startup file changed")
                from yleum_orchestrator.services.machine_startup import PrepareRecord

                record = PrepareRecord.model_validate_json(raw, strict=True)
                if (
                    record.state not in {"completed", "recovered"}
                    or str(record.binding.workspace_id) != workspace.name
                    or str(record.binding.operation_id) != path.stem
                    or record.model_dump(mode="json") != json.loads(raw)
                ):
                    raise ValueError("startup outcome or identity")
                observed[str(path.relative_to(state_parent))] = hashlib.sha256(
                    raw
                ).hexdigest()
    except Exception as exc:
        raise PhysicalDrainError("physical startup preparation is unresolved") from exc
    return observed


def _idle_checkpoint_preview_locks(state_parent: Path) -> dict[str, tuple[int, int]]:
    """Probe the native lifetime locks, including startup before a resource exists."""
    locks = state_parent / "locks"
    try:
        directory = locks.lstat()
    except FileNotFoundError:
        return {}
    if not stat.S_ISDIR(directory.st_mode):
        raise PhysicalDrainError("checkpoint preview lock directory is unsafe")
    found = {}
    try:
        for path in locks.iterdir():
            if not path.name.startswith("checkpoint-preview-"):
                continue
            import fcntl

            identity = path.name.removeprefix("checkpoint-preview-").removesuffix(".lock")
            if path.name != f"checkpoint-preview-{UUID(identity)}.lock":
                raise ValueError("invalid checkpoint preview lock")
            expected = path.lstat()
            if (not stat.S_ISREG(expected.st_mode) or expected.st_nlink != 1
                    or expected.st_uid != directory.st_uid or stat.S_IMODE(expected.st_mode) != 0o600):
                raise ValueError("unsafe checkpoint preview lock")
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
            try:
                info = os.fstat(fd)
                if not os.path.samestat(expected, info):
                    raise ValueError("checkpoint preview lock replaced")
                try:
                    fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise PhysicalDrainError("checkpoint preview operation is active") from exc
                if not os.path.samestat(info, path.lstat()):
                    raise ValueError("checkpoint preview lock replaced")
                found[path.name] = (info.st_dev, info.st_ino)
            finally:
                os.close(fd)
        if not os.path.samestat(directory, locks.lstat()):
            raise ValueError("checkpoint preview lock directory changed")
    except (OSError, ValueError) as exc:
        raise PhysicalDrainError("checkpoint preview lock inventory is unknown") from exc
    return found


def require_physical_writers_drained(
    state_parent: Path, client: object
) -> dict[str, int]:
    """Read actual helper/exec state in addition to historical terminal SQL proof."""
    # A closing list can race too. Discard that attempt's journals, locks and
    # physical observations before starting the next read-only proof.
    for attempt in range(5):
        try:
            return _physical_writers_sample(state_parent, client)
        except ContainerDisappeared:
            if attempt == 4:
                raise
    raise AssertionError("unreachable")


def _physical_writers_sample(state_parent: Path, client: object) -> dict[str, int]:
    checkpoint_locks = _idle_checkpoint_preview_locks(state_parent)
    containers = _physical_container_list(client)
    startup_prepares = _startup_prepare_journals(state_parent)
    by_name = {}
    by_id = {}
    inspected = {}

    def inspect(exec_id: str):
        if exec_id not in inspected:
            try:
                inspected[exec_id] = client.api.exec_inspect(exec_id)
            except Exception as exc:
                from docker.errors import NotFound

                if type(exc) is NotFound and exc.status_code == 404:
                    inspected[exec_id] = None
                else:
                    raise PhysicalDrainError(
                        "physical exec inspection is unknown"
                    ) from exc
        return inspected[exec_id]

    for container in containers:
        container.reload()
        attrs = container.attrs
        labels = attrs.get("Config", {}).get("Labels") or {}
        kind = labels.get("omnia.resource_kind")
        if kind == "publication-migration-verifier" or container.name.startswith(
            "omnia-publication-migration-"
        ):
            # Even an exited verifier is unresolved until its exact-owned cleanup
            # is confirmed. Never restart the controller around an orphan helper.
            raise PhysicalDrainError(
                "publication migration verifier cleanup is not confirmed"
            )
        affected = (
            labels.get("omnia.helper") == "true"
            or labels.get("omnia.project_machine") == "true"
            or "omnia.source_operation_id" in labels
            # The trusted core bootstrap inherits project-cell identity labels,
            # unlike helpers created by DockerMachineBackend.
            or labels.get("omnia.project_cell") == "true"
            and kind == "core-database-bootstrap"
        )
        if not affected:
            continue
        for key in ("workspace_id", "project_id", "owner_id"):
            value = labels.get("omnia." + key)
            if not isinstance(value, str) or str(UUID(value)) != value:
                raise PhysicalDrainError("affected physical writer identity is unknown")
        by_name[container.name] = (attrs, labels)
        by_id[container.id] = (attrs, labels)
        helper = (
            labels.get("omnia.helper") == "true"
            or kind in _MACHINE_HELPERS
            or "omnia.source_operation_id" in labels
        )
        if not helper and kind not in _MACHINE_SERVICES:
            raise PhysicalDrainError("affected physical resource kind is unknown")
        state = attrs.get("State", {})
        if helper and not (
            state.get("Status") == "exited"
            and state.get("Running") is False
            and state.get("Paused") is False
            and state.get("Dead") is False
            and type(state.get("Pid")) is int
            and state["Pid"] == 0
            and attrs.get("HostConfig", {}).get("RestartPolicy", {}).get("Name") == "no"
        ):
            raise PhysicalDrainError("affected physical helper is active or unknown")
        exec_ids = attrs.get("ExecIDs")
        if exec_ids is not None and not isinstance(exec_ids, list):
            raise PhysicalDrainError("affected physical exec inventory is unknown")
        services, _commands = _machine_execs(state_parent, labels)
        for exec_id in set(exec_ids or []):
            if not isinstance(exec_id, str) or not re.fullmatch(
                r"[0-9a-f]{64}", exec_id
            ):
                raise PhysicalDrainError("affected physical exec identity is unknown")
            execution = inspect(exec_id)
            if (
                execution is None
                or execution.get("ContainerID") != attrs.get("Id")
                or not (
                    execution.get("Running") is False
                    and type(execution.get("ExitCode")) is int
                    or exec_id in services
                    and execution.get("Running") is True
                    and execution.get("ExitCode") is None
                )
            ):
                raise PhysicalDrainError("affected physical exec is active or unknown")

    journals = 0
    missing_exec_workspaces = set()
    missing_exec_ids = set()
    shell_timeout_finishes: dict[str, datetime] = {}
    shell_timeout_journals: dict[Path, str] = {}
    for family, filename in (
        ("project-machines", "machine.json"),
        ("source-write-operations", "*.json"),
        ("command-operations", "*.json"),
    ):
        root = state_parent / family
        if root.is_symlink():
            raise PhysicalDrainError("physical journal root is unsafe")
        for path in root.glob("*/" + filename):
            if path.is_symlink() or path.parent.is_symlink():
                raise PhysicalDrainError("physical journal path is unsafe")
            value = json.loads(path.read_bytes())
            identity = (
                value.get("binding", {}) if family == "command-operations" else value
            )
            if (
                str(UUID(path.parent.name)) != path.parent.name
                or identity.get("workspace_id") != path.parent.name
            ):
                raise PhysicalDrainError("physical journal identity is unknown")
            if family == "command-operations":
                _terminal_record(value, family, path)
            elif family == "source-write-operations":
                _terminal_record(value, family, path)
                helpers = value.get("helpers")
                if not isinstance(helpers, dict):
                    raise PhysicalDrainError("source helper journal is unknown")
                for name, expected in helpers.items():
                    if name in by_name:
                        _attrs, actual = by_name[name]
                        if not isinstance(expected, dict) or any(
                            actual.get(k) != v for k, v in expected.items()
                        ):
                            raise PhysicalDrainError(
                                "source helper receipt binding changed"
                            )
            else:
                commands, shell_timeouts = _machine_command_exec_ids(
                    value, path, state_parent, client
                )
                if shell_timeouts:
                    if not shell_timeout_journals:
                        _kernel_need(
                            _portable_quiescence_sources() in _SHELL_TIMEOUT_PRODUCERS,
                            "shell timeout producer is unknown",
                        )
                    shell_timeout_finishes[path.parent.name] = max(
                        finished for _exec_id, finished in shell_timeouts
                    )
                    shell_timeout_journals[path] = _digest(value)
                    for exec_id, _finished in shell_timeouts:
                        _kernel_need(
                            inspect(exec_id) is None,
                            "shell timeout exec absence is unconfirmed",
                        )
                        missing_exec_workspaces.add(path.parent.name)
                        missing_exec_ids.add(exec_id)
                for exec_id in commands:
                    execution = inspect(exec_id)
                    if execution is None:
                        missing_exec_workspaces.add(path.parent.name)
                        missing_exec_ids.add(exec_id)
                    else:
                        owner = by_id.get(execution.get("ContainerID"))
                        if (
                            owner is None
                            or owner[1]["omnia.workspace_id"] != path.parent.name
                            or owner[1].get("omnia.resource_kind") != "development"
                            or execution.get("Running") is not False
                            or type(execution.get("ExitCode")) is not int
                        ):
                            raise PhysicalDrainError(
                                "command physical owner or outcome is unknown"
                            )
            journals += 1
    if shell_timeout_journals:
        _require_shell_timeout_no_orphans(client, containers)
    # One complete repeated sample per workspace, not per historical command.
    for workspace_id in sorted(missing_exec_workspaces):
        development = [
            container
            for container in containers
            if container.id in by_id
            and by_id[container.id][1]["omnia.workspace_id"] == workspace_id
            and by_id[container.id][1].get("omnia.resource_kind") == "development"
        ]
        if development:
            _require_current_command_absence(
                state_parent, client, development,
                created_after=shell_timeout_finishes.get(workspace_id),
            )
    for exec_id in missing_exec_ids:
        inspected.pop(exec_id, None)
        if inspect(exec_id) is not None:
            raise PhysicalDrainError("missing command inspection changed")
    # A helper appearing after enumeration invalidates the sample; there is no
    # expiry-as-termination inference and no mutation of foreign resources.
    if {c.id for c in _physical_container_list(client)} != {c.id for c in containers}:
        raise PhysicalDrainError(
            "physical container inventory changed during inspection"
        )
    if _startup_prepare_journals(state_parent) != startup_prepares:
        raise PhysicalDrainError(
            "physical startup preparation changed during inspection"
        )
    if _idle_checkpoint_preview_locks(state_parent) != checkpoint_locks:
        raise PhysicalDrainError("checkpoint preview lock inventory changed")
    _kernel_need(
        all(_digest(_journal(path)) == digest for path, digest in shell_timeout_journals.items()),
        "shell timeout journal changed during inspection",
    )
    return {"affected_containers": len(by_name), "physical_journals": journals}


def require_migrations_drained(root: Path) -> None:
    """Durable exclusion also covers orphan journals and lost asyncio tasks."""
    active = {"preparing", "applying", "reconciling"}
    states = active | {"prepared", "applied", "failed", "stale", "blocked"}
    for path in root.glob("*/migrations/*.json"):
        try:
            if any(item.is_symlink() for item in (path, path.parent, path.parent.parent)):
                raise ValueError("unsafe migration journal")
            if path.stat().st_size > 2 * 1024 * 1024:
                raise ValueError("oversized migration journal")
            value = json.loads(path.read_text(encoding="utf-8"))
            if (
                value["version"] != 1
                or value["project_id"] != path.parent.parent.name
                or str(UUID(value["project_id"])) != value["project_id"]
                or value["operation_id"] != path.stem
                or str(UUID(value["operation_id"])) != path.stem
                or value["state"] not in states
                or type(value["effect_possible"]) is not bool
                or value["effect_possible"]
                or value["state"] in active
            ):
                raise ValueError("unfinished or unknown migration")
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            raise RuntimeError("migration journals are not quiescent") from exc


def _require_configuration_writes_drained(root: Path) -> None:
    locks = root / "locks"
    try:
        if locks.is_symlink():
            raise ValueError("unsafe publication lock directory")
        for path in locks.glob("configuration-*.lock"):
            import fcntl

            project_id = path.stem.removeprefix("configuration-")
            if str(UUID(project_id)) != project_id:
                raise ValueError("invalid publication configuration lock")
            fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
            try:
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                        or info.st_uid != root.stat().st_uid or stat.S_IMODE(info.st_mode) != 0o600):
                    raise ValueError("unsafe publication configuration lock")
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(fd)
    except (OSError, ValueError) as exc:
        raise RuntimeError("publication configuration writes are not quiescent") from exc


def require_publications_drained(root: Path) -> int:
    if not root.parent.is_dir() or root.is_symlink():
        raise RuntimeError("publication storage authority is unavailable")
    _require_configuration_writes_drained(root)
    require_migrations_drained(root)
    count = 0
    for path in root.glob("*/publication.json"):
        try:
            if path.is_symlink() or path.parent.is_symlink():
                raise ValueError("unsafe journal path")
            value = json.loads(path.read_text(encoding="utf-8"))
            if value["project_id"] != path.parent.name:
                raise ValueError("journal identity mismatch")
            history = value["history"]
            if not isinstance(history, list):
                raise ValueError("invalid journal history")
            if history and history[-1]["response"]["phase"] not in {"done", "failed"}:
                raise ValueError("unfinished or unknown publication")
            count += 1
        except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
            # No log bodies/project data are emitted, including malformed JSON.
            raise RuntimeError("publication journals are not quiescent") from exc
    return count


def live_publication_root(*, expected_cwd: Path | None = None) -> Path:
    processes = set()
    for service in ("yleum-orchestrator", "omnia-orchestrator"):
        result = subprocess.run(
            ["systemctl", "show", service, "--property=MainPID", "--value"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode == 0 and result.stdout.strip().isdigit():
            pid = int(result.stdout.strip())
            if pid > 0:
                processes.add(pid)
    if len(processes) != 1:
        raise RuntimeError("expected exactly one live controller process")
    proc = _PROC_ROOT / str(processes.pop())
    if b"yleum_orchestrator" not in (proc / "cmdline").read_bytes():
        raise RuntimeError("controller process identity is unconfirmed")
    cwd = (proc / "cwd").resolve(strict=True)
    if expected_cwd is not None and cwd != expected_cwd.resolve(strict=True):
        raise RuntimeError("controller checkout identity is unconfirmed")
    environment = dict(
        item.decode().split("=", 1)
        for item in (proc / "environ").read_bytes().split(b"\0")
        if b"=" in item
    )
    # Changes affect this read-only helper only, never the live process. Settings
    # resolve the same environment/.env defaults as that controller; no secrets print.
    os.environ.clear()
    os.environ.update(environment)
    os.chdir(cwd)
    sys.path.insert(0, str(Path.cwd() / "src"))
    from yleum_orchestrator.core.config import get_settings

    return Path(get_settings().cell_state_path).parent / "cell-publications"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record-machine-quiescence", metavar="WORKSPACE_UUID")
    args = parser.parse_args()
    try:
        root = live_publication_root()
        count = require_publications_drained(root)
        import docker

        from yleum_orchestrator.core.config import get_settings

        client = docker.DockerClient(base_url=get_settings().docker_host, timeout=10)
        try:
            if args.record_machine_quiescence:
                covered = machine_quiescence(
                    root.parent, client, args.record_machine_quiescence, record=True
                )
                print(
                    json.dumps(
                        {"machine_quiescence_recorded": True, "commands": len(covered)}
                    )
                )
            physical = require_physical_writers_drained(root.parent, client)
        finally:
            client.close()
    except Exception as exc:
        reason = (
            str(exc)
            if isinstance(exc, PhysicalDrainError)
            else "publication_or_physical_unknown"
        )
        print(json.dumps({"publication_drained": False, "reason": reason}))
        raise SystemExit(75) from None
    print(json.dumps({"publication_drained": True, "journals": count, **physical}))
