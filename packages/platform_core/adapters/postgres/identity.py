"""Principal lookup and provisioning before tenant selection."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.identity import Principal


class PostgresPrincipalRepository(PostgresRepository):
    def _principal(self, sql: str, **params: Any) -> Principal | None:
        with self._db.unscoped_transaction() as conn:
            row = conn.execute(text(sql), params).mappings().one_or_none()
        return record(Principal, row) if row else None

    def get_by_subject(self, oidc_subject: str) -> Principal | None:
        return self._principal("SELECT * FROM identity.users WHERE oidc_subject = :sub", sub=oidc_subject)

    def get_by_id(self, principal_id: str) -> Principal | None:
        return self._principal("SELECT * FROM identity.users WHERE principal_id = :pid", pid=principal_id)

    def rename(self, principal_id: str, display_name: str) -> Principal | None:
        return self._principal(
            "UPDATE identity.users SET display_name = :name WHERE principal_id = :pid RETURNING *",
            name=display_name, pid=principal_id,
        )

    def upsert_principal(self, principal: Principal) -> Principal:
        with self._db.unscoped_transaction() as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO identity.users (principal_id, oidc_subject, email, display_name, is_active)
                    VALUES (:pid, :sub, :email, :name, :active)
                    ON CONFLICT (oidc_subject) DO UPDATE
                        SET email = EXCLUDED.email, display_name = EXCLUDED.display_name
                    RETURNING principal_id, oidc_subject, email, display_name, is_active, created_at
                    """
                ),
                {
                    "pid": principal.principal_id,
                    "sub": principal.oidc_subject,
                    "email": principal.email,
                    "name": principal.display_name,
                    "active": principal.is_active,
                },
            ).mappings().one()
        return record(Principal, row)
