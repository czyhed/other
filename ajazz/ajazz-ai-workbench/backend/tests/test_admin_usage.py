"""Verify the usage and calls JSON through authenticated admin HTTP requests."""

import asyncio
import json
import os
from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from ajazz_admin.api.routes.usage import get_usage_coverage_reader
from ajazz_workbench.contracts.usage import UsageEvent
from ajazz_workbench.main import api
from ajazz_workbench.models import Department, Employee, EmploymentStatus
from ajazz_workbench.models.usage_call import UsageCall
from ajazz_workbench.repositories.usage import UsageRepository
from ajazz_workbench.services.usage_events import UsageCoverage as UsageCoverageMetadata
from ajazz_workbench.services.usage_events import UsageRecorder, _usage_keys
from ajazz_workbench.usage_projection import project_batch
from redis.asyncio import Redis
from sqlalchemy import delete
from test_admin import client, login
from test_admin import deployment as deployment  # noqa: PLC0414 -- pytest fixture


@pytest.fixture
async def report(deployment):
    cfg, other, sessions = deployment
    enterprise = cfg.admin_enterprise_id
    now = datetime.now(UTC).replace(microsecond=0)
    start, end = now - timedelta(days=3), now - timedelta(days=1)

    async def record(tokens=None, **fields):
        event = UsageEvent.model_validate(
            {
                "enterprise_id": enterprise,
                "call_id": uuid4(),
                "employee_id": uuid4(),
                "department_id": uuid4(),
                "started_at": start + timedelta(hours=1),
                "model_id": "provider/report-model",
                "dispatched": True,
                "status": "completed",
            }
            | (
                {
                    "input_tokens": max(tokens - 1, 0),
                    "output_tokens": int(tokens > 0),
                    "total_tokens": tokens,
                    "usage_status": "confirmed",
                }
                if tokens is not None
                else {}
            )
            | fields
        )
        async with sessions.begin() as db:
            await UsageRepository.apply(db, event)
        return event

    try:
        async with client() as http:
            assert (await login(http)).status_code == 200
            yield http, record, {"from": start.isoformat(), "to": end.isoformat()}
    finally:
        async with sessions.begin() as db:
            await db.execute(
                delete(UsageCall).where(UsageCall.enterprise_id.in_([enterprise, other]))
            )


