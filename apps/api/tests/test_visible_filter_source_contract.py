"""Reduced regression for accepted Fitness run 222be365, not its full source.

The real QA receipt established the unreferenced setter and zero-match script.
These tests retain that failure without private application data or provider calls.
"""
from __future__ import annotations

import json

import pytest

from yleum_api.services.max_generation_contract import max_source_completion_gap

PROMPT = "Добавь видимые кнопки фильтра: Все / До 30 минут / Больше 30 минут."
PAGE = '''"use client";
import { useState } from "react";
export default function Page({workouts}: {workouts: {id:string;duration:number}[]}) {
  const [filter, setFilter] = useState<"all" | "short" | "long">("all");
  const shown = workouts.filter(w => filter === "all" ||
    (filter === "short" ? w.duration <= 30 : w.duration > 30));
  return <main>{shown.map(w => <article key={w.id}>{w.duration}</article>)}</main>;
}'''


def candidate(page: str = PAGE) -> dict[str, str]:
    return {
        ".omnia/cell.json": json.dumps({
            "version": 1,
            "tasks": [{"name": "final-test", "role": "full_build", "argv": ["pnpm", "test"]}],
            "services": [{"name": "web", "argv": ["pnpm", "start"]}],
            "routes": [{"path": "/", "service": "web", "port": 3000}],
        }),
        "src/app/page.tsx": page,
    }


def test_zero_match_script_cannot_supply_controls_to_accepted_root() -> None:
    files = candidate()
    search = "{workouts.length === 0 && !loading && !error ? ("
    replacement = '<button onClick={() => setFilter("all")}>Все</button>'
    assert search not in files["src/app/page.tsx"]
    # Equivalent of String.replace in the reported helper: no mutation, no error.
    files["src/app/page.tsx"] = files["src/app/page.tsx"].replace(search, replacement, 1)
    files["patch.js"] = (
        "const inserted = 'Все / До 30 минут / Больше 30 минут; setFilter(all)';\n"
        "console.log('Patch applied successfully');"
    )
    gap = max_source_completion_gap(PROMPT, files, portable=True)
    assert gap is not None and "setFilter" in gap and "src/app/page.tsx" in gap


@pytest.mark.parametrize("primary_action_only", [False, True])
def test_unused_filter_setter_is_not_a_source_completion(primary_action_only: bool) -> None:
    gap = max_source_completion_gap(
        PROMPT, candidate(), portable=True, primary_action_only=primary_action_only,
    )
    assert gap is not None and "setFilter" in gap


def test_first_preview_can_handoff_source_with_an_unconnected_filter() -> None:
    assert max_source_completion_gap(
        PROMPT, candidate(), portable=True, primary_action_only=True,
        allow_unconfirmed_preview=True,
    ) is None


@pytest.mark.parametrize("handler", [
    '<button onClick={() => setFilter("short")}>До 30 минут</button>',
    '<FilterControls onChange={setFilter}/>',
    'const change = setFilter; '
    'return <button onClick={() => change("short")}>До 30 минут</button>;',
    'const info = `value ${setFilter("short")}`;',
    '// setFilter is referenced here; conservative source analysis stays unknown',
    'const explanation = "setFilter";',
])
def test_any_other_setter_reference_is_unknown_not_a_false_rejection(handler: str) -> None:
    page = PAGE.replace("return <main>", handler + "\nreturn <main>")
    assert max_source_completion_gap(PROMPT, candidate(page), portable=True) is None


@pytest.mark.parametrize("prompt", [
    "Добавь описание тренировок, фильтры не нужны.",
    "Не добавляй кнопки фильтра.",
    "Объясни, почему кнопки фильтра отсутствуют.",
    "Review the existing visible filter buttons.",
    "Добавь фильтры в SQL, интерфейс не менять.",
])
def test_noninteractive_or_excluded_requests_keep_existing_acceptance(prompt: str) -> None:
    assert max_source_completion_gap(prompt, candidate(), portable=True) is None


