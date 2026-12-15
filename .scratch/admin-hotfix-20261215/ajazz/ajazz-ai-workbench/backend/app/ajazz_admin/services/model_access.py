"""Roster-scoped model access administration over the runtime policy repository."""

from collections.abc import Callable
from dataclasses import replace
from uuid import UUID

from ajazz_workbench.config import Settings
from ajazz_workbench.contracts.model_access import (
    EmployeeModelAccessMode,
    ModelAccessSnapshot,
    ModelGroup,
    ModelGroupCreate,
)
from ajazz_workbench.contracts.model_policy import AuthorizedModel
from ajazz_workbench.gateway_deployment import DeploymentUnavailable, gateway_config
from ajazz_workbench.model_policy import ModelCatalogUnavailable, fetch_model_catalog
from ajazz_workbench.models import EmploymentStatus
from ajazz_workbench.repositories.model_access import (
    ModelAccessUnavailable,
    first_login_snapshot_id,
)
from ajazz_workbench.repositories.roster import first_login_group_id
from ajazz_workbench.services.model_access import effective_models
from pydantic import ValidationError
from redis.asyncio import Redis
from sqlalchemy.exc import NoResultFound
from sqlalchemy.ext.asyncio import AsyncSession

from ajazz_admin.contracts.model_access import (
    AdminCatalog,
    CustomizeEmployeeModelAccess,
    DepartmentModelAccess,
    DepartmentModelAccessWrite,
    EmployeeModelAccess,
    EmployeeModelAccessWrite,
    FirstLoginDefault,
    FirstLoginDefaultWrite,
    FirstLoginModelsWrite,
    GroupDepartmentModelAccess,
    GroupEmployeeModelAccess,
    InactiveModel,
    InactiveReason,
    ModelAccessTarget,
)
from ajazz_admin.repositories import roster as admin_roster
from ajazz_admin.repositories.model_access import AdminModelAccessRepository, ModelAccessConflict
from ajazz_admin.services.model_catalog import required_model_catalog
from ajazz_admin.services.roster import TargetNotFound


class WritesDisabled(Exception):
    pass


class ModelsNotApproved(Exception):
    pass


class ModelsOutsideDepartment(Exception):
    pass


class DepartmentRuleUnavailable(Exception):
    pass


