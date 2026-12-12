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
