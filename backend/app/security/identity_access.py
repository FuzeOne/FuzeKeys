"""Single access-resolution point for identities (owner / shared / none).

Personas are private to their owner. The only way another user gains access is
an active IdentityShare, and only while that user is still an active member of
the identity's organization (the tenant boundary). Revocation and membership
removal take effect on the next request: nothing is cached.
"""
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.identity import Identity
from app.models.identity_share import IdentityShare
from app.models.organization import OrganizationMember
from app.models.user import User

OWNER = "owner"
USE = "use"
VIEW = "view"


async def is_active_org_member(db: AsyncSession, org_id: int, user_id: int) -> bool:
    row = await db.execute(
        select(OrganizationMember.id)
        .join(User, User.id == OrganizationMember.user_id)
        .where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == user_id,
            User.is_active.is_(True),
        )
    )
    return row.first() is not None


async def resolve_identity_access(
    db: AsyncSession, user: User, identity: Identity
) -> Optional[str]:
    """Return "owner", "use", "view" or None (fail closed)."""
    if identity.user_id == user.id:
        return OWNER
    if identity.org_id is None or not getattr(user, "is_active", False):
        return None
    share = (
        await db.execute(
            select(IdentityShare).where(
                IdentityShare.identity_id == identity.id,
                IdentityShare.grantee_user_id == user.id,
                IdentityShare.revoked_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if share is None or share.permission not in (USE, VIEW):
        return None
    if not await is_active_org_member(db, int(identity.org_id), int(user.id)):
        return None
    return str(share.permission)