@pytest.mark.parametrize("change", [
    ('import { useState } from "react";', 'import { useState } from "./custom";'),
    ('filter ===', 'other ==='),
    ('return <main>', 'const selected = useSearchParams(); return <main>'),
    ('return <main>', '<DurationFilterControls/>; return <main>'),
    ('return <main>', 'const [otherFilter,setOtherFilter]=useState("all"); '
     'const alternate=workouts.filter(w=>otherFilter === "all"); '
     'setOtherFilter("short"); return <main>'),
    ('const [filter, setFilter]', 'const [\u0066ilter, set\u0046ilter]'),
])
def test_unsupported_or_alternate_filter_implementations_are_not_rejected(
    change: tuple[str, str],
) -> None:
    # The escape case deliberately produces equivalent source; test actual JS escapes.
    if change[0] == 'const [filter, setFilter]':
        page = PAGE.replace(change[0], r'const [\u0066ilter, set\u0046ilter]')
    else:
        page = PAGE.replace(*change)
    assert max_source_completion_gap(PROMPT, candidate(page), portable=True) is None


@pytest.mark.parametrize("alias,import_line", [
    ("state", 'import { useState as state } from "react";'),
    ("React.useState", 'import React from "react";'),
])
def test_known_react_import_aliases_still_report_unreferenced_filter(
    alias: str, import_line: str,
) -> None:
    page = PAGE.replace('import { useState } from "react";', import_line)
    page = page.replace("= useState<", "= " + alias + "<")
    assert "setFilter" in str(max_source_completion_gap(PROMPT, candidate(page), portable=True))


@pytest.mark.parametrize("page", [
    PAGE.replace("export default function Page", "function OldList")
    + '\nexport default function Page(){ const [selected,setSelected]=useState("all"); '
    'return <button onClick={()=>setSelected("short")}>До 30 минут</button>;}',
    PAGE.replace(
        'filter === "all" ||\n    (filter === "short" ? w.duration <= 30 : w.duration > 30)',
        'w.duration > 0 && ({filter: true}).filter',
    ),
    PAGE.replace('workouts.filter(w => filter', 'workouts.filter(filter => filter'),
    PAGE.replace('function Page({workouts}', 'function Page({workouts,useState}'),
    '''import {useState} from "react";
export default function Page(){
  const example = /const [filter, setFilter] = useState("all"); rows.filter(item => filter)/;
  return <main>{String(example)}</main>;
}''',
])
def test_review_falsifiers_skip_unsupported_scopes_and_regex(page: str) -> None:
    assert max_source_completion_gap(PROMPT, candidate(page), portable=True) is None


SORT_PROMPT = "Добавь видимые кнопки сортировки каталога по цене: Исходный / Дешевле / Дороже."
SORT_PAGE = '''"use client";
import {useState} from "react";
export default function Page({filteredCatalog}: {filteredCatalog: {id:string;price:number}[]}) {
  const [sortOrder,setSortOrder]=useState<"original"|"asc"|"desc">("original");
  const sortedCatalog=[...filteredCatalog].sort((a,b)=>sortOrder === "asc"
    ? a.price-b.price : sortOrder === "desc" ? b.price-a.price : 0);
  return <main>{filteredCatalog.map(item=><article key={item.id}>{item.price}</article>)}</main>;
}'''

CATALOG_SORT_PROMPT = (
    "В существующем приложении добавь сортировку каталога: „По умолчанию“, "
    "„Цена по возрастанию“, „Цена по убыванию“. "
    "Проверь реальные цены и порядок всех трёх напитков."
)
MEMO_SORT_PAGE = SORT_PAGE.replace(
    "import {useState}", "import {useState,useMemo}",
).replace(
    "const sortedCatalog=[...filteredCatalog].sort(",
    "const sortedCatalog=useMemo(()=>[...filteredCatalog].sort(",
).replace(": 0);", ": 0), [filteredCatalog,sortOrder]);")
MEMO_CATALOG_PAGE = '''"use client";
import {useState,useMemo} from "react";
const BASE_CATALOG = [{id:"latte",priceRub:260},{id:"americano",priceRub:220}];
export default function Page() {
  const [sort,setSort]=useState<"default"|"asc"|"desc">("default");
  const CATALOG=useMemo(()=>{
    const list=[...BASE_CATALOG];
    if(sort === "asc") list.sort((a,b)=>a.priceRub-b.priceRub);
    else if(sort === "desc") list.sort((a,b)=>b.priceRub-a.priceRub);
    return list;
  },[sort]);
  return <main>{CATALOG.map(item=><article key={item.id}>{item.priceRub}</article>)}</main>;
}'''


