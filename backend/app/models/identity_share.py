import enum

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.sql import func

from app.database import Base


class SharePermission(str, enum.Enum):
    """What a grantee may do with a shared identity."""

    VIEW = "view"  # non-secret metadata only
    USE = "use"  # may request release through the existing policy path


class IdentityShare(Base):
    """Owner-controlled grant of an Identity to another member of its org.

    Holds no secret material: only who may see/use which persona. At most one
    active (non-revoked) share exists per (identity, grantee).
    """

    __tablename__ = "identity_shares"
    __table_args__ = (
        Index(
            "uq_identity_share_active",
            "identity_id",
            "grantee_user_id",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
            sqlite_where=text("revoked_at IS NULL"),
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    identity_id = Column(
        Integer,
        ForeignKey("identities.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    grantee_user_id = Column(
        Integer, ForeignKey("users.id"), nullable=False, index=True
    )
    permission = Column(String(10), nullable=False)  # view|use
    granted_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    revoked_at = Column(DateTime(timezone=True), nullable=True)

    def __repr__(self):
        return (
            f"<IdentityShare(identity={self.identity_id}, "
            f"grantee={self.grantee_user_id}, permission={self.permission})>"
        )
