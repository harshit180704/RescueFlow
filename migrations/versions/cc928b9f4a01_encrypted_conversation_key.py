"""Store encrypted credentials for conversation-scoped TMS access."""
from alembic import op
import sqlalchemy as sa

revision = "cc928b9f4a01"
down_revision = "8baf089637e6"
branch_labels = None
depends_on = None

def upgrade():
    op.add_column("conversations", sa.Column("encrypted_tms_key", sa.LargeBinary(), nullable=True))

def downgrade():
    op.drop_column("conversations", "encrypted_tms_key")
