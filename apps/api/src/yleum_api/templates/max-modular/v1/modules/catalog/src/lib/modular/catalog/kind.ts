import plan from "@/lib/modular/composition.json";

export const hasSchedule = plan.install_order.some(id => id === "booking");
export const defaultService = hasSchedule && plan.composition.preset === "beauty";

// All callers alias the catalog row as item. Never reference an optional table
// in a composition without booking. Explicit owner choices take precedence.
export const kindSql = "(select kind from module_catalog_kind where item_id = item.id)";
export const serviceSql = !hasSchedule ? "false" : `coalesce(${kindSql} = 'service',
  ${defaultService ? "true" : `exists (select 1 from module_booking_slots s where s.service = item.name)
    and not exists (select 1 from module_catalog_items other where other.name = item.name and other.id <> item.id)`})`;

// A pause never changes stock. Checkout and reads use the same database clock.
export const pausedSql = `exists (select 1 from module_catalog_display paused
  where paused.item_id = item.id and paused.paused_until > now())`;
export const sellingSql = `item.visible and not (${serviceSql}) and not (${pausedSql})`;