async def get_json(http, path, params):
    response = await http.get(path, params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def test_cost_rollup_uses_call_time_department_and_only_dispatched_calls(report):
    http, record, window = report
    employee, old_department, new_department = uuid4(), uuid4(), uuid4()
    price = {"version": "fixture-v1", "input_usd_per_million": "1", "output_usd_per_million": "2"}
    await record(800, employee_id=employee, department_id=old_department, price=price)
    await record(200, employee_id=employee, department_id=new_department, price=price)
    await record(0, employee_id=employee, department_id=new_department, price=price)
    await record(4, employee_id=employee, department_id=new_department)  # Legacy, no price
    await record(employee_id=employee, department_id=new_department, price=price)  # No receipt
    await record(employee_id=employee, department_id=new_department, dispatched=False, status="rejected")

    scope = window | {"employee_id": str(employee), "model_id": "provider/report-model"}
    summary = await get_json(http, "usage", scope | {"group_by": "employee"})
    person, = summary["items"]
    assert (person["cost_usd"], person["unpriced_calls"], person["dispatched_calls"]) == (
        "0.00100200000000", 2, 5,
    )
    departments = await get_json(http, "usage", scope | {"group_by": "department"})
    assert {row["group_id"]: (row["cost_usd"], row["unpriced_calls"]) for row in departments["items"]} == {
        str(old_department): ("0.00080100000000", 0),
        str(new_department): ("0.00020100000000", 2),
    }
    new_scope = scope | {"department_id": str(new_department)}
    totals = (await get_json(http, "usage/trend", new_scope | {"bucket": "day"}))["totals"]
    assert (totals["cost_usd"], totals["unpriced_calls"], totals["dispatched_calls"]) == (
        "0.00020100000000", 2, 4,
    )
    logs = (await get_json(http, "calls", new_scope))["items"]
    assert {row["total_tokens"]: (row["cost_usd"], row["price_version"]) for row in logs if row["total_tokens"] is not None} == {
        0: ("0.00000000000000", "fixture-v1"),
        4: (None, None),
        200: ("0.00020100000000", "fixture-v1"),
    }
    assert next(row for row in logs if row["status"] == "rejected")["cost_usd"] is None
    assert next(row for row in logs if row["status"] == "completed" and row["total_tokens"] is None)["cost_usd"] is None


async def test_conflicting_receipts_leave_one_unpriced_call_across_reports(report):
    http, record, window = report
    price = {"version": "fixture-v1", "input_usd_per_million": "1", "output_usd_per_million": "2"}
    call = {"call_id": uuid4(), "employee_id": uuid4(), "department_id": uuid4(), "price": price}
    first = await record(8, **call)
    await record(9, **call)

    (detail,) = (await get_json(http, "calls", window))["items"]
    assert (detail["usage_status"], detail["total_tokens"], detail["price_version"]) == (
        "pending", None, "fixture-v1",
    )
    assert detail["cost_usd"] is None

    for group in ("employee", "department"):
        (row,) = (await get_json(http, "usage", window | {"group_by": group}))["items"]
        assert (row["confirmed_tokens"], row["pending_usage_calls"]) == (None, 1)
        assert (row["cost_usd"], row["unpriced_calls"]) == (None, 1)

    params = window | {"bucket": "day", "dimension": "model"}
    trend = await get_json(http, "usage/trend", params)
    totals = trend["totals"]
    assert (totals["cost_usd"], totals["unpriced_calls"]) == (None, 1)
    (active,) = [p for p in trend["analysis"]["points"] if p["values"][0]["dispatched_calls"]]
    assert active["values"] == [_analysis_value(first.model_id, 1, None, 1)]


async def test_transfer_rollup_matches_drilldown(report):
    http, record, window = report
    employee, old_department, new_department = uuid4(), uuid4(), uuid4()
    await record(800, employee_id=employee, department_id=old_department)
    await record(200, employee_id=employee, department_id=new_department)
    await record(employee_id=employee, department_id=new_department)

    scope = window | {"employee_id": str(employee), "model_id": "provider/report-model"}
    employees = await get_json(http, "usage", scope | {"group_by": "employee"})
    assert len(employees["items"]) == 1
    (person,) = employees["items"]
    assert (person["group_id"], person["confirmed_tokens"], person["pending_usage_calls"]) == (
        str(employee),
        1000,
        1,
    )

    departments = await get_json(http, "usage", scope | {"group_by": "department"})
    assert {row["group_id"]: row["confirmed_tokens"] for row in departments["items"]} == {
        str(old_department): 800,
        str(new_department): 200,
    }
    for department, expected in [(old_department, [800]), (new_department, [200, None])]:
        drilldown = await get_json(http, "calls", scope | {"department_id": str(department)})
        assert {row["department_id"] for row in drilldown["items"]} == {str(department)}
        assert sorted(
            (row["total_tokens"] for row in drilldown["items"]), key=lambda n: n or 0
        ) == sorted(expected, key=lambda n: n or 0)


def coverage_reader(monkeypatch, metadata, enterprise):
    async def read(requested_enterprise):
        assert requested_enterprise == enterprise
        return metadata

    monkeypatch.setitem(api.dependency_overrides, get_usage_coverage_reader, lambda: read)


async def add_roster(deployment, *, enterprise=None, department_name="产品部"):
    cfg, _, sessions = deployment
    enterprise = enterprise or cfg.admin_enterprise_id
    async with sessions.begin() as db:
        department = Department(
            enterprise_id=enterprise, external_id=uuid4().hex, name=department_name
        )
        db.add(department)
        await db.flush()
        employee = Employee(
            enterprise_id=enterprise,
            department_id=department.id,
            name="员工甲",
            status=EmploymentStatus.ACTIVE,
        )
        db.add(employee)
        await db.flush()
    return employee, department


async def test_complete_window_shows_rostered_employee_with_true_zero(
    report, deployment, monkeypatch
):
    http, _, window = report
    employee, department = await add_roster(deployment)
    start, end = (datetime.fromisoformat(window[key]) for key in ("from", "to"))
    coverage_reader(monkeypatch, UsageCoverageMetadata(start, end, False), employee.enterprise_id)
    summary = await get_json(
        http,
        "usage",
        window
        | {
            "group_by": "employee",
            "department_id": str(department.id),
        },
    )
    assert summary["coverage"]["status"] == "complete"
    assert summary["total"] == 1
    assert summary["items"] == [
        {
            "group_id": str(employee.id),
            "group_name": "员工甲",
            "dispatched_calls": 0,
            "successful_calls": 0,
            "abnormal_calls": 0,
            "pending_usage_calls": 0,
            "cost_usd": "0",
            "unpriced_calls": 0,
            "confirmed_input_tokens": 0,
            "confirmed_output_tokens": 0,
            "confirmed_tokens": 0,
        }
    ]


async def test_gapped_projection_is_partial_even_with_watermarks(report, deployment, monkeypatch):
    http, _, window = report
    start, end = (datetime.fromisoformat(window[key]) for key in ("from", "to"))
    coverage_reader(
        monkeypatch, UsageCoverageMetadata(start, end, True), deployment[0].admin_enterprise_id
    )
    calls = await get_json(http, "calls", window)
    assert calls["coverage"] == {
        "source": "ajazz_usage_projection",
        "status": "partial",
        "collecting_since": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "projected_through": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "has_gaps": True,
        "pending_events": None,
        "oldest_pending_ms": None,
        "known_loss": None,
    }


async def test_expired_window_is_rejected_before_revealing_old_rows(report):
    http, record, window = report
    expired_at = datetime.now(UTC) - timedelta(days=30, seconds=2)
    await record(10, started_at=expired_at)
    for path, params in (("calls", {}), ("usage", {"group_by": "employee"})):
        result = await http.get(path, params=window | params | {"from": expired_at.isoformat()})
        assert (result.status_code, result.json()) == (422, {"error": {"code": "invalid_window"}})


async def test_window_outside_datetime_utc_range_is_only_a_validation_error(report):
    http, _, window = report
    response = await http.get("calls", params=window | {"to": "9999-12-31T23:59:59-08:00"})
    assert (response.status_code, response.json()) == (422, {"error": {"code": "invalid_window"}})


async def test_calls_paginate_filtered_rows_with_same_start(report):
    http, record, window = report
    lower, upper, excluded = (UUID(int=i) for i in (1, 2, 3))
    start, end = (datetime.fromisoformat(window[key]) for key in ("from", "to"))
    for call_id in (lower, upper):
        await record(call_id=call_id, started_at=start, status="failed")
    await record(call_id=excluded, started_at=start, status="completed")
    await record(started_at=end, status="failed")
    await record(started_at=start - timedelta(microseconds=1), status="failed")
    await record(started_at=start, status="failed", model_id="other-model")
    scope = window | {
        "from": start.astimezone(timezone(timedelta(hours=8))).isoformat(),
        "status": "failed",
        "model_id": "provider/report-model",
        "page_size": 1,
    }
    for page, expected in enumerate((upper, lower), start=1):
        result = await get_json(http, "calls", scope | {"page": page})
        assert result["total"] == 2
        assert result["page"] == page and result["page_size"] == 1
        assert [item["call_id"] for item in result["items"]] == [str(expected)]
        assert result["window"] == {
            "from": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "to": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "timezone": "UTC",
        }
    assert (await get_json(http, "calls", scope | {"call_id": str(lower)}))["total"] == 1
    assert (await get_json(http, "calls", scope | {"call_id": str(excluded)}))["total"] == 0


async def test_failed_receipts_count_and_predispatch_rejections_only_appear_in_log(
    report, deployment
):
    http, record, window = report
    employee, current_department = await add_roster(deployment)
    _, old_department = await add_roster(deployment, department_name="客服部")
    attribution = {"employee_id": employee.id, "department_id": old_department.id}
    await record(5, **attribution)
    failed = await record(
        7, **attribution, status="failed", duration_ms=123, error_category="upstream_error"
    )
    await record(
        **attribution, status="rejected", dispatched=False, error_category="quota_rejected"
    )
    params = window | {"employee_id": str(employee.id), "department_id": str(old_department.id)}
    summary = await get_json(http, "usage", params | {"group_by": "department"})
    assert summary["items"] == [
        {
            "group_id": str(old_department.id),
            "group_name": "客服部",
            "dispatched_calls": 2,
            "successful_calls": 1,
            "abnormal_calls": 1,
            "pending_usage_calls": 0,
            "cost_usd": None,
            "unpriced_calls": 2,
            "confirmed_input_tokens": 10,
            "confirmed_output_tokens": 2,
            "confirmed_tokens": 12,
        }
    ]
    assert old_department.id != current_department.id
    logs = await get_json(http, "calls", params)
    assert logs["total"] == 3
    log = {item["status"]: item for item in logs["items"]}
    assert log["failed"] == {
        "call_id": str(failed.call_id),
        "request_id": None,
        "queue_wait_ms": None,
        "employee_id": str(employee.id),
        "employee_name": "员工甲",
        "department_id": str(old_department.id),
        "department_name": "客服部",
        "model_id": "provider/report-model",
        "started_at": failed.started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "dispatched": True,
        "status": "failed",
        "duration_ms": 123,
        "error_category": "upstream_error",
        "input_tokens": 6,
        "output_tokens": 1,
        "total_tokens": 7,
        "usage_status": "confirmed",
        "cost_usd": None,
        "price_version": None,
        "input_usd_per_million": None,
        "output_usd_per_million": None,
    }
    assert (log["rejected"]["dispatched"], log["rejected"]["total_tokens"]) == (False, None)


async def test_openapi_advertises_admin_query_and_error_json():
    schema = api.openapi()
    for route, response_model, route_filter in (
        ("usage", "UsageSummary", {"group_by", "sort", "page", "page_size"}),
        ("usage/trend", "UsageTrend", {"bucket", "dimension"}),
        ("calls", "UsageCalls", {"status", "call_id", "page", "page_size"}),
    ):
        operation = schema["paths"][f"/api/admin/{route}"]["get"]
        assert {param["name"] for param in operation["parameters"]} == route_filter | {
            "from",
            "to",
            "employee_id",
            "department_id",
            "model_id",
        }
        assert operation["responses"]["200"]["content"]["application/json"]["schema"][
            "$ref"
        ].endswith(f"/{response_model}")
        error_schema = operation["responses"]["422"]["content"]["application/json"]["schema"]
        assert error_schema["$ref"].endswith("/UsageQueryError")
    assert set(schema["components"]["schemas"]["UsageWindow"]["properties"]) == {
        "from",
        "to",
        "timezone",
    }


async def test_window_rejects_epoch_number_instead_of_rfc3339(report):
    http, _, window = report
    epoch = str(int(datetime.fromisoformat(window["from"]).timestamp()))
    result = await http.get("calls", params=window | {"from": epoch})
    assert (result.status_code, result.json()) == (422, {"error": {"code": "invalid_request"}})


async def test_missing_coverage_and_pending_receipts_are_not_fabricated_zero(report, deployment):
    http, record, window = report
    rostered, department = await add_roster(deployment)
    missing = await record(status="interrupted", usage_status="pending")
    measured_zero = await record(0)
    summary = await get_json(http, "usage", window | {"group_by": "employee"})
    assert summary["coverage"]["status"] == "unavailable"
    assert summary["coverage"]["collecting_since"] is None
    assert summary["coverage"]["projected_through"] is None
    groups = {item["group_id"]: item for item in summary["items"]}
    empty = groups[str(rostered.id)]
    assert empty["dispatched_calls"] is None and empty["confirmed_tokens"] is None
    pending = groups[str(missing.employee_id)]
    assert pending["dispatched_calls"] == 1 and pending["pending_usage_calls"] == 1
    assert pending["confirmed_tokens"] is None
    zero = groups[str(measured_zero.employee_id)]
    assert zero["confirmed_tokens"] == 0 and zero["pending_usage_calls"] == 0
    incompatible = await get_json(
        http,
        "usage",
        window
        | {
            "group_by": "employee",
            "employee_id": str(rostered.id),
            "department_id": str(uuid4()),
        },
    )
    assert incompatible["total"] == 0
    department_report = await get_json(
        http, "calls", window | {"department_id": str(department.id)}
    )
    assert (
        department_report["items"] == []
        and department_report["coverage"]["status"] == "unavailable"
    )


async def test_partial_startup_coverage_does_not_make_zero(report, deployment, monkeypatch):
    http, _, window = report
    employee, _ = await add_roster(deployment)
    start, end = (datetime.fromisoformat(window[key]) for key in ("from", "to"))
    coverage_reader(
        monkeypatch,
        UsageCoverageMetadata(start + timedelta(hours=1), end, False),
        employee.enterprise_id,
    )
    usage = await get_json(http, "usage", window | {"group_by": "employee"})
    assert usage["coverage"]["status"] == "partial"
    assert usage["items"][0]["dispatched_calls"] is None


async def test_scope_is_applied_to_grouped_and_call_totals(report, deployment):
    http, record, window = report
    remote, foreign_department = await add_roster(deployment, enterprise=deployment[1])
    shared_id = uuid4()
    local = await record(5, call_id=shared_id)
    await record(
        999,
        enterprise_id=deployment[1],
        call_id=shared_id,
        employee_id=remote.id,
        department_id=foreign_department.id,
    )
    calls = await get_json(http, "calls", window | {"page_size": 1, "call_id": str(shared_id)})
    assert calls["total"] == 1 and len(calls["items"]) == 1
    assert calls["items"][0]["employee_id"] == str(local.employee_id)
    assert calls["items"][0]["total_tokens"] == 5
    for mode in ("employee", "department"):
        summary = await get_json(http, "usage", window | {"group_by": mode, "page_size": 1})
        assert summary["total"] == 1 and summary["items"][0]["confirmed_tokens"] == 5
    for path, options in (("calls", {}), ("usage", {"group_by": "employee"})):
        foreign = await get_json(http, path, window | options | {"employee_id": str(remote.id)})
        assert foreign["total"] == 0 and foreign["items"] == []
        spoof = await http.get(path, params=window | options | {"enterprise_id": deployment[1]})
        assert (spoof.status_code, spoof.json()) == (422, {"error": {"code": "invalid_request"}})


async def test_employee_bearer_is_not_admin_authority_for_usage_reports(report):
    async with client() as http:
        for path, params in (
            ("calls", {}),
            ("usage", {"group_by": "employee"}),
            ("usage/trend", {"bucket": "day"}),
        ):
            denied = await http.get(
                path, params=params, headers={"Authorization": "Bearer employee-only"}
            )
            assert (denied.status_code, denied.json()) == (
                401,
                {"error": {"code": "not_authenticated"}},
            )
            assert denied.headers["Cache-Control"] == "no-store"


async def test_default_uses_latest_30_days_and_can_pin_only_the_end(report):
    http, _, window = report
    default = (await get_json(http, "calls", {}))["window"]
    assert datetime.fromisoformat(default["to"]) - datetime.fromisoformat(
        default["from"]
    ) == timedelta(days=30)
    pinned = (await get_json(http, "usage", {"group_by": "employee", "to": window["to"]}))["window"]
    assert datetime.fromisoformat(pinned["to"]) == datetime.fromisoformat(window["to"])
    assert datetime.fromisoformat(default["from"]) <= datetime.fromisoformat(pinned["from"])


async def test_hourly_trend_uses_dispatched_call_scope_and_utc_boundaries(report, deployment):
    http, record, window = report
    employee, current_department = await add_roster(deployment)
    previous_department = uuid4()
    hour = datetime.fromisoformat(window["from"]).replace(minute=0, second=0)
    start = hour + timedelta(minutes=15)
    next_hour = hour + timedelta(hours=1)
    end = hour + timedelta(hours=2)
    attribution = {"employee_id": employee.id, "department_id": previous_department}
    await record(5, **attribution, started_at=start)
    await record(7, **attribution, started_at=start, status="failed")
    await record(**attribution, started_at=next_hour, status="interrupted")
    await record(**attribution, started_at=next_hour, status="rejected", dispatched=False)
    await record(99, **(attribution | {"department_id": current_department.id}), started_at=start)
    await record(99, **(attribution | {"employee_id": uuid4()}), started_at=start)
    await record(99, **attribution, started_at=start, model_id="other-model")
    await record(99, **attribution, started_at=start, enterprise_id=deployment[1])
    await record(99, **attribution, started_at=start - timedelta(microseconds=1))
    await record(99, **attribution, started_at=end)

    response = await get_json(
        http,
        "usage/trend",
        {
            "from": start.astimezone(timezone(timedelta(hours=8))).isoformat(),
            "to": end.isoformat(),
            "employee_id": str(employee.id),
            "department_id": str(previous_department),
            "model_id": "provider/report-model",
            "bucket": "hour",
        },
    )
    assert set(response) == {"window", "coverage", "bucket", "points", "totals"}
    assert response["bucket"] == "hour"
    assert response["window"]["timezone"] == "UTC"
    assert response["coverage"]["status"] == "unavailable"
    assert response["points"] == [
        {"time": hour.strftime("%Y-%m-%dT%H:%M:%SZ"), "input_tokens": 10, "output_tokens": 2},
        {
            "time": next_hour.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "input_tokens": None,
            "output_tokens": None,
        },
    ]
    assert response["totals"] == {
        "dispatched_calls": 3,
        "successful_calls": 1,
        "confirmed_tokens": 12,
        "pending_usage_calls": 1,
        "cost_usd": None,
        "unpriced_calls": 3,
    }


@pytest.mark.parametrize(
    "covered_from_start, has_gaps, expected_status, first, second, total",
    [
        (True, False, "complete", 0, 0, 0),
        (False, False, "partial", None, 0, None),
        (True, True, "partial", None, None, None),
    ],
)
async def test_daily_trend_zero_requires_coverage_of_requested_bucket_slice(
    report,
    deployment,
    monkeypatch,
    covered_from_start,
    has_gaps,
    expected_status,
    first,
    second,
    total,
):
    http, _, window = report
    midnight = datetime.fromisoformat(window["from"]).replace(hour=0, minute=0, second=0)
    next_day = midnight + timedelta(days=1)
    start, end = midnight + timedelta(hours=7), next_day + timedelta(hours=3)
    since = start if covered_from_start else start + timedelta(hours=1)
    coverage_reader(
        monkeypatch, UsageCoverageMetadata(since, end, has_gaps), deployment[0].admin_enterprise_id
    )
    result = await get_json(
        http, "usage/trend", {"from": start.isoformat(), "to": end.isoformat(), "bucket": "day"}
    )
    assert result["bucket"] == "day"
    assert result["coverage"]["status"] == expected_status
    assert result["points"] == [
        {
            "time": midnight.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "input_tokens": first,
            "output_tokens": first,
        },
        {
            "time": next_day.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "input_tokens": second,
            "output_tokens": second,
        },
    ]
    assert result["totals"] == {
        "dispatched_calls": total,
        "successful_calls": total,
        "confirmed_tokens": total,
        "pending_usage_calls": total,
        "cost_usd": "0" if total == 0 else None,
        "unpriced_calls": total,
    }


async def test_daily_trend_retains_null_receipts_in_covered_bucket(report, deployment, monkeypatch):
    http, record, window = report
    start = datetime.fromisoformat(window["from"]).replace(hour=0, minute=0, second=0)
    next_day = start + timedelta(days=1)
    end = start + timedelta(days=2)
    coverage_reader(
        monkeypatch, UsageCoverageMetadata(start, end, False), deployment[0].admin_enterprise_id
    )
    pending = await record(started_at=start, status="interrupted")
    await record(0, started_at=next_day)
    params = {"from": start.isoformat(), "to": end.isoformat(), "bucket": "day"}
    all_calls = await get_json(http, "usage/trend", params)
    assert [(p["input_tokens"], p["output_tokens"]) for p in all_calls["points"]] == [
        (None, None),
        (0, 0),
    ]
    filtered = await get_json(
        http, "usage/trend", params | {"employee_id": str(pending.employee_id)}
    )
    assert filtered["totals"] == {
        "dispatched_calls": 1,
        "successful_calls": 0,
        "confirmed_tokens": None,
        "cost_usd": None,
        "unpriced_calls": 1,
        "pending_usage_calls": 1,
    }


async def test_trend_limits_hourly_window_and_rejects_non_trend_filters(report):
    http, _, window = report
    end = datetime.fromisoformat(window["from"]).replace(minute=15, second=0)
    start = end - timedelta(hours=24)
    params = {"from": start.isoformat(), "to": end.isoformat(), "bucket": "hour"}
    legacy = await get_json(http, "usage/trend", params)
    assert len(legacy["points"]) == 25
    assert all(p["input_tokens"] is None and p["output_tokens"] is None for p in legacy["points"])
    assert all(value is None for value in legacy["totals"].values())
    too_long = await http.get("usage/trend", params=params | window)
    assert (too_long.status_code, too_long.json()) == (422, {"error": {"code": "invalid_window"}})
    for invalid in (
        {"bucket": "week"},
        {"dimension": "employee"},
        {"page": 1},
        {"enterprise_id": "other"},
    ):
        result = await http.get("usage/trend", params=params | invalid)
        assert (result.status_code, result.json()) == (422, {"error": {"code": "invalid_request"}})
    grouped = await get_json(http, "usage/trend", params | {"dimension": "model"})
    assert grouped.pop("analysis") == {
        "series": [],
        "points": [{"time": point["time"], "values": []} for point in legacy["points"]],
    }
    assert grouped == legacy


async def test_model_trend_uses_fixed_cost_and_bucket_coverage(report, deployment, monkeypatch):
    http, record, window = report
    hour = datetime.fromisoformat(window["from"]).replace(minute=0, second=0)
    start = hour + timedelta(minutes=15)
    end = hour + timedelta(hours=4)
    coverage_reader(
        monkeypatch,
        UsageCoverageMetadata(hour + timedelta(hours=1), end, False),
        deployment[0].admin_enterprise_id,
    )
    price = {"version": "fixture-v1", "input_usd_per_million": "1", "output_usd_per_million": "2"}
    alpha = {"model_id": "fixture/alpha", "started_at": hour + timedelta(hours=1)}
    beta = {"model_id": "fixture/beta", "started_at": hour + timedelta(hours=2)}
    await record(7, **alpha, price=price, status="failed")
    await record(4, **alpha)
    await record(**beta, price=price, status="interrupted")
    await record(0, **(alpha | {"started_at": beta["started_at"]}), price=price)
    await record(**(beta | {"model_id": "rejected"}), dispatched=False, status="rejected")
    params = {
        "from": start.astimezone(timezone(timedelta(hours=8))).isoformat(),
        "to": end.isoformat(),
        "bucket": "hour",
    }
    legacy = await get_json(http, "usage/trend", params)
    grouped = await get_json(http, "usage/trend", params | {"dimension": "model"})
    analysis = grouped.pop("analysis")
    assert grouped == legacy
    assert analysis["series"] == [
        {"id": "fixture/alpha", "name": "fixture/alpha", "dispatched_calls": 3},
        {"id": "fixture/beta", "name": "fixture/beta", "dispatched_calls": 1},
    ]
    assert [point["time"] for point in analysis["points"]] == [
        (hour + timedelta(hours=offset)).strftime("%Y-%m-%dT%H:%M:%SZ") for offset in range(4)
    ]
    assert [point["values"] for point in analysis["points"]] == [
        [
            _analysis_value("fixture/alpha", None, None, None),
            _analysis_value("fixture/beta", None, None, None),
        ],
        [
            _analysis_value("fixture/alpha", 2, "0.00000800000000", 1),
            _analysis_value("fixture/beta", 0, "0", 0),
        ],
        [
            _analysis_value("fixture/alpha", 1, "0.00000000000000", 0),
            _analysis_value("fixture/beta", 1, None, 1),
        ],
        [_analysis_value("fixture/alpha", 0, "0", 0), _analysis_value("fixture/beta", 0, "0", 0)],
    ]


def _analysis_value(series_id, dispatched_calls, cost_usd, unpriced_calls):
    return {
        "series_id": series_id,
        "dispatched_calls": dispatched_calls,
        "cost_usd": cost_usd,
        "unpriced_calls": unpriced_calls,
    }


async def test_department_trend_only_resolves_names_in_its_enterprise(report, deployment):
    http, record, window = report
    employee, local = await add_roster(deployment)
    _, foreign = await add_roster(deployment, enterprise=deployment[1])
    await record(8, employee_id=employee.id, department_id=local.id)
    await record(3, employee_id=employee.id, department_id=foreign.id)
    await record(2, employee_id=employee.id, department_id=foreign.id, model_id="ignored")
    await record(2, department_id=foreign.id)
    await record(90, employee_id=employee.id, department_id=local.id, enterprise_id=deployment[1])
    params = window | {
        "bucket": "day",
        "employee_id": str(employee.id),
        "model_id": "provider/report-model",
    }
    grouped = await get_json(http, "usage/trend", params | {"dimension": "department"})
    analysis = grouped.pop("analysis")
    assert grouped == await get_json(http, "usage/trend", params)
    local_series = {"id": str(local.id), "name": local.name, "dispatched_calls": 1}
    assert {item["id"]: item for item in analysis["series"]} == {
        str(local.id): local_series,
        str(foreign.id): {"id": str(foreign.id), "name": str(foreign.id), "dispatched_calls": 1},
    }
    filtered = await get_json(
        http, "usage/trend", params | {"dimension": "department", "department_id": str(local.id)}
    )
    assert filtered["analysis"]["series"] == [local_series]
    assert filtered["totals"]["dispatched_calls"] == 1


async def test_trend_sums_all_rows_outside_top_six(report):
    http, record, window = report
    start = datetime.fromisoformat(window["from"]).replace(minute=0, second=0)
    next_hour = start + timedelta(hours=1)
    price = {"version": "fixture-v1", "input_usd_per_million": "1", "output_usd_per_million": "2"}
    leaders = [("z", 3), ("__other__", 2), ("a", 2), ("b", 2), ("c", 2), ("d", 2)]
    for model, calls in leaders:
        for _ in range(calls):
            await record(3, model_id=model, started_at=start)
    await record(8, model_id="f", started_at=start, price=price)
    await record(4, model_id="g", started_at=start)
    await record(model_id="g", started_at=next_hour)
    params = {
        "from": start.isoformat(),
        "to": (next_hour + timedelta(hours=1)).isoformat(),
        "bucket": "hour",
    }
    grouped = await get_json(http, "usage/trend", params | {"dimension": "model"})
    analysis = grouped.pop("analysis")
    assert grouped == await get_json(http, "usage/trend", params)
    assert analysis["series"][:-1] == [
        {"id": model, "name": model, "dispatched_calls": calls} for model, calls in leaders
    ]
    other = analysis["series"][-1]
    assert (other["name"], other["dispatched_calls"]) == ("其他", 3)
    assert other["id"] not in {model for model, _ in leaders}
    assert [point["values"][-1] for point in analysis["points"]] == [
        _analysis_value(other["id"], 2, "0.00000900000000", 1),
        _analysis_value(other["id"], 1, None, 1),
    ]
    assert grouped["totals"]["dispatched_calls"] == 16


async def test_summary_ranks_departments_by_confirmed_tokens_before_pagination(report):
    http, record, window = report
    departments = [UUID(int=i) for i in range(1, 7)]
    for department, tokens in zip(departments, (None, 3, 10, 15, 10, 0), strict=True):
        await record(tokens, department_id=department)

    params = window | {"group_by": "department", "page_size": 3}
    default = await get_json(http, "usage", params)
    assert [row["group_id"] for row in default["items"]] == [str(d) for d in departments[:3]]
    for page, ids, tokens in ((1, (4, 3, 5), (15, 10, 10)), (2, (2, 6, 1), (3, 0, None))):
        result = await get_json(http, "usage", params | {"sort": "confirmed_tokens", "page": page})
        assert result["total"] == 6 and result["page"] == page
        assert [(row["group_id"], row["confirmed_tokens"]) for row in result["items"]] == list(
            zip((str(UUID(int=i)) for i in ids), tokens, strict=True)
        )


async def test_summary_ranks_covered_idle_employees_ahead_of_pending(
    report, deployment, monkeypatch
):
    http, record, window = report
    idle, department = await add_roster(deployment)
    await record(department_id=department.id)
    start, end = (datetime.fromisoformat(window[key]) for key in ("from", "to"))
    coverage_reader(monkeypatch, UsageCoverageMetadata(start, end, False), idle.enterprise_id)
    result = await get_json(
        http,
        "usage",
        window
        | {
            "group_by": "employee",
            "department_id": str(department.id),
            "sort": "confirmed_tokens",
            "page_size": 1,
        },
    )
    assert result["total"] == 2
    assert [(row["group_id"], row["confirmed_tokens"]) for row in result["items"]] == [
        (str(idle.id), 0)
    ]


async def test_admin_reads_real_projection_coverage_and_fails_closed_on_gap(
    report,
    deployment,
    record_property,
):
    http, _, _ = report
    cfg, _, sessions = deployment
    employee, current = await add_roster(deployment)
    idle_employee, previous = await add_roster(deployment, department_name="客服部")
    enterprise = cfg.admin_enterprise_id

    def event(department_id, *, tokens=None, model="synthetic/usage-fixture"):
        return UsageEvent(
            enterprise_id=enterprise,
            call_id=uuid4(),
            employee_id=employee.id,
            department_id=department_id,
            started_at=datetime.now(UTC),
            model_id=model,
            dispatched=True,
            status="completed",
            duration_ms=23,
            usage_status="confirmed" if tokens is not None else "pending",
            input_tokens=tokens,
            output_tokens=0 if tokens is not None else None,
            total_tokens=tokens,
        )

    async with Redis.from_url(os.environ["AUTH_TEST_REDIS_URL"], decode_responses=True) as redis:
        recorder = UsageRecorder(redis)
        try:
            # Bookend the report interval with real Redis stream IDs, which have millisecond precision.
            await recorder.emit(event(previous.id))
            start = datetime.now(UTC)
            await recorder.emit(event(previous.id, tokens=800))
            await recorder.emit(event(current.id, tokens=200))
            await recorder.emit(event(current.id))
            end = datetime.now(UTC)
            await asyncio.sleep(0.01)
            await recorder.emit(event(current.id))
            queued = (await get_json(http, "calls", {}))["coverage"]
            assert queued.get("pending_events") == 5
            assert queued["oldest_pending_ms"] >= 10
            assert queued.get("known_loss") is False and queued["has_gaps"]
            assert queued["status"] == "unavailable" and queued["projected_through"] is None
            assert (
                await project_batch(redis, sessions, enterprise, consumer="admin-usage-test") == 5
            )

            window = {"from": start.isoformat(), "to": end.isoformat()}
            employees = await get_json(http, "usage", window | {"group_by": "employee"})
            departments = await get_json(http, "usage", window | {"group_by": "department"})
            calls = await get_json(http, "calls", window)
            coverage = employees["coverage"]
            assert coverage["status"] == "complete" and not coverage["has_gaps"]
            assert coverage["pending_events"] == 0 and coverage["oldest_pending_ms"] is None
            assert coverage["known_loss"] is False
            assert datetime.fromisoformat(coverage["collecting_since"]) <= start
            assert datetime.fromisoformat(coverage["projected_through"]) >= end
            assert calls["coverage"] == departments["coverage"] == coverage
            rows = {item["group_id"]: item for item in employees["items"]}
            assert rows[str(employee.id)]["confirmed_tokens"] == 1000
            assert rows[str(employee.id)]["pending_usage_calls"] == 1
            assert rows[str(idle_employee.id)]["confirmed_tokens"] == 0
            assert {
                item["group_id"]: item["confirmed_tokens"] for item in departments["items"]
            } == {
                str(previous.id): 800,
                str(current.id): 200,
            }
            assert calls["total"] == 3

            # A worker-discarded event marks a real gap even after the queue has drained.
            await recorder.emit(event(current.id, model="synthetic/invalid\0"))
            assert (
                await project_batch(redis, sessions, enterprise, consumer="admin-usage-test") == 1
            )
            gapped = await get_json(http, "usage", window | {"group_by": "employee"})
            gapped_calls = await get_json(http, "calls", window)
            assert (
                gapped["coverage"]
                == gapped_calls["coverage"]
                == {
                    "source": "ajazz_usage_projection",
                    "status": "unavailable",
                    "collecting_since": coverage["collecting_since"],
                    "projected_through": None,
                    "has_gaps": True,
                    "pending_events": 0,
                    "oldest_pending_ms": None,
                    "known_loss": True,
                }
            )
            rows = {item["group_id"]: item for item in gapped["items"]}
            assert rows[str(idle_employee.id)]["confirmed_tokens"] is None
            assert rows[str(employee.id)]["confirmed_tokens"] == 1000
            assert gapped_calls["items"] == calls["items"]

            record_property(
                "ticket18_responses",
                json.dumps(
                    {
                        "window_query": window,
                        "usage_by_employee": employees,
                        "usage_by_department": departments,
                        "calls": calls,
                        "usage_after_projection_gap": gapped,
                        "calls_after_projection_gap": gapped_calls,
                    },
                    ensure_ascii=False,
                ),
            )
        finally:
            await redis.delete(*_usage_keys(enterprise))
