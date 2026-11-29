"""Product-fidelity contract for full MAX Mini App generations.

The MAX runtime scaffold is deliberately buildable before the model starts.  A
green compiler result therefore proves only that the platform substrate still
works; it does not prove that the requested product was built.  This module
turns the user's explicit brief into a small deterministic acceptance checklist
that the native agent must satisfy before ``done`` is accepted.

The checks intentionally stay source/evidence based.  They do not judge taste
or invent requirements: they look only for capabilities the user named.  MAX
preview authentication is different from the generic web-app harness. Visual
review receives a signed MAX preview session; generic persistence/isolation
tools stay advisory and must never turn a clean product into another model loop.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from yleum_api.services.build_plan import max_request_build_plan
from yleum_api.services.max_api_source_contract import max_api_source_gap, next_api_sources
from yleum_api.services.max_stylesheet_contract import disconnected_component_styles_gap
from yleum_api.services.max_typescript_source import next_router_roots

_WIZARD_INFRASTRUCTURE = (
    "Используй готовую обвязку MAX Bridge, серверную проверку initData, "
    "MAX-профиль пользователя и webhook бота из шаблона. "
    "Не добавляй отдельную регистрацию или вход по email."
)
_WIZARD_OWNER_MANAGEMENT_RE = re.compile(
    r"^Управление в Yleum: [^\r\n]*?\.omnia/management\.json[^\r\n]*\r?$",
    re.MULTILINE,
)
_JS_NON_CODE_RE = re.compile(
    r'//[^\r\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|'
    r"'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|"
    r"/(?![/*])(?:\\.|[^/\\\r\n])+/[dgimsuvy]*"
)


def _managed_lead_calls(content: str) -> set[str]:
    """Recognize executed named SDK imports, not comments or illustrative strings.

    This supplements the existing source coverage heuristic; compilation and
    signed runtime proof still establish whether the product actually works.
    """

    def mask(match: re.Match[str]) -> str:
        token = match.group()
        if token in {
            '"@/lib/omnia/integration-client"',
            "'@/lib/omnia/integration-client'",
        }:
            return " __YLEUM_MANAGED_CLIENT__ "
        return " "

    code = _JS_NON_CODE_RE.sub(mask, content)
    code = re.sub(r"(</?[A-Za-z][\w.:-]*(?:\s[^<>]*)?>)[^<>{]*(?=<)", r"\1 ", code)
    called: set[str] = set()
    for imported in re.finditer(
        r"\bimport\s*\{([^}]+)\}\s*from\s+__YLEUM_MANAGED_CLIENT__", code
    ):
        for specifier in imported.group(1).split(","):
            binding = re.fullmatch(
                r"\s*(getYleumLeads|createYleumLead)"
                r"(?:\s+as\s+([A-Za-z_$][\w$]*))?\s*", specifier
            )
            if not binding:
                continue
            name = binding.group(2) or binding.group(1)
            body = re.sub(r"\bimport\s*\{[^}]+\}\s*from\s+__YLEUM_MANAGED_CLIENT__", "", code)
            if re.search(r"\b(?:function|const|let|var)\s+" + re.escape(name) + r"\b", body):
                continue
            # This is deliberately conservative without a JS scope parser:
            # only direct calls may reference the binding outside imports.
            # Parameters/destructuring can shadow it even in a buildable file.
            references = list(re.finditer(r"(?<![\w$])" + re.escape(name) + r"(?![\w$])", body))
            if references and all(
                (match.start() == 0 or body[match.start() - 1] != ".")
                and re.match(r"\s*\(", body[match.end():])
                for match in references
            ):
                called.add(binding.group(1))
    return called


_CAPABILITIES: tuple[tuple[str, str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "workouts",
        "тренировки",
        (r"трениров", r"workout", r"exercise"),
        ("трениров", "workout", "exercise"),
    ),
    (
        "sleep",
        "сон и восстановление",
        (
            r"\bсон\b", r"\bсн(?:а|ом|е|у)\b", r"sleep",
            r"восстановлен\w*\s+(?:после\s+)?(?:трениров|физическ\w*\s+нагруз)",
        ),
        ("сон", "сна", "sleep", "восстановлен"),
    ),
    (
        "nutrition",
        "питание",
        (r"питан", r"рацион", r"калори", r"nutrition", r"meal"),
        ("питан", "рацион", "калори", "nutrition", "meal"),
    ),
    (
        "statistics",
        "статистика и графики",
        (r"статист", r"график", r"динамик", r"chart", r"analytics"),
        ("статист", "график", "динамик", "chart", "analytics"),
    ),
    (
        "history",
        "история действий",
        (r"истори(?:я|и|ю|ей|й|ями|ях)\b", r"history", r"timeline"),
        ("истори", "history", "timeline"),
    ),
    (
        "profile",
        "профиль пользователя",
        (r"профил", r"profile", r"account"),
        ("профил", "profile", "account"),
    ),
    (
        "notifications",
        "уведомления",
        (r"уведом", r"напомин", r"notification", r"reminder"),
        ("уведом", "напомин", "notification", "reminder"),
    ),
    (
        "search",
        "поиск",
        (r"поиск", r"search"),
        ("поиск", "search"),
    ),
    (
        "filters",
        "фильтры",
        (r"фильтр", r"filter"),
        ("фильтр", "filter"),
    ),
    (
        "booking",
        "запись и бронирование",
        (
            r"бронир", r"booking", r"appointment", r"slot",
            r"онлайн[- ]?запис",
            r"запис(?:ь|и|аться)\s+(?:(?:клиент|пациент|посетител)\w*\s+)?"
            r"(?:на|к|в)\s+(?!(?:диск|сервер|носител|экран|страниц|файл|таблиц|"
            r"баз|устройств|памят|буфер|документ|приложени)\w*\b)\w+",
        ),
        ("бронир", "запис", "booking", "appointment", "slot"),
    ),
    (
        "catalog",
        "каталог",
        (r"каталог", r"catalog", r"товар"),
        ("каталог", "catalog", "товар"),
    ),
    (
        "loyalty",
        "лояльность и баллы",
        (r"лояльн", r"балл", r"loyalty", r"reward"),
        ("лояльн", "балл", "loyalty", "reward"),
    ),
)

_AI_PROMPT_RE = re.compile(
    r"(?:\bии\b|искусственн\w* интеллект|ai[- ]?(?:тренер|ассистент|анализ)|"
    r"нейросет|gemini|claude|gpt)",
    re.IGNORECASE,
)
_PERSISTENCE_PROMPT_RE = re.compile(
    r"(?:сохран|истори|профил|трениров|питан|сон|уведом|заказ|запис|бронир|данн)",
    re.IGNORECASE,
)
_MUTATION_PROMPT_RE = re.compile(
    r"(?:добав|созда|сохран|запис|отмет|измен|редакт|удал|внес|логир|трек|"
    r"уч[её]т|вести|оформ|брони|заказ|оплат|отправ|зафикс|"
    r"\b(?:add|create|save|edit|update|delete|track|log|record|submit|book|order|pay)\b)",
    re.IGNORECASE,
)
_ASYNC_STATES_PROMPT_RE = re.compile(
    r"(?:loading|empty|error|retry|загрузк|пуст\w*|ошибк|повтор)",
    re.IGNORECASE,
)

_PRODUCT_SUFFIXES = (".ts", ".tsx", ".css")
_NON_PRODUCT_PATHS = {
    "src/app/layout.tsx",
    "src/app/globals.css",
    "src/lib/omnia/max-config.ts",
    "src/components/MaxAppProvider.tsx",
    "src/components/YleumCompliance.tsx",
    "src/lib/omnia/integration-client.ts",
}
_MANAGED_DB_PATHS = {
    "src/lib/db/index.ts",
    "src/lib/db/schema.ts",
    "src/app/api/max/session/route.ts",
    "src/app/api/max/webhook/route.ts",
    "src/app/api/omnia/actions/route.ts",
    "src/app/api/omnia/actions/[id]/route.ts",
    "src/app/api/omnia/consents/route.ts",
    "src/app/api/omnia/events/route.ts",
    "src/app/api/omnia/preview-session/route.ts",
}


def _is_managed_max_backend_path(path: str) -> bool:
    """Return whether Yleum, rather than generated product code, owns a path."""

    return (
        path in _MANAGED_DB_PATHS
        or path.startswith("src/app/api/max/")
        or path.startswith("src/app/api/omnia/")
    )

_FAKE_USER_DATA_RE = re.compile(
    r"(?:\b(?:demo|mock|fake|sample|fixture|placeholder|seed(?:ed)?)"
    r"[-_\s]*(?:data|dataset|records?|state|profile|history|workouts?|meals?|metrics?)\b|"
    r"\b(?:data|dataset|records?|state|profile|history|workouts?|meals?|metrics?)"
    r"[-_\s]*(?:demo|mock|fake|sample|fixture|placeholder|seed(?:ed)?)\b|"
    r"(?:демо|тестов|фиктивн|примерн|заглушк)\w*[-_\s]*"
    r"(?:данн|набор|профил|истори|трениров|питан|метрик)\w*)",
    re.IGNORECASE,
)

# Strongly user-owned state names. Immutable domain references (for example,
# REFERENCE_EXERCISES) deliberately stay outside this list: a technique catalog
# may be static, but the current user's meals/readiness/history may not be.
_CONST_LITERAL_RE = re.compile(
    r"\b(?:export\s+)?const\s+(?P<name>[A-Z_$][A-Z0-9_$]*)"
    r"\b[^\n=]*=\s*(?!\[\s*\]|\{\s*\})(?:\[|\{|[-+]?\d|[\"'`])",
    re.IGNORECASE,
)
_USER_STATE_NAMES = frozenset(
    {
        "workout",
        "workouts",
        "recentworkouts",
        "workouthistory",
        "meal",
        "meals",
        "mealtoday",
        "mealstoday",
        "readiness",
        "readinesscurrent",
        "weekload",
        "userprofile",
        "currentuser",
        "personalstats",
        "progressdata",
        "sleepdata",
        "nutritiondata",
        "activitydata",
        "dashboarddata",
        "historydata",
        "history",
        "profile",
        "progress",
        "stats",
        "metrics",
        "sessions",
        "activities",
        "usermetrics",
        "usersessions",
    }
)
_REFERENCE_CATALOG_PATH_RE = re.compile(
    r"(?:^|[/_.-])(?:reference|catalog|taxonomy|library)(?:[/_.-]|$)", re.IGNORECASE
)
_EXPLICIT_REFERENCE_PATH_RE = re.compile(
    r"(?:^|[/_.-])(?:reference|taxonomy|library)(?:[/_.-]|$)", re.IGNORECASE
)
_REFERENCE_CATALOG_DECL_RE = re.compile(
    r"\bconst\s+(?:REFERENCE_[A-Z0-9_]+|[A-Z0-9_]+_(?:CATALOG|TAXONOMY|LIBRARY))\b",
    re.IGNORECASE,
)
_DIRECT_DB_RE = re.compile(
    r"(?:@/lib/db|drizzle-orm|(?:from\s+|import\s*\(|require\s*\()\s*[\"'](?:pg|postgres)[\"'])",
    re.IGNORECASE,
)


def _direct_db_product_paths(files: Mapping[str, str]) -> dict[str, str]:
    return {
        path: content
        for path, content in files.items()
        if path.startswith("src/")
        and path.endswith((".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"))
        and not _is_managed_max_backend_path(path)
        and _DIRECT_DB_RE.search(content)
    }


def _unsafe_direct_db_paths(files: Mapping[str, str]) -> list[str]:
    """Reject raw product DB access until isolation is enforced below app code.

    A source scan cannot prove that every query is tied to the authenticated MAX
    user: unrelated ``requireMaxUser``/``user.id`` text can satisfy a regex while
    a query remains unscoped.  Product persistence therefore stays on the managed
    API boundary until the runtime provides DB-enforced row isolation.
    """

    return sorted(_direct_db_product_paths(files))


def unsafe_max_backend_paths(files: Mapping[str, str]) -> list[str]:
    """Public, deterministic gate used by both native and text agent loops."""
    return _unsafe_direct_db_paths(files)


def _is_product_source(path: str) -> bool:
    return (
        path.startswith("src/")
        and path.endswith(_PRODUCT_SUFFIXES)
        and path not in _NON_PRODUCT_PATHS
        and path not in _MANAGED_DB_PATHS
        and not path.startswith("src/lib/max/")
        and not path.startswith("src/lib/omnia/")
        and not path.startswith("src/app/api/max/")
        and not path.startswith("src/app/api/omnia/")
        and "/legal/" not in path
        and "/support/" not in path
    )


def _fake_user_data_paths(files: Mapping[str, str]) -> list[str]:
    def has_hardcoded_user_state(content: str) -> bool:
        return any(
            match.group("name").replace("_", "").replace("$", "").lower() in _USER_STATE_NAMES
            for match in _CONST_LITERAL_RE.finditer(content)
        )

    hits: list[str] = []
    for path, content in files.items():
        if not _is_product_source(path):
            continue
        is_reference_catalog = bool(
            _EXPLICIT_REFERENCE_PATH_RE.search(path)
            or (
                _REFERENCE_CATALOG_PATH_RE.search(path)
                and _REFERENCE_CATALOG_DECL_RE.search(content)
            )
        )
        if not is_reference_catalog and (
            has_hardcoded_user_state(content) or _FAKE_USER_DATA_RE.search(content)
        ):
            hits.append(path)
    return sorted(hits)


_EXCLUSION_PREFIX = (
    r"\b(?:без|without|no|никак\w*|не\s+(?!только\b)(?:нуж\w*|добав\w*|дела\w*|"
    r"показыв\w*|требу\w*|превращ\w*|реализ\w*|созда\w*|выдум\w*|придум\w*|"
    r"трог\w*|меня\w*|включ\w*|сохран\w*|запис\w*|хран\w*|отправ\w*)|"
    r"do\s+not|don['’]t|avoid)\b"
)
_REQUEST_CLAUSE_SEPARATOR = re.compile(
    r"[.!?;\n]|\b(?:but|но|зато)\b|,\s*(?:(?:and|и)\s+)?"
    r"(?=(?:add|include|enable|create|добавь|добавьте|включи|сделай|реализуй)\b)",
    re.IGNORECASE,
)
_KEEP_UNCHANGED = re.compile(
    r"^\s*(?:keep|leave)\b.*\bunchanged\b|^\s*остав\w*\b.*\bбез\s+изменений\b",
    re.IGNORECASE,
)


def _product_request_text(prompt: str) -> str:
    if prompt.startswith("Задание MAX\n"):
        idea, separator, parameters = prompt.removeprefix("Задание MAX\n").rpartition(
            "\n\nНазвание продукта: "
        )
        if separator and re.search(r"(?m)^Сценари(?:й|и): ", parameters):
            # Module availability, exclusions, the app name and support address are
            # configuration. Only explicit product choices can add required actions.
            requests = re.findall(
                r"(?m)^(?:Сценари(?:й|и)|Главное действие пользователя|Нужные возможности): "
                r"([^\n]*(?:\n  [^\n]*)*)", parameters,
            )
            return "\n".join([idea, *(item.replace("\n  ", "\n") for item in requests)])
    return _WIZARD_OWNER_MANAGEMENT_RE.sub("", prompt.replace(_WIZARD_INFRASTRUCTURE, ""))


def positive_request_clauses(prompt: str) -> tuple[str, ...]:
    text = _without_excluded_lists(_product_request_text(prompt))
    return tuple(
        re.split(_EXCLUSION_PREFIX, clause, maxsplit=1, flags=re.IGNORECASE)[0]
        for clause in _REQUEST_CLAUSE_SEPARATOR.split(text)
        if not _KEEP_UNCHANGED.search(clause)
    )


def positive_request_scope(prompt: str) -> str:
    """Keep requested clauses and trim explicit exclusions at their lexical boundary."""
    return " ".join(positive_request_clauses(prompt))


def _without_excluded_lists(prompt: str) -> str:
    """Keep explicit negative headings attached to their Markdown list items."""
    result = []
    excluded_list = False
    for line in prompt.splitlines():
        if excluded_list and not line.strip():
            result.append(line)
            continue
        if excluded_list and re.match(r"^\s*(?:[-*•]|\d+[.)])\s+", line):
            continue
        excluded_list = bool(
            line.rstrip().endswith(":")
            and re.match(r"\s*(?:#{1,6}\s+)?" + _EXCLUSION_PREFIX, line, re.IGNORECASE)
        )
        result.append(line)
    return "\n".join(result)


def _explicit_capability_mentions(prompt: str, pattern: str) -> bool:
    # Match word beginnings, not arbitrary substrings: демонстрационные and
    # интеграционные are not requests for рацион (nutrition).
    for match in re.finditer(r"\b(?:" + pattern + r")\w*", prompt, re.IGNORECASE):
        before = re.split(
            r"[.!?;\n]|\b(?:но|зато|but)\b|,\s*(?=(?:нужен|нужна|нужны|нужно|"
            r"добавь|добавьте|сделай|реализуй|покажи|add|include)\b)",
            prompt[:match.start()], flags=re.IGNORECASE,
        )[-1]
        after = re.split(r"[.!?;,\n]", prompt[match.end():], maxsplit=1)[0]
        # Deliberately narrow negation handling: no inferred requirements from
        # explicit exclusions. A later positive mention can still request it.
        negated_before = re.search(
            _EXCLUSION_PREFIX + r"[^.!?;\n]*$",
            before, re.IGNORECASE,
        )
        negated_after = re.match(
            r"\s+(?:не\s+(?:нуж\w*|требу\w*)|is\s+not\s+required)\b",
            after, re.IGNORECASE,
        )
        if not negated_before and not negated_after:
            return True
    return False


def requested_max_capabilities(prompt: str) -> list[tuple[str, str, tuple[str, ...]]]:
    """Return only explicitly named product capabilities, in stable order."""

    # The wizard asks every app to preserve MAX identity infrastructure. That
    # platform instruction must not invent a visible product profile screen.
    prompt = _without_excluded_lists(_product_request_text(prompt))
    found: list[tuple[str, str, tuple[str, ...]]] = []
    for key, label, prompt_patterns, source_needles in _CAPABILITIES:
        if any(_explicit_capability_mentions(prompt, pattern) for pattern in prompt_patterns):
            found.append((key, label, source_needles))
    return found


_API_MODE = r"(?:api[- ]only|backend[- ]only|only\s+api|api\s+only|только\s+api)"
_API_REQUEST_VERB = (
    r"(?:(?:мне\s+)?(?:нужен|нужно|нужна|создай|сделай|реализуй|разработай|"
    r"implement|build|create|sort|i\s+need)\s+(?:an?\s+)?)"
)
_API_ONLY_RE = re.compile(r"^(?:" + _API_REQUEST_VERB + r")?" + _API_MODE + r"\b", re.I)
_QUOTED_API_REQUEST = re.compile(
    r"(^|[.!?;\n]\s*)(" + _API_REQUEST_VERB + r")[\"«“‘'`](" + _API_MODE + r")[\"»”’'`]",
    re.I,
)
_API_MODE_REJECTION = re.compile(
    r"^\s*(?:[—–:-]\s*)?(?:не\s+(?:нужен|нужна|нужны|нужно|хочу|требуется)|"
    r"is\s+not\s+(?:needed|required)|not\s+(?:needed|required))"
    r"(?:\s+(?:совсем|вообще))?\s*(?=[:,;]|$)", re.I,
)


def _unquoted_api_request(prompt: str) -> str:
    # Unquote an explicit requested mode, while masking quoted UI copy/examples.
    prompt = re.sub(
        r"(?P<fence>```|~~~).*?(?:(?P=fence)|\Z)",
        lambda match: "".join("\n" if char == "\n" else " " for char in match[0]),
        prompt, flags=re.S,
    )
    prompt = _QUOTED_API_REQUEST.sub(r"\1\2\3", prompt)
    pairs = {'"': '"', "'": "'", "«": "»", "“": "”", "‘": "’", "`": "`"}
    result, closing = [], ""
    for index, char in enumerate(prompt):
        if closing:
            if char in {closing, "\n"}:
                closing = ""
            result.append("\n" if char == "\n" else " ")
        elif char in pairs and not (char == "'" and index > 0 and prompt[index - 1].isalpha()):
            closing = pairs[char]
            result.append(" ")
        else:
            result.append(char)
    return "".join(result)


def is_api_only_request(prompt: str) -> bool:
    request = _product_request_text(prompt)
    # The wizard's owner description is data, separate from names and metadata.
    request = re.sub(r"(?m)^Что должно делать приложение:\s*", "", request)
    request = _unquoted_api_request(request)
    if re.search(r"(?:не\s+только\s+api|not\s+only\s+api)", request, re.I):
        return False
    for clause in re.split(r"[.!?;\n]", request):
        value = clause.strip()
        scope = _API_ONLY_RE.match(value)
        if scope and not _API_MODE_REJECTION.match(value[scope.end():]):
            return True
    return False


_PRODUCT_EXPERIENCE_GUIDANCE = (
    "- Implement the owner's complete requested journeys and applicable prepared screen plan. "
    "Keep requested views, transitions and available actions usable; a working first screen "
    "is not completion of a multi-screen request. Do not invent screens for a deliberately "
    "blank, static or API-only scope.",
    "- Design the first visit with no personal data as a finished product state: a specific "
    "composition, clear visual hierarchy, purposeful type/color/spacing roles and the next "
    "permitted action. Keep this product-led direction coherent across the requested views, "
    "rather than falling back to an unrelated template, an unstyled form or library defaults. "
    "Owner-specified content and visual choices remain authoritative.",
    "- Separate missing user context, missing owner tariff/provider setup, and verified paid "
    "entitlement. Missing tariffs or an unavailable provider must not automatically replace "
    "the entire requested interface/navigation with a paywall or setup notice. Keep useful "
    "requested onboarding, context and existing-data views within their allowed access scope; "
    "explain the unavailable operation where it belongs. A subscription business model or "
    "primary 'Buy a subscription' CTA alone does not prohibit other requested navigation "
    "or completing the user's initial context before payment. An app-wide restriction "
    "requires an explicit owner condition or a verified existing server contract; do not "
    "invent that boundary from the subscription mention. Keep the purchase visually dominant "
    "when it is the owner's primary action, without making an unavailable tariff choice "
    "the only permitted step. Honor an explicit owner-wide access "
    "restriction. Paid operations must remain server-enforced; do not grant paid access from "
    "order creation, a redirect, client state or a UI-only check. Do not invent prices, plans, "
    "entitlements, records or provider success.",
)


def build_max_product_contract(
    prompt: str, *, portable: bool = False, coordinator_handoff: bool = False,
) -> str:
    """Human/model-readable checklist appended to a full MAX build task."""

    if is_api_only_request(prompt):
        return (
            "MAX API-ONLY PRODUCT ACCEPTANCE: implement the requested product API routes and "
            "exercise their actual request/response and authorization contracts. Keep a technical "
            "root route for service readiness. Use the existing MAX authorization boundary and "
            "leave product UI outside this scope. Follow the current mode's completion checks."
        )
    capabilities = requested_max_capabilities(prompt)
    if portable:
        completion = "" if coordinator_handoff else " Pass build and signed runtime_check."
        contract = (
            "PORTABLE MAX PRODUCT ACCEPTANCE: implement the complete requested product, "
            f"and declare real build/test/service commands.{completion} "
            "Do not fabricate user data or integration success. Explicit brief coverage: "
            + ", ".join(label for _key, label, _needles in capabilities)
        )
        return "\n".join((contract, *_PRODUCT_EXPERIENCE_GUIDANCE))
    lines = [
        "MAX PRODUCT ACCEPTANCE CONTRACT (done is rejected until this is true):",
        "- No product home page or visual template exists initially. Create "
        "src/app/page.tsx, product styling, screens and navigation from scratch.",
        "- Build a coherent mobile product with domain components/routes and real actions. "
        "For a multi-feature brief, one giant page.tsx with decorative tabs is insufficient.",
        "- Every button must execute a real state change or persisted request. No decorative "
        "controls, fake timers, TODOs, simulated success or claimed integrations.",
        "- Never fabricate the current user's history, profile, progress, workouts, meals or "
        "metrics with demo/mock/test constants. Load user-owned state with getMaxActions; when "
        "it is empty, show an honest empty/onboarding state. Static immutable reference "
        "catalogs are allowed only when they are not presented as the user's activity.",
        "- Use createMaxAction for persisted MAX user activity and getMaxActions to read it "
        "(page long histories with getMaxActions({ limit, cursor }) when needed). Never "
        "store a provider key in source code or expose it to the browser.",
        "- For CRM requests use createYleumLead/getYleumLeads from the same managed "
        "integration client. CRM requests and their scoped list are already persisted; "
        "do not create a duplicate activity just to satisfy the persistence contract.",
        "- The reserved /api/max and /api/omnia routes remain platform-owned. Custom "
        "product APIs may authenticate with requireMaxUser(), but must not import the raw "
        "project DB/Drizzle/pg client. Persist user state only through the managed "
        "integration client, which enforces MAX identity outside generated product code.",
        "- If the brief asks for AI, call requestYleumAI from "
        "@/lib/omnia/integration-client. It reaches the managed Google model server-side; "
        "the exact shape is `const { answer } = await requestYleumAI({ message, "
        "instructions, context })`. setTimeout/random/static text is not AI.",
    ]
    lines.extend(_PRODUCT_EXPERIENCE_GUIDANCE)
    if not coordinator_handoff:
        lines.append(
            "- After implementation: run a clean build, runtime_check the finished home screen "
            "through the signed MAX preview and fix real runtime failures. "
            "Do not retry incompatible generic probe/verify_isolation."
        )
    if capabilities:
        lines.append("- Explicit brief coverage (each needs visible UI and behaviour):")
        lines.extend(f"  - {label}" for _key, label, _needles in capabilities)
    if _ASYNC_STATES_PROMPT_RE.search(prompt):
        lines.append("  - loading, empty, error/retry and success states named in the brief")
    return "\n".join(lines)


def normalize_max_globals_css(css: str) -> str:
    """Normalize generated styles for the MAX template's Tailwind v4 compiler.

    Tailwind expands ``@import "tailwindcss"`` into hundreds of rules.  A font
    import placed immediately after it therefore becomes an illegal late import
    only in the real Next/Turbopack compiler; ``tsc --noEmit`` cannot see it.
    Keeping external imports first is deterministic and does not alter the
    model-owned product styles. Legacy v3 directives silently produce no utility
    rules with the v4 PostCSS plugin, so replace them with its package import.
    """

    lines = css.splitlines()
    legacy_directives: set[int] = set()
    in_comment = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if in_comment:
            if "*/" in stripped:
                in_comment = False
            continue
        if stripped.startswith("/*"):
            in_comment = "*/" not in stripped
            continue
        if re.fullmatch(r"@tailwind\s+(?:base|components|utilities)\s*;", stripped):
            legacy_directives.add(index)
    if legacy_directives:
        lines = [line for index, line in enumerate(lines) if index not in legacy_directives]
        if not any(
            re.match(r"@import\s+(['\"])tailwindcss\1(?:\s|;)", line.strip())
            for line in lines
        ):
            lines.append('@import "tailwindcss";')
    imports = [line for line in lines if line.strip().lower().startswith("@import ")]
    if not imports:
        return css

    ordered_imports = sorted(
        imports,
        key=lambda line: 1 if "tailwindcss" in line.lower() else 0,
    )
    import_order_is_safe = imports == ordered_imports
    import_location_is_safe = True
    seen_rule = False
    in_comment = False
    for line in lines:
        stripped = line.strip()
        if in_comment:
            if "*/" in stripped:
                in_comment = False
            continue
        if stripped.startswith("/*"):
            in_comment = "*/" not in stripped
            continue
        if not stripped or stripped.lower().startswith("@charset "):
            continue
        if stripped.lower().startswith("@import "):
            if seen_rule:
                import_location_is_safe = False
            continue
        seen_rule = True

    if import_order_is_safe and import_location_is_safe and not legacy_directives:
        return css

    charsets = [line for line in lines if line.strip().lower().startswith("@charset ")]
    body = [
        line for line in lines if not line.strip().lower().startswith(("@charset ", "@import "))
    ]
    while body and not body[0].strip():
        body.pop(0)

    normalized = "\n".join([*charsets, *ordered_imports, "", *body]).rstrip()
    return normalized + ("\n" if css.endswith("\n") else "")


def max_source_completion_gap(
    prompt: str,
    files: Mapping[str, str],
    *,
    portable: bool = False,
    primary_action_only: bool = False,
    allow_unconfirmed_preview: bool = False,
) -> str | None:
    """Return a source/product gap independently of runtime proof infrastructure.

    Keeping this separate lets the caller decide whether another model segment
    could materially improve the product.  A failed screenshot/login harness is
    not a source gap and therefore never authorises another paid segment.
    """

    prompt = _product_request_text(prompt)
    api_only = is_api_only_request(prompt)
    from yleum_api.services.max_management_generation import (
        management_implemented_capabilities,
        management_source_gap,
    )

    # Legacy apps host the platform tables themselves. Portable apps use the
    # separate trusted core; their schema.ts exports are compatibility types,
    # and the product migration controller deliberately skips core 0000/0001.
    # Requiring those files here sends an otherwise valid portable draft back
    # to the model for a repair that cannot affect its actual product database.
    if not portable:
        from yleum_api.services.max_starter_artifacts import starter_artifact_gap

        starter_gap = starter_artifact_gap(files)
        if starter_gap:
            return starter_gap
    management_gap = management_source_gap(files)
    if management_gap:
        return management_gap

    build_plan = max_request_build_plan(prompt)
    api_sources = next_api_sources(files) if api_only or not build_plan.is_empty else ()
    plan_gap = max_api_source_gap(files, api_sources, build_plan)
    if plan_gap:
        return plan_gap
    if api_only and (not portable or next_router_roots(files)) and not api_sources:
        return "Implement the requested product API route before done."

    if portable and primary_action_only and allow_unconfirmed_preview and not api_only:
        from yleum_api.services.portable_cell_contract import portable_source_gap

        return portable_source_gap(files, [], require_test_task=False)

    stylesheet_gap = disconnected_component_styles_gap(
        files, (path for path in files if path.endswith(".tsx") and _is_product_source(path)),
    )
    if stylesheet_gap:
        return stylesheet_gap

    capabilities = [] if api_only else requested_max_capabilities(prompt)
    collection_operations = frozenset(
        operation for operation, requested in (
            ("filter", any(key == "filters" for key, _, _ in capabilities)),
            ("sort", not api_only and _explicit_capability_mentions(
                _without_excluded_lists(prompt), r"сортиров|sort",
            )),
        ) if requested
    )
    if collection_operations:
        from yleum_api.services.max_visible_filter_contract import unused_visible_filter_gap

        visible_filter_gap = unused_visible_filter_gap(
            prompt, files, operations=collection_operations,
        )
        if visible_filter_gap:
            return visible_filter_gap

    if portable:
        from yleum_api.services.portable_cell_contract import portable_source_gap

        if primary_action_only and not api_only:
            return portable_source_gap(files, [], require_first_use_test=True)

        def implemented_capabilities(modules: Mapping[str, str]) -> frozenset[str]:
            managed_capabilities = management_implemented_capabilities(files)
            if any("getYleumLeads" in _managed_lead_calls(content) for content in modules.values()):
                return managed_capabilities | {"history"}
            return managed_capabilities

        return portable_source_gap(
            files,
            capabilities,
            implemented_capabilities=implemented_capabilities,
        )
    page = files.get("src/app/page.tsx", "")
    if not page:
        return (
            "MAX product has no home page. Create src/app/page.tsx with the actual "
            "requested product before done."
        )
    if "max-generation-canvas" in page:
        return (
            "MAX product still contains the retired generation canvas. Replace "
            "src/app/page.tsx with the actual requested product before done."
        )

    product_sources = {path: content for path, content in files.items() if _is_product_source(path)}
    corpus = "\n".join(content.lower() for content in product_sources.values())
    lead_calls: set[str] = set().union(
        *(_managed_lead_calls(content) for content in product_sources.values())
    )
    unsafe_product_db_paths = _unsafe_direct_db_paths(files)
    if unsafe_product_db_paths:
        return (
            "Direct project DB access is unavailable until DB-enforced MAX-user row "
            "isolation exists. Unsafe files: "
            + ", ".join(sorted(unsafe_product_db_paths))
            + ". Use createMaxAction/getMaxActions from the managed integration client; "
            "a requireMaxUser/user.id string check is not a security boundary."
        )
    fake_user_data_paths = _fake_user_data_paths(files)
    if fake_user_data_paths:
        return (
            "Product ships demo/test or hardcoded personal user data in: "
            + ", ".join(fake_user_data_paths)
            + ". Remove fabricated history/profile/progress/workouts/meals/metrics, load "
            "user-scoped state with getMaxActions and render an honest empty/onboarding "
            "state. Immutable reference catalogs are allowed only when clearly separate "
            "from the user's activity."
        )
    if api_only:
        return None
    missing = [
        label
        for key, label, needles in capabilities
        if not any(needle in corpus for needle in needles)
        and not (key == "history" and "getYleumLeads" in lead_calls)
    ]
    if missing:
        return "Explicit brief capabilities are still missing: " + ", ".join(missing) + "."

    product_files = [
        path
        for path, content in files.items()
        if path.startswith("src/")
        and path.endswith((".ts", ".tsx"))
        and path not in _NON_PRODUCT_PATHS
        and not path.startswith("src/lib/max/")
        and not path.startswith("src/app/api/max/")
        and not path.startswith("src/app/api/omnia/")
        and "/legal/" not in path
        and "/support/" not in path
        and len(content.strip()) >= 180
    ]
    minimum_files = 4 if len(capabilities) >= 4 else 2
    if len(product_files) < minimum_files:
        return (
            f"Product breadth is too thin ({len(product_files)}/{minimum_files} meaningful "
            "product files). Split the domain into real screens/components/API behaviour; "
            "do not ship a cosmetic single-page patch."
        )

    positive_scope = positive_request_scope(prompt)
    if _AI_PROMPT_RE.search(positive_scope):
        # Принимаем оба имени: приложения, собранные до переименования, вызывают
        # requestOmniaAI — он остался синонимом и работает.
        if "requestyleumai" not in corpus and "requestomniaai" not in corpus:
            return (
                "The brief requests real AI, but the product does not call requestYleumAI. "
                "Use the managed server-side Google AI primitive; do not simulate analysis."
            )
        if re.search(r"settimeout\s*\([^)]*(?:analy|анализ|coach|тренер)", corpus, re.DOTALL):
            return "A timer is still simulating AI work. Replace it with requestYleumAI."

    if _PERSISTENCE_PROMPT_RE.search(positive_scope):
        managed_read = bool(re.search(r"\bgetmaxactions\s*\(", corpus)) or (
            "getYleumLeads" in lead_calls
        )
        managed_write = bool(re.search(r"\bcreatemaxaction\s*\(", corpus)) or (
            "createYleumLead" in lead_calls
        )
        missing_persistence: list[str] = []
        if not managed_read:
            missing_persistence.append("authenticated read")
        if _MUTATION_PROMPT_RE.search(positive_scope) and not managed_write:
            missing_persistence.append("authenticated write")
        if missing_persistence:
            return (
                "The brief requires user data/history, but the product does not complete "
                "an authenticated persistence loop. Missing: "
                + ", ".join(missing_persistence)
                + ". Use createMaxAction/getMaxActions, or "
                "createYleumLead/getYleumLeads for CRM requests. Render "
                "loading/empty/error/success states; scaffold definitions do not count."
            )

    if _ASYNC_STATES_PROMPT_RE.search(prompt):
        state_groups = (
            ("loading", "загруз"),
            ("empty", "пуст"),
            ("error", "ошиб"),
            ("retry", "повтор"),
        )
        absent_states = [
            english
            for english, russian in state_groups
            if english not in corpus and russian not in corpus
        ]
        if absent_states:
            return "Named async states are missing from the UI: " + ", ".join(absent_states) + "."

    return None


def max_completion_gap(
    prompt: str,
    files: Mapping[str, str],
    evidence: Mapping[str, int],
    *,
    portable: bool = False,
) -> str | None:
    """Return the actionable product/runtime gap for the native MAX agent.

    A clean build is still enforced by the native loop's fact gate. The MAX-safe
    evidence is ``runtime_check`` using a signed preview session.
    Generic ``probe`` and ``verify_isolation`` require a normal web login and are
    intentionally not blocking for MAX.
    """

    source_gap = max_source_completion_gap(prompt, files, portable=portable)
    if source_gap:
        return source_gap
    if evidence.get("runtime_check_after_write", 0) < 1:
        return "Run runtime_check on the finished product after the last source write."
    return None


__all__ = [
    "build_max_product_contract",
    "max_completion_gap",
    "max_source_completion_gap",
    "normalize_max_globals_css",
    "requested_max_capabilities",
    "unsafe_max_backend_paths",
]