def test_requested_catalog_sort_does_not_need_an_extra_control_keyword() -> None:
    gap = max_source_completion_gap(CATALOG_SORT_PROMPT, candidate(SORT_PAGE), portable=True)
    assert gap is not None and "setSortOrder" in gap


def test_memo_sort_with_unreferenced_setter_is_not_source_completion() -> None:
    gap = max_source_completion_gap(SORT_PROMPT, candidate(MEMO_SORT_PAGE), portable=True)
    assert gap is not None and "setSortOrder" in gap


@pytest.mark.parametrize("prompt", [SORT_PROMPT, CATALOG_SORT_PROMPT])
def test_rendered_memo_catalog_cannot_hide_unreferenced_sort_setter(prompt: str) -> None:
    gap = max_source_completion_gap(prompt, candidate(MEMO_CATALOG_PAGE), portable=True)
    assert gap is not None and "setSort" in gap


@pytest.mark.parametrize("prompt", [
    "Не добавляй сортировку каталога.",
    "Добавь сортировку каталога в SQL, интерфейс не менять.",
    "Добавь сортировку каталога на сервере, интерфейс менять не нужно.",
    "Add server-side catalog sorting, keep UI unchanged.",
    "Keep catalog sorting unchanged. Change the title.",
    "Сортировку каталога оставь без изменений. Добавь новый заголовок.",
    "Добавь заголовок и сохрани сортировку каталога без изменений.",
    "Объясни сортировку каталога.",
])
def test_catalog_sort_does_not_invent_interactive_intent(prompt: str) -> None:
    assert max_source_completion_gap(prompt, candidate(MEMO_CATALOG_PAGE), portable=True) is None


@pytest.mark.parametrize("change", [
    ('import {useState,useMemo} from "react";',
     'import {useState} from "react"; import {useMemo} from "./custom";'),
    ('import {useState,useMemo}', 'import {useState,useMemo as memo}'),
    ('const CATALOG=useMemo', 'const memo=useMemo; const CATALOG=memo'),
    ('function Page()', 'function Page({useMemo})'),
    ('const CATALOG=useMemo', 'function useMemo(fn){return fn();} const CATALOG=useMemo'),
    ('useMemo(()=>{', 'useMemo((sort)=>{'),
    ('useMemo(()=>{', 'useMemo(function sort(){'),
    ('const list=[...BASE_CATALOG];', 'const sort="asc"; const list=[...BASE_CATALOG];'),
    ('const list=[...BASE_CATALOG];', 'function sort(){} const list=[...BASE_CATALOG];'),
    ('const list=[...BASE_CATALOG];', 'const list=copyCatalog(BASE_CATALOG);'),
    ('const list=[...BASE_CATALOG];', 'const list=[...BASE_CATALOG]; recordVisit();'),
    ('a.priceRub-b.priceRub', '(recordVisit(), a.priceRub-b.priceRub)'),
    ('list.sort((a,b)', 'list.sort(async (a,b)'),
    ('const CATALOG=useMemo', 'const CATALOG=()=>useMemo'),
    ('return list;', 'return decorate(list);'),
    ('if(sort === "asc")', 'if(mode === "asc")'),
])
def test_unknown_memo_catalog_dataflow_remains_inconclusive(change: tuple[str, str]) -> None:
    page = MEMO_CATALOG_PAGE.replace(*change)
    assert max_source_completion_gap(SORT_PROMPT, candidate(page), portable=True) is None


@pytest.mark.parametrize("alias", [False, True])
def test_memo_sort_does_not_reject_delegated_original_catalog(alias: bool) -> None:
    page = MEMO_CATALOG_PAGE.replace(
        'return <main>',
        ('const items=BASE_CATALOG; ' if alias else '') + 'return <main><Catalog items={'
        + ('items' if alias else 'BASE_CATALOG') + '}/>',
    )
    assert max_source_completion_gap(SORT_PROMPT, candidate(page), portable=True) is None


