"""OpenBao (KV-v2) credential vault adapter implementing CredentialVaultPort."""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

import httpx

_RETRYABLE_STATUSES = frozenset({500, 502, 503, 504})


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
            trust_env=False,
        )

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                resp = self._client.request(method, url, **kwargs)
            except httpx.TransportError as exc:
                last_exc = exc
                if attempt < 2:
                    time.sleep(0.15 * (attempt + 1))
                    continue
                raise RuntimeError(f"OpenBao unreachable: {type(exc).__name__}") from exc
            if resp.status_code in _RETRYABLE_STATUSES and attempt < 2:
                time.sleep(0.15 * (attempt + 1))
                continue
            return resp
        raise RuntimeError(f"OpenBao request failed: {last_exc}")

    def _data_url(self, path: str) -> str:
        clean = path.strip("/")
        return f"/v1/{self._mount}/data/{clean}"

    def _metadata_url(self, path: str) -> str:
        clean = path.strip("/")
        return f"/v1/{self._mount}/metadata/{clean}"

    def put_secret(self, path: str, data: Mapping[str, Any]) -> None:
        resp = self._request("POST", self._data_url(path), json={"data": dict(data)})
        resp.raise_for_status()

    def get_secret(self, path: str) -> dict[str, Any] | None:
        resp = self._request("GET", self._data_url(path))
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        body = resp.json()
        inner = (body.get("data") or {}).get("data")
        return dict(inner) if isinstance(inner, dict) else None

    def delete_secret(self, path: str) -> None:
        resp = self._request("DELETE", self._metadata_url(path))
        if resp.status_code not in {200, 204, 404}:
            resp.raise_for_status()

    def health(self) -> bool:
        try:
            resp = self._client.get("/v1/sys/health")
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    def close(self) -> None:
        self._client.close()
