"""First-party analytics. Group in PostgreSQL and never return raw event/session identifiers."""

from datetime import UTC, datetime, time, timedelta

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from yleum_api.models.product_metrics import ProductMetricEvent, ProductRegistrationDay
from yleum_api.schemas.product_metrics import SOURCES, EventBatch, Summary

RETENTION_DAYS = 30
CLEANUP_BATCH = 2000


async def ingest(session: AsyncSession, batch: EventBatch) -> None:
    rows = [
        {
            "event_id": e.id,
            "session_id": batch.session_id,
            "route": e.route,
            "action": e.action,
            "target": e.target,
        }
        for e in batch.events
    ]
    stmt = insert(ProductMetricEvent).values(rows)
    await session.execute(stmt.on_conflict_do_nothing(index_elements=["event_id"]))
    await session.commit()


async def prune(session: AsyncSession, *, now: datetime, limit: int = CLEANUP_BATCH) -> int:
    cutoff = now - timedelta(days=RETENTION_DAYS)
    expired = (
        select(ProductMetricEvent.sequence)
        .where(ProductMetricEvent.received_at < cutoff)
        .order_by(ProductMetricEvent.received_at, ProductMetricEvent.sequence)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    result = await session.scalars(
        delete(ProductMetricEvent)
        .where(ProductMetricEvent.sequence.in_(expired))
        .returning(ProductMetricEvent.sequence)
    )
    removed = len(result.all())
    # At most three counters per UTC day. Preserve the active day at the cutoff.
    await session.execute(
        delete(ProductRegistrationDay).where(ProductRegistrationDay.day < cutoff.date())
    )
    await session.commit()
    return removed


# One SQL statement gives all panels the same committed snapshot, even during concurrent writes.
# sequence is assigned by PostgreSQL, including in-batch order. Both the funnel and the totals
# are scoped to this window. A later successful server registration is deliberately independent.
_REPORT = text("""
WITH e AS MATERIALIZED (
    SELECT sequence, session_id, route, action, target, (received_at AT TIME ZONE 'UTC')::date AS d
    FROM product_metric_events WHERE received_at >= :start_ts AND received_at < :end_ts
), r AS (
    SELECT day, source, count FROM product_registration_days
    WHERE day BETWEEN CAST(:first_day AS date) AND CAST(:last_day AS date)
), daily_e AS (
    SELECT d, count(DISTINCT session_id) AS sessions, count(*) FILTER(WHERE action='view') AS views,
        count(*) FILTER(WHERE action='click') AS clicks FROM e GROUP BY d
), daily_r AS (
    SELECT day AS d, sum(count) AS registrations FROM r GROUP BY day
), dates AS (
    SELECT CAST(:first_day AS date) + n AS d
    FROM generate_series(0, CAST(:last_day AS date) - CAST(:first_day AS date)) n
), pages AS (
    SELECT route,count(*) AS views,count(DISTINCT session_id) AS sessions FROM e
    WHERE action='view' GROUP BY route
), actions AS (
    SELECT route,target,count(*) AS clicks FROM e WHERE action='click' GROUP BY route,target
), land AS (
    SELECT session_id,min(sequence) AS seq FROM e
    WHERE route='landing' AND action='view' GROUP BY session_id
), opened AS (
    SELECT e.session_id,min(e.sequence) AS seq FROM e JOIN land USING (session_id)
    WHERE e.sequence>land.seq AND e.route IN ('register','oauth_complete') AND e.action='view'
    GROUP BY e.session_id
), submitted AS (
    SELECT DISTINCT e.session_id FROM e JOIN opened USING (session_id)
    WHERE e.sequence>opened.seq AND e.route IN ('register','oauth_complete')
        AND e.action='click' AND e.target='submit_signup'
), builder AS (
    SELECT session_id,min(sequence) AS seq FROM e
    WHERE route='builder' AND action='view' GROUP BY session_id
), created AS (
    SELECT e.session_id,min(e.sequence) AS seq FROM e JOIN builder USING (session_id)
    WHERE e.sequence>builder.seq AND e.route='builder' AND e.target='create_project'
    GROUP BY e.session_id
), preview AS (
    SELECT e.session_id,min(e.sequence) AS seq FROM e JOIN created USING (session_id)
    WHERE e.sequence>created.seq AND e.target='open_preview' GROUP BY e.session_id
), publish AS (
    SELECT DISTINCT e.session_id FROM e JOIN preview USING (session_id)
    WHERE e.sequence>preview.seq AND e.target='publish_project'
)
SELECT jsonb_build_object(
    'collection_started_at',(SELECT started_at FROM product_metric_epoch WHERE singleton=1),
    'totals',jsonb_build_object('sessions',count(DISTINCT session_id),
        'views',count(*) FILTER(WHERE action='view'),'clicks',count(*) FILTER(WHERE action='click'),
        'registrations',(SELECT coalesce(sum(count),0) FROM r)),
    'daily',(SELECT jsonb_agg(jsonb_build_object('date',d,'sessions',coalesce(sessions,0),
        'views',coalesce(views,0),'clicks',coalesce(clicks,0),
        'registrations',coalesce(registrations,0)) ORDER BY d)
        FROM dates LEFT JOIN daily_e USING (d) LEFT JOIN daily_r USING (d)),
    'pages',coalesce((SELECT jsonb_agg(to_jsonb(pages) ORDER BY views DESC,route) FROM pages),'[]'),
    'actions',coalesce((SELECT jsonb_agg(to_jsonb(actions) ORDER BY clicks DESC,route,target)
        FROM actions),'[]'),
    'funnel',jsonb_build_array(
        jsonb_build_object('stage','landing_view','sessions',(SELECT count(*) FROM land)),
        jsonb_build_object('stage','signup_open','sessions',(SELECT count(*) FROM opened)),
        jsonb_build_object('stage','signup_submit','sessions',(SELECT count(*) FROM submitted))),
    'builder_funnel',jsonb_build_array(
        jsonb_build_object('stage','builder_open','sessions',(SELECT count(*) FROM builder)),
        jsonb_build_object('stage','create_project','sessions',(SELECT count(*) FROM created)),
        jsonb_build_object('stage','preview_open','sessions',(SELECT count(*) FROM preview)),
        jsonb_build_object('stage','publish_request','sessions',(SELECT count(*) FROM publish))),
    'source_counts',coalesce((SELECT jsonb_object_agg(source,total) FROM
        (SELECT source,sum(count) AS total FROM r GROUP BY source) s),'{}')
) FROM e
""")


async def summary(session: AsyncSession, *, days: int, now: datetime) -> Summary:
    now = now.astimezone(UTC)
    start = datetime.combine(now.date() - timedelta(days=days - 1), time.min, tzinfo=UTC)
    row = (
        await session.execute(
            _REPORT,
            {"start_ts": start, "end_ts": now, "first_day": start.date(), "last_day": now.date()},
        )
    ).scalar_one()
    source_counts = row.pop("source_counts")
    return Summary.model_validate(
        {
            **row,
            "days": days,
            "from_utc": start,
            "until_utc": now,
            "registration_sources": [
                {"source": s, "registrations": source_counts.get(s, 0)} for s in SOURCES
            ],
        }
    )
