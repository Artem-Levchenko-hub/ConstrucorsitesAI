"""Technology-neutral guidance used only for an enabled, selected Cell provider."""

import json
import re
from collections.abc import Awaitable, Callable, Mapping
from pathlib import PurePosixPath
from typing import Protocol

from tree_sitter import Node, Parser

from yleum_api.services.max_typescript_source import language
from yleum_api.services.portable_product_source import is_product_file, reachable_product_source

RequestedCapability = tuple[str, str, tuple[str, ...]]
FIRST_USE_TEST_PATH = "tests/first-use.test.mjs"
FIRST_USE_TEST_GAP = (
    f"Register {FIRST_USE_TEST_PATH} in full build. "
    "Call exerciseFirstUse in its Node test for the main user action."
)
PRODUCT_TEST_TASK_GAP = "Portable product requires a declared test task that checks its behavior."
_NEXT_HOME = re.compile(
    r"(?:src/)?(?:app/(?:\([^/]+\)/)*page|pages/index)\.(?:tsx|ts|jsx|js)"
)
_NEXT_LAYOUT = re.compile(r"(?:src/)?app/(?:\([^/]+\)/)*layout\.(?:tsx|ts|jsx|js)")


def has_next_home(files: Mapping[str, str]) -> bool:
    return any(_NEXT_HOME.fullmatch(path) and source.strip() for path, source in files.items())


class PortableGuideExecutor(Protocol):
    @property
    def capabilities(self) -> Mapping[str, object]: ...

    @property
    def snapshot_files(self) -> Callable[[], Awaitable[Mapping[str, str]]]: ...


MAX_COORDINATOR_HANDOFF = (
    "COORDINATOR HANDOFF: Finish the requested source changes and applicable local tests. "
    "For requested UI work, connect the planned screens, navigation and real data/actions; "
    "file presence or a green build alone does not complete that interface. "
    "Handoff requires a clean FAST_CHECK on the latest source. Use build for diagnostics "
    "or when your coding protocol requires an explicit build. Once source is complete, call done. "
    "The server coordinator launches the candidate and owns full build, signed runtime proof "
    "and release checks. Leave those steps to the coordinator. Report the source changes "
    "and checks actually performed."
)


def is_max_stack_guide(guide: str) -> bool:
    return (
        "MAX PLATFORM CORE CONTRACT" in guide
        or guide.startswith("# MAX Mini App generation contract")
    )


_PORTABLE_DIRECT_RUNTIME = """
Run build and runtime_check after the final source write. The controller applies
the checked manifest and migrations before testing the running application.
Run runtime_check before testing migrated data in the signed preview.
runtime_check independently verifies the product HTTP route, signed MAX session,
protected data read, rejected anonymous/bad-cookie access and trusted project
identity. Exercise the requested behavior in the declared product tests.
""".strip()

_PORTABLE_DATA_EVOLUTION = """
Manage your own schema, migrations, roles, settings and bundled extensions in the
dedicated project database. Follow the MAX DATA EVOLUTION POLICY. Project
drizzle/*.sql files are applied transactionally by the controller before
full_build tasks. Add new files and keep applied migrations immutable. Leave
application of these files to the controller. Declare product tests that exercise
the migrated schema. Keep the migration journal and the existing data intact.
An untracked existing database requires explicit migration reconciliation.
""".strip()

