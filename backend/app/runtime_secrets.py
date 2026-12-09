"""Runtime secret fetch via Kubernetes workload identity (Vault/OpenBao).

Flow: projected ServiceAccount token (file, short-lived, audience-bound)
-> ``auth/<mount>/login`` with a role -> short-lived Vault token -> KV v2 read.
Nothing is baked into the image or injected as an env var; the only credential
on disk is the kubelet-rotated projected token.

Safety properties (asserted in tests):
* secret values, the SA JWT and the Vault token are NEVER logged or put in
  exception messages;
* every failure raises :class:`RuntimeSecretError` with a non-secret message
  (fail closed - callers must not fall back to a default);
* values are cached in memory only, for ``cache_ttl`` seconds, then re-fetched;
  the Vault token is cached until shortly before its lease ends and re-minted
  (re-login) on expiry or on a 403 from KV.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, Optional, Tuple

import httpx

logger = logging.getLogger(__name__)

DEFAULT_TOKEN_PATH = "/var/run/secrets/vault/token"  # nosec B105 - file path only
_RENEW_MARGIN_SECONDS = 30.0
_TRUTHY = {"1", "true", "yes"}


class RuntimeSecretError(RuntimeError):
    """Raised for any failure to obtain a runtime secret. Never carries values."""


def runtime_secrets_enabled(environ=None) -> bool:
    env = os.environ if environ is None else environ
    return env.get("RUNTIME_SECRETS_ENABLED", "").strip().lower() in _TRUTHY


@dataclass(frozen=True)
class RuntimeSecretConfig:
    address: str
    role: str
    token_path: str = DEFAULT_TOKEN_PATH
    auth_mount: str = "kubernetes"
    kv_mount: str = "secret"
    cache_ttl: float = 300.0
    timeout: float = 5.0

    @classmethod
    def from_env(cls, environ=None) -> Optional["RuntimeSecretConfig"]:
        """Return config when RUNTIME_SECRETS_ENABLED is truthy, else None."""
        env = os.environ if environ is None else environ
        if not runtime_secrets_enabled(env):
            return None
        address = env.get("VAULT_ADDR", "").strip()
        role = env.get("RUNTIME_SECRETS_ROLE", "").strip()
        if not address or not role:
            raise RuntimeSecretError(
                "runtime secrets enabled but VAULT_ADDR or "
                "RUNTIME_SECRETS_ROLE is not set"
            )
        try:
            ttl = float(env.get("RUNTIME_SECRETS_CACHE_TTL", "300"))
        except ValueError:
            raise RuntimeSecretError("RUNTIME_SECRETS_CACHE_TTL is not a number")
        return cls(
            address=address,
            role=role,
            token_path=env.get("RUNTIME_SECRETS_TOKEN_PATH", DEFAULT_TOKEN_PATH),
            auth_mount=env.get("RUNTIME_SECRETS_AUTH_MOUNT", "kubernetes"),
            kv_mount=env.get("VAULT_KV_MOUNT", "secret"),
            cache_ttl=ttl,
        )


class RuntimeSecretClient:
    def __init__(
        self,
        config: RuntimeSecretConfig,
        *,
        transport: Optional[httpx.BaseTransport] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cfg = config
        self._clock = clock
        self._http = httpx.Client(
            base_url=config.address.rstrip("/"),
            timeout=config.timeout,
            transport=transport,
        )
        self._lock = threading.Lock()
        self._token: Optional[str] = None
        self._token_expires = 0.0
        self._cache: Dict[Tuple[str, str], Tuple[str, float]] = {}

    # -- auth -----------------------------------------------------------
    def _read_jwt(self) -> str:
        try:
            with open(self._cfg.token_path, encoding="utf-8") as fh:
                jwt = fh.read().strip()
        except OSError as exc:
            raise RuntimeSecretError(
                f"cannot read service account token file ({type(exc).__name__})"
            ) from None
        if not jwt:
            raise RuntimeSecretError("service account token file is empty")
        return jwt

    def _login(self) -> str:
        jwt = self._read_jwt()  # re-read every login: kubelet rotates the file
        try:
            resp = self._http.post(
                f"/v1/auth/{self._cfg.auth_mount}/login",
                json={"role": self._cfg.role, "jwt": jwt},
            )
        except httpx.HTTPError as exc:
            raise RuntimeSecretError(
                f"vault login unreachable ({type(exc).__name__})"
            ) from None
        if resp.status_code != 200:
            raise RuntimeSecretError(
                f"vault login rejected (status {resp.status_code})"
            )
        try:
            auth = resp.json()["auth"]
            token = auth["client_token"]
            lease = float(auth.get("lease_duration", 0))
        except (ValueError, KeyError, TypeError):
            raise RuntimeSecretError(
                "vault login returned a malformed response"
            ) from None
        self._token = token
        self._token_expires = self._clock() + lease - _RENEW_MARGIN_SECONDS
        logger.info(
            "runtime secrets: vault login ok role=%s lease=%ss",
            self._cfg.role,
            int(lease),
        )
        return token

    def _vault_token(self) -> str:
        if self._token and self._clock() < self._token_expires:
            return self._token
        return self._login()

    # -- read -----------------------------------------------------------
    def _kv_get(self, path: str) -> httpx.Response:
        return self._http.get(
            f"/v1/{self._cfg.kv_mount}/data/{path.strip('/')}",
            headers={"X-Vault-Token": self._vault_token()},
        )

    def get(self, path: str, key: str) -> str:
        """Return ``key`` from KV v2 secret ``path``; raises RuntimeSecretError."""
        with self._lock:
            hit = self._cache.get((path, key))
            if hit and self._clock() < hit[1]:
                return hit[0]
            try:
                resp = self._kv_get(path)
                if resp.status_code == 403:
                    # token revoked/expired server-side: re-login once.
                    self._token = None
                    resp = self._kv_get(path)
            except httpx.HTTPError as exc:
                raise RuntimeSecretError(
                    f"vault read unreachable ({type(exc).__name__})"
                ) from None
            if resp.status_code != 200:
                if resp.status_code == 403:
                    self._token = None
                raise RuntimeSecretError(
                    f"vault read failed for path {path!r} (status {resp.status_code})"
                )
            try:
                value = resp.json()["data"]["data"][key]
            except (ValueError, KeyError, TypeError):
                raise RuntimeSecretError(
                    f"secret key {key!r} missing at path {path!r}"
                ) from None
            if not isinstance(value, str) or not value:
                raise RuntimeSecretError(
                    f"secret key {key!r} at path {path!r} is empty or not a string"
                )
            self._cache[(path, key)] = (value, self._clock() + self._cfg.cache_ttl)
            return value

    def close(self) -> None:
        self._http.close()


_client: Optional[RuntimeSecretClient] = None
_client_lock = threading.Lock()


def get_runtime_client() -> Optional[RuntimeSecretClient]:
    """Process-wide client, or None when RUNTIME_SECRETS_ENABLED is off."""
    global _client
    with _client_lock:
        if _client is None:
            cfg = RuntimeSecretConfig.from_env()
            if cfg is None:
                return None
            _client = RuntimeSecretClient(cfg)
        return _client


def reset_runtime_client() -> None:
    """Test hook."""
    global _client
    with _client_lock:
        if _client is not None:
            _client.close()
        _client = None
