"""Single-use nonces for Sign in with Apple.

Revision ID: 0006
Revises: 0005
"""
from alembic import op
import sqlalchemy as sa

revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'auth_nonces',
        sa.Column('nonce_hash', sa.String(64), primary_key=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_auth_nonces_expires_at', 'auth_nonces', ['expires_at'])


def downgrade() -> None:
    op.drop_table('auth_nonces')