@pytest.mark.parametrize("setup,prop", [
    ("", "data={{items:BASE_CATALOG}}"),
    ("const data={items:BASE_CATALOG}; ", "data={data}"),
    ("", "{...{items:BASE_CATALOG}}"),
    ("", "items={transform(BASE_CATALOG)}"),
    ("", "data={[BASE_CATALOG]}"),
    ("", "items={available ? BASE_CATALOG : CATALOG}"),
])
def test_memo_sort_does_not_reject_catalog_delegated_in_object(setup: str, prop: str) -> None:
    page = MEMO_CATALOG_PAGE.replace(
        'return <main>', setup + 'return <main><Catalog ' + prop + '/>',
    )
    assert max_source_completion_gap(SORT_PROMPT, candidate(page), portable=True) is None


def test_connected_memo_catalog_control_has_no_negative_witness() -> None:
    page = MEMO_CATALOG_PAGE.replace(
        'return <main>', 'return <main><button onClick={()=>setSort("asc")}>Дешевле</button>',
    )
    assert max_source_completion_gap(CATALOG_SORT_PROMPT, candidate(page), portable=True) is None


@pytest.mark.parametrize("change", [
    ('[...filteredCatalog]', '[...readCatalog(filteredCatalog)]'),
    ('(a,b)=>sortOrder', '(sortOrder,b)=>sortOrder'),
    ('useMemo(()=>', 'useMemo(async ()=>'),
    ('[filteredCatalog,sortOrder]', '[filteredCatalog,sortOrder,recordVisit()]'),
    ('sortOrder ===', 'mode ==='),
])
def test_unknown_memo_expression_stays_inconclusive(change: tuple[str, str]) -> None:
    page = MEMO_SORT_PAGE.replace(*change)
    assert max_source_completion_gap(SORT_PROMPT, candidate(page), portable=True) is None


@pytest.mark.parametrize("import_line", [
    'import React,{useState} from "react";',
    'import * as React from "react"; import {useState} from "react";',
])
def test_genuine_react_namespace_memo_reports_unreferenced_sort(import_line: str) -> None:
    page = MEMO_CATALOG_PAGE.replace('import {useState,useMemo} from "react";', import_line)
    page = page.replace('CATALOG=useMemo', 'CATALOG=React.useMemo')
    gap = max_source_completion_gap(CATALOG_SORT_PROMPT, candidate(page), portable=True)
    assert gap is not None and "setSort" in gap


def test_shadowed_react_namespace_memo_is_inconclusive() -> None:
    page = MEMO_CATALOG_PAGE.replace(
        'import {useState,useMemo} from "react";', 'import React,{useState} from "react";',
    ).replace('function Page()', 'function Page({React})')
    page = page.replace('CATALOG=useMemo', 'CATALOG=React.useMemo')
    assert max_source_completion_gap(SORT_PROMPT, candidate(page), portable=True) is None


def test_coffee_sort_setter_and_result_missing_is_not_source_completion() -> None:
    files = candidate(SORT_PAGE)
    assert "setSortOrder" in str(max_source_completion_gap(SORT_PROMPT, files, portable=True))


def test_control_connected_but_sorted_result_not_rendered_is_still_incomplete() -> None:
    page = SORT_PAGE.replace(
        "return <main>",
        'return <main><button onClick={()=>setSortOrder("asc")}>Дешевле</button>',
    )
    gap = max_source_completion_gap(SORT_PROMPT, candidate(page), portable=True)
    assert gap is not None and "sortedCatalog" in gap


def test_reachable_sort_controls_and_collection_have_no_negative_witness() -> None:
    page = SORT_PAGE.replace(
        "return <main>",
        'return <main><button onClick={()=>setSortOrder("asc")}>Дешевле</button>',
    ).replace("{filteredCatalog.map", "{sortedCatalog.map")
    assert max_source_completion_gap(SORT_PROMPT, candidate(page), portable=True) is None


@pytest.mark.parametrize("initial", ["0", "() => 0"])
def test_numeric_and_lazy_alternative_filter_state_do_not_falsely_reject(initial: str) -> None:
    page = PAGE.replace(
        "return <main>",
        'const [duration,setDuration]=useState(' + initial + ');\n'
        'const visible=workouts.filter(w=>duration === 0 || w.duration<=30);\n'
        'return <main><button onClick={()=>setDuration(1)}>До 30 минут</button>',
    ).replace("{shown.map", "{visible.map")
    assert max_source_completion_gap(PROMPT, candidate(page), portable=True) is None


