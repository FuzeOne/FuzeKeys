from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.database import get_db
from app.models.approval import AuditLog
from app.models.identity import Identity
from app.models.identity_share import IdentityShare, SharePermission
from app.models.user import User
from app.routers.auth import get_current_user
from app.security.identity_access import (
    OWNER,
    is_active_org_member,
    resolve_identity_access,
)
from app.security.owner_authz import require_owner_permission
from app.utils.encryption import decrypt_field, decrypt_json_field, encrypt_field
from app.utils.logging import get_logger
from app.utils.pagination import Page, PageInfo

logger = get_logger(__name__)
router = APIRouter()


class IdentityCreate(BaseModel):
    model_config = {"extra": "forbid"}
    name: str
    description: Optional[str] = None
    first_name: str
    last_name: str
    email: EmailStr
    phone: Optional[str] = None
    date_of_birth: Optional[str] = None
    address_line1: Optional[str] = None
    address_line2: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    zip_code: Optional[str] = None
    country: Optional[str] = None
    profession: Optional[str] = None
    company: Optional[str] = None
    bio: Optional[str] = None
    custom_fields: Optional[Dict[str, Any]] = None
    preferred_username_pattern: Optional[str] = None


class IdentityUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    email: Optional[EmailStr] = None
    phone: Optional[str] = None
    date_of_birth: Optional[str] = None
    address_line1: Optional[str] = None
    address_line2: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    zip_code: Optional[str] = None
    country: Optional[str] = None
    profession: Optional[str] = None
    company: Optional[str] = None
    bio: Optional[str] = None
    custom_fields: Optional[Dict[str, Any]] = None
    preferred_username_pattern: Optional[str] = None


class IdentityResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    first_name: str
    last_name: str
    email: str
    phone: Optional[str]
    date_of_birth: Optional[str]
    address_line1: Optional[str]
    address_line2: Optional[str]
    city: Optional[str]
    state: Optional[str]
    zip_code: Optional[str]
    country: Optional[str]
    profession: Optional[str]
    company: Optional[str]
    bio: Optional[str]
    custom_fields: Optional[Dict[str, Any]]
    preferred_username_pattern: Optional[str]
    created_at: datetime
    updated_at: Optional[datetime]


class IdentityListResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    created_at: datetime


async def _load_identity_with_access(db: AsyncSession, user: User, identity_id: int):
    """Return (identity, access); (None, None) when absent or not visible."""
    identity = (
        await db.execute(select(Identity).where(Identity.id == identity_id))
    ).scalar_one_or_none()
    if identity is None:
        return None, None
    access = await resolve_identity_access(db, user, identity)
    if access is None:
        return None, None
    return identity, access


async def _load_owned_identity(db: AsyncSession, user: User, identity_id: int):
    """Owner-only load, keeping the SQL ownership predicate.

    Anything the user does not own (including identities merely shared with
    them) is a non-disclosing 404: grantees never act on, or learn the
    owner-only surface of, someone else's persona.
    """
    result = await db.execute(
        select(Identity).where(
            (Identity.id == identity_id) & (Identity.user_id == user.id)
        )
    )
    identity = result.scalar_one_or_none()
    if identity is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Identity not found"
        )
    return identity


def decrypt_identity_data(identity: Identity) -> IdentityResponse:
    """Decrypt identity data for response."""
    try:
        return IdentityResponse(
            id=identity.id,
            name=identity.name,
            description=identity.description,
            first_name=decrypt_field(identity.encrypted_first_name) or "",
            last_name=decrypt_field(identity.encrypted_last_name) or "",
            email=decrypt_field(identity.encrypted_email) or "",
            phone=decrypt_field(identity.encrypted_phone),
            date_of_birth=decrypt_field(identity.encrypted_date_of_birth),
            address_line1=decrypt_field(identity.encrypted_address_line1),
            address_line2=decrypt_field(identity.encrypted_address_line2),
            city=decrypt_field(identity.encrypted_city),
            state=decrypt_field(identity.encrypted_state),
            zip_code=decrypt_field(identity.encrypted_zip_code),
            country=decrypt_field(identity.encrypted_country),
            profession=decrypt_field(identity.encrypted_profession),
            company=decrypt_field(identity.encrypted_company),
            bio=decrypt_field(identity.encrypted_bio),
            custom_fields=decrypt_json_field(identity.encrypted_custom_fields),
            preferred_username_pattern=identity.preferred_username_pattern,
            created_at=identity.created_at,
            updated_at=identity.updated_at,
        )
    except Exception as e:
        logger.error(f"Error decrypting identity data: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error decrypting identity data",
        )


