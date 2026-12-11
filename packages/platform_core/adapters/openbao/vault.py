"""OpenBao (KV-v2) credential vault adapter implementing CredentialVaultPort."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx


class OpenBaoVaultAdapter:
    """HTTP client for OpenBao KV-v2 secrets engine (`secret/data/<path>`)."""

    def __init__(
        self,
        *,
        addr: str,
        token: str,
        mount_point: str = "secret",
        timeout_seconds: float = 10.0,
    ) -> None:
        self._addr = addr.rstrip("/")
        self._mount = mount_point.strip("/")
        self._client = httpx.Client(
            base_url=self._addr,
            headers={"X-Vault-Token": token},
            timeout=timeout_seconds,
        )

    def _data_url(self, path: str) -> str:
        clean = path.strip("/")
        return f"/v1/{self._mount}/data/{clean}"

    def _metadata_url(self, path: str) -> str:
        clean = path.strip("/")
        return f"/v1/{self._mount}/metadata/{clean}"

    def put_secret(self, path: str, data: Mapping[str, Any]) -> None:
        resp = self._client.post(self._data_url(path), json={"data": dict(data)})
        resp.raise_for_status()

    def get_secret(self, path: str) -> dict[str, Any] | None:
        resp = self._client.get(self._data_url(path))
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        body = resp.json()
        inner = (body.get("data") or {}).get("data")
        return dict(inner) if isinstance(inner, dict) else None

    def delete_secret(self, path: str) -> None:
        resp = self._client.delete(self._metadata_url(path))
        if resp.status_code not in {200, 204, 404}:
            resp.raise_for_status()

    def health(self) -> bool:
        resp = self._client.get("/v1/sys/health")
        return resp.status_code == 200

    def close(self) -> None:
        self._client.close()
