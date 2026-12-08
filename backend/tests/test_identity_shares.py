"""Owner-controlled identity sharing within an organization (fixtures only)."""

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.main import app
from app.models.approval import AuditLog
from app.models.identity import Identity
from app.models.identity_share import IdentityShare
from app.models.organization import Organization, OrganizationMember
from app.models.user import User
from app.routers.auth import get_current_user
from app.security import identity_access
from app.utils.encryption import encrypt_field

pytestmark = pytest.mark.usefixtures("verified_owner_permissions")

BASE = "/api/v1/identities"
SECRET = "fixture-secret-not-real"


async def _user(db, name):
    u = User(
        username=name,
        email=f"{name}@example.com",
        hashed_password="not-a-real-hash",
        master_key_hash="not-a-real-master-key-hash",
        is_active=True,
    )
    db.add(u)
    await db.commit()
    await db.refresh(u)
    return u


@pytest_asyncio.fixture
async def world(db_session, test_user):
    """org A: owner(test_user) + grantee; org B: outsider. Identity in org A."""
    org_a = Organization(name="A", slug="org-a")
    org_b = Organization(name="B", slug="org-b")
    db_session.add_all([org_a, org_b])
    await db_session.commit()
    grantee = await _user(db_session, "grantee")
    outsider = await _user(db_session, "outsider")
    db_session.add_all(
        [
            OrganizationMember(organization_id=org_a.id, user_id=test_user.id),
            OrganizationMember(organization_id=org_a.id, user_id=grantee.id),
            OrganizationMember(organization_id=org_b.id, user_id=outsider.id),
        ]
    )
    ident = Identity(
        user_id=test_user.id,
        org_id=org_a.id,
        name="Shared Persona",
        description="d",
        encrypted_first_name=encrypt_field(SECRET),
        encrypted_last_name=encrypt_field(SECRET),
        encrypted_email=encrypt_field("fixture@example.com"),
    )
    personal = Identity(
        user_id=test_user.id,
        name="Personal",
        encrypted_first_name=encrypt_field(SECRET),
        encrypted_last_name=encrypt_field(SECRET),
        encrypted_email=encrypt_field("fixture@example.com"),
    )
    db_session.add_all([ident, personal])
    await db_session.commit()
    return dict(
        org_a=org_a,
        org_b=org_b,
        owner=test_user,
        grantee=grantee,
        outsider=outsider,
        ident=ident,
        personal=personal,
    )


def act_as(user):
    app.dependency_overrides[get_current_user] = lambda: user


async def share(client, w, permission="view", grantee=None):
    return await client.post(
        f"{BASE}/{w['ident'].id}/shares",
        json={
            "grantee_user_id": (grantee or w["grantee"]).id,
            "permission": permission,
        },
    )


@pytest.mark.asyncio
async def test_owner_creates_lists_and_audits(authed_client, world, db_session):
    r = await share(authed_client, world, "use")
    assert r.status_code == 201
    body = r.json()
    assert body["permission"] == "use"
    assert body["granted_by"] == world["owner"].id
    lst = await authed_client.get(f"{BASE}/{world['ident'].id}/shares")
    assert lst.status_code == 200
    assert lst.json()["page"]["total"] == 1
    rows = (await db_session.execute(select(AuditLog))).scalars().all()
    assert [(a.decision, a.identity_id) for a in rows] == [
        ("share_granted", world["ident"].id)
    ]
    assert SECRET not in repr(vars(rows[0]))


@pytest.mark.asyncio
async def test_validation_rules(authed_client, world):
    # self
    r = await share(authed_client, world, grantee=world["owner"])
    assert r.status_code == 422
    # grantee in another org
    r = await share(authed_client, world, grantee=world["outsider"])
    assert r.status_code == 422
    # unknown user: same response (no enumeration)
    r2 = await authed_client.post(
        f"{BASE}/{world['ident'].id}/shares", json={"grantee_user_id": 99999}
    )
    assert r2.status_code == 422 and r2.json() == r.json()
    # org-less personal persona cannot be shared
    r = await authed_client.post(
        f"{BASE}/{world['personal'].id}/shares",
        json={"grantee_user_id": world["grantee"].id},
    )
    assert r.status_code == 409
    # duplicate active share
    assert (await share(authed_client, world)).status_code == 201
    assert (await share(authed_client, world)).status_code == 409
    # bad permission
    r = await share(authed_client, world, permission="admin")
    assert r.status_code == 422


@pytest.mark.asyncio
async def test_grantee_reads_metadata_only(authed_client, world):
    assert (await share(authed_client, world)).status_code == 201
    act_as(world["grantee"])
    lst = await authed_client.get(f"{BASE}/shared")
    assert lst.status_code == 200
    item = lst.json()["items"][0]
    assert item["access"] == "view"
    assert item["name"] == "Shared Persona"
    assert not any(k.startswith("encrypted") for k in item)
    detail = await authed_client.get(f"{BASE}/shared/{world['ident'].id}")
    assert detail.status_code == 200
    assert SECRET not in detail.text
    # full (decrypted) read stays owner-only (non-disclosing)
    full = await authed_client.get(f"{BASE}/{world['ident'].id}")
    assert full.status_code == 404
    assert SECRET not in full.text