PORTABLE_CELL_GUIDE = """
MAX PLATFORM CORE CONTRACT — EXTENSIBLE MAIN STACK
PROJECT CELL: MAX Next.js / React / TypeScript, Node.js 22 and pnpm 9.15.0.
Build the product on this primary stack first. The selected provider supports
public package installation and persistent Linux userland. package.json and lock
files are project-controlled: add compatible libraries as needed. Use auxiliary
tools/processes only when the task needs them; do not replace the whole UI stack.
New pristine projects have .omnia/cell.json with bootstrap/fast/full/start defaults.
For UI work, create src/app/page.tsx and the requested product screens.
For an explicit API-only build, keep the root route technical and implement the
requested API. Declare meaningful tests for the scope requested.
If an older untouched seed lacks the manifest, use the Next commands below first.
Existing projects without this manifest keep their legacy Next.js behavior until
you intentionally migrate them. Do not run legacy pnpm/typecheck assumptions for
a portable project. This capability is provider-enforced, not permission to use
host Docker, host files, devices, privileged flags or other projects' networks.

Default manifest for the Next stack:
{"version":1,"app_config_protocol":1,"tasks":[
 {"name":"install","role":"bootstrap","argv":["pnpm","install","--frozen-lockfile"],"timeout_seconds":900},
 {"name":"typecheck","role":"fast_check","argv":["pnpm","typecheck"],"timeout_seconds":180},
 {"name":"build","role":"full_build","argv":["pnpm","build"],"timeout_seconds":600},
 {"name":"final-test","role":"full_build","argv":["pnpm","test"],"timeout_seconds":300}],
 "services":[{"name":"web","argv":["pnpm","start"],
 "readiness":{"port":3000,"path":"/api/omnia/health","timeout_seconds":120}}],
 "routes":[{"path":"/","service":"web","port":3000}]}

argv is explicit, cwd is relative to /workspace. Use sh -lc explicitly if needed.
The controller runs pnpm build followed by pnpm test for the managed root Next stack.
Leave the standard pipeline in place and implement the requested product tests.
Custom stacks declare their own release tasks.
Preserve an existing database-test opt-in flag so the database suite runs.
Include new product tests in package.json scripts.test alongside the existing suite,
or append node --test tests/<file>.mjs after the package tests.
Database-backed application tests belong in full_build, after the controller applies
project migrations. Declare custom fast_check tests only when they can run without
the project database.
Final tests must preserve production build output. Never run next dev against
.next after next build: it erases the production build. Use a separate distDir
for a test dev server, or test next start on a separate port and terminate it.
For small database features, SQL integration tests remain useful storage/isolation
checks, but cannot substitute for the client-route contract. For requested UI/API
writes, exercise the actual UI payload through the custom route and response mapping,
then write -> read/reload and matching history values. Use the route's real schema,
not a separately invented test payload. Read-only means no writes; API-only means no
extra UI changes. For requested writes, contract tests may use isolated disposable test
records in the project's own local test environment: no external business actions;
never change existing or unrelated data and never truncate the database.
Do not weaken or skip actual persistence/isolation checks.
bash executes in this same machine. Never use a fake
test exit or claim build success without exercising product behavior. Services
are controller-supervised after the checked manifest is applied;
bind HTTP services to 0.0.0.0, not only localhost. Do not daemonize a service argv.
Public HTTP(S)/CONNECT package traffic must honor HTTP_PROXY/HTTPS_PROXY. Raw
outbound sockets, private/metadata/host/platform/cross-cell destinations and Docker
DNS are blocked. No package/language allowlist. Root can install guest userland,
but cannot change the trusted network guard. Installer failures include log tails.
Source, /root caches, system-installed userland and declared named volumes are
retained via checked immutable environment artifacts. /run, /tmp and logs are
ephemeral. Services may declare depends_on and mounts [{"volume":"data",
"target":"/data"}]. One named volume has one guest target. Resource limits are
aggregate; defaults per service: .25 CPU,128 MiB RAM,1 GiB disk admission,64 pids.
RAM/CPU/pids are enforced; disk is admission/snapshot bounded, not a hard quota.
A dedicated project PostgreSQL is reachable at 127.0.0.1 via DATABASE_URL with
development admin access. It is isolated from the managed MAX core PostgreSQL and from
other projects. The platform snapshots and restore-smokes its disk. Database
superuser access does not grant container, host or managed-platform privileges.
A new product database starts empty. Legacy drizzle/0000_max_core.sql and
drizzle/0001_business_core.sql describe the separate trusted core and are skipped
by the product migration controller. Existing schema.ts core exports are compile-time
compatibility definitions, NOT evidence of physical product tables. For own records,
store getMaxUser().id as a text subject without a foreign key to max_users, unless
an explicit product migration creates and maintains a local parent first. Never
copy managed auth/session/CRM secrets or core tables into the product database.
For the seeded MAX Next stack, src/lib/db/index.ts is a platform-owned compatibility
module: preserve db, pool, schema, withMaxUser and MaxUserTx. Never create src/lib/db.ts,
db.tsx, db.d.ts or another sibling that shadows @/lib/db. Keep the original imports
and core declarations in src/lib/db/schema.ts unchanged: maxUsers, maxWebhookEvents,
maxCatalogItems, maxBusinessActions, maxConsents, maxAnalyticsEvents, maxBotOutbox,
maxAuditLog. Append new product imports/tables after that block; do not replace it
with a product-only schema. Managed routes still compile against the core exports.
This does not create those tables or authorize bypassing the product SQL migration rules.
Next.js 15 dynamic route handlers use asynchronous params, for example
DELETE(request: Request, context: { params: Promise<{ id: string }> }); obtain id
with const { id } = await context.params. Do not use synchronous params signatures.
The fast check uses the live product catalog to report simple missing FK prerequisites
without applying SQL. The final PostgreSQL transaction remains authoritative.
Preserve existing data. Restoration adaptation only verifies the copied database
against its current physical schema.
For custom project database features, provide GET /api/yleum-readiness in
src/app/api/yleum-readiness/route.ts. Read actual data through the product's data
layer and return {"ok": true} with HTTP 200. Keep this health read free of writes,
paid calls and other side-effect integrations.

MAX AUTH AND MANAGED INTEGRATIONS ARE A SEPARATE TRUSTED BOUNDARY.
PostgreSQL-backed managed APIs remain in the trusted core. /api/max/* and /api/omnia/* stay
platform-owned, as do /__omnia/* and /auth. Product routes cannot replace them.
The browser uses same-origin authenticated fetch for the existing managed MAX
APIs. Keep MAX Bridge/session initialization for real MAX launches; signed owner
preview is supplied by the platform. Product servers receive trusted
X-Omnia-User-ID, X-Omnia-Project-ID and X-Omnia-Session-Epoch from the gateway,
not a signing key or managed PostgreSQL password. For Next.js product routes,
getMaxUser from @/lib/max/session is preconfigured to read this trusted identity;
use it rather than implementing cookie validation in the product. Never trust a user id in a
request body. Product-owned storage must scope records by the trusted user id.
Generic persisted user actions use GET/POST /api/omnia/actions and GET/PATCH/DELETE
/api/omnia/actions/:id. Prefer createMaxAction/getMaxActions/getMaxAction/updateMaxAction
from the managed SDK. Create requires a stable operationKey retained across unknown
outcomes and renewed for a separate deliberate intent; equal payload alone is not
operation identity. Two-argument createMaxAction supports a normal uncertain retry;
provide an explicit operationKey or newIntent for ambiguous submission lifetimes.
PATCH requires the revision from the original form read in If-Match; a stale baseline
returns412 and must be reconciled, never silently resubmitted with a fresh token.
Missing write preconditions return428; deleted-operation replay returns410. Existing
MAX client source can be read for exact request shapes. Managed integrations use the
reserved browser API, never embedded provider keys. The machine cannot contact managed PostgreSQL.
Use the dedicated DATABASE_URL above for product data. Do not write credential
files or provider secrets, disable auth, forge evidence, fabricate user history
or simulate integrations. Own product data/SQLite/service volumes are allowed;
keep backup/recovery checks honest.

Do not invent loading for static content: render a static welcome/about page
immediately. For real asynchronous loading, keep the attempt's lifetime separate
from its displayed status. Changing an effect dependency runs its cleanup: an
effect guarded by status === idle that sets status to loading while depending on
status cancels its own timer/request and then refuses to restart it. Start the
attempt from a stable identity/query/retry key, or let an effect driven by loading
start work only after that transition. Keep unmount/key-change cleanup and ignore
stale results; do not fix this by disabling cleanup. Test actual React rerenders
and completion so loading reaches success or error, including explicit Retry.

For UI data loading, keep explicit idle/loading/success/error state per resource
and authenticated identity/query key. Automatically fetch only idle resources;
null data plus !loading is not a retry condition. Preserve successful results,
including empty lists, across renders and tab switches. After failure, stop until
an explicit Retry action; each Retry starts one attempt with only one in-flight
request per resource key. Acquire a synchronous in-flight guard inside the shared
loader before the first await or state update (for example, a React useRef);
reject duplicate calls while held. All entry points, including initial load,
Retry, focus and visibility, must use this loader. React loading state alone is
not a lock. Release the guard in finally, including error paths.
Distinguish 401/403 access failures from network/503
temporary failures; never bypass authentication. Reset cached state when the
authenticated identity or query changes, and ignore stale in-flight responses
from the previous key.

Create the requested UI, behavior, navigation and real failure/empty states.
For a first visit, use the absence of real user records to explain the requested
next action, not to fabricate progress or fill a dashboard with empty charts.
Keep explicitly blank, static and API-only requests within their requested scope.
Before editing an existing app, trace its actual entry route through the components
it imports and renders. Connect new UI and actions to that reachable route and
navigation; an unused component does not deliver the feature. Preserve existing
data and behavior outside the requested change. A manifest, starter server,
decorative tabs or bundled core is not the product. The final test must exercise
the actual route/component wiring and requested behavior; testing only an unused
helper or searching source text for feature names is insufficient.
Do not claim deployment, payment or business integrations untested.
Proof invalidation follows observed before/after source, dependency, schema,
manifest and environment digests. Clean commands keep their proof. No
screenshot/see tools are available.
""".strip()


