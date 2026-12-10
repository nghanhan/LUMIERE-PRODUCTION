"""Validated, deterministic commercial pricing for Design Atelier."""
from datetime import datetime, timezone
from decimal import Decimal, DecimalException, InvalidOperation, ROUND_HALF_UP
import json
import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict
from shared.atelier_dispatch import digest

VERSION = 'atelier-pricing-v2'
HASH = r'^[0-9a-f]{64}$'
MAX_VND = Decimal('9999999999999999')
DEFAULT_POLICY_PATH = '/atelier-images/.atelier-pricing-rates.json'
MANUAL_MESSAGE = ('Thiết kế có thông số đặc biệt cần được chuyên viên LUMIÈRE xem xét. '
                  'Bạn vẫn có thể gửi thiết kế để nhận báo giá chính thức.')


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


def decimal_value(value, *, maximum=MAX_VND):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError('Invalid decimal')
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError('Invalid decimal') from None
    if not result.is_finite() or not 0 <= result <= maximum:
        raise ValueError('Amount outside supported limits')
    return result


def official_amount(value):
    amount = decimal_value(value)
    if amount <= 0 or amount != amount.to_integral_value():
        raise ValueError('Positive whole VND amount required')
    return amount


def _policy_path():
    return Path(os.getenv('LUMIERE_ATELIER_PRICING_CONFIG', DEFAULT_POLICY_PATH))


def _valid_rate(value):
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= int(MAX_VND)


