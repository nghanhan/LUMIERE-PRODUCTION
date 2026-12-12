"""Seed two valid pre-0023 Cloudflare image unknowns on the test database.

The script refuses any revision other than 20261209_0022, uses Core SQL for
the pre-column schema, keeps all Atelier triggers enabled, and never reads
Production data or private configuration.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from uuid import uuid4

from sqlalchemy import create_engine, text

from shared.atelier_dispatch import IMAGE_MODEL, digest
from shared.atelier_generation_contract import DesignProposal
from shared.atelier_image_prompt import VERSION as PROMPT_VERSION, build as build_prompt


def valid_proposal():
    evidence = {
        'evidence_id': 'E0', 'kind': 'requirement', 'source_id': 'customer',
        'facts': {'field': 'category'}, 'trust': 'customer_request_not_fact',
        'usable_as_instruction': False,
    }
    value = {
        'schema_version': 'atelier-design-proposal-3.3B-v1',
        'proposal_id': str(uuid4()), 'persistence': 'transient_response_only',
        'brief_revision': 1, 'session_binding': 'a' * 64, 'context_id': 'b' * 64,
        'strategy': 'hybrid', 'issued_at_utc': '2026-01-01T00:00:00+00:00',
        'expires_at_utc': '2027-01-01T00:00:00+00:00', 'design_name': 'Recovery test ring',
        'description': 'A verified test ring proposal.', 'category_id': 1,
        'visual_style': {}, 'specifications': {'customer_form': {}},
        'material': {'id': 1, 'name': 'Recovery Test Material'},
        'gemstone': {'id': 1, 'name': 'Recovery Test Gemstone'},
        'personalization': {}, 'evidence': [evidence], 'evidence_citations': [evidence],
        'verified_facts': [], 'source_references': [{
            'source_id': 'customer', 'store': 'customer_requirement', 'locator': 'brief',
            'version': '1', 'verification': 'customer_supplied',
        }],
        'reference_products': [], 'unknowns': [], 'private_requirements': [],
        'image_generation_prompt': 'Studio product photography of one primary ring.',
        'image': {'generated': False, 'status': 'placeholder'},
        'manufacturing_price': {'status': 'undetermined', 'amount_vnd': None},
        'manufacturing_feasibility': 'not_assessed', 'provider': {}, 'generation': {},
        'source_status': {}, 'policy': {},
    }
    return DesignProposal.model_validate(value).model_dump(mode='json')


def seed_customer(db, ordinal, proposal, proposal_sha, prompt, prompt_sha,
                  marker_prefix='pre_0023_cloudflare_unknown_'):
    role_id = db.execute(text(
        "INSERT INTO roles (name) VALUES ('customer') ON CONFLICT (name) DO UPDATE SET name=EXCLUDED.name RETURNING id"
    )).scalar_one()
    user_id = db.execute(text(
        """
        INSERT INTO users (role_id,full_name,email,password_hash,is_active,created_at)
        VALUES (:role_id,:name,:email,'recovery-test-only',true,now()) RETURNING id
        """
    ), {'role_id': role_id, 'name': f'Cloudflare Recovery Test {ordinal}',
        'email': f'cloudflare-recovery-{uuid4()}@example.invalid'}).scalar_one()
    design_id, content_id, content_usage_id = uuid4(), uuid4(), uuid4()
    image_id, image_usage_id, claim_token = uuid4(), uuid4(), uuid4()
    requirements = {'intent': {'form': {'category': '1', 'material': '1', 'gemstone': '1'},
                               'stone_policy': 'with_stones'}}
    requirements_json = json.dumps(requirements, separators=(',', ':'))
    requirements_sha = hashlib.sha256(requirements_json.encode()).hexdigest()
    proposal_json = json.dumps(proposal, separators=(',', ':'))
    now = datetime.now(timezone.utc)
    window_start = now.timestamp() - 86400
    marker = f'{marker_prefix}{uuid4()}'
    unknown_details = json.dumps({
        'fixture': marker, 'accounting_window_seconds': 86400,
        'max_wire_bytes': 12288, 'max_output_width': 1024, 'max_output_height': 1024,
        'artifact_key': f'fixture-{image_id}',
    })
    unknown_units = json.dumps({'calls': 1, 'neurons': 60})
    unknown_basis = json.dumps({k: 'unknown' for k in ('input_tokens','output_tokens','total_tokens','reasoning_tokens','neurons')})
    content_created = db.execute(text("SELECT clock_timestamp() - interval '400 seconds'")).scalar_one()

    db.execute(text("INSERT INTO categories (id,name) VALUES (1,'Recovery Test Category') ON CONFLICT (id) DO NOTHING"))
    db.execute(text("INSERT INTO materials (id,name) VALUES (1,'Recovery Test Material') ON CONFLICT (id) DO NOTHING"))
    db.execute(text("INSERT INTO gemstones (id,name) VALUES (1,'Recovery Test Gemstone') ON CONFLICT (id) DO NOTHING"))
    db.execute(text(
        """
        INSERT INTO atelier_designs
          (id,user_id,intent_revision,requirements_snapshot,requirements_sha256,category_id,material_id,gemstone_id,stone_free)
        VALUES (:design_id,:user_id,1,CAST(:requirements AS jsonb),:requirements_sha,1,1,1,false)
        """
    ), {'design_id': design_id, 'user_id': user_id, 'requirements': requirements_json, 'requirements_sha': requirements_sha})
    db.execute(text(
        """
        INSERT INTO atelier_generation_runs
          (id,design_id,user_id,kind,operation,version,idempotency_key,request_sha256,status,processing_stage,stage_updated_at,created_at)
        VALUES (:id,:design_id,:user_id,'content','content_generate',1,:key,:sha,'reserved','reservation',:created_at,:created_at)
        """
    ), {'id': content_id, 'design_id': design_id, 'user_id': user_id, 'key': f'content-{uuid4()}',
        'sha': hashlib.sha256(str(content_id).encode()).hexdigest(), 'created_at': content_created})
    db.execute(text(
        """
        INSERT INTO atelier_ai_usage
          (id,run_id,design_id,user_id,provider,model,usage_basis,usage_details,reservation_units,reservation_basis,
           quota_window_start,quota_window_end,policy_version,reservation_expires_at,reserved_at)
        VALUES (:id,:run_id,:design_id,:user_id,'groq','recovery-test-content',
          CAST(:basis AS jsonb),CAST(:details AS jsonb),CAST(:units AS jsonb),'recovery-test',
          to_timestamp(:start),to_timestamp(:start+172800),'recovery-test',:expires_at,:reserved_at)
        """
    ), {'id': content_usage_id, 'run_id': content_id, 'design_id': design_id, 'user_id': user_id,
        'basis': json.dumps({'input_tokens':'unknown','output_tokens':'unknown','total_tokens':'unknown','reasoning_tokens':'unknown','neurons':'unknown'}),
        'details': json.dumps({'accounting_window_seconds': 86400}), 'units': json.dumps({'calls': 1, 'tokens': 100}),
        'start': window_start, 'expires_at': datetime.now(timezone.utc) + timedelta(seconds=180),
        'reserved_at': content_created})
    db.execute(text("UPDATE atelier_ai_usage SET invocation_state='dispatch_claimed',dispatch_claimed_at=reserved_at,dispatch_claim_token=:token WHERE id=:id"), {'token': uuid4(), 'id': content_usage_id})
    db.execute(text("UPDATE atelier_generation_runs SET status='running',processing_stage='provider',started_at=clock_timestamp() WHERE id=:id"), {'id': content_id})
    db.execute(text(
        """
        UPDATE atelier_ai_usage SET invocation_state='response_received',input_tokens=1,output_tokens=2,total_tokens=3,
          usage_basis=CAST(:basis AS jsonb),
          usage_details=jsonb_set(usage_details,'{response_observed_at_us}',to_jsonb((extract(epoch from clock_timestamp())*1000000)::bigint)),
          status='succeeded',finished_at=clock_timestamp(),reservation_settled_at=clock_timestamp(),provider_request_id='fixture-content-1'
        WHERE id=:id
        """
    ), {'id': content_usage_id, 'basis': json.dumps({'input_tokens':'provider_reported','output_tokens':'provider_reported',
        'total_tokens':'provider_reported','reasoning_tokens':'unknown','neurons':'unknown'})})
    db.execute(text("UPDATE atelier_generation_runs SET status='succeeded',processing_stage='completed',finished_at=clock_timestamp() WHERE id=:id"), {'id': content_id})
    db.execute(text(
        """
        UPDATE atelier_designs SET validated_proposal=CAST(:proposal AS jsonb),proposal_schema_version='atelier-design-proposal-3.3B-v1',
          proposal_sha256=:proposal_sha,validation_version='atelier-v5-final-validation',validated_at=now(),status='ready'
        WHERE id=:id
        """
    ), {'proposal': proposal_json, 'proposal_sha': proposal_sha, 'id': design_id})
    image_t = db.execute(text('SELECT clock_timestamp()')).scalar_one()
    image_times = {
        'created_at': image_t - timedelta(seconds=300),
        'reserved_at': image_t - timedelta(seconds=300),
        'dispatch_claimed_at': image_t - timedelta(seconds=299),
        'started_at': image_t - timedelta(seconds=298),
        'stage_updated_at': image_t,
        'expires_at': image_t - timedelta(seconds=120),
    }
    db.execute(text(
        """
        INSERT INTO atelier_generation_runs
          (id,design_id,user_id,kind,operation,parent_run_id,version,idempotency_key,request_sha256,status,processing_stage,
           stage_updated_at,created_at,validated_prompt,prompt_sha256,proposal_sha256,generation_parameters)
        VALUES (:id,:design_id,:user_id,'image','image_generate',:parent,2,:key,:sha,'reserved','reservation',:stage_updated_at,:created_at,
                :prompt,:prompt_sha,:proposal_sha,CAST(:params AS jsonb))
        """
    ), {'id': image_id, 'design_id': design_id, 'user_id': user_id, 'parent': content_id,
        'key': f'image-{uuid4()}', 'sha': hashlib.sha256(str(image_id).encode()).hexdigest(),
        'prompt': prompt, 'prompt_sha': prompt_sha, 'proposal_sha': proposal_sha,
        'params': json.dumps({'count': 1, 'steps': 4, 'prompt_builder': PROMPT_VERSION}), **image_times})
    db.execute(text(
        """
        INSERT INTO atelier_ai_usage
          (id,run_id,design_id,user_id,provider,model,usage_basis,usage_details,reservation_units,reservation_basis,
           quota_window_start,quota_window_end,policy_version,reservation_expires_at,reserved_at)
        VALUES (:id,:run_id,:design_id,:user_id,'cloudflare',:model,CAST(:basis AS jsonb),CAST(:details AS jsonb),
                CAST(:units AS jsonb),'approved_flux_max_dimensions_v1:test',:quota_start,:quota_end,
                'recovery-test',:expires_at,:reserved_at)
        """
    ), {'id': image_usage_id, 'run_id': image_id, 'design_id': design_id, 'user_id': user_id,
        'model': IMAGE_MODEL, 'basis': unknown_basis, 'details': unknown_details, 'units': unknown_units,
        'quota_start': image_t - timedelta(days=1), 'quota_end': image_t + timedelta(days=1), **image_times})
    db.execute(text("UPDATE atelier_ai_usage SET invocation_state='dispatch_claimed',dispatch_claimed_at=:dispatch_claimed_at,dispatch_claim_token=:token WHERE id=:id"), {'dispatch_claimed_at': image_times['dispatch_claimed_at'], 'token': claim_token, 'id': image_usage_id})
    db.execute(text("UPDATE atelier_generation_runs SET status='running',processing_stage='provider',started_at=:started_at WHERE id=:id"), {'started_at': image_times['started_at'], 'id': image_id})
    db.execute(text("UPDATE atelier_ai_usage SET invocation_state='outcome_unknown',status='unknown',safe_error_code='outcome_unknown' WHERE id=:id"), {'id': image_usage_id})
    db.execute(text("UPDATE atelier_generation_runs SET status='unknown',processing_stage='unknown',stage_updated_at=:stage_updated_at,safe_error_code='outcome_unknown' WHERE id=:id"), {'stage_updated_at': image_times['stage_updated_at'], 'id': image_id})
    return user_id, design_id, content_id, image_id, image_usage_id, marker


def main():
    engine = create_engine(os.environ['TEST_DATABASE_URL'])
    proposal = valid_proposal()
    proposal_sha = digest(proposal)
    requirements = {'intent': {'form': {'category': '1', 'material': '1', 'gemstone': '1'}, 'stone_policy': 'with_stones'}}
    prompt = build_prompt(proposal, requirements, proposal_sha)
    prompt_sha = hashlib.sha256(prompt.encode()).hexdigest()
    with engine.begin() as db:
        identity = db.execute(text('SELECT current_database(),current_user,inet_server_port()')).one()
        if identity != ('lumiere_recovery_test', 'recovery_test', 5432):
            raise RuntimeError(f'Refusing wrong test database identity: {identity}')
        if db.execute(text('SELECT version_num FROM alembic_version')).scalar_one() != '20261209_0022':
            raise RuntimeError('Fixture must be seeded at revision 20261209_0022')
        for ordinal in (1, 2):
            seed_customer(db, ordinal, proposal, proposal_sha, prompt, prompt_sha)
    print('Seeded two valid pre-0023 Cloudflare image unknown Atelier fixtures.')


if __name__ == '__main__':
    main()
