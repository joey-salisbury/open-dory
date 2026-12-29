"""Exercise manual release guards offline; never dispatch or publish anything."""

import textwrap
from pathlib import Path

import pytest

WORKFLOW = (
    Path(__file__).resolve().parents[1] / ".github/workflows/release.yml"
).read_text(encoding="utf-8")
GUARD = textwrap.dedent(
    WORKFLOW.split("python - <<'PY'\n", 1)[1].split("          PY\n", 1)[0]
)


@pytest.mark.parametrize("version", ["0.1.0rc1", "0.2.0", "1.4.2rc3"])
@pytest.mark.parametrize("target", ["testpypi", "pypi"])
def test_release_guard_accepts_exact_future_versions(
    monkeypatch, tmp_path, version, target
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text(f'[project]\nversion = "{version}"\n')
    monkeypatch.setenv("TARGET", target)
    monkeypatch.setenv("RELEASE_VERSION", version)
    monkeypatch.setenv("CONFIRMATION", f"publish open-dory {version}")
    exec(compile(GUARD, "release-guard", "exec"), {})


@pytest.mark.parametrize(
    "target,version,confirmation",
    [
        ("testpypi", "0.1.0rc1", ""),
        ("pypi", "0.1.0rc1", "publish open-dory 0.1.0rc1"),
        ("pypi", "0.2.0", ""),
        ("pypi", "0.2.0", "publish open-dory 0.1.0"),
        ("invalid", "0.2.0", "publish open-dory 0.2.0"),
    ],
)
def test_release_guard_rejects_mismatch_or_missing_confirmation(
    monkeypatch, tmp_path, target, version, confirmation
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.2.0"\n')
    monkeypatch.setenv("TARGET", target)
    monkeypatch.setenv("RELEASE_VERSION", version)
    monkeypatch.setenv("CONFIRMATION", confirmation)
    with pytest.raises(AssertionError):
        exec(compile(GUARD, "release-guard", "exec"), {})


def test_publishing_boundaries_remain_explicit():
    assert "workflow_dispatch:" in WORKFLOW
    assert "github.ref == 'refs/heads/main'" in WORKFLOW
    assert "github.repository == 'joey-salisbury/open-dory'" in WORKFLOW
    assert "format('publish open-dory {0}', inputs.version)" in WORKFLOW
    build, publishers = WORKFLOW.split("\n  testpypi:", 1)
    assert "id-token: write" not in build
    assert publishers.count("id-token: write") == 2
    assert "name: testpypi" in publishers and "name: pypi" in publishers
    assert publishers.count("sha256sum --check SHA256SUMS") == 2
    assert publishers.count("needs: build") == 2
    assert "python -m build" not in publishers
    assert "password:" not in WORKFLOW
    for command in (
        "libegl1",
        ".[dev,client,video,piloting,gui]",
        "tools/run_offline_tests.py",
        "python -m twine check --strict dist/*",
        "tools/check_release.py dist",
        "tools/verify_install.py dist --core-only",
        "tools/verify_install.py dist",
        "tools/verify_install.py dist --gui",
    ):
        assert command in build
