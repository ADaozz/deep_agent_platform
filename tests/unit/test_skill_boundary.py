from pathlib import Path

import pytest

from apps.api.composition import discover_builtin_skills
from packages.runtime_adapter.skills_mount import SkillSnapshotError, SkillSnapshotMaterializer


def test_builtin_pin_covers_resources_and_rejects_mutation(tmp_path):
    root = tmp_path / "catalog"
    package = root / "example"
    package.mkdir(parents=True)
    (package / "SKILL.md").write_text("# example")
    resource = package / "template"
    resource.write_bytes(b"one")
    pins = discover_builtin_skills(root)
    assert pins[0].version.startswith("sha256:")
    snapshots = tmp_path / "snapshots"
    materializer = SkillSnapshotMaterializer(snapshots)
    resource.write_bytes(b"two")
    assert discover_builtin_skills(root) != pins
    with pytest.raises(SkillSnapshotError, match="version"):
        materializer.materialize(run_id="test", pins=pins)
    assert not list(snapshots.iterdir())


def test_product_has_no_builtin_skill_specific_behavior():
    root = Path(__file__).resolve().parents[2]
    names = {p.parent.name for p in (root / "skills/builtin").glob("*/SKILL.md")}
    web = root / "apps/web/src"
    for source in (web, root / "packages", root / "apps/api", root / "apps/agent_worker"):
        for path in source.rglob("*"):
            if path.suffix not in {".py", ".ts", ".tsx", ".css", ".js", ".jsx"} or "__tests__" in path.parts:
                continue
            forbidden = names | ({"/platform-skills", "skills/builtin"} if source == web else set())
            content = path.read_text()
            assert not any(token in content for token in forbidden), path


def test_markdown_round_trip_preserves_yaml_literals_and_inline_separator():
    from packages.platform_core.application.skill_builder_service import build_skill_markdown
    from packages.platform_core.application.skill_service import parse_agentskills_markdown

    description = 'a --- b "quoted" \\x 中文'
    spec = parse_agentskills_markdown(build_skill_markdown(
        slug="off", instructions="test", description=description, license_text="License: custom"
    ))
    assert (spec["name"], spec["description"], spec["license"]) == ("off", description, "License: custom")
    with pytest.raises(ValueError):
        parse_agentskills_markdown("---\nname: ok\ndescription: [invalid\n---\nbody")


def test_concurrent_skill_restore_is_atomic_and_preserves_modes(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from unittest.mock import Mock

    from packages.runtime_adapter.skill_packages import SkillPackages
    from packages.runtime_adapter.skills_mount import skill_version

    packages = SkillPackages(tmp_path)
    package = packages.from_files({"SKILL.md": b"one", "scripts/hello": b"two"}, executable_scripts=True)
    load = Mock(return_value=package.content)

    def restore(_):
        path = packages.cached("tenant", "skill", package.version, load)
        assert skill_version(path) == package.version
        assert (path / "scripts/hello").stat().st_mode & 0o111
        return path

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(restore, range(20)))
    load.assert_called_once()
    (results[0] / "scripts/hello").write_text("corrupt")
    assert restore(0) == results[0]
    assert load.call_count == 2


def test_invalid_archives_and_aliases_are_rejected(tmp_path):
    import io
    import zipfile

    from packages.runtime_adapter.skill_packages import SkillPackages

    packages = SkillPackages(tmp_path)
    for key in ["/root", "../parent", "empty//file", "C:/drive", "a/./b", "a\x00b", "file/nested"]:
        with pytest.raises(ValueError):
            packages.from_files({"SKILL.md": b"one", "file": b"data", key: b"no"})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("SKILL.md", b"one")
        archive.writestr("a/b", b"two")
        archive.writestr("a\\b", b"three")
    with pytest.raises(ValueError):
        packages.from_zip(buf.getvalue())
    with pytest.raises(ValueError):
        packages.cached("tenant", "skill", "sha256:" + 64 * "0", lambda: b"bad archive")
    assert not list(tmp_path.rglob("SKILL.md"))


def test_failed_mount_check_skips_command_and_cleans_up(tmp_path, monkeypatch):
    from unittest.mock import Mock

    from packages.runtime_adapter import skill_packages
    from packages.runtime_adapter.skill_packages import SkillPackages

    packages = SkillPackages(tmp_path)
    package = packages.from_files({"SKILL.md": b"one"})
    backend = Mock()
    executor = backend.backend.executor
    executor.execute.return_value.exit_code = 0  # a write unexpectedly succeeded
    monkeypatch.setattr(skill_packages, "tenant_backend", lambda config: backend)
    check = packages.verify("demo", package, "must_not_run")
    assert not check.ok
    assert not check.read_only_enforced
    assert "must_not_run" not in str(executor.execute.call_args_list)
    executor.pool.shutdown.assert_called_once()
    assert not list((tmp_path / "skill_snapshots").iterdir())
