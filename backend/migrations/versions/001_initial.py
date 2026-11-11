"""Initial dashboard schema."""
from alembic import op
import sqlalchemy as sa
revision='001'
down_revision=None
branch_labels=None
depends_on=None
def upgrade():
    op.create_table('users',sa.Column('email',sa.String,primary_key=True),sa.Column('subject',sa.String,unique=True))
    op.create_table('sessions',sa.Column('token',sa.String,primary_key=True),sa.Column('email',sa.String),sa.Column('expires',sa.Float),sa.Column('csrf',sa.String))
    op.create_table('api_keys',sa.Column('id',sa.Integer,primary_key=True),sa.Column('label',sa.String),sa.Column('digest',sa.String,unique=True),sa.Column('creator',sa.String),sa.Column('created',sa.Float),sa.Column('last_used',sa.Float),sa.Column('revoked',sa.Integer))
    op.create_table('events',sa.Column('id',sa.Integer,primary_key=True),sa.Column('received',sa.Float),sa.Column('measured',sa.Float),sa.Column('temp',sa.Float),sa.Column('humidity',sa.Float),sa.Column('settings',sa.JSON),sa.Column('key_id',sa.Integer))
    op.create_index('ix_events_received','events',['received']);op.create_index('ix_events_measured','events',['measured'])
def downgrade():
    for name in ['events','api_keys','sessions','users']:op.drop_table(name)