def _validate_policy(policy, now):
    if not isinstance(policy, dict) or policy.get('schema_version') != VERSION or policy.get('approved') is not True:
        return None
    for key in ('version', 'approved_by', 'approval_evidence', 'approved_at', 'valid_until', 'currency', 'rounding', 'rates'):
        if not isinstance(policy.get(key), str if key != 'rates' else dict) or (key != 'rates' and not policy[key].strip()):
            return None
    if policy['currency'] != 'VND' or policy['rounding'] != 'component_half_up_whole_vnd':
        return None
    try:
        approved_at = datetime.fromisoformat(policy['approved_at'].replace('Z', '+00:00'))
        valid_until = datetime.fromisoformat(policy['valid_until'].replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return None
    if approved_at.tzinfo is None or valid_until.tzinfo is None or valid_until <= approved_at or not approved_at <= now < valid_until:
        return None
    rates = policy['rates']
    expected = {
        'base_prices': {'ring': {'silver_925','gold_14k','gold_18k'}, 'necklace': {'silver_925','gold_14k','gold_18k'}, 'bracelet': {'silver_925','gold_14k','gold_18k'}, 'earrings': {'silver_925','gold_14k','gold_18k'}},
        'gemstone_surcharges': {'none','diamond','ruby','sapphire'},
        'ring_styles': {'Trơn','Solitaire','Halo','Đính đá quanh thân'},
        'ring_shapes': {'Tròn','Oval','Giọt nước','Không đá'},
        'necklace_styles': {'Dây mảnh','Mắt xích','Dây xoắn'},
        'necklace_placements': {'Không đính đá','Một viên chủ','Viền mặt dây'},
        'pendants': {'none','heart','flower','teardrop'},
        'bracelet_styles': {'Dây mảnh','Mắt xích','Chuỗi hạt'},
        'charms': {'none','heart','flower','clover'},
        'earrings_styles': {'Nụ','Khoen','Dài'},
        'earrings_sizes': {'Nhỏ','Vừa','Lớn'},
        'earrings_shapes': {'Tròn','Trái tim','Giọt nước'},
        'earrings_fastening': {'Chốt đẩy','Chốt vặn','Khóa bật','Móc','Kẹp'},
    }
    for name, keys in expected.items():
        table = rates.get(name)
        if not isinstance(table, dict): return None
        if name == 'base_prices':
            if set(table) != set(expected[name]): return None
            if any(
                not isinstance(table[cat], dict) or set(table[cat]) != keys
                for cat, keys in expected[name].items()
            ):
                return None
            values = [v for cat in table.values() for v in cat.values()]
        else:
            if set(table) != keys: return None
            values = list(table.values())
        if not all(_valid_rate(value) for value in values): return None
    if not _valid_rate(rates.get('fabrication_fee_vnd')):
        return None
    return policy


def load_policy(now=None):
    if os.getenv('LUMIERE_ATELIER_PRICING_POLICY_REVOKED', 'false') != 'false':
        return None
    now = now or datetime.now(timezone.utc)
    path = _policy_path()
    if path.exists():
        try:
            raw = path.read_bytes()
            if len(raw) > 262144: return None
            return _validate_policy(json.loads(raw.decode('utf-8')), now)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return None
    raw = os.getenv('LUMIERE_ATELIER_PRICING_POLICY')
    if not raw:
        return None
    try:
        # Legacy isolated configurations are accepted only for legacy snapshots;
        # they can never produce a new automatic estimate without v2 rates.
        policy = json.loads(raw)
        return policy if isinstance(policy, dict) and policy.get('schema_version') == 'atelier-pricing-v1' else None
    except json.JSONDecodeError:
        return None


def binding(design):
    return {'design_id': str(design.id), 'user_id': design.user_id,
            'requirements_sha256': design.requirements_sha256, 'proposal_sha256': design.proposal_sha256,
            'selected_generation_id': str(design.selected_generation_id), 'category_id': design.category_id,
            'material_id': design.material_id, 'gemstone_id': design.gemstone_id, 'stone_free': design.stone_free}


def _form(design):
    requirements = design.requirements_snapshot
    if not isinstance(requirements, dict): raise ValueError('requirements_snapshot')
    intent = requirements.get('intent')
    if not isinstance(intent, dict) or not isinstance(intent.get('form'), dict): raise ValueError('requirements_form')
    return intent['form']


def _value(form, key):
    value = form.get(key)
    return form.get(key + '-custom') if value == 'custom' else value


def _dimension(form, key):
    value = _value(form, key)
    if value in (None, ''): raise ValueError('missing:' + key)
    try: result = Decimal(str(value))
    except (DecimalException, ValueError, TypeError): raise ValueError('invalid:' + key) from None
    if not result.is_finite(): raise ValueError('invalid:' + key)
    return result


def _amount(value):
    return str(Decimal(value).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def _line(group, label, value, evidence, quantity=1):
    value = decimal_value(value); quantity = decimal_value(quantity, maximum=Decimal('1000000'))
    return {'kind': {'base':'category', 'gemstone':'gemstone', 'fabrication':'labor'}.get(group, 'surcharge'),
            'label': label, 'quantity': str(quantity), 'unit': 'item', 'unit_price_vnd': str(value),
            'amount_vnd': _amount(value * quantity), 'evidence': evidence, 'group': group}


def _manual(design, image, now, reasons, policy):
    snapshot = {'schema_version': VERSION, 'status': 'requires_manual_quote' if policy else 'pricing_unavailable',
        'currency': 'VND', 'policy_version': policy.get('version') if policy else None,
        'policy_sha256': digest(policy) if policy else None, 'inputs': binding(design), 'components': [],
        'total_vnd': None, 'missing': sorted(set(reasons)), 'manual_message': MANUAL_MESSAGE,
        'calculated_at': now.isoformat(), 'selected_image_sha256': image.image_sha256 if image else None,
        'selected_image_version': image.version if image else None,
        'estimate_basis': 'Commercial estimate unavailable for this specification.',
        'limitations': 'Không suy đoán trọng lượng, carat, chất lượng hoặc số lượng đá từ ảnh AI.'}
    snapshot['sha256'] = digest(snapshot)
    return snapshot


def _has_unpriced_customization(form):
    if form.get('ring-engrave') == 'yes' or form.get('lettering-text') or form.get('notes'):
        return True
    return any(str(key).endswith('-description') and value not in (None, '') for key, value in form.items())

def _preview_payload(snapshot):
    keys = (
        'schema_version',
        'currency',
        'policy_version',
        'policy_sha256',
        'inputs',
        'selected_image_sha256',
        'selected_image_version',
        'components',
        'total_vnd',
    )
    return {key: snapshot[key] for key in keys}

def calculate(design, image, policy, now):
    try:
        form = _form(design)
    except ValueError as error:
        return _manual(design, image, now, [str(error)], policy)
    if not policy: return _manual(design, image, now, ['approved_pricing_policy'], None)
    if not (image and image.kind == 'image' and image.design_id == design.id and image.user_id == design.user_id
            and image.status == 'succeeded' and image.id == design.selected_generation_id
            and image.proposal_sha256 == design.proposal_sha256):
        return _manual(design, image, now, ['successful_selected_image'], policy)
    rates = policy.get('rates') if isinstance(policy, dict) else None
    if not isinstance(rates, dict) or 'base_prices' not in rates:
        return _manual(design, image, now, ['pricing_policy_rates'], policy)
    category = {'1':'ring','2':'necklace','3':'earrings','4':'bracelet'}.get(str(design.category_id))
    material = {1:'silver_925', 3:'gold_14k', 4:'gold_18k'}.get(design.material_id)
    gemstone = {None:'none', 1:'diamond', 2:'ruby', 3:'sapphire'}.get(design.gemstone_id)
    missing = []
    if not category: missing.append('unsupported_category')
    if not material: missing.append('unsupported_material')
    if not design.stone_free and (
        design.gemstone_id is None or gemstone is None
    ):
        missing.append('missing_or_unsupported_gemstone')
    if design.stone_free and design.gemstone_id is not None: missing.append('conflicting_stone_free_selection')
    if _has_unpriced_customization(form): missing.append('unpriced_customization')
    def required(*keys):
        for key in keys:
            if _value(form, key) in (None, ''): missing.append('missing:' + key)
    quantity = 1
    if category == 'ring':
        required('ring-mode','ring-size-1','ring-width','ring-shape','ring-stone-shape')
        mode = _value(form, 'ring-mode')
        if mode not in ('single','pair'): missing.append('unsupported:ring-mode')
        quantity = 2 if mode == 'pair' else 1
        style, shape = _value(form, 'ring-shape'), _value(form, 'ring-stone-shape')
        if style not in rates['ring_styles']: missing.append('unsupported_ring_style')
        if shape not in rates['ring_shapes']: missing.append('unsupported_ring_stone_shape')
        if design.stone_free and (style != 'Trơn' or shape != 'Không đá'): missing.append('stone_free_ring_conflict')
        if not design.stone_free and (style == 'Trơn' or shape == 'Không đá'): missing.append('gemstone_ring_conflict')
        for key, low, high in [('ring-size-1',Decimal('10'),Decimal('22')), ('ring-width',Decimal('1.5'),Decimal('6'))]:
            try:
                value = _dimension(form, key)
                if not low <= value <= high: missing.append('outside:' + key)
            except ValueError as error: missing.append(str(error))
        if quantity == 2:
            try:
                value = _dimension(form, 'ring-size-2')
                if not Decimal('10') <= value <= Decimal('22'): missing.append('outside:ring-size-2')
            except ValueError as error: missing.append(str(error))
    elif category == 'necklace':
        required('necklace-length','necklace-chain','pendant','necklace-stones')
        if _value(form,'necklace-chain') not in rates['necklace_styles']: missing.append('unsupported_necklace_style')
        if _value(form,'pendant') not in rates['pendants']: missing.append('unsupported_pendant')
        placement = _value(form,'necklace-stones')
        if placement not in rates['necklace_placements']: missing.append('unsupported_necklace_placement')
        try:
            if not Decimal('40') <= _dimension(form,'necklace-length') <= Decimal('60'): missing.append('outside:necklace-length')
        except ValueError as error: missing.append(str(error))
        if placement != 'Không đính đá' and design.stone_free:
            missing.append('stone_free_necklace_conflict')

        if placement == 'Không đính đá' and not design.stone_free:
            missing.append('gemstone_necklace_conflict')
        if placement in ('Viền mặt dây','Rải dọc dây','Cụm đá') and _value(form,'pendant') == 'none': missing.append('conflicting_pendant_and_placement')
    elif category == 'bracelet':
        required('wrist-size','bracelet-style','charm')
        if _value(form,'bracelet-style') not in rates['bracelet_styles']: missing.append('unsupported_bracelet_style')
        charm = _value(form,'charm')
        if charm not in rates['charms']: missing.append('unsupported_charm')
        try:
            if not Decimal('14') <= _dimension(form,'wrist-size') <= Decimal('21'): missing.append('outside:wrist-size')
        except ValueError as error: missing.append(str(error))
        if charm != 'none':
            try:
                count = _dimension(form, 'charm-count')
                if count != count.to_integral_value() or not Decimal('1') <= count <= Decimal('5'): missing.append('charm_count_requires_manual_quote')
            except ValueError as error: missing.append(str(error))
    elif category == 'earrings':
        required('earring-type','earring-size','earring-shape','earring-lock','earring-symmetry')
        for key, table in [('earring-type','earrings_styles'),('earring-size','earrings_sizes'),('earring-shape','earrings_shapes'),('earring-lock','earrings_fastening')]:
            if _value(form,key) not in rates[table]: missing.append('unsupported:' + key)
        if _value(form,'earring-symmetry') != 'symmetric': missing.append('asymmetric_earrings')
    if missing: return _manual(design, image, now, missing, policy)
    lines = [_line('base','Giá trang sức cơ sở',rates['base_prices'][category][material],'approved base selling price',quantity)]
    lines.append(_line('gemstone','Phụ phí đá quý',rates['gemstone_surcharges'][gemstone],'approved gemstone package surcharge',quantity if category == 'ring' else 1))
    style_key = _value(form, {'ring':'ring-shape','necklace':'necklace-chain','bracelet':'bracelet-style','earrings':'earring-type'}[category])
    style_table = {'ring':'ring_styles','necklace':'necklace_styles','bracelet':'bracelet_styles','earrings':'earrings_styles'}[category]
    lines.append(_line('style','Phụ phí kiểu dáng',rates[style_table][style_key],'approved style surcharge',quantity if category == 'ring' else 1))
    dimension = Decimal(0)
    if category == 'ring':
        for key in ['ring-size-1'] + (['ring-size-2'] if quantity == 2 else []):
            value = _dimension(form,key); dimension += Decimal(0) if value <= 16 else Decimal(50000) if value <= 20 else Decimal(100000)
        value = _dimension(form,'ring-width'); width_fee = Decimal(0) if value <= 2 else Decimal(50000) if value <= 3 else Decimal(100000) if value <= 4 else Decimal(150000) if value <= 5 else Decimal(200000); dimension += width_fee * quantity
    elif category == 'necklace':
        value = _dimension(form,'necklace-length'); dimension += Decimal(0) if value <= 45 else Decimal(50000) if value <= 50 else Decimal(100000) if value <= 55 else Decimal(150000)
    elif category == 'bracelet':
        value = _dimension(form,'wrist-size'); dimension += Decimal(0) if value <= 16 else Decimal(50000) if value <= 18 else Decimal(100000)
    lines.append(_line('dimension','Phụ phí kích thước',dimension,'approved dimension surcharge'))
    custom = Decimal(0)
    if category == 'necklace': custom += rates['pendants'][_value(form,'pendant')] + rates['necklace_placements'][_value(form,'necklace-stones')]
    if category == 'bracelet' and _value(form,'charm') != 'none': custom += rates['charms'][_value(form,'charm')] * _dimension(form,'charm-count')
    if category == 'earrings': custom += rates['earrings_shapes'][_value(form,'earring-shape')] + rates['earrings_fastening'][_value(form,'earring-lock')] + rates['earrings_sizes'][_value(form,'earring-size')]
    lines.append(_line('customization','Phụ phí tùy chỉnh',custom,'approved customization surcharge'))
    lines.append(_line('fabrication','Phí chế tác riêng',rates['fabrication_fee_vnd'],'approved fabrication fee'))
    total = sum((Decimal(line['amount_vnd']) for line in lines), Decimal(0)); official_amount(total)
    stable = {'schema_version':VERSION,'currency':'VND','policy_version':policy['version'],'policy_sha256':digest(policy),
      'inputs':{**binding(design),'form':form},'selected_image_sha256':image.image_sha256,'selected_image_version':image.version,
      'components':lines,'total_vnd':str(total)}
    snapshot = {**stable,'status':'estimated','calculated_at':now.isoformat(),'estimate_basis':'Approved commercial estimate; no additional profit margin.',
      'limitations':'Giá dự kiến; giá chính thức được xác nhận sau khi duyệt thiết kế.'}
    snapshot['preview_sha256'] = digest(_preview_payload(snapshot))
    snapshot['sha256'] = digest(snapshot)
    if len(json.dumps(snapshot, ensure_ascii=False).encode()) > 32768: raise ValueError('Pricing snapshot exceeds PostgreSQL limit')
    return snapshot


def valid_snapshot(design, image, snapshot=None):
    if snapshot is None:
        snapshot = design.pricing_snapshot

    try:
        if not isinstance(snapshot, dict):
            return False

        copy = dict(snapshot)
        sha = copy.pop('sha256')

        if sha != digest(copy):
            return False

        if snapshot.get('currency') != 'VND':
            return False

        version = snapshot.get('schema_version')
        status = snapshot.get('status')

        if version == 'atelier-pricing-v1':
            if status == 'estimated':
                if official_amount(snapshot['total_vnd']) != design.estimated_price_vnd:
                    return False

            elif status in (
                'pricing_unavailable',
                'requires_manual_quote'
            ):
                if (
                    snapshot.get('total_vnd') is not None
                    or design.estimated_price_vnd is not None
                    or not snapshot.get('missing')
                ):
                    return False
            else:
                return False

        elif version == VERSION:
            if status != 'estimated':
                return False

            if snapshot.get('preview_sha256') != digest(
                _preview_payload(snapshot)
            ):
                return False

            if official_amount(snapshot['total_vnd']) != design.estimated_price_vnd:
                return False

            if snapshot['inputs'].get('form') != _form(design):
                return False

            components_total = sum(
                (
                    decimal_value(line['amount_vnd'])
                    for line in snapshot['components']
                ),
                Decimal(0)
            )

            if components_total != official_amount(snapshot['total_vnd']):
                return False

        else:
            return False

        required_binding = {
            key: value
            for key, value in binding(design).items()
            if version != 'atelier-pricing-v1'
            or key != 'user_id'
        }

        return (
            all(
                snapshot['inputs'][key] == value
                for key, value in required_binding.items()
            )
            and image is not None
            and image.kind == 'image'
            and image.status == 'succeeded'
            and image.id == design.selected_generation_id
            and image.design_id == design.id
            and image.user_id == design.user_id
            and image.proposal_sha256 == design.proposal_sha256
            and snapshot['selected_image_version'] == image.version
            and snapshot['selected_image_sha256'] == image.image_sha256
        )

    except (
        KeyError,
        TypeError,
        ValueError,
        AttributeError,
        DecimalException
    ):
        return False