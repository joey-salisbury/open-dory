"""Inspect built wheel/sdist contents, metadata and public documentation locally."""

from __future__ import annotations

import argparse
import email
import re
import tarfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN = {
    "references",
    "analysis",
    "experiments",
    "publication",
    "publication-private",
    "release-validation",
    ".git",
}
BAD_SUFFIXES = {".pcap", ".pcapng", ".apk", ".ipynb", ".so", ".dll", ".pem", ".key"}


def check_members(names: list[str], wheel: bool) -> None:
    """Reject private artifacts and non-SDK payloads in the wheel."""
    for name in names:
        path = Path(name)
        assert not (set(path.parts) & FORBIDDEN), f"private archive member: {name}"
        assert path.suffix.lower() not in BAD_SUFFIXES, f"forbidden artifact: {name}"
        assert "__pycache__" not in path.parts
        if wheel:
            assert name.startswith("open_dory/") or ".dist-info/" in name, name


def main() -> int:
    """Validate both distributions and local links; never install or upload."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path)
    args = parser.parse_args()
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]["version"]
    exported = re.search(r'__version__ = "([^"]+)"', (ROOT / "src/open_dory/__init__.py").read_text())[1]  # type: ignore[index]
    assert exported == version
    wheels = list(args.dist.glob(f"*{version}*.whl"))
    sdists = list(args.dist.glob(f"*{version}*.tar.gz"))
    assert (
        len(wheels) == len(sdists) == 1
    ), "exactly one versioned wheel and sdist required"
    with zipfile.ZipFile(wheels[0]) as archive:
        names = archive.namelist()
        check_members(names, True)
        metadata = email.message_from_bytes(
            archive.read(next(n for n in names if n.endswith("/METADATA")))
        )
        assert metadata["Version"] == version
        assert metadata["Name"] == "open-dory"
        assert metadata["Author"] == "Joey Salisbury"
        assert "pymavlink>=2.4.50" in metadata.get_all("Requires-Dist", [])
        assert metadata["Requires-Python"] == ">=3.12"
        assert metadata["License-Expression"] == "MIT"
        payload = metadata.get_payload()
        assert isinstance(payload, str)
        assert "independent, unofficial" in payload.lower()
        expected = {
            p.relative_to(ROOT / "src").as_posix()
            for p in (ROOT / "src/open_dory").rglob("*")
            if p.is_file() and "__pycache__" not in p.parts
        }
        actual = {n for n in names if n.startswith("open_dory/")}
        assert actual == expected, (actual - expected, expected - actual)
        for name in expected:
            assert archive.read(name) == (ROOT / "src" / name).read_bytes(), name
        assert any(n.endswith("/licenses/LICENSE") for n in names)
    with tarfile.open(sdists[0]) as archive:
        names = [
            m.name.split("/", 1)[1]
            for m in archive.getmembers()
            if m.isfile() and "/" in m.name
        ]
        check_members(names, False)
        assert {
            "README.md",
            "LICENSE",
            "pyproject.toml",
            "CITATION.cff",
            "tools/run_offline_tests.py",
        } <= set(names)
        assert any(n.startswith("tests/") for n in names)
        assert not any(
            n.endswith(("backlog.json", "ai-development.json", "baseline-source.json"))
            for n in names
        )
    checked = 0
    for path in [
        *ROOT.glob("*.md"),
        *ROOT.glob("docs/*.md"),
        *ROOT.glob("examples/*.md"),
    ]:
        text = path.read_text(encoding="utf-8")
        assert not re.search(
            r"(?i)([a-z]:[/\\]+users[/\\]|/home/|/Users/)", text
        ), path.name
        for link in re.findall(r"\[[^\]]*\]\(([^)]+)\)", text):
            repository_prefix = "https://github.com/joey-salisbury/open-dory/blob/main/"
            if link.startswith(repository_prefix):
                target = link.removeprefix(repository_prefix).split("#")[0]
                assert (ROOT / target).is_file(), (path.name, link)
                checked += 1
            elif "://" not in link and not link.startswith("#"):
                assert (path.parent / link.split("#")[0]).exists(), (path.name, link)
                checked += 1
    print(f"Wheel/sdist metadata, exact SDK payload and {checked} local links verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
