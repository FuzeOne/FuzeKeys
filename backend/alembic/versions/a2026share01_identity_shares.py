"""identity_shares: owner-controlled sharing of an identity within its org

Stores NO secret material, only (identity, grantee, permission) grants.
"""
import sqlalchemy as sa

from alembic import op

revision = "a2026share01"
down_revision = "e2026secver01"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "identity_shares",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "identity_id",
            sa.Integer(),
            sa.ForeignKey("identities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "grantee_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id"),
            nullable=False,
        ),
        sa.Column("permission", sa.String(length=10), nullable=False),
        sa.Column(
            "granted_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now()
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_identity_shares_id", "identity_shares", ["id"])
    op.create_index(
        "ix_identity_shares_identity_id", "identity_shares", ["identity_id"]
    )
    op.create_index(
        "ix_identity_shares_grantee_user_id", "identity_shares", ["grantee_user_id"]
    )
    op.create_index(
        "uq_identity_share_active",
        "identity_shares",
        ["identity_id", "grantee_user_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )


def downgrade():
    op.drop_index("uq_identity_share_active", table_name="identity_shares")
    op.drop_index("ix_identity_shares_grantee_user_id", table_name="identity_shares")
    op.drop_index("ix_identity_shares_identity_id", table_name="identity_shares")
    op.drop_index("ix_identity_shares_id", table_name="identity_shares")
    op.drop_table("identity_shares")
