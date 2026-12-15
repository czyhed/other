"""Company publishing exercises native packages and the authorized HTTP seam."""

import io
import zipfile
import zlib

import pytest
from ajazz_workbench.company_skills import inspect_package


def package(files=None):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in (
            files
            or {
                "SKILL.md": "---\nname: report-helper\ndescription: Prepare a report\n---\n\n# Report\nUse references/guide.md",
                "references/guide.md": "Reference data",
            }
        ).items():
            archive.writestr(name, content)
    return out.getvalue()


def test_native_package_retains_skill_document_and_resources():
    # Break: accepting only an invented JSON manifest loses native instructions.
    assert inspect_package(package()) == ("report-helper", "Prepare a report")


def test_native_package_reports_corrupt_deflate_as_invalid_package():
    damaged = bytearray(package())
    # Reserved deflate block type, inside an otherwise well-formed ZIP container.
    offset = (
        30 + int.from_bytes(damaged[26:28], "little") + int.from_bytes(damaged[28:30], "little")
    )
    damaged[offset] = 0x07
    observed = None
    try:
        inspect_package(bytes(damaged))
    except (ValueError, zlib.error) as error:
        observed = error
    assert isinstance(observed, ValueError)
    assert str(observed) == "invalid_package"


def test_native_package_rejects_path_escape():
    with pytest.raises(ValueError, match="invalid_package"):
        inspect_package(
            package(
                {
                    "SKILL.md": "---\nname: report-helper\ndescription: Report\n---\nBody",
                    "../escape": "bad",
                }
            )
        )


@pytest.mark.parametrize(
    "files",
    [
        {"SKILL.md": "instructions without frontmatter"},
        {"SKILL.md": "---\nname: ../escape\ndescription: Report\n---\nBody"},
        {"SKILL.md": "---\nname: ok\ndescription: Report\n---\nBody", "C:/file": "bad"},
        {"SKILL.md": "---\nname: ok\ndescription: Report\n---\nBody", "refs\\escape": "bad"},
        {
            "SKILL.md": "---\nname: ok\ndescription: Report\n---\nBody",
            "ref": "x" * (4 * 1024 * 1024 + 1),
        },
    ],
)
def test_native_package_rejects_unsafe_or_invalid_content(files):
    with pytest.raises(ValueError, match="invalid_package"):
        inspect_package(package(files))
