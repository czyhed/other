"""Prepare and check the validation launcher's private Desktop and Hermes preferences."""

import json
import sys
from pathlib import Path

from agent.runtime_scope import bind_profile_scope
from agent.skill_utils import get_external_skills_dirs
from gateway.session_policy import _resolve_toolsets
from hermes_cli.config import atomic_config_replace, atomic_config_write, require_readable_config_before_write
from hermes_cli.config_defaults import DEFAULT_CONFIG
from hermes_cli.config_effective import load_user_config_effective
from hermes_cli.config_version_stamp import note_first_stamp
from hermes_cli.profiles import profiles_to_serve
from hermes_cli.workbench.profiles import BASE_TOOLSETS, EMPLOYEE_TOOLSETS, set_model_policy, tool_preferences
from hermes_constants import PROFILE_ID_RE, get_hermes_home, workbench_home_in_scope
from model_tools import get_tool_definitions
from toolsets import resolve_toolset
from utils.files import atomic_json_write, atomic_write_text

def configure(home: Path, files: Path, skills: Path, *, employee: bool = False) -> None:
    path = home / "config.yaml"
    config = require_readable_config_before_write(path)
    # Desktop's authority reads CLI selection and then folds in client toolsets.
    # It always folds in desktop_ui by name; schema assembly subtracts it last.
    prefs = {
        "terminal": {"cwd": str(files)},
        "skills": {"external_dirs": [str(skills)], "inline_shell": False},
        **tool_preferences(employee=employee),
    }
    unstamped = "_config_version" not in config
    changed = any(config.get(section, {}).get(key) != value
                  for section, values in prefs.items() for key, value in values.items())
    if changed or unstamped:
        for section, values in prefs.items():
            config.setdefault(section, {}).update(values)
        if unstamped:
            config["_config_version"] = DEFAULT_CONFIG["_config_version"]
            note_first_stamp(home, {}, config)
        # Managed search deliberately replaces old provider tiers and managed surface hints.
        if employee:
            atomic_config_replace(path, config)
        else:
            atomic_config_write(path, config)
    effective = load_user_config_effective(path, fail_closed=True)
    enabled = _resolve_toolsets({}, effective, "gui", safe_mode=False)
    schemas = get_tool_definitions(sorted(enabled), effective["agent"]["disabled_toolsets"], quiet_mode=True)
    names = {schema["function"]["name"] for schema in schemas}
    selected = EMPLOYEE_TOOLSETS if employee else BASE_TOOLSETS
    allowed = {tool for name in selected for tool in resolve_toolset(name)}
    if names != allowed:
        raise SystemExit(f"Refusing launch: GUI tools differ from validation policy: {sorted(names ^ allowed)}")


def update_json(path: Path, fields: dict) -> None:
    record = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    if any(record.get(key) != value for key, value in fields.items()):
        atomic_json_write(path, {**record, **fields})


def workspace_homes(root: Path, employee: Path) -> list[Path]:
    # A first login hasn't given the employee directory its identity markers yet.
    # Existing bots can still have the previous launcher's standalone template.
    # Runtime enumeration hides invalid homes. An upgrade must reject those layouts,
    # not silently start with a partially migrated workspace.
    candidates = (p for p in (root / 'profiles').iterdir() if PROFILE_ID_RE.fullmatch(p.name))
    if not workbench_home_in_scope(root, root) or any(not workbench_home_in_scope(p, root) for p in candidates):
        raise ValueError('Refusing linked profile state in the employee workspace')
    homes = dict.fromkeys([root, employee])
    installed = profiles_to_serve(True, include_standalone=True, include_parked=True)
    for name, home in installed:
        expected = root if name == 'default' else root / 'profiles' / name
        if home != expected:
            raise ValueError('Refusing a profile outside the verified workspace')
        homes[home] = None
    return list(homes)


def drain_orphaned_employee_gateway(profile: Path, files: Path) -> None:
    """Retire a pre-job-object Windows gateway left behind by its dead launcher."""
    import psutil
    from gateway.status import get_process_start_time, write_planned_stop_marker
    from hermes_cli.gateway_runtime_discovery import query_identify

    if get_hermes_home() != profile:
        raise ValueError('The planned stop must be scoped to the verified employee profile.')
    try:
        record = json.loads((profile / 'gateway.pid').read_text(encoding='utf-8-sig'))
        owner = query_identify(profile, timeout=2)
        pid = owner.get('pid')
        if (type(pid) is not int or pid <= 0 or owner.get('kind') != 'hermes-gateway'
                or owner.get('profile') != 'employee' or Path(owner['hermes_home']) != profile
                or record.get('pid') != pid or record.get('kind') != owner['kind']
                or Path(record['hermes_home']) != profile or type(owner.get('start_time')) is not int
                or record.get('start_time') != owner['start_time']
                or get_process_start_time(pid) != owner['start_time']):
            return
        child = psutil.Process(pid)
        if (child.parent() is not None or not Path(child.cwd()).samefile(files)
                or not Path(child.exe()).samefile(sys.executable)
                or child.cmdline()[1:] != ['-m', 'hermes_cli.main', 'gateway', 'run', '--quiet']):
            return
        if child.is_running() and write_planned_stop_marker(pid):
            child.wait(timeout=30)
    except (OSError, KeyError, TypeError, ValueError, psutil.Error):
        # A missing, unverified or still-draining owner is handled by normal startup.
        # The launcher can report occupancy. Never force-stop an ambiguous process.
        return


def main(base: Path, profile_name: str, skills: Path, policy=None) -> None:
    root, files, desktop = (base / name for name in ("hermes", "files", "desktop"))
    profile = root / "profiles" / profile_name
    if get_hermes_home() != profile or profile.resolve() != profile:
        raise SystemExit("Expected to run under the validation profile.")
    managed = profile_name == 'employee' and policy is not None
    homes = workspace_homes(root, profile) if managed else (root, profile)
    if sys.platform == 'win32' and managed:
        drain_orphaned_employee_gateway(profile, files)
    for home in homes:
        with bind_profile_scope(home, hydrate_secrets=False):
            configure(home, files, skills, employee=managed)
            if managed:
                set_model_policy(home, policy, host=home == root)
    if get_external_skills_dirs() != [skills]:
        raise SystemExit("Hermes did not resolve the validation skills directory.")
    active = root / "active_profile"
    if not active.exists() or active.read_text(encoding="utf-8-sig").strip() != profile.name:
        atomic_write_text(active, profile.name + "\n")
    update_json(desktop / "project-dir.json", {"dir": str(files)})
    update_json(desktop / "active-profile.json", {"profile": profile.name, "defaultRoute": {"connectionId": None, "profile": profile.name}})
    print(f"Profile: {profile}\nFiles: {files}\nExternal skills: {skills}\nEffective model toolsets: {', '.join(EMPLOYEE_TOOLSETS if managed else BASE_TOOLSETS)}", flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), json.loads(sys.argv[4]) if sys.argv[4:5] and sys.argv[4] else None)