def machine_stack_guide(
    legacy: str,
    capabilities: Mapping[str, object],
    files: Mapping[str, str],
    *,
    new_product: bool = False,
    coordinator_handoff: bool = False,
    preserve_current_database: bool = False,
) -> str:
    if capabilities.get("portable_machine") is True and ".omnia/cell.json" in files:
        parts = [PORTABLE_CELL_GUIDE]
        if not preserve_current_database:
            parts.append(_PORTABLE_DATA_EVOLUTION)
        if not coordinator_handoff:
            parts.append(_PORTABLE_DIRECT_RUNTIME)
        return "\n\n".join(parts)
    return legacy


async def machine_stack_guide_from_executor(
    legacy: str, executor: PortableGuideExecutor, *, new_product: bool = False,
    coordinator_handoff: bool = False, preserve_current_database: bool = False,
) -> str:
    # History is not selection: customized legacy source may have no snapshots.
    files = await executor.snapshot_files()
    return machine_stack_guide(
        legacy, executor.capabilities, files, coordinator_handoff=coordinator_handoff,
        preserve_current_database=preserve_current_database,
    )


def _root_next_test_script(files: Mapping[str, str]) -> str | None:
    try:
        package = json.loads(files.get("package.json", ""))
    except ValueError:
        return None
    if not isinstance(package, dict):
        return None
    dependencies = package.get("dependencies")
    scripts = package.get("scripts")
    if (
        isinstance(dependencies, dict) and "next" in dependencies
        and isinstance(scripts, dict) and scripts.get("build") == "next build"
        and isinstance(test := scripts.get("test"), str) and bool(test.strip())
    ):
        return test
    return None