def test_in_place_sort_with_rendered_receiver_is_not_rejected() -> None:
    page = SORT_PAGE.replace('[...filteredCatalog].sort', 'filteredCatalog.sort').replace(
        'return <main>',
        'return <main><button onClick={()=>setSortOrder("asc")}>Дешевле</button>',
    )
    assert max_source_completion_gap(SORT_PROMPT, candidate(page), portable=True) is None


def test_unexecuted_collection_initializer_is_not_root_dataflow() -> None:
    page = PAGE.replace('const shown = workouts.filter', 'const Legacy = () => workouts.filter')
    page = page.replace('{shown.map(w => <article key={w.id}>{w.duration}</article>)}',
                        '<ActualControls workouts={workouts}></ActualControls>')
    assert max_source_completion_gap(PROMPT, candidate(page), portable=True) is None


def test_nested_callback_function_shadow_is_not_root_state() -> None:
    page = PAGE.replace(
        'filter === "all" ||\n    (filter === "short" ? w.duration <= 30 : w.duration > 30)',
        '(() => { function filter() {} return !!filter; })()',
    )
    assert max_source_completion_gap(PROMPT, candidate(page), portable=True) is None


def test_named_predicate_shadow_is_not_root_state() -> None:
    page = PAGE.replace(
        'w => filter === "all" ||\n    (filter === "short" ? w.duration <= 30 : w.duration > 30)',
        'function filter(w) { return !!filter && w.duration > 0; }',
    )
    assert max_source_completion_gap(PROMPT, candidate(page), portable=True) is None


def test_local_function_shadows_imported_hook() -> None:
    page = PAGE.replace('  const [filter,',
        '  function useState<T>(value:T):[T,(value:T)=>void] { return [value,()=>{}]; }\n'
        '  const [filter,')
    assert max_source_completion_gap(PROMPT, candidate(page), portable=True) is None


def test_active_alternative_filter_in_jsx_is_unknown() -> None:
    page = PAGE.replace('return <main>',
        'const [duration,setDuration]=useState(0);\n'
        'return <main><button onClick={()=>setDuration(30)}>До 30 минут</button>')
    page = page.replace('{shown.map',
        '{workouts.filter(w=>duration === 0 || w.duration <= duration).map')
    assert max_source_completion_gap(PROMPT, candidate(page), portable=True) is None


def test_same_state_inline_sort_is_not_a_dead_result_witness() -> None:
    page = SORT_PAGE.replace('return <main>',
        'return <main><button onClick={()=>setSortOrder("asc")}>Дешевле</button>')
    page = page.replace('{filteredCatalog.map',
        '{[...filteredCatalog].sort((a,b)=>sortOrder === "asc" ? '
        'a.price-b.price : b.price-a.price).map')
    assert max_source_completion_gap(SORT_PROMPT, candidate(page), portable=True) is None


def test_generic_child_collection_delegation_is_inconclusive() -> None:
    page = PAGE.replace('{shown.map(w => <article key={w.id}>{w.duration}</article>)}',
                        '<Catalog items={workouts}/>')
    files = candidate(page)
    files['src/app/Catalog.tsx'] = '''import {useState} from "react";
export default function Catalog({items}) {
  const [duration,setDuration]=useState(0);
  return <section><button onClick={()=>setDuration(1)}>До 30 минут</button>
    {items.filter(w=>duration===0 || w.duration<=30).map(w=><article>{w.duration}</article>)}
  </section>;
}'''
    assert max_source_completion_gap(PROMPT, files, portable=True) is None

PRIORITY_PROMPT = "Добавь видимый фильтр по приоритету."
SELECTOR_PRIORITY_PROMPT = (
    "Доработай видимый интерфейс: приоритет не виден. "
    "Используй уже добавленные поля приоритета low/normal/high. "
    "Покажи селектор в форме создания и редактирования, понятную метку "
    "приоритета в списке и работающий фильтр."
)
MIXED_PRIORITY_PAGE = '''import {useState} from "react";
export default function Page({orders}) {
  const [filter,setFilter]=useState("all");
  const [priorityFilter,setPriorityFilter]=useState("all");
  const visible=orders.filter(o=>(filter==="all" || o.status===filter) &&
    (priorityFilter==="all" || o.priority===priorityFilter));
  return <ListView orders={visible} filter={filter} onFilter={setFilter}/>;
}
function ListView({orders,filter,onFilter}) {
  return <section><button onClick={()=>onFilter("ready")}>Ready</button>
    {orders.map(o=><article key={o.id}>{o.status}</article>)}</section>;
}'''


