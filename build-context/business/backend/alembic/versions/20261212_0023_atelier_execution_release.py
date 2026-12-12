"""Separate execution-slot release from immutable Atelier reservations.

Unknown provider outcomes keep their usage reservation and accounting history,
but may release the local execution slot after the bounded recovery policy says
it is safe to admit another execution. This migration is additive and does not
rewrite existing unknown rows.
"""
from alembic import op
import sqlalchemy as sa


revision = '20261212_0023'
down_revision = '20261209_0022'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'atelier_generation_runs',
        sa.Column('execution_released_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        'ck_atelier_execution_release_created', 'atelier_generation_runs',
        'execution_released_at IS NULL OR execution_released_at >= created_at',
    )
    op.create_check_constraint(
        'ck_atelier_execution_release_started', 'atelier_generation_runs',
        'execution_released_at IS NULL OR started_at IS NULL OR execution_released_at >= started_at',
    )
    op.create_check_constraint(
        'ck_atelier_execution_release_status', 'atelier_generation_runs',
        "status NOT IN ('queued','reserved','running') OR execution_released_at IS NULL",
    )
    op.execute("""
    CREATE FUNCTION atelier_execution_release_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
    BEGIN
      IF TG_OP = 'INSERT' AND NEW.execution_released_at IS NOT NULL THEN
        RAISE EXCEPTION 'New Atelier execution cannot be released' USING ERRCODE = '23514';
      END IF;
      IF TG_OP = 'UPDATE' THEN
        IF OLD.execution_released_at IS NULL
           AND NEW.execution_released_at IS NOT NULL
           AND NEW.execution_released_at > clock_timestamp() THEN
          RAISE EXCEPTION 'Atelier execution release cannot be in the future' USING ERRCODE = '23514';
        END IF;
        IF OLD.execution_released_at IS NOT NULL THEN
          IF NEW.execution_released_at IS DISTINCT FROM OLD.execution_released_at THEN
            RAISE EXCEPTION 'Atelier execution release timestamp is immutable' USING ERRCODE = '23514';
          END IF;
          IF NEW.status IN ('queued','reserved','running') THEN
            RAISE EXCEPTION 'Released Atelier execution cannot become active' USING ERRCODE = '23514';
          END IF;
        ELSIF NEW.execution_released_at IS NOT NULL AND NEW.status IN ('queued','reserved','running') THEN
          RAISE EXCEPTION 'Active Atelier execution cannot be released' USING ERRCODE = '23514';
        END IF;
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER atelier_execution_release_guard
      BEFORE INSERT OR UPDATE ON atelier_generation_runs
      FOR EACH ROW EXECUTE FUNCTION atelier_execution_release_guard();
    """)
    op.execute("""
    CREATE FUNCTION atelier_execution_release_usage_guard() RETURNS trigger
    LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
    DECLARE u RECORD;
    BEGIN
      IF OLD.execution_released_at IS NULL
         AND NEW.execution_released_at IS NOT NULL
         AND NEW.status = 'unknown' THEN
        SELECT invocation_state, status, reservation_expires_at, reservation_settled_at
          INTO u FROM atelier_ai_usage WHERE run_id = NEW.id;
        IF NOT FOUND OR u.invocation_state IS DISTINCT FROM 'outcome_unknown'
           OR u.status IS DISTINCT FROM 'unknown'
           OR u.reservation_settled_at IS NOT NULL
           OR u.reservation_expires_at IS NULL
           OR NEW.execution_released_at < u.reservation_expires_at THEN
          RAISE EXCEPTION 'Unknown execution release violates reservation lifecycle'
            USING ERRCODE = '23514';
        END IF;
      END IF;
      RETURN NULL;
    END $$;
    CREATE CONSTRAINT TRIGGER atelier_execution_release_usage_guard
      AFTER UPDATE ON atelier_generation_runs
      DEFERRABLE INITIALLY DEFERRED
      FOR EACH ROW EXECUTE FUNCTION atelier_execution_release_usage_guard();
    """)
    op.drop_index('uq_atelier_active_run_user', table_name='atelier_generation_runs')
    op.create_index(
        'uq_atelier_active_run_user',
        'atelier_generation_runs',
        ['user_id'],
        unique=True,
        postgresql_where=sa.text(
            "status IN ('queued','reserved','running','unknown') "
            "AND execution_released_at IS NULL"
        ),
    )


def downgrade():
    # The old schema cannot represent any release history without losing
    # lifecycle evidence; refuse safely instead of deleting or rewriting it.
    op.execute("""
    DO $$ BEGIN
      IF EXISTS (
        SELECT 1 FROM atelier_generation_runs
        WHERE execution_released_at IS NOT NULL
      ) THEN
        RAISE EXCEPTION
          'Cannot downgrade Atelier execution release while release history exists';
      END IF;
    END $$
    """)
    op.execute('DROP TRIGGER atelier_execution_release_guard ON atelier_generation_runs')
    op.execute('DROP FUNCTION atelier_execution_release_guard()')
    op.execute('DROP TRIGGER atelier_execution_release_usage_guard ON atelier_generation_runs')
    op.execute('DROP FUNCTION atelier_execution_release_usage_guard()')
    op.drop_index('uq_atelier_active_run_user', table_name='atelier_generation_runs')
    op.create_index(
        'uq_atelier_active_run_user',
        'atelier_generation_runs',
        ['user_id'],
        unique=True,
        postgresql_where=sa.text("status IN ('queued','reserved','running','unknown')"),
    )
    op.drop_constraint('ck_atelier_execution_release_status', 'atelier_generation_runs', type_='check')
    op.drop_constraint('ck_atelier_execution_release_started', 'atelier_generation_runs', type_='check')
    op.drop_constraint('ck_atelier_execution_release_created', 'atelier_generation_runs', type_='check')
    op.drop_column('atelier_generation_runs', 'execution_released_at')
