import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote


def test_alembic_accepts_percent_encoded_database_url():
    # Synthetic userinfo; --sql loads the migration environment without connecting.
    userinfo = quote("fixture@local", safe="")
    url = f"postgresql+asyncpg://{userinfo}@example.invalid/test"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=Path(__file__).resolve().parents[1],
        check=False,
        capture_output=True,
        text=True,
        env={**os.environ, "DATABASE_URL": url},
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