@pytest.mark.parametrize("prompt", [PRIORITY_PROMPT, "Add visible priority filter controls."])
def test_working_status_filter_cannot_hide_requested_inert_priority(prompt: str) -> None:
    gap = max_source_completion_gap(prompt, candidate(MIXED_PRIORITY_PAGE), portable=True)
    assert gap is not None and "setPriorityFilter" in gap


@pytest.mark.parametrize("prompt", [
    "Добавь видимый фильтр по статусу.",
    "Добавь видимые фильтры.",
    "Не добавляй видимый фильтр по приоритету.",
    "Добавь видимый фильтр по статусу. Не меняй приоритет.",
])
def test_unrequested_priority_keeps_existing_mixed_filter_acceptance(prompt: str) -> None:
    assert max_source_completion_gap(prompt, candidate(MIXED_PRIORITY_PAGE), portable=True) is None


def test_connected_priority_control_has_no_negative_witness() -> None:
    page = MIXED_PRIORITY_PAGE.replace(
        'return <ListView',
        'return <><button onClick={()=>setPriorityFilter("high")}>High</button><ListView',
    ).replace('onFilter={setFilter}/>;', 'onFilter={setFilter}/></>;')
    assert max_source_completion_gap(PRIORITY_PROMPT, candidate(page), portable=True) is None


@pytest.mark.parametrize("page", [
    MIXED_PRIORITY_PAGE.split('function ListView')[0]
    + '\n// ListView implementation is imported or otherwise unknown',
    MIXED_PRIORITY_PAGE.replace('function ListView', 'function OldListView'),
    MIXED_PRIORITY_PAGE.replace('return <section>',
                               'const shown = customFilter(orders); return <section>'),
    MIXED_PRIORITY_PAGE.replace('{orders.map', '{orders.filter(o=>o.priority==="high").map'),
    MIXED_PRIORITY_PAGE.replace('return <section>',
                               'const p = useSearchParams(); return <section>'),
    MIXED_PRIORITY_PAGE.replace('return <section>', 'return <section><OtherList items={orders}/>'),
    MIXED_PRIORITY_PAGE.replace('{o.status}', '{o[column]}'),
])
def test_unknown_or_alternative_priority_view_remains_inconclusive(page: str) -> None:
    assert max_source_completion_gap(PRIORITY_PROMPT, candidate(page), portable=True) is None

@pytest.mark.parametrize("change", [
    ('return <ListView', 'const [priority,setPriority]=useState("all"); '
     'const alternate=orders.filter(o=>priority==="all" || o.priority===priority); '
     'setPriority("high"); return <ListView'),
    ('function ListView({orders,filter,onFilter})',
     'function ListView({orders:rows,filter,onFilter})'),
])
def test_alternative_priority_state_or_aliased_child_input_is_unknown(change) -> None:
    page = MIXED_PRIORITY_PAGE.replace(*change)
    if 'orders:rows' in page:
        page = page.replace('{orders.map', '{customFilter(rows).map')
    assert max_source_completion_gap(PRIORITY_PROMPT, candidate(page), portable=True) is None


def test_member_prop_alias_with_unknown_filter_is_inconclusive() -> None:
    page = MIXED_PRIORITY_PAGE.replace(
        'function ListView({orders,filter,onFilter}) {',
        'function ListView(props) { const rows=props.orders;',
    ).replace('{orders.map', '{customFilter(rows).map')
    assert max_source_completion_gap(PRIORITY_PROMPT, candidate(page), portable=True) is None


def test_normalized_priority_comparison_still_exposes_inert_setter() -> None:
    page = MIXED_PRIORITY_PAGE.replace('o.priority===priorityFilter',
                                       'normalizePriority(o.priority)===priorityFilter')
    gap = max_source_completion_gap(PRIORITY_PROMPT, candidate(page), portable=True)
    assert gap is not None and 'setPriorityFilter' in gap


