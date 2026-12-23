"""Principal lookup and provisioning before tenant selection."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.identity import Principal

_USER_COLS = "principal_id, oidc_subject, email, display_name, is_active, created_at"


class PostgresPrincipalRepository(PostgresRepository):
    def _principal(self, sql: str, **params: Any) -> Principal | None:
        with self._db.unscoped_transaction() as conn:
            row = conn.execute(text(sql), params).mappings().one_or_none()
        return record(Principal, row) if row else None

    def get_by_subject(self, oidc_subject: str) -> Principal | None:
        return self._principal(
            f"SELECT {_USER_COLS} FROM identity.users WHERE oidc_subject = :sub",
            sub=oidc_subject,
        )

    def get_by_id(self, principal_id: str) -> Principal | None:
        return self._principal(
            f"SELECT {_USER_COLS} FROM identity.users WHERE principal_id = :pid",
            pid=principal_id,
        )

    def get_by_email(self, email: str) -> Principal | None:
        return self._principal(
            f"""
            SELECT {_USER_COLS}
            FROM identity.users
            WHERE lower(email) = :email
            ORDER BY (password_hash IS NOT NULL) DESC, created_at ASC
            LIMIT 1
            """,
            email=email.strip().lower(),
        )

    def get_password_hash(self, principal_id: str) -> str | None:
        with self._db.unscoped_transaction() as conn:
            val = conn.scalar(
                text("SELECT password_hash FROM identity.users WHERE principal_id = :pid"),
                {"pid": principal_id},
            )
        return str(val) if isinstance(val, str) and val else None

    def set_password_hash(self, principal_id: str, password_hash: str) -> None:
        with self._db.unscoped_transaction() as conn:
            conn.execute(
                text("UPDATE identity.users SET password_hash = :ph WHERE principal_id = :pid"),
                {"ph": password_hash, "pid": principal_id},
            )

    def rename(self, principal_id: str, display_name: str) -> Principal | None:
        return self._principal(
            f"UPDATE identity.users SET display_name = :name WHERE principal_id = :pid RETURNING {_USER_COLS}",
            name=display_name,
            pid=principal_id,
        )

    def upsert_principal(self, principal: Principal) -> Principal:
        with self._db.unscoped_transaction() as conn:
            row = conn.execute(
                text(
                    f"""
                    INSERT INTO identity.users (principal_id, oidc_subject, email, display_name, is_active)
                    VALUES (:pid, :sub, :email, :name, :active)
                    ON CONFLICT (oidc_subject) DO UPDATE
                        SET email = EXCLUDED.email, display_name = EXCLUDED.display_name
                    RETURNING {_USER_COLS}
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
