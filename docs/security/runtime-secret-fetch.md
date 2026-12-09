# Runtime secret fetch (workload identity)

Services should read secrets at runtime with their pod identity, with nothing
baked into images or env files. This proves the pattern on **one** secret of
**one** service: the backend's `CREDENTIAL_ENCRYPTION_KEY`.

Why this one: the backend already depends on the chart's Vault, the key is read
lazily through a single choke point (`_get_cipher()` in
`backend/app/routers/credentials.py`) that already fails closed with HTTP 503,
and it is a single scalar. The pii-tokenizer was rejected because it is OFF in
prod (`tokenizer.enabled: false`), so it could not be proven live.

## Flow

1. The pod mounts a projected ServiceAccount token (audience `vault`, 10 min,
   kubelet-rotated) at `/var/run/secrets/vault/token`.
2. `backend/app/runtime_secrets.py` POSTs `{role, jwt}` to
   `auth/kubernetes/login`; Vault validates the JWT via TokenReview and returns
   a short-lived (15 min) token bound to a read-only policy.
3. It reads KV v2 `secret/data/runtime/backend`, field
   `credential_encryption_key`, and caches the value in memory for
   `cacheTtlSeconds` (default 300). The Vault token is re-minted (re-reading the
   rotated JWT) when its lease nears expiry or on a 403.
4. Any failure raises a non-secret `RuntimeSecretError`; the credentials router
   returns HTTP 503. There is no fallback key. Values, the JWT and the Vault
   token are never logged.

## Pieces

| Piece | Where |
|---|---|
| Client | `backend/app/runtime_secrets.py` |
| Wiring | `_get_cipher()` in `backend/app/routers/credentials.py`; env `RUNTIME_SECRETS_ENABLED` |
| Pod identity | `templates/runtime-secrets.yaml` (dedicated SA `<release>-backend-runtime`, no automount, `system:auth-delegator` binding for that SA only) |
| Backend pod | `templates/backend.yaml`: projected token volume; when enabled the shared Secret is **not** `envFrom`-ed (explicit `secretKeyRef`s for the other keys) |
| Vault side | `pii-tokenizer/service/vault_bootstrap.py` `_ensure_k8s_auth()`: enables `auth/kubernetes`, writes role `fuzekeys-backend` (bound to that SA + release namespace + audience, 15 min TTL) and policy `fuzekeys-runtime-fuzekeys-backend` (`read` on `secret/data/runtime/backend` only). Runs from the existing `vault-bootstrap` Job only when `runtimeSecrets.enabled` |

The in-cluster Vault is configured entirely from this chart, so no FuzeInfra
change is needed. If Vault is instead the shared FuzeInfra one
(`config.vaultAddress`), the same auth config + policy must be created there:
that is a FuzeInfra request, not done here.

## Enable

Default is `runtimeSecrets.enabled: false` (no rendering change; verified
byte-identical to master apart from version labels).

Operator steps, in order, before setting `runtimeSecrets.enabled: true`
(in `values-contabo.yaml`):

1. Confirm `vault.enabled` + `vaultBootstrap.enabled` are on and Vault is
   unsealed (already true in prod).
2. Confirm the Argo AppProject allows a cluster-scoped `ClusterRoleBinding`
   (or set `createAuthDelegatorBinding: false` and grant `system:auth-delegator`
   to the SA out of band).
3. **Seed the value in Vault out of band** (never via git/Argo). With a
   break-glass/operator token, copy the existing production key (it must stay
   identical or stored credentials become undecryptable):
   `vault kv put secret/runtime/backend credential_encryption_key=<existing Fernet key>`.
   The bootstrap Job deliberately never writes values.
4. The FuzeFront workload-identity ConfigMap (`fuzekeys`) advertises the
   backend ServiceAccount name; when enabled it switches to
   `<release>-backend-runtime`. Confirm FuzeFront's trust binding accepts that
   SA before flipping (the backend's existing `fuzefront-security` token is now
   issued to the new SA).
5. Flip the value; Argo syncs: bootstrap Job creates role + policy, backend
   rolls with the new SA. Verify a credentials encrypt/decrypt round-trips and
   the backend log shows `runtime secrets: vault login ok`.
6. Only after verification: remove `CREDENTIAL_ENCRYPTION_KEY` from the
   `fuzekeys-secrets` SealedSecret (re-seal). Until then the key still exists in
   the cluster Secret (and the Alembic migrate Job still `envFrom`s that Secret);
   only the backend pod is clear of it.

Rollback: set `runtimeSecrets.enabled: false`. The key is still in the
SealedSecret until step 6, so rollback is a pure value flip.

## Not covered

Rotation of the Fernet key (needs re-encrypt of stored data), other services,
the migrate Job, and Vault auto-unseal.