def _declares_test(task: dict[str, object]) -> bool:
    argv = task.get("argv")
    if not isinstance(argv, list) or not argv:
        return False
    return task.get("role") == "test" or (
        task.get("role") == "full_build" and (
            "test" in str(task.get("name", "")).lower() or argv == ["pnpm", "test"]
            or argv[:2] == ["node", "--test"] or argv[:4] == ["pnpm", "exec", "node", "--test"]
        )
    )


def _runs_first_use_test(argv: list[str]) -> bool:
    if argv[:2] == ["pnpm", "exec"]:
        argv = argv[2:]
    paths = [path.removeprefix("./") for path in argv[2:]]
    return (
        argv[:2] == ["node", "--test"]
        and all(path.startswith("tests/") for path in paths)
        and (FIRST_USE_TEST_PATH in paths or "tests/*.test.mjs" in paths)
    )


def _calls_first_use(body: Node) -> bool:
    if body.type == "statement_block":
        return any(
            _calls_first_use(statement.named_children[0])
            for statement in body.named_children
            if statement.type in {"expression_statement", "return_statement"}
            and statement.named_children
            and (
                statement.type == "return_statement"
                or statement.named_children[0].type == "await_expression"
            )
        )
    if body.type == "await_expression" and body.named_children:
        body = body.named_children[0]
    function = body.child_by_field_name("function")
    return body.type == "call_expression" and function is not None and (
        function.text == b"exerciseFirstUse"
    )