@router.post("/", response_model=IdentityResponse)
async def create_identity(
    identity_data: IdentityCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a new identity."""
    try:
        # Create new identity with encrypted fields
        new_identity = Identity(
            user_id=current_user.id,
            name=identity_data.name,
            description=identity_data.description,
            encrypted_first_name=encrypt_field(identity_data.first_name),
            encrypted_last_name=encrypt_field(identity_data.last_name),
            encrypted_email=encrypt_field(identity_data.email),
            encrypted_phone=encrypt_field(identity_data.phone)
            if identity_data.phone
            else None,
            encrypted_date_of_birth=encrypt_field(identity_data.date_of_birth)
            if identity_data.date_of_birth
            else None,
            encrypted_address_line1=encrypt_field(identity_data.address_line1)
            if identity_data.address_line1
            else None,
            encrypted_address_line2=encrypt_field(identity_data.address_line2)
            if identity_data.address_line2
            else None,
            encrypted_city=encrypt_field(identity_data.city)
            if identity_data.city
            else None,
            encrypted_state=encrypt_field(identity_data.state)
            if identity_data.state
            else None,
            encrypted_zip_code=encrypt_field(identity_data.zip_code)
            if identity_data.zip_code
            else None,
            encrypted_country=encrypt_field(identity_data.country)
            if identity_data.country
            else None,
            encrypted_profession=encrypt_field(identity_data.profession)
            if identity_data.profession
            else None,
            encrypted_company=encrypt_field(identity_data.company)
            if identity_data.company
            else None,
            encrypted_bio=encrypt_field(identity_data.bio)
            if identity_data.bio
            else None,
            encrypted_custom_fields=encrypt_field(identity_data.custom_fields)
            if identity_data.custom_fields
            else None,
            preferred_username_pattern=identity_data.preferred_username_pattern,
        )

        db.add(new_identity)
        await db.commit()
        await db.refresh(new_identity)

        logger.info(f"Created identity {new_identity.id} for user {current_user.id}")

        return decrypt_identity_data(new_identity)

    except Exception as e:
        logger.error(f"Error creating identity: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error creating identity",
        )


@router.get("/", response_model=Page[IdentityListResponse])
async def list_identities(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List all identities for the current user."""
    try:
        total = (
            await db.execute(
                select(func.count(Identity.id)).where(
                    Identity.user_id == current_user.id
                )
            )
        ).scalar_one()
        result = await db.execute(
            select(Identity)
            .where(Identity.user_id == current_user.id)
            .order_by(Identity.id)
            .offset(offset)
            .limit(limit)
        )
        identities = result.scalars().all()

        for identity in identities:
            await require_owner_permission(
                db, current_user.id, "Identity", identity.id, "read"
            )

        items = [
            IdentityListResponse(
                id=identity.id,
                name=identity.name,
                description=identity.description,
                created_at=identity.created_at,
            )
            for identity in identities
        ]
        return Page(
            items=items,
            page=PageInfo(
                offset=offset,
                limit=limit,
                total=total,
                next_offset=offset + limit if offset + limit < total else None,
            ),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error listing identities: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error retrieving identities",
        )


# --- Sharing (owner-controlled, same-organization only) -------------------
# Decision: only the identity OWNER manages shares. Org admins/owners do not
# inherit control over a member's private persona (spec 7: personas are private
# to owner_user_id). Grants carry no secret material. Declared before the
# "/{identity_id}" routes so "/shared" is not captured by the int path param.


class ShareCreate(BaseModel):
    model_config = {"extra": "forbid"}
    grantee_user_id: int
    permission: SharePermission = SharePermission.VIEW


class ShareResponse(BaseModel):
    id: int
    identity_id: int
    grantee_user_id: int
    permission: str
    granted_by: int
    created_at: Optional[datetime]
    revoked_at: Optional[datetime]


class SharedIdentityResponse(BaseModel):
    """Non-secret metadata only: no encrypted_* fields, ever."""

    id: int
    name: str
    description: Optional[str]
    org_id: Optional[int]
    owner_user_id: int
    access: str
    created_at: datetime


def _share_out(share: IdentityShare) -> ShareResponse:
    return ShareResponse(
        id=share.id,
        identity_id=share.identity_id,
        grantee_user_id=share.grantee_user_id,
        permission=share.permission,
        granted_by=share.granted_by,
        created_at=share.created_at,
        revoked_at=share.revoked_at,
    )


def _shared_out(identity: Identity, access: str) -> SharedIdentityResponse:
    return SharedIdentityResponse(
        id=identity.id,
        name=identity.name,
        description=identity.description,
        org_id=identity.org_id,
        owner_user_id=identity.user_id,
        access=access,
        created_at=identity.created_at,
    )


def _audit_share(
    db: AsyncSession, owner: User, identity_id: int, share_id: int, decision: str
) -> None:
    db.add(
        AuditLog(
            on_behalf_user_id=owner.id,
            identity_id=identity_id,
            resource_ref=f"identity:{identity_id}:share:{share_id}",
            decision=decision,
        )
    )


@router.get("/shared", response_model=Page[SharedIdentityResponse])
async def list_shared_identities(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Identities shared with the current user (non-secret metadata only)."""
    rows = (
        (
            await db.execute(
                select(Identity)
                .join(IdentityShare, IdentityShare.identity_id == Identity.id)
                .where(
                    IdentityShare.grantee_user_id == current_user.id,
                    IdentityShare.revoked_at.is_(None),
                )
                .order_by(Identity.id)
            )
        )
        .scalars()
        .all()
    )
    visible = []
    for identity in rows:
        access = await resolve_identity_access(db, current_user, identity)
        if access is not None and access != OWNER:
            visible.append((identity, access))
    total = len(visible)
    return Page(
        items=[_shared_out(i, a) for i, a in visible[offset : offset + limit]],
        page=PageInfo(
            offset=offset,
            limit=limit,
            total=total,
            next_offset=offset + limit if offset + limit < total else None,
        ),
    )


@router.get("/shared/{identity_id}", response_model=SharedIdentityResponse)
async def get_shared_identity(
    identity_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Non-secret metadata of an identity shared with the current user."""
    identity, access = await _load_identity_with_access(db, current_user, identity_id)
    if identity is None or access == OWNER:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Identity not found"
        )
    return _shared_out(identity, access)


@router.post(
    "/{identity_id}/shares",
    response_model=ShareResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_share(
    identity_id: int,
    body: ShareCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Share an identity with another active member of its organization."""
    identity = await _load_owned_identity(db, current_user, identity_id)
    await require_owner_permission(
        db, current_user.id, "Identity", identity.id, "update"
    )
    if identity.org_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Identity is not in an organization and cannot be shared",
        )
    if body.grantee_user_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Cannot share an identity with yourself",
        )
    # Same message for unknown user and non-member: no user enumeration.
    if not await is_active_org_member(db, identity.org_id, body.grantee_user_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Grantee must be an active member of the identity's organization",
        )
    existing = (
        await db.execute(
            select(IdentityShare.id).where(
                IdentityShare.identity_id == identity.id,
                IdentityShare.grantee_user_id == body.grantee_user_id,
                IdentityShare.revoked_at.is_(None),
            )
        )
    ).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active share already exists for this grantee",
        )
    share = IdentityShare(
        identity_id=identity.id,
        grantee_user_id=body.grantee_user_id,
        permission=body.permission.value,
        granted_by=current_user.id,
    )
    db.add(share)
    await db.flush()
    _audit_share(db, current_user, identity.id, share.id, "share_granted")
    await db.commit()
    await db.refresh(share)
    logger.info(f"Identity {identity.id} shared by user {current_user.id}")
    return _share_out(share)


@router.get("/{identity_id}/shares", response_model=Page[ShareResponse])
async def list_shares(
    identity_id: int,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List active shares of an identity (owner only)."""
    identity = await _load_owned_identity(db, current_user, identity_id)
    await require_owner_permission(db, current_user.id, "Identity", identity.id, "read")
    where = (
        IdentityShare.identity_id == identity.id,
        IdentityShare.revoked_at.is_(None),
    )
    total = (
        await db.execute(select(func.count(IdentityShare.id)).where(*where))
    ).scalar_one()
    shares = (
        (
            await db.execute(
                select(IdentityShare)
                .where(*where)
                .order_by(IdentityShare.id)
                .offset(offset)
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return Page(
        items=[_share_out(s) for s in shares],
        page=PageInfo(
            offset=offset,
            limit=limit,
            total=total,
            next_offset=offset + limit if offset + limit < total else None,
        ),
    )


@router.delete("/{identity_id}/shares/{share_id}", response_model=ShareResponse)
async def revoke_share(
    identity_id: int,
    share_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Revoke a share (owner only). Takes effect on the grantee's next request."""
    identity = await _load_owned_identity(db, current_user, identity_id)
    await require_owner_permission(
        db, current_user.id, "Identity", identity.id, "update"
    )
    share = (
        await db.execute(
            select(IdentityShare).where(
                IdentityShare.id == share_id,
                IdentityShare.identity_id == identity.id,
                IdentityShare.revoked_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if share is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Share not found"
        )
    share.revoked_at = datetime.now(timezone.utc)
    _audit_share(db, current_user, identity.id, share.id, "share_revoked")
    await db.commit()
    await db.refresh(share)
    logger.info(f"Identity {identity.id} share revoked by user {current_user.id}")
    return _share_out(share)


@router.get("/{identity_id}", response_model=IdentityResponse)
async def get_identity(
    identity_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get a specific identity."""
    try:
        identity = await _load_owned_identity(db, current_user, identity_id)

        await require_owner_permission(
            db, current_user.id, "Identity", identity.id, "read"
        )
        return decrypt_identity_data(identity)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting identity {identity_id}: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error retrieving identity",
        )


@router.put("/{identity_id}", response_model=IdentityResponse)
async def update_identity(
    identity_id: int,
    identity_data: IdentityUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update an identity."""
    try:
        identity = await _load_owned_identity(db, current_user, identity_id)

        await require_owner_permission(
            db, current_user.id, "Identity", identity.id, "update"
        )

        # Update fields
        if identity_data.name is not None:
            identity.name = identity_data.name
        if identity_data.description is not None:
            identity.description = identity_data.description
        if identity_data.first_name is not None:
            identity.encrypted_first_name = encrypt_field(identity_data.first_name)
        if identity_data.last_name is not None:
            identity.encrypted_last_name = encrypt_field(identity_data.last_name)
        if identity_data.email is not None:
            identity.encrypted_email = encrypt_field(identity_data.email)
        if identity_data.phone is not None:
            identity.encrypted_phone = encrypt_field(identity_data.phone)
        if identity_data.date_of_birth is not None:
            identity.encrypted_date_of_birth = encrypt_field(
                identity_data.date_of_birth
            )
        if identity_data.address_line1 is not None:
            identity.encrypted_address_line1 = encrypt_field(
                identity_data.address_line1
            )
        if identity_data.address_line2 is not None:
            identity.encrypted_address_line2 = encrypt_field(
                identity_data.address_line2
            )
        if identity_data.city is not None:
            identity.encrypted_city = encrypt_field(identity_data.city)
        if identity_data.state is not None:
            identity.encrypted_state = encrypt_field(identity_data.state)
        if identity_data.zip_code is not None:
            identity.encrypted_zip_code = encrypt_field(identity_data.zip_code)
        if identity_data.country is not None:
            identity.encrypted_country = encrypt_field(identity_data.country)
        if identity_data.profession is not None:
            identity.encrypted_profession = encrypt_field(identity_data.profession)
        if identity_data.company is not None:
            identity.encrypted_company = encrypt_field(identity_data.company)
        if identity_data.bio is not None:
            identity.encrypted_bio = encrypt_field(identity_data.bio)
        if identity_data.custom_fields is not None:
            identity.encrypted_custom_fields = encrypt_field(
                identity_data.custom_fields
            )
        if identity_data.preferred_username_pattern is not None:
            identity.preferred_username_pattern = (
                identity_data.preferred_username_pattern
            )

        await db.commit()
        await db.refresh(identity)

        logger.info(f"Updated identity {identity_id} for user {current_user.id}")

        return decrypt_identity_data(identity)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating identity {identity_id}: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error updating identity",
        )


@router.delete("/{identity_id}")
async def delete_identity(
    identity_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete an identity."""
    try:
        identity = await _load_owned_identity(db, current_user, identity_id)

        await require_owner_permission(
            db, current_user.id, "Identity", identity.id, "delete"
        )

        await db.delete(identity)
        await db.commit()

        logger.info(f"Deleted identity {identity_id} for user {current_user.id}")

        return {"message": "Identity deleted successfully"}

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting identity {identity_id}: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error deleting identity",
        )
