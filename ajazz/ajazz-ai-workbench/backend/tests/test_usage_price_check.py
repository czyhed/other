"""Run the release check using only synthetic price files, never an environment file."""

import json
import subprocess
import sys

import pytest

ROW = {
    "model_id": "fixture/chat",
    "version": "fiction-1",
    "effective_at": "2020-01-01T00:00:00Z",
    "input_usd_per_million": "1",
    "output_usd_per_million": "2",
}
NEXT = ROW | {"version": "fiction-2", "effective_at": "2099-01-01T00:00:00Z"}


def check(tmp_path, candidate, previous=None, initialize=False):
    cmd = [sys.executable, "-m", "ajazz_workbench.usage_price_check"]
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps(candidate))
    if previous is not None:
        old = tmp_path / "previous.json"
        old.write_text(json.dumps(previous))
        cmd.extend(["--previous", str(old)])
    if initialize:
        cmd.append("--initialize")
    return subprocess.run([*cmd, str(path)], capture_output=True, text=True, check=False)


def test_append_normalized_price_definition(tmp_path):
    equivalent = ROW | {
        "input_usd_per_million": "1.0000",
        "currency": "USD",
        "unit": "per_million_tokens",
        "effective_at": "2020-01-01T08:00:00+08:00",
    }
    result = check(tmp_path, [NEXT, equivalent], [ROW])
    assert result.returncode == 0 and "1 added" in result.stdout


@pytest.mark.parametrize(
    "candidate",
    [
        [],
        [ROW | {"input_usd_per_million": "3"}],
        [ROW | {"output_usd_per_million": "1"}],
        [ROW | {"currency": "CNY"}],
        [ROW | {"unit": "per_token"}],
        [ROW | {"effective_at": "2021-01-01T00:00:00Z"}],
        [ROW, NEXT | {"effective_at": "2021-01-01T00:00:00Z"}],
        [ROW, NEXT, NEXT],
        [ROW, ROW | {"version": "duplicate-date"}],
        {"unrelated": "private-fixture"},
    ],
)
def test_deny_changed_or_retroactive_definitions(tmp_path, candidate):
    result = check(tmp_path, candidate, [ROW])
    assert result.returncode != 0
    assert "private-fixture" not in result.stderr


def test_initialization_is_explicit_and_cannot_backdate(tmp_path):
    assert check(tmp_path, [NEXT]).returncode != 0
    assert check(tmp_path, [NEXT], initialize=True).returncode == 0
    assert check(tmp_path, [ROW], initialize=True).returncode != 0


def test_reject_environment_file_path_even_if_contents_are_valid_prices(tmp_path):
    path = tmp_path / "fixture.env"
    path.write_text(json.dumps([NEXT]))
    result = subprocess.run(
        [sys.executable, "-m", "ajazz_workbench.usage_price_check", "--initialize", str(path)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode != 0
