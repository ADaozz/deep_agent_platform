"""Rebuild a scoped index offline. Authorize every batch and retain the live generation."""

import argparse

from apps.api.composition import build_container
from apps.api.settings import PlatformSettings


def rebuild(container, tenant, principal, space):
    service = container.knowledge_service
    authorize = container.identity_service.worker_context
    ctx = authorize(principal, tenant)
    if not service.qa or not service.qa.visible(ctx):
        raise PermissionError("No authorized retrieval profile")
    skipped = service.index_documents(ctx, space)
    count = 0
    while True:
        ctx = authorize(principal, tenant)
        if space != "base":
            service.index.require_space(ctx, space)
        added = service.qa.backfill(ctx, space)
        count += added
        if added == 0:
            return count, len(skipped)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--principal", required=True)
    parser.add_argument("--space", default="base")
    parser.add_argument("--generation")
    args = parser.parse_args()
    settings = PlatformSettings()
    if args.generation:
        settings.retrieval_generation = args.generation
    container = build_container(settings)
    try:
        count, skipped = rebuild(container, args.tenant, args.principal, args.space)
        print(f"Indexed {count} chunks, skipped {skipped} files")
        return int(skipped > 0)
    finally:
        container.close()


if __name__ == "__main__":
    raise SystemExit(main())