@pytest.mark.asyncio
async def test_mutations_owner_only(authed_client, world):
    assert (await share(authed_client, world, "use")).status_code == 201
    act_as(world["grantee"])
    ident = world["ident"].id
    assert (
        await authed_client.put(f"{BASE}/{ident}", json={"name": "x"})
    ).status_code == 404
    assert (await authed_client.delete(f"{BASE}/{ident}")).status_code == 404
    assert (
        await authed_client.post(
            f"{BASE}/{ident}/shares", json={"grantee_user_id": world["owner"].id}
        )
    ).status_code == 404
    assert (await authed_client.get(f"{BASE}/{ident}/shares")).status_code == 404
    act_as(world["owner"])
    assert (
        await authed_client.put(f"{BASE}/{ident}", json={"name": "renamed"})
    ).status_code == 200


@pytest.mark.asyncio
async def test_foreign_identity_is_non_disclosing_404(authed_client, world):
    assert (await share(authed_client, world)).status_code == 201
    act_as(world["outsider"])  # other org, no share
    ident = world["ident"].id
    missing = await authed_client.get(f"{BASE}/shared/987654")
    for path in (f"{BASE}/{ident}", f"{BASE}/shared/{ident}"):
        r = await authed_client.get(path)
        assert r.status_code == 404
        assert r.json() == missing.json() or r.json()["detail"] == "Identity not found"
    assert (
        await authed_client.put(f"{BASE}/{ident}", json={"name": "x"})
    ).status_code == 404
    assert (await authed_client.get(f"{BASE}/shared")).json()["items"] == []


@pytest.mark.asyncio
async def test_revoked_share_loses_access_immediately(authed_client, world, db_session):
    sid = (await share(authed_client, world)).json()["id"]
    act_as(world["grantee"])
    assert (
        await authed_client.get(f"{BASE}/shared/{world['ident'].id}")
    ).status_code == 200
    act_as(world["owner"])
    r = await authed_client.delete(f"{BASE}/{world['ident'].id}/shares/{sid}")
    assert r.status_code == 200 and r.json()["revoked_at"]
    act_as(world["grantee"])
    assert (
        await authed_client.get(f"{BASE}/shared/{world['ident'].id}")
    ).status_code == 404
    assert (await authed_client.get(f"{BASE}/shared")).json()["items"] == []
    decisions = [
        a.decision for a in (await db_session.execute(select(AuditLog))).scalars()
    ]
    assert decisions == ["share_granted", "share_revoked"]
    # re-share after revoke is allowed
    act_as(world["owner"])
    assert (await share(authed_client, world)).status_code == 201


@pytest.mark.asyncio
async def test_removed_org_member_loses_access(authed_client, world, db_session):
    assert (await share(authed_client, world)).status_code == 201
    member = (
        await db_session.execute(
            select(OrganizationMember).where(
                OrganizationMember.user_id == world["grantee"].id
            )
        )
    ).scalar_one()
    await db_session.delete(member)
    await db_session.commit()
    act_as(world["grantee"])
    assert (
        await authed_client.get(f"{BASE}/shared/{world['ident'].id}")
    ).status_code == 404


@pytest.mark.asyncio
async def test_revoke_requires_owner_and_matching_identity(authed_client, world):
    sid = (await share(authed_client, world)).json()["id"]
    act_as(world["outsider"])
    r = await authed_client.delete(f"{BASE}/{world['ident'].id}/shares/{sid}")
    assert r.status_code == 404
    act_as(world["owner"])
    r = await authed_client.delete(f"{BASE}/{world['personal'].id}/shares/{sid}")
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_access_check_is_load_bearing(authed_client, world, monkeypatch):
    """Fails if resolve_identity_access stops enforcing the share/membership."""
    assert (await share(authed_client, world)).status_code == 201
    act_as(world["outsider"])
    # sanity: denied with the real check
    assert (
        await authed_client.get(f"{BASE}/shared/{world['ident'].id}")
    ).status_code == 404

    async def always_view(db, user, identity):
        return "view"

    import app.routers.identities as router_mod

    monkeypatch.setattr(router_mod, "resolve_identity_access", always_view)
    # With the check removed the outsider would get through -- proving the
    # denial above comes from the helper, not from incidental filtering.
    assert (
        await authed_client.get(f"{BASE}/shared/{world['ident'].id}")
    ).status_code == 200


@pytest.mark.asyncio
async def test_resolve_identity_access_values(db_session, world):
    w = world
    r = identity_access.resolve_identity_access
    assert await r(db_session, w["owner"], w["ident"]) == "owner"
    assert await r(db_session, w["grantee"], w["ident"]) is None
    db_session.add(
        IdentityShare(
            identity_id=w["ident"].id,
            grantee_user_id=w["grantee"].id,
            permission="use",
            granted_by=w["owner"].id,
        )
    )
    await db_session.commit()
    assert await r(db_session, w["grantee"], w["ident"]) == "use"
    assert await r(db_session, w["outsider"], w["ident"]) is None
