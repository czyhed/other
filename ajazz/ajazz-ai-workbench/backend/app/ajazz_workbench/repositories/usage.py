from decimal import Decimal, localcontext
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ajazz_workbench.contracts.usage import UsageEvent
from ajazz_workbench.models.usage_call import UsageCall, UsageProjectionReceipt


class UsageRepository:
    @staticmethod
    async def apply_delivery(
        session: AsyncSession, event: UsageEvent, *, event_id: str, stream_id: str,
    ) -> None:
        receipt = (
            insert(UsageProjectionReceipt)
            .values(
                enterprise_id=event.enterprise_id, event_id=event_id,
                stream_id=stream_id, call_id=event.call_id,
            )
            .on_conflict_do_nothing()
            .returning(UsageProjectionReceipt.event_id)
        )
        if await session.scalar(receipt) is not None:
            projected_id = await UsageRepository.apply(session, event, delivery_id=event_id)
            if projected_id != event.call_id:
                await session.execute(update(UsageProjectionReceipt).where(
                    UsageProjectionReceipt.enterprise_id == event.enterprise_id,
                    UsageProjectionReceipt.event_id == event_id,
                ).values(call_id=projected_id))

    @staticmethod
    async def apply(session: AsyncSession, event: UsageEvent, *, delivery_id: str | None = None) -> UUID:
        """Merge in the caller's transaction and return the ledger key for its receipt."""
        base_call_id = event.call_id
        call = await _insert_or_lock(session, event)
        if (call is not None and event.status == call.status == "rejected"
                and event.employee_id == call.employee_id and not _same_denial(call, event)):
            # The legacy client-denial key is shared by all stages. Its first row stays
            # untouched; further material outcomes each own a stable, independently locked row.
            event = event.model_copy(update={"call_id": event.denial_outcome_id(event.call_id, event.error_category)})
            call = await _insert_or_lock(session, event)
        if call is None:
            return event.call_id
        # Keep first-observed call metadata, including unknown historical request IDs.
        # Only an actual second delivery with the same attribution and denial supplies a link.
        if _same_denial(call, event):
            if delivery_id is not None and event.request_id is not None and event.request_id != call.request_id:
                receipt = await session.execute(update(UsageProjectionReceipt).where(
                    UsageProjectionReceipt.enterprise_id == event.enterprise_id,
                    UsageProjectionReceipt.event_id == delivery_id,
                    UsageProjectionReceipt.call_id == base_call_id,
                    UsageCall.enterprise_id == UsageProjectionReceipt.enterprise_id,
                    UsageCall.call_id == call.call_id,
                ).values(denial_request_id=event.request_id, denial_witness=UsageCall.denial_identity())
                    .returning(UsageProjectionReceipt.event_id))
                if receipt.scalar_one_or_none() is not None and event.request_id not in (call.denial_request_ids or []):
                    call.denial_request_ids = sorted([*(call.denial_request_ids or []), event.request_id])
            return event.call_id
        if (
            call.request_id != event.request_id
            or call.employee_id != event.employee_id
            or call.department_id != event.department_id
            or call.started_at != event.started_at
            or call.model_id != event.model_id
        ):
            return event.call_id

        if (call.status == "rejected" and event.dispatched) or (
            call.dispatched and event.status == "rejected"
        ):
            return event.call_id

        if call.queue_wait_ms is None:
            call.queue_wait_ms = event.queue_wait_ms
        call.dispatched = call.dispatched or event.dispatched
        if call.status == "started" and event.status != "started":
            call.status = event.status
            call.duration_ms = event.duration_ms
            call.error_category = event.error_category
        _merge_receipt(call, event)
        # The first projected snapshot (even if absent) and first fixed estimate win.
        if call.usage_status == "confirmed" and call.cost_usd is None:
            call.cost_usd = _estimate_cost(
                event, call.input_usd_per_million, call.output_usd_per_million
            )
        await session.flush()
        return event.call_id


def _same_denial(call: UsageCall, event: UsageEvent) -> bool:
    return (
        event.status == call.status == "rejected" and event.employee_id == call.employee_id
        and event.department_id == call.department_id and event.model_id == call.model_id
        and event.error_category == call.error_category
    )


async def _insert_or_lock(session: AsyncSession, event: UsageEvent) -> UsageCall | None:
    price = event.price
    input_rate = price.input_usd_per_million if price else None
    output_rate = price.output_usd_per_million if price else None
    insert_call = (
        insert(UsageCall)
        .values(
            **event.model_dump(exclude={"price", "schema_version", "event_id"}),
            price_version=price.version if price else None,
            input_usd_per_million=input_rate,
            output_usd_per_million=output_rate,
            cost_usd=_estimate_cost(event, input_rate, output_rate),
        )
        .on_conflict_do_nothing(index_elements=[UsageCall.enterprise_id, UsageCall.call_id])
        .returning(UsageCall.call_id)
    )
    if await session.scalar(insert_call) is not None:
        return None

    # Lock existing rows so two consumers cannot both merge against stale usage.
    existing_call = (
        select(UsageCall)
        .where(
            UsageCall.enterprise_id == event.enterprise_id, UsageCall.call_id == event.call_id
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return (await session.execute(existing_call)).scalar_one()


def _estimate_cost(
    event: UsageEvent, input_rate: Decimal | None, output_rate: Decimal | None,
) -> Decimal | None:
    if (
        event.input_tokens is None
        or event.output_tokens is None
        or input_rate is None
        or output_rate is None
    ):
        return None
    # A BigInt count times an 18-digit rate fits exactly within 38 digits.
    with localcontext() as context:
        context.prec = 38
        return (event.input_tokens * input_rate + event.output_tokens * output_rate) / 1_000_000


def _merge_receipt(call: UsageCall, event: UsageEvent) -> None:
    # Ordinary replays cannot resolve a conflict between trusted receipts.
    if event.usage_status == "unknown" or call.usage_status == "pending":
        return

    counts = event.input_tokens, event.output_tokens, event.total_tokens
    if call.usage_status == "confirmed" and counts != (
        call.input_tokens,
        call.output_tokens,
        call.total_tokens,
    ):
        call.usage_status = "pending"
        call.input_tokens = call.output_tokens = call.total_tokens = None
    else:
        call.usage_status = event.usage_status
        call.input_tokens, call.output_tokens, call.total_tokens = counts
