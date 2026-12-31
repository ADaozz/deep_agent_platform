"""Request-local project labels and memberships for resource lists."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog

from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.domain.rbac import PROJECT_ROLE_RANK
from packages.platform_core.domain.scope import ResourceAction, ResourceType
from packages.platform_core.domain.tenancy import MemberProject, ProjectRole, TenantContext

if TYPE_CHECKING:
    from packages.platform_core.application.resource_link_service import ResourceLinkService

_VISIBLE = {ResourceAction.DISCOVER, ResourceAction.READ, ResourceAction.USE, ResourceAction.EDIT}
logger = structlog.get_logger(__name__)


def visible_links(ctx: TenantContext, links: "ResourceLinkService | None", kind: ResourceType,
                  project_id: str | None = None) -> dict[str, set[str]]:
    targets: dict[str, set[str]] = {}
    if links is not None:
        for link in links.list_links(ctx, resource_type=kind, target_project_id=project_id):
            if link.granted_actions & _VISIBLE:
                targets.setdefault(link.resource_id, set()).add(link.target_project_id)
    return targets


@dataclass(frozen=True)
class ProjectReferences:
    by_id: dict[str, MemberProject]
    targets: dict[str, set[str]]

    @classmethod
    def load(cls, ctx: TenantContext, tenancy: TenancyService, links: "ResourceLinkService | None",
             kind: ResourceType) -> "ProjectReferences":
        # Missing memberships grant no access. Scoped list filters still propagate authorization errors.
        try:
            projects = {p.project_id: p for p in tenancy.list_projects(ctx, include_archived=True)}
        except Exception as exc:  # noqa: BLE001 - fail closed on missing membership
            logger.debug("projects.names_unavailable", error=str(exc))
            projects = {}
        try:
            targets = visible_links(ctx, links, kind)
        except Exception as exc:  # noqa: BLE001 - optional labels only
            logger.debug("projects.links_unavailable", error=str(exc))
            targets = {}
        return cls(projects, targets)

    def has_role(self, project_id: str | None, minimum_role: ProjectRole) -> bool:
        project = self.by_id.get(project_id) if project_id else None
        return project is not None and PROJECT_ROLE_RANK[project.my_role] >= PROJECT_ROLE_RANK[minimum_role]

    def describe(self, resource_id: str, project_id: str | None) -> dict[str, object]:
        ids = sorted(self.targets.get(resource_id, ()))
        project = self.by_id.get(project_id) if project_id else None
        return {
            "project_id": project_id,
            "project_name": project.name if project else None,
            "linked_project_ids": ids,
            "linked_project_names": [self.by_id[pid].name if pid in self.by_id else pid for pid in ids],
        }