def _has_first_use_test(source: str) -> bool:
    tree = Parser(language(False)).parse(source.encode())
    for statement in tree.root_node.named_children:
        if statement.type != "expression_statement" or not statement.named_children:
            continue
        call = statement.named_children[0]
        function = call.child_by_field_name("function")
        arguments = call.child_by_field_name("arguments")
        # The full build checks this regular Node test using the shipped first-use helper.
        if (
            function is not None and function.text == b"test"
            and arguments is not None and len(arguments.named_children) == 2
            and arguments.named_children[1].type in {"arrow_function", "function_expression"}
            and (body := arguments.named_children[1].child_by_field_name("body")) is not None
            and _calls_first_use(body)
        ):
            return True
    return False


def portable_source_gap(
    files: Mapping[str, str], capabilities: list[RequestedCapability],
    *, implemented_capabilities: Callable[[Mapping[str, str]], frozenset[str]] | None = None,
    require_first_use_test: bool = False,
    require_test_task: bool = True,
) -> str | None:
    try:
        manifest = json.loads(files.get(".omnia/cell.json", ""))
        if not isinstance(manifest, dict) or manifest.get("version") != 1:
            raise ValueError
        tasks = [task for task in manifest.get("tasks", []) if isinstance(task, dict)]
        full_build = [task for task in tasks if task.get("role") == "full_build"]
        release_tasks = full_build or [
            task for task in tasks if task.get("role") in ("build", "test")
        ]
        root_tasks = [
            task for task in release_tasks
            if isinstance(cwd := task.get("cwd", "."), str) and cwd
            and PurePosixPath(cwd).as_posix() == "."
        ]
        test_script = _root_next_test_script(files)
        package_supplies_test = bool(
            manifest.get("app_config_protocol") == 1 and test_script
            and len(root_tasks) == len(release_tasks)
            and all(task.get("argv") == ["pnpm", "build"] for task in root_tasks)
        )
        if require_test_task and not (
            package_supplies_test or any(_declares_test(task) for task in tasks)
        ):
            return PRODUCT_TEST_TASK_GAP
        if require_first_use_test:
            package_tests_first_use = (
                _runs_first_use_test((test_script or "").split())
                and (package_supplies_test or any(
                    task.get("argv") == ["pnpm", "test"] for task in root_tasks
                ))
            )
            if not _has_first_use_test(files.get(FIRST_USE_TEST_PATH, "")) or not (
                package_tests_first_use or any(
                    _runs_first_use_test(argv)
                    for task in root_tasks
                    if isinstance(argv := task.get("argv"), list)
                    and all(isinstance(arg, str) for arg in argv)
                )
            ):
                return FIRST_USE_TEST_GAP
        if not manifest.get("services") or not any(
            route.get("path") == "/" for route in manifest.get("routes", [])
        ):
            return "Portable product needs a declared service and root HTTP route."
    except (ValueError, TypeError, AttributeError):
        return "Write a valid .omnia/cell.json portable manifest before done."

    if any(_NEXT_LAYOUT.fullmatch(path) for path in files) and not has_next_home(files):
        return "MAX Next.js product has no home page. Create src/app/page.tsx."
    if not any(
        is_product_file(path)
        and path not in {"package.json", "pnpm-lock.yaml", "package-lock.json", "SYSTEM_PROMPT.md"}
        and not path.endswith((".md", ".lock", ".json"))
        and len(content.strip()) >= 40
        for path, content in files.items()
    ):
        return "Portable manifest is present but actual product implementation is missing."
    if not capabilities:
        return None
    source = reachable_product_source(files, manifest)
    if source is None:
        # An opaque custom service still needs its declared product tests and
        # runtime proof. It cannot use unrelated files as static evidence.
        return None
    modules, corpus = source
    implemented = implemented_capabilities(modules) if implemented_capabilities else frozenset()
    missing = [
        label
        for key, label, needles in capabilities
        if key not in implemented and not any(word in corpus for word in needles)
    ]
    return (
        "Explicit brief capabilities are still missing: " + ", ".join(missing) if missing else None
    )
