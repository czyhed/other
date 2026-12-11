from decimal import Decimal, localcontext

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ajazz_workbench.contracts.usage import UsageEvent
from ajazz_workbench.models.usage_call import UsageCall


class UsageRepository:
    @staticmethod
    async def apply(session: AsyncSession, event: UsageEvent) -> None:
        """Merge an event without committing the caller's transaction."""
        price = event.price
        input_rate = price.input_usd_per_million if price else None
        output_rate = price.output_usd_per_million if price else None
        insert_call = (
            insert(UsageCall)
            .values(
                **event.model_dump(exclude={"price"}),
                price_version=price.version if price else None,
                input_usd_per_million=input_rate,
                output_usd_per_million=output_rate,
                cost_usd=_estimate_cost(event, input_rate, output_rate),
            )
            .on_conflict_do_nothing(index_elements=[UsageCall.enterprise_id, UsageCall.call_id])
            .returning(UsageCall.call_id)
        )
        if await session.scalar(insert_call) is not None:
            return

        # Lock existing rows so two consumers cannot both merge against stale usage.
        existing_call = (
            select(UsageCall)
            .where(
                UsageCall.enterprise_id == event.enterprise_id, UsageCall.call_id == event.call_id
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        call = (await session.execute(existing_call)).scalar_one()
        if (
            call.employee_id != event.employee_id
            or call.department_id != event.department_id
            or call.started_at != event.started_at
            or call.model_id != event.model_id
        ):
            return

        if (call.status == "rejected" and event.dispatched) or (
            call.dispatched and event.status == "rejected"
        ):
            return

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