@pytest.mark.parametrize("prompt", [
    SELECTOR_PRIORITY_PROMPT,
    "Show a selector and a priority label in the list with a working filter.",
    "Исправь селектор CSS и добавь селектор фильтра по приоритету.",
    "Fix the CSS selector and add a selector for the priority filter.",
])
def test_requested_selector_exposes_existing_inert_priority_filter(prompt: str) -> None:
    page = MIXED_PRIORITY_PAGE.replace(
        'o.priority===priorityFilter', 'normalizePriority(o.priority)===priorityFilter',
    )
    gap = max_source_completion_gap(prompt, candidate(page), portable=True)
    assert gap is not None and "setPriorityFilter" in gap


@pytest.mark.parametrize("prompt", [
    "Не добавляй селектор фильтра по приоритету.",
    "Покажи селектор фильтра по статусу. Не меняй приоритет.",
    "Покажи селектор приоритета в форме и метку в списке.",
    "Do not add a priority filter selector.",
    "Исправь только CSS-селектор фильтра по приоритету.",
    "Fix the CSS selector for the priority filter.",
    "Исправь только селектор CSS для фильтра по приоритету.",
    "Fix only the CSS  selector for the priority filter.",
    "Fix only the selector   CSS for the priority filter.",
    "Исправь только CSS - селектор фильтра по приоритету.",
])
def test_selector_does_not_invent_positive_priority_filter_intent(prompt: str) -> None:
    assert max_source_completion_gap(prompt, candidate(MIXED_PRIORITY_PAGE), portable=True) is None


@pytest.mark.parametrize(("prompt", "page"), [
    ("API-only: add filters for workouts.", PAGE),
    ("Только API: добавь фильтры тренировок.", PAGE),
    ("Только API: добавь сортировку каталога.", MEMO_CATALOG_PAGE),
    ("API-only: add catalog sorting.", MEMO_CATALOG_PAGE),
    ("Sort only API results, catalog UI unchanged.", MEMO_CATALOG_PAGE),
    ("Только API: добавь видимый фильтр по приоритету.", MIXED_PRIORITY_PAGE),
    ("Только API: добавь селектор фильтра по приоритету.", MIXED_PRIORITY_PAGE),
    ("API-only: add a priority filter selector.", MIXED_PRIORITY_PAGE),
])
def test_api_only_collections_require_a_product_route_without_ui_changes(
    prompt: str, page: str,
) -> None:
    files = candidate(page)
    assert max_source_completion_gap(prompt, files, portable=True) == (
        "Implement the requested product API route before done."
    )
    files["src/app/api/items/route.ts"] = '''
import { getMaxUser } from "@/lib/max/session";

const items = [
  {duration: 25, price: 250, priority: "high"},
  {duration: 40, price: 150, priority: "normal"},
];

export async function GET(request: Request) {
  if (!await getMaxUser()) return new Response(null, {status: 401});
  const query = new URL(request.url).searchParams;
  const priority = query.get("priority");
  const minDuration = Number(query.get("minDuration") ?? 0);
  const results = items.filter(item =>
    item.duration >= minDuration && (priority === null || item.priority === priority));
  if (query.get("sort") === "price") results.sort((a, b) => a.price - b.price);
  return Response.json({items: results});
}
'''
    assert max_source_completion_gap(prompt, files, portable=True) is None


@pytest.mark.parametrize("predicate", [
    'priority === "all" || o["priority"] === priority',
    'matchesPriority(o, priority)',
    'priority === "all" || o[field] === priority',
    'priority === "all" || (priority === "high" && o.priority === "high")',
])
@pytest.mark.parametrize("prompt", [PRIORITY_PROMPT, SELECTOR_PRIORITY_PROMPT])
def test_active_unknown_priority_filter_after_visible_collection_is_inconclusive(predicate, prompt):
    page = MIXED_PRIORITY_PAGE.replace(
        'return <ListView',
        'const [priority,setPriority]=useState("all"); '
        f'const actual=visible.filter(o=>{predicate}); '
        'return <><button onClick={()=>setPriority("high")}>High</button><ListView',
    ).replace('orders={visible}', 'orders={actual}').replace(
        'onFilter={setFilter}/>;', 'onFilter={setFilter}/></>;',
    )
    assert max_source_completion_gap(prompt, candidate(page), portable=True) is None
