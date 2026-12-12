"""PostgreSQL integration tests for Atelier execution release.

The test requires an explicitly supplied isolated database. It inserts valid
Atelier rows through the real schema/triggers and intentionally leaves audit
rows behind; run it only on the disposable recovery test database.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import os
import time
import unittest
from decimal import Decimal
from threading import Barrier
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4


DATABASE_URL = os.getenv("TEST_DATABASE_URL")
EXPECTED_DATABASE = os.getenv("TEST_DATABASE_NAME", "lumiere_recovery_test")
EXPECTED_USER = os.getenv("TEST_DATABASE_USER", "recovery_test")
EXPECTED_PORT = int(os.getenv("TEST_DATABASE_PORT", "5432"))


@unittest.skipUnless(DATABASE_URL, "TEST_DATABASE_URL is required; no default/private URL is allowed")
class AtelierExecutionReleaseIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from sqlalchemy import create_engine, text
        from sqlalchemy.orm import sessionmaker

        cls.engine = create_engine(DATABASE_URL)
        with cls.engine.connect() as connection:
            identity = connection.execute(text(
                "SELECT current_database(), current_user, inet_server_addr()::text, inet_server_port()"
            )).one()
            if (identity[0], identity[1], identity[3]) != (EXPECTED_DATABASE, EXPECTED_USER, EXPECTED_PORT):
                raise RuntimeError(f"Refusing wrong test database identity: {identity}")
            revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            if revision != "20261212_0023":
                raise RuntimeError(f"Expected migration 20261212_0023, got {revision}")
            cls.historical_run_ids = [row[0] for row in connection.execute(text(
                """
                SELECT r.id
                FROM atelier_generation_runs r
                JOIN atelier_ai_usage u ON u.run_id=r.id
                WHERE u.usage_details->>'fixture' LIKE 'pre_0023_cloudflare_unknown_%'
                ORDER BY r.id
                """
            )).all()]
            if len(cls.historical_run_ids) != 2:
                raise RuntimeError(f"Expected exactly two pre-0023 Cloudflare fixtures, got {len(cls.historical_run_ids)}")

        cls.session_factory = sessionmaker(bind=cls.engine)

    def setUp(self):
        self.fixture_group, self.fixture = self._seed_fixture(
            include_unexpired=self._testMethodName ==
            'test_recovery_uses_real_atelier_rows_and_preserves_unknown_accounting')

    def tearDown(self):
        if not hasattr(self, 'fixture'):
            return
        from sqlalchemy import text
        unexpired = self.fixture.get('unexpired_unknown')
        if unexpired:
            with self.session_factory() as session:
                expires_at = session.execute(text(
                    "SELECT reservation_expires_at FROM atelier_ai_usage WHERE id=:id"
                ), {'id': unexpired[3]}).scalar_one()
            remaining = (expires_at - datetime.now(timezone.utc)).total_seconds()
            if remaining > 0:
                time.sleep(remaining + 0.1)
        from app.services.atelier_usage import recover
        recover(self.session_factory, limit=100, time_budget_seconds=5)

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    @classmethod
    def _seed_fixture(cls, *, include_unexpired=False):
        from sqlalchemy import text
        from app.models import AtelierAIUsage as Usage, AtelierDesign as Design, AtelierGenerationRun as Run
        from shared.atelier_dispatch import METRICS

        now = datetime.now(timezone.utc)
        session = cls.session_factory()
        try:
            role_id = session.execute(text(
                "INSERT INTO roles (name) VALUES ('customer') ON CONFLICT (name) DO UPDATE SET name=EXCLUDED.name RETURNING id"
            )).scalar_one()
            session.execute(text(
                "INSERT INTO categories (id, name) VALUES (1, 'Recovery Test Category') ON CONFLICT (id) DO NOTHING"
            ))
            session.execute(text(
                "INSERT INTO materials (id, name) VALUES (1, 'Recovery Test Material') ON CONFLICT (id) DO NOTHING"
            ))
            session.execute(text(
                "INSERT INTO gemstones (id, name) VALUES (1, 'Recovery Test Gemstone') ON CONFLICT (id) DO NOTHING"
            ))

            rows = {}
            fixture_group = str(uuid4())
            fixture_states = [
                ('dispatch_unknown', 'dispatch_unknown', True),
                ('legacy_unknown', 'outcome_unknown', True),
                ('pre_dispatch', 'not_attempted', True),
                ('response_received', 'response_received', True),
            ]
            if include_unexpired:
                fixture_states.insert(2, ('unexpired_unknown', 'outcome_unknown', False))
            for label, state, expired in fixture_states:
                user_id = session.execute(text(
                    """
                    INSERT INTO users (role_id, full_name, email, password_hash, is_active, created_at)
                    VALUES (:role_id, :name, :email, :password, true, now()) RETURNING id
                    """
                ), {
                    'role_id': role_id, 'name': label, 'email': f'{label}-{uuid4()}@example.invalid',
                    'password': 'recovery-test-only',
                }).scalar_one()
                design_id = uuid4()
                requirements = {'intent': {'form': {'category': 1}, 'stone_policy': 'with_stones'}}
                design = Design(
                    id=design_id, user_id=user_id, intent_revision=1,
                    requirements_snapshot=requirements,
                    requirements_sha256=hashlib.sha256(b'recovery-test').hexdigest(),
                    category_id=1, material_id=1, gemstone_id=1, stone_free=False,
                )
                session.add(design)
                session.flush()
                run_id, usage_id = uuid4(), uuid4()
                reserved_at = now - timedelta(seconds=300) if expired else now
                expires_at = now - timedelta(seconds=120) if expired else now + timedelta(seconds=3)
                run = Run(
                    id=run_id, design_id=design_id, user_id=user_id, kind='content',
                    operation='content_generate', version=1, idempotency_key=f'{label}-{uuid4()}',
                    request_sha256=hashlib.sha256(label.encode()).hexdigest(),
                    status='reserved', processing_stage='reservation', stage_updated_at=reserved_at,
                    created_at=reserved_at,
                )
                usage = Usage(
                    id=usage_id, run_id=run_id, design_id=design_id, user_id=user_id,
                    provider='groq', model='recovery-test-model',
                    usage_basis={key: 'unknown' for key in METRICS},
                    usage_details={'accounting_window_seconds': 86400, 'fixture_group': fixture_group},
                    reservation_units={'calls': 1, 'tokens': 1000}, reservation_basis='recovery-test',
                    quota_window_start=now - timedelta(days=1), quota_window_end=now + timedelta(days=1),
                    policy_version='recovery-test', reservation_expires_at=expires_at,
                    reserved_at=reserved_at,
                )
                session.add(run)
                session.flush()
                session.add(usage)
                session.flush()
                rows[label] = (user_id, design_id, run_id, usage_id)

                if state in ('dispatch_unknown', 'outcome_unknown', 'response_received'):
                    usage.dispatch_claimed_at = reserved_at + timedelta(seconds=1)
                    usage.dispatch_claim_token = uuid4()
                    usage.invocation_state = 'dispatch_claimed'
                    run.status, run.processing_stage, run.started_at = 'running', 'provider', usage.dispatch_claimed_at
                    session.flush()
                if state in ('outcome_unknown', 'response_received'):
                    usage.invocation_state = 'outcome_unknown' if state == 'outcome_unknown' else 'response_received'
                    usage.status = 'unknown' if state == 'outcome_unknown' else 'reserved'
                    if state == 'response_received':
                        usage.usage_details = dict(usage.usage_details or {},
                                                   response_observed_at_us=int((reserved_at + timedelta(seconds=2)).timestamp() * 1000000))
                    run.status, run.processing_stage = ('unknown', 'unknown') if state == 'outcome_unknown' else ('running', 'provider')
                    session.flush()
            session.commit()
            return fixture_group, rows
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def _row(self, label):
        from sqlalchemy import select
        from app.models import AtelierAIUsage as Usage, AtelierGenerationRun as Run
        with self.session_factory() as session:
            _, _, run_id, usage_id = self.fixture[label]
            return session.execute(select(Run, Usage).join(Usage, Usage.run_id == Run.id)
                                   .where(Run.id == run_id, Usage.id == usage_id)).one()

    def test_recovery_uses_real_atelier_rows_and_preserves_unknown_accounting(self):
        from sqlalchemy import text
        from app.services.atelier_usage import recover

        recovered = recover(self.session_factory, limit=100, time_budget_seconds=5)
        self.assertGreaterEqual(recovered, 4)

        dispatch_run, dispatch_usage = self._row('dispatch_unknown')
        legacy_run, legacy_usage = self._row('legacy_unknown')
        unexpired_run, unexpired_usage = self._row('unexpired_unknown')
        pre_run, pre_usage = self._row('pre_dispatch')
        response_run, response_usage = self._row('response_received')

        for run, usage in ((dispatch_run, dispatch_usage), (legacy_run, legacy_usage)):
            self.assertEqual((run.status, usage.status, usage.invocation_state), ('unknown', 'unknown', 'outcome_unknown'))
            self.assertIsNotNone(run.execution_released_at)
            self.assertIsNone(usage.reservation_settled_at)
            self.assertEqual(usage.reservation_units, {'calls': 1, 'tokens': 1000})
            self.assertIsNotNone(usage.dispatch_claim_token)
        self.assertIsNone(unexpired_run.execution_released_at)
        self.assertEqual(unexpired_usage.invocation_state, 'outcome_unknown')
        self.assertEqual(pre_run.status, 'cancelled')
        self.assertEqual(pre_usage.status, 'cancelled')
        self.assertIsNotNone(pre_run.execution_released_at)
        self.assertEqual(response_run.status, 'failed')
        self.assertEqual(response_usage.status, 'failed')
        self.assertIsNotNone(response_run.execution_released_at)
        self.assertIsNone(response_usage.reservation_settled_at)
        self.assertIsNotNone((response_usage.usage_details or {}).get('response_observed_at_us'))
        with self.session_factory() as session:
            historical = session.execute(text(
                """
                SELECT count(*), array_agg(r.id ORDER BY r.id)
                FROM atelier_generation_runs r
                JOIN atelier_ai_usage u ON u.run_id=r.id
                WHERE u.usage_details->>'fixture' LIKE 'pre_0023_cloudflare_unknown_%'
                  AND r.id = ANY(:run_ids)
                  AND r.status='unknown'
                  AND r.execution_released_at IS NOT NULL
                  AND u.invocation_state='outcome_unknown'
                  AND u.reservation_settled_at IS NULL
                """), {'run_ids': self.historical_run_ids}).one()
            self.assertEqual(historical[0], 2)
            self.assertEqual(set(historical[1]), set(self.historical_run_ids))

    def _seed_callback_fixture(self):
        from tests.seed_atelier_recovery_fixture import build_prompt, digest, seed_customer, valid_proposal

        proposal = valid_proposal()
        proposal_sha = digest(proposal)
        requirements = {'intent': {'form': {'category': '1', 'material': '1', 'gemstone': '1'},
                                    'stone_policy': 'with_stones'}}
        prompt = build_prompt(proposal, requirements, proposal_sha)
        prompt_sha = hashlib.sha256(prompt.encode()).hexdigest()
        with self.session_factory.begin() as session:
            return seed_customer(session, f'callback-{uuid4()}', proposal, proposal_sha,
                                 prompt, prompt_sha, marker_prefix='callback_cloudflare_unknown_')

    def _cloudflare_policy(self, global_budget=(10, 180), provider_budget=None,
                           account_budget=None, window_budget=None):
        from app.services.atelier_admission import ImageBudget
        from app.services.atelier_operations import ImagePolicy
        from shared.atelier_dispatch import IMAGE_MODEL

        provider_budget = provider_budget or global_budget
        account_budget = account_budget or global_budget
        window_budget = window_budget or provider_budget

        def budget(value):
            calls, neurons = value
            return ImageBudget(calls=int(calls), neurons=Decimal(str(neurons)))
        return ImagePolicy.model_validate({
            'approved': True, 'approved_by': 'recovery-test',
            'approved_at': datetime.now(timezone.utc) - timedelta(minutes=1),
            'valid_until': None, 'evidence_ref': 'recovery-test',
            'evidence_sha256': 'a' * 64, 'allocation_id': 'recovery-test',
            'atelier_allocation_with_external_headroom': False,
            'output_bound_verified': False, 'bound_evidence': 'recovery-test',
            'bound_method': 'operator_estimate_stop_threshold_v1',
            'version': 'recovery-test', 'provider': 'cloudflare', 'model': IMAGE_MODEL,
            'max_output_width': 1024, 'max_output_height': 1024,
            'max_wire_bytes': 12288, 'reservation_neurons': Decimal('60'),
            'global_budget': budget(global_budget), 'provider_budget': budget(provider_budget),
            'account_budget': budget(account_budget),
            'global_concurrency': 3, 'provider_concurrency': 2, 'account_concurrency': 1,
            'daily_global_calls': 1000, 'daily_account_calls': 1000,
            'rate_window_seconds': 60, 'rate_max_requests': 1000, 'cooldown_seconds': 0,
            'window_seconds': 86400, 'reservation_ttl_seconds': 180,
            'per_design_limit': 10, 'per_user_limit': 10,
            'short_window_seconds': 60, 'short_window_budget': budget(window_budget),
            'long_window_seconds': 86400, 'long_window_budget': budget(window_budget),
            'operations': {'schema_version': 'recovery-test'},
        })

    def test_operations_admission_distinguishes_busy_from_cumulative_allocation(self):
        from fastapi import HTTPException
        from app.services import atelier_operations
        from sqlalchemy import text

        first = self._seed_callback_fixture()
        second = self._seed_callback_fixture()
        user_id = first[0]
        test_run_ids = (first[3], second[3])
        with self.session_factory() as session:
            total_used_calls, total_used_neurons = session.execute(text(
                """
                SELECT coalesce(sum((reservation_units->>'calls')::numeric), 0),
                       coalesce(sum((reservation_units->>'neurons')::numeric), 0)
                FROM atelier_ai_usage WHERE provider='cloudflare'
                """
            )).one()
            account_used_calls, account_used_neurons = session.execute(text(
                """
                SELECT coalesce(sum((reservation_units->>'calls')::numeric), 0),
                       coalesce(sum((reservation_units->>'neurons')::numeric), 0)
                FROM atelier_ai_usage
                WHERE provider='cloudflare' AND user_id=:user_id
                """
            ), {'user_id': user_id}).one()
        required = Decimal('60')
        capacity_budget = (
            (total_used_calls + 1, total_used_neurons + required),
            (total_used_calls + 1, total_used_neurons + required),
            (account_used_calls + 1, account_used_neurons + required),
        )
        window_budget = (total_used_calls + 1, total_used_neurons + required)
        capacity_policy = self._cloudflare_policy(
            global_budget=capacity_budget[0], provider_budget=capacity_budget[1],
            account_budget=capacity_budget[2], window_budget=window_budget)
        with self.session_factory() as session:
            now = session.execute(text('SELECT clock_timestamp()')).scalar_one()
            diagnostics = (
                ('global', total_used_calls, capacity_policy.global_budget.calls,
                 total_used_neurons, capacity_policy.global_budget.neurons),
                ('provider:cloudflare', total_used_calls, capacity_policy.provider_budget.calls,
                 total_used_neurons, capacity_policy.provider_budget.neurons),
                ('account', account_used_calls, capacity_policy.account_budget.calls,
                 account_used_neurons, capacity_policy.account_budget.neurons),
            )
            for scope, used_calls, budget_calls, used_neurons, budget_neurons in diagnostics:
                calls_ok = used_calls + 1 <= budget_calls
                neurons_ok = used_neurons + required <= budget_neurons
                print({
                    'scope': scope, 'used_calls': used_calls, 'budget_calls': budget_calls,
                    'used_neurons': used_neurons, 'budget_neurons': budget_neurons,
                    'requested_neurons': required, 'calls_ok': calls_ok,
                    'neurons_ok': neurons_ok,
                })
                self.assertTrue(calls_ok)
                self.assertTrue(neurons_ok)
            active_predicate = """
                reservation_settled_at IS NULL
                AND run_id IN (
                    SELECT id FROM atelier_generation_runs
                    WHERE status IN ('reserved','running','unknown')
                      AND execution_released_at IS NULL
                )
            """
            active_global = session.execute(text(
                f"SELECT count(*) FROM atelier_ai_usage WHERE {active_predicate}"
            )).scalar_one()
            active_provider = session.execute(text(
                f"SELECT count(*) FROM atelier_ai_usage WHERE provider='cloudflare' AND {active_predicate}"
            )).scalar_one()
            active_account = session.execute(text(
                f"SELECT count(*) FROM atelier_ai_usage WHERE provider='cloudflare' AND user_id=:user_id AND {active_predicate}"
            ), {'user_id': user_id}).scalar_one()
            print({'active_global': active_global, 'active_provider': active_provider,
                   'active_account': active_account,
                   'limits': {'global': 3, 'provider': 2, 'account': 1}})
            self.assertGreaterEqual(active_provider, 2)
            self.assertGreaterEqual(active_account, 1)
            with self.assertRaises(HTTPException) as error:
                atelier_operations.check_capacity(session, capacity_policy, user_id, now)
            self.assertEqual(error.exception.status_code, 429)
            self.assertEqual(error.exception.detail['reason'], 'busy')

        from app.services.atelier_usage import recover
        recover(self.session_factory, limit=100, time_budget_seconds=5)
        with self.session_factory() as session:
            now = session.execute(text('SELECT clock_timestamp()')).scalar_one()
            released = session.execute(text(
                "SELECT count(*) FROM atelier_generation_runs "
                "WHERE id = ANY(:run_ids) AND execution_released_at IS NOT NULL"
            ), {'run_ids': list(test_run_ids)}).scalar_one()
            self.assertEqual(released, 2)
            after_calls, after_neurons = session.execute(text(
                """
                SELECT coalesce(sum((reservation_units->>'calls')::numeric), 0),
                       coalesce(sum((reservation_units->>'neurons')::numeric), 0)
                FROM atelier_ai_usage WHERE provider='cloudflare'
                """
            )).one()
            after_account_calls, after_account_neurons = session.execute(text(
                """
                SELECT coalesce(sum((reservation_units->>'calls')::numeric), 0),
                       coalesce(sum((reservation_units->>'neurons')::numeric), 0)
                FROM atelier_ai_usage
                WHERE provider='cloudflare' AND user_id=:user_id
                """
            ), {'user_id': user_id}).one()
            self.assertEqual((after_calls, after_neurons), (total_used_calls, total_used_neurons))
            self.assertEqual((after_account_calls, after_account_neurons),
                             (account_used_calls, account_used_neurons))
            active_predicate = """
                reservation_settled_at IS NULL
                AND run_id IN (
                    SELECT id FROM atelier_generation_runs
                    WHERE status IN ('reserved','running','unknown')
                      AND execution_released_at IS NULL
                )
            """
            active_after_global = session.execute(text(
                f"SELECT count(*) FROM atelier_ai_usage WHERE {active_predicate}"
            )).scalar_one()
            active_after_provider = session.execute(text(
                f"SELECT count(*) FROM atelier_ai_usage WHERE provider='cloudflare' AND {active_predicate}"
            )).scalar_one()
            active_after_account = session.execute(text(
                f"SELECT count(*) FROM atelier_ai_usage WHERE provider='cloudflare' AND user_id=:user_id AND {active_predicate}"
            ), {'user_id': user_id}).scalar_one()
            print({'active_after_recovery_global': active_after_global,
                   'active_after_recovery_provider': active_after_provider,
                   'active_after_recovery_account': active_after_account})
            self.assertEqual(active_after_provider, 0)
            self.assertEqual(active_after_account, 0)
            atelier_operations.check_capacity(session, capacity_policy, user_id, now)
            neurons_exhausted_policy = self._cloudflare_policy(
                global_budget=(total_used_calls + 1, total_used_neurons),
                provider_budget=capacity_budget[1], account_budget=capacity_budget[2],
                window_budget=window_budget)
            with self.assertRaises(HTTPException) as error:
                atelier_operations.check_capacity(session, neurons_exhausted_policy, user_id, now)
            self.assertEqual(error.exception.status_code, 429)
            self.assertEqual(error.exception.detail['reason'], 'allocation')

    def test_recovery_is_idempotent_under_two_independent_sessions(self):
        from app.services.atelier_usage import recover

        barrier = Barrier(2)

        def worker():
            barrier.wait(timeout=10)
            return recover(self.session_factory, limit=100, time_budget_seconds=5)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [future.result(timeout=30) for future in
                       (pool.submit(worker), pool.submit(worker))]
        self.assertTrue(all(isinstance(value, int) for value in results))
        run, usage = self._row('dispatch_unknown')
        self.assertIsNotNone(run.execution_released_at)
        released_at = run.execution_released_at
        self.assertEqual(usage.invocation_state, 'outcome_unknown')
        recover(self.session_factory, limit=100, time_budget_seconds=5)
        run_again, _ = self._row('dispatch_unknown')
        self.assertEqual(run_again.execution_released_at, released_at)

    def test_database_release_invariants_and_real_partial_index(self):
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        user_id, design_id, run_id, _ = self.fixture['dispatch_unknown']
        self._recover_fixture('dispatch_unknown')
        with self.session_factory() as session:
            # The real partial unique index must allow a new active run after
            # the old unknown execution has been released.
            session.execute(text(
                """
                INSERT INTO atelier_generation_runs
                  (id, design_id, user_id, kind, operation, version,
                   idempotency_key, request_sha256, status, processing_stage, stage_updated_at)
                VALUES (:id, :design_id, :user_id, 'content', 'content_generate', 2,
                        :key, :request_sha256, 'reserved', 'reservation', now())
                """
            ), {'id': uuid4(), 'design_id': design_id, 'user_id': user_id,
                'key': f'active-after-release-{uuid4()}', 'request_sha256': 'b' * 64})
            session.commit()
            with self.assertRaises(IntegrityError):
                session.execute(text(
                    "UPDATE atelier_generation_runs SET execution_released_at=NULL WHERE id=:id"
                ), {'id': run_id})
                session.commit()
            session.rollback()
            with self.assertRaises(IntegrityError):
                session.execute(text(
                    "UPDATE atelier_generation_runs SET status='running' WHERE id=:id"
                ), {'id': run_id})
                session.commit()
            session.rollback()
            with self.assertRaises(IntegrityError):
                session.execute(text(
                    "UPDATE atelier_generation_runs SET execution_released_at=execution_released_at + interval '1 second' WHERE id=:id"
                ), {'id': run_id})
                session.commit()

    def test_released_execution_is_fenced_in_real_services(self):
        from app.services import atelier_persistence, atelier_usage
        from fastapi import HTTPException

        _, _, _, usage_id = self._recover_fixture('dispatch_unknown')
        with self.assertRaises(HTTPException):
            atelier_usage.bind_input(self.session_factory, {'usage_id': usage_id}, {'input': 'late'})
        with self.assertRaises(HTTPException):
            atelier_usage.finish(self.session_factory, usage_id, proposal={'schema_version': 'late'})
        with self.assertRaises(HTTPException):
            atelier_persistence.stage(self.session_factory, {'usage_id': usage_id}, 'validation')

    def _recover_fixture(self, label):
        from app.services.atelier_usage import recover

        recover(self.session_factory, limit=100, time_budget_seconds=5)
        run, usage = self._row(label)
        self.assertIsNotNone(run.execution_released_at)
        return self.fixture[label][0], self.fixture[label][1], self.fixture[label][2], self.fixture[label][3]

    def test_late_cloudflare_observation_finishes_old_run_without_design_mutation(self):
        from copy import deepcopy
        from fastapi import HTTPException
        from sqlalchemy import text
        from unittest.mock import patch
        from app.services.atelier_usage import observe, recover
        from shared.atelier_dispatch import IMAGE_MODEL, ticket

        secret_patcher = patch.dict(os.environ, {
            'LUMIERE_ATELIER_DISPATCH_SECRET': 'recovery-test-dispatch-secret-' + ('x' * 48),
        })
        secret_patcher.start()
        self.addCleanup(secret_patcher.stop)
        _, design_id, _, run_id, usage_id, _ = self._seed_callback_fixture()
        with self.session_factory() as session:
            row = session.execute(text(
                """
                SELECT r.id, r.design_id, r.user_id, u.id, u.dispatch_claim_token,
                       r.request_sha256, u.reservation_expires_at, d.status,
                       d.selected_generation_id, d.pricing_snapshot, d.submission_snapshot
                FROM atelier_generation_runs r
                JOIN atelier_ai_usage u ON u.run_id=r.id
                JOIN atelier_designs d ON d.id=r.design_id
                WHERE r.id=:run_id AND r.design_id=:design_id
                """), {'run_id': run_id, 'design_id': design_id}).one()
            before = tuple(deepcopy(value) for value in row[7:])
            run_id, design_id, user_id, usage_id, claim_token, request_sha, expires = row[:7]
        recover(self.session_factory, limit=100, time_budget_seconds=5)
        with self.session_factory() as session:
            self.assertIsNotNone(session.execute(text(
                "SELECT execution_released_at FROM atelier_generation_runs WHERE id=:id"
            ), {'id': run_id}).scalar_one())
        signed = ticket(run_id, usage_id, user_id, None, request_sha,
                        expires.timestamp(), provider='cloudflare', model=IMAGE_MODEL)
        with self.assertRaises(HTTPException):
            observe(self.session_factory, signed, uuid4(),
                    {'input_tokens': None, 'output_tokens': None, 'total_tokens': None,
                     'reasoning_tokens': None, 'neurons': None}, None, 123)
        observe(self.session_factory, signed, claim_token,
                {'input_tokens': None, 'output_tokens': None, 'total_tokens': None,
                 'reasoning_tokens': None, 'neurons': None}, None, 123)
        with self.session_factory() as session:
            after = session.execute(text(
                """
                SELECT r.status, r.execution_released_at, u.status, u.invocation_state,
                       u.reservation_settled_at, d.status, d.selected_generation_id,
                       d.pricing_snapshot, d.submission_snapshot, u.finished_at,
                       u.usage_details, u.latency_ms
                FROM atelier_generation_runs r
                JOIN atelier_ai_usage u ON u.run_id=r.id
                JOIN atelier_designs d ON d.id=r.design_id
                WHERE r.id=:run_id
                """
            ), {'run_id': run_id}).one()
        self.assertEqual((after[0], after[2], after[3]), ('failed', 'failed', 'response_received'))
        self.assertIsNotNone(after[1])
        self.assertIsNone(after[4])
        self.assertEqual(after[5:9], before)
        finished_at, details, latency_ms = after[9:]
        observe(self.session_factory, signed, claim_token,
                {'input_tokens': None, 'output_tokens': None, 'total_tokens': None,
                 'reasoning_tokens': None, 'neurons': None}, None, 999)
        with self.session_factory() as session:
            duplicate = session.execute(text(
                "SELECT finished_at, usage_details, latency_ms FROM atelier_ai_usage WHERE id=:id"
            ), {'id': usage_id}).one()
        self.assertEqual(duplicate, (finished_at, details, latency_ms))

    def test_late_cloudflare_artifact_and_claim_are_fenced(self):
        from decimal import Decimal
        from types import SimpleNamespace
        from unittest.mock import patch
        from fastapi import HTTPException
        from sqlalchemy import text
        from app.services import atelier_usage
        from shared.atelier_dispatch import IMAGE_MODEL, ticket

        secret_patcher = patch.dict(os.environ, {
            'LUMIERE_ATELIER_DISPATCH_SECRET': 'recovery-test-dispatch-secret-' + ('x' * 48),
        })
        secret_patcher.start()
        self.addCleanup(secret_patcher.stop)
        _, _, _, run_id, usage_id, _ = self._seed_callback_fixture()
        with self.session_factory() as session:
            row = session.execute(text(
                """
                SELECT r.id,r.user_id,u.id,r.request_sha256,u.reservation_expires_at,u.dispatch_claim_token
                FROM atelier_generation_runs r JOIN atelier_ai_usage u ON u.run_id=r.id
                WHERE r.id=:run_id
                """), {'run_id': run_id}).one()
        run_id, user_id, usage_id, request_sha, expires, claim_token = row
        atelier_usage.recover(self.session_factory, limit=100, time_budget_seconds=5)
        with self.session_factory() as session:
            self.assertIsNotNone(session.execute(text(
                "SELECT execution_released_at FROM atelier_generation_runs WHERE id=:id"
            ), {'id': run_id}).scalar_one())
        with self.assertRaises(HTTPException):
            atelier_usage.finish_image(self.session_factory, usage_id)
        signed = ticket(run_id, usage_id, user_id, None, request_sha, expires.timestamp(),
                        provider='cloudflare', model=IMAGE_MODEL)
        policy = SimpleNamespace(provider='cloudflare', model=IMAGE_MODEL, version='recovery-test',
                                 max_wire_bytes=12288, max_output_width=1024, max_output_height=1024,
                                 output_bound_verified=True, reservation_neurons=Decimal('60'))
        with patch('app.services.atelier_admission.revalidate'), \
             patch('app.services.atelier_admission.policy_fingerprint', return_value=None), \
             patch('app.services.atelier_admission.check_image_capacity'):
            with self.assertRaises(HTTPException):
                atelier_usage.claim(self.session_factory, signed, 100, policy)