class AdminModelAccess:
    def __init__(
        self,
        session: AsyncSession,
        ledger: Redis,
        settings: Settings,
        enterprise: str,
        *,
        on_target: Callable[[UUID], None] | None = None,
    ):
        self.session = session
        self.on_target = on_target
        self.repository = AdminModelAccessRepository(ledger)
        self.settings = settings
        self.enterprise = enterprise

    async def _policy(
        self,
        employee: UUID | None,
        department: UUID | None,
        *,
        proposed_mode: EmployeeModelAccessMode | None = None,
        has_first_login_selection: bool = False,
    ) -> tuple[tuple[AuthorizedModel, ...], ModelAccessSnapshot, str]:
        try:
            config = gateway_config(self.settings)
            if self.enterprise != self.settings.dingtalk_corp_id or not (
                config and config.deployment_digest
            ):
                raise ModelAccessUnavailable
            catalog = await fetch_model_catalog(config)
            snapshot = await self.repository.read_snapshot(
                self.enterprise, employee, department, deployment_digest=config.deployment_digest,
                explicit_department_ids=config.explicit_department_ids,
                proposed_mode=proposed_mode,
                has_first_login_selection=has_first_login_selection,
            )
        except (DeploymentUnavailable, ModelCatalogUnavailable, ValidationError):
            raise ModelAccessUnavailable from None
        return catalog, snapshot, config.deployment_digest

    async def catalog(self) -> AdminCatalog:
        catalog, _, _ = await self._policy(None, None)
        return AdminCatalog(
            items=catalog, writes_enabled=self.settings.admin_model_access_writes_enabled,
            required_models=required_model_catalog(
                (model.id for model in catalog), self.settings.admin_required_models,
            ),
        )

    def _require_writes(self) -> None:
        if not self.settings.admin_model_access_writes_enabled:
            raise WritesDisabled

    async def list_groups(self) -> list[ModelGroup]:
        return await self.repository.list_groups(self.enterprise)

    async def first_login_default(self) -> FirstLoginDefault:
        return await self.repository.first_login_default(self.enterprise)

    async def save_first_login_default(
        self, data: FirstLoginDefaultWrite, actor: str
    ) -> FirstLoginDefault:
        self._require_writes()
        digest = ""
        group = None
        snapshot = False
        if isinstance(data, FirstLoginModelsWrite) or data.model_group_id is not None:
            catalog, _, digest = await self._policy(None, None)
            if isinstance(data, FirstLoginModelsWrite):
                selected = sorted(set(data.model_ids))
                try:
                    group = next((g for g in await self.list_groups() if g.model_ids == selected), None)
                except ModelAccessUnavailable:
                    # A damaged manual group cannot be reused. The catalog still validates this list.
                    pass
                if group is None:
                    # Prior grants pin their own list independently of the reusable default ID.
                    group = ModelGroup(
                        id=first_login_snapshot_id(self.enterprise),
                        name="首次登录默认模型组",
                        model_ids=selected,
                    )
                    snapshot = True
            else:
                group = await self.repository.get_group(self.enterprise, data.model_group_id)
                if group is None:
                    raise TargetNotFound
            # Every model the gateway offers is a first-login choice, not only the required names.
            approved = {model.id for model in catalog}
            if not approved.issuperset(group.model_ids):
                raise ModelsNotApproved
        return await self.repository.save_first_login_default(
            self.enterprise, data.expected_revision, actor, deployment_digest=digest,
            group=group, snapshot=snapshot,
        )

    async def create_group(self, data: ModelGroupCreate) -> ModelGroup:
        self._require_writes()
        catalog, _, digest = await self._policy(None, None)
        if not {model.id for model in catalog}.issuperset(data.model_ids):
            raise ModelsNotApproved
        return await self.repository.create_group(self.enterprise, data, deployment_digest=digest)

    async def _group_models(self, group_id: UUID) -> frozenset[str]:
        group = await self.repository.get_group(self.enterprise, group_id)
        if group is None:
            raise TargetNotFound
        return frozenset(group.model_ids)

    async def department(
        self,
        department_id: UUID,
        *,
        write: DepartmentModelAccessWrite | None = None,
        actor: str = "",
    ) -> DepartmentModelAccess:
        if write is not None:
            self._require_writes()
        if await admin_roster.find_department(self.session, self.enterprise, department_id) is None:
            raise TargetNotFound
        if self.on_target is not None:
            self.on_target(department_id)
        catalog, snapshot, _ = await self._policy(None, department_id)
        approved, callable_ids = _catalog_ids(catalog)
        if write is not None:
            if write.expected_revision != snapshot.revision:
                raise ModelAccessConflict
            if isinstance(write, GroupDepartmentModelAccess):
                group_id = write.model_group_id
                selected = await self._group_models(group_id)
            else:
                group_id = None
                selected = frozenset(write.model_ids)
            if not selected <= approved:
                raise ModelsNotApproved
            if selected and not snapshot.department_available:
                raise DepartmentRuleUnavailable
            revision = await self.repository.compare_and_set(
                self.enterprise,
                ModelAccessTarget("department", department_id),
                write.expected_revision,
                selected,
                actor,
                model_group_id=group_id,
            )
            snapshot = replace(
                snapshot, revision=revision, department=selected, department_group_id=group_id
            )
        effective = snapshot.department & callable_ids if snapshot.department_available else frozenset()
        return DepartmentModelAccess(
            department_id=department_id,
            revision=snapshot.revision,
            model_group_id=snapshot.department_group_id,
            configured_model_ids=sorted(snapshot.department),
            effective_model_ids=sorted(effective),
            inactive_models=[
                InactiveModel(
                    model_id=model, reason=_inactive_reason(snapshot, approved, callable_ids, model)
                )
                for model in sorted(snapshot.department - effective)
            ],
        )

    async def employee(
        self,
        employee_id: UUID,
        *,
        write: EmployeeModelAccessWrite | None = None,
        actor: str = "",
    ) -> EmployeeModelAccess:
        if write is not None:
            self._require_writes()
        try:
            employee, _, verified = await admin_roster.get_employee(
                self.session, self.enterprise, employee_id, for_update=write is not None
            )
        except NoResultFound:
            raise TargetNotFound from None
        # Hold the same row lock as roster transfers until Redis accepts or rejects the edit.
        department_id = employee.department_id
        if self.on_target is not None:
            self.on_target(employee_id)
        if write is not None and write.expected_department_id != department_id:
            raise ModelAccessConflict
        initial_group = (
            await first_login_group_id(self.session, self.enterprise, employee_id) if verified else None
        )
        has_selection = initial_group is not None
        catalog, snapshot, _ = await self._policy(
            employee_id,
            department_id,
            proposed_mode=write.mode if write is not None else None,
            has_first_login_selection=has_selection,
        )
        approved, callable_ids = _catalog_ids(catalog)
        if write is not None:
            if write.expected_revision != snapshot.revision:
                raise ModelAccessConflict
            group_id = None
            if isinstance(write, GroupEmployeeModelAccess):
                group_id = write.model_group_id
                selected = await self._group_models(group_id)
            elif isinstance(write, CustomizeEmployeeModelAccess):
                selected = frozenset(write.model_ids)
            else:
                selected = None
            if selected:
                if not selected <= approved:
                    raise ModelsNotApproved
                if not snapshot.department_available or not selected <= snapshot.department:
                    raise ModelsOutsideDepartment
            revision = await self.repository.compare_and_set(
                self.enterprise,
                ModelAccessTarget("employee", employee_id),
                write.expected_revision,
                selected,
                actor,
                model_group_id=group_id,
            )
            # Return the snapshot accepted by CAS, not a later concurrent edit or deployment.
            snapshot = replace(
                snapshot,
                revision=revision,
                personal=selected,
                legacy_grants=None,
                employee_group_id=group_id,
            )
        requires_explicit_restore = has_selection and snapshot.inherits_implicitly
        eligibility: InactiveReason | None = None
        if employee.status != EmploymentStatus.ACTIVE:
            eligibility = "employee_disabled"
        elif not verified:
            eligibility = "employee_unverified"
        elif requires_explicit_restore:
            # Keep the revision and department editable without advertising legacy access.
            eligibility = "legacy_grant_missing"
        effective = effective_models(snapshot, callable_ids) if eligibility is None else frozenset()
        configured = snapshot.personal
        desired = snapshot.enterprise_default if configured is None else configured
        mode = "default" if configured is None else "custom"
        ceiling = snapshot.department & approved if snapshot.department_available else frozenset()
        personal_only = snapshot.personal_only_department
        return EmployeeModelAccess(
            employee_id=employee_id,
            department_id=department_id,
            mode="group" if snapshot.employee_group_id is not None else mode,
            revision=snapshot.revision,
            model_group_id=snapshot.employee_group_id,
            configured_model_ids=None if configured is None else sorted(configured),
            enterprise_default_model_ids=sorted(snapshot.enterprise_default),
            requires_explicit_restore=requires_explicit_restore,
            is_first_login_group=has_selection and snapshot.employee_group_id == initial_group,
            department_model_ids=sorted(ceiling),
            group_department_model_ids=sorted(ceiling) if personal_only is None else [],
            custom_department_model_ids=sorted(
                personal_only & approved if personal_only is not None else ceiling
            ),
            effective_model_ids=sorted(effective),
            inactive_models=[
                InactiveModel(
                    model_id=model,
                    reason=eligibility or _inactive_reason(snapshot, approved, callable_ids, model),
                )
                for model in sorted(desired - effective)
            ],
        )


def _catalog_ids(catalog: tuple[AuthorizedModel, ...]) -> tuple[frozenset[str], frozenset[str]]:
    # Keep configured grants intact; native sessions and gateway calls both require text.
    return (
        frozenset(model.id for model in catalog),
        frozenset(model.id for model in catalog if model.capabilities.text),
    )


def _inactive_reason(
    snapshot: ModelAccessSnapshot, approved: frozenset[str], callable_ids: frozenset[str], model: str
) -> InactiveReason:
    if not snapshot.department_available:
        return "department_rule_unavailable"
    if model not in snapshot.department:
        return "not_in_department"
    if model not in approved:
        return "not_in_catalog"
    if model not in callable_ids:
        return "text_not_supported"
    return "legacy_grant_missing"
