from collections.abc import Set as AbstractSet

from ajazz_workbench.contracts.model_access import ModelAccessSnapshot


def resolve_access(
    personal: AbstractSet[str] | None,
    enterprise_default: AbstractSet[str],
    department: AbstractSet[str],
    catalog: AbstractSet[str],
) -> frozenset[str]:
    selected = enterprise_default if personal is None else personal
    return frozenset(selected & department & catalog)


def effective_models(snapshot: ModelAccessSnapshot, catalog: AbstractSet[str]) -> frozenset[str]:
    if not snapshot.department_available:
        return frozenset()
    if snapshot.legacy_grants is not None:
        catalog = catalog & snapshot.legacy_grants
    return resolve_access(
        snapshot.personal, snapshot.enterprise_default, snapshot.department, catalog
    )
