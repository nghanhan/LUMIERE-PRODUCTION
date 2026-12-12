"""Fixed Cloudflare FLUX REST transport. No retry, redirect or local model."""
import json
import os
import re
import time
import logging
import httpx
from shared.atelier_image import FluxInput, ImageError, MODEL, MAX_RESPONSE, decode_payload, inspect_image

LIVE_IMAGE_GENERATION_VALIDATED = False
HTTP_DEADLINE = 60
MAX_REQUEST = 12288
logger = logging.getLogger('atelier.image.provider')


def _log(stage, lifecycle=None, *, started=None, error_code=None, http_status=None):
    body = getattr(lifecycle, 'body', {}) or {}
    logger.info(
        'ATELIER_IMAGE_STAGE stage=%s run_id=%s usage_id=%s error_code=%s '
        'http_status=%s duration_ms=%s', stage, body.get('run_id'), body.get('usage_id'),
        error_code, http_status,
        max(0, int((time.monotonic() - started) * 1000)) if started else None,
    )


def configuration(lifecycle=None):
    from shared.atelier_local_campaign import authorized_invocation
    from shared.atelier_operations import authorized_invocation as operational_invocation
    local = lifecycle is not None and authorized_invocation(getattr(lifecycle,'body',{}))
    ongoing = lifecycle is not None and operational_invocation(getattr(lifecycle,'body',{}))
    if not local and not ongoing and (not LIVE_IMAGE_GENERATION_VALIDATED or os.getenv('LUMIERE_ATELIER_IMAGE_GENERATION_ENABLED') != 'true' or
            os.getenv('LUMIERE_ATELIER_PERSISTENT_DISPATCH_ENABLED') != 'true'):
        raise ImageError('image_dispatch_disabled')
    account = os.getenv('CLOUDFLARE_ACCOUNT_ID', '')
    token = os.getenv('CLOUDFLARE_API_TOKEN', '')
    if not re.fullmatch(r'[0-9a-fA-F]{32}', account) or not token or len(token) > 4096 or not token.isascii() or any(c.isspace() for c in token):
        raise ImageError('missing_or_invalid_cloudflare_configuration')
    return 'https://api.cloudflare.com/client/v4/accounts/' + account + '/ai/run/' + MODEL, token


def generate(inputs, lifecycle, *, transport=None):
    started = time.monotonic()
    try:
        endpoint, token = configuration(lifecycle)
    except ImageError as error:
        _log('configuration', lifecycle, started=started, error_code=error.code)
        raise
    request = FluxInput.model_validate(inputs).model_dump(mode='json')
    wire = json.dumps(request, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    if len(wire) > MAX_REQUEST:
        raise ImageError('request_size')
    _log('request_accepted', lifecycle, started=started)
    # Construct the client before the committed one-use claim. No credentials
    # in URLs/errors; MockTransport is injectable only by server-side tests.
    try:
        with httpx.Client(verify=True, trust_env=False, follow_redirects=False,
                          transport=transport, timeout=httpx.Timeout(connect=5, read=10, write=5, pool=1),
                          limits=httpx.Limits(max_connections=1, max_keepalive_connections=0)) as client:
            lifecycle.before_dispatch(wire)
            _log('dispatch_claimed', lifecycle, started=started)
            with client.stream('POST', endpoint, content=wire,
                               headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json', 'Accept': 'application/json', 'Accept-Encoding': 'identity'}) as response:
                _log('provider_response', lifecycle, started=started, http_status=response.status_code)
                # Receipt proves a response, not billable usage. The documented
                # image schema has no authoritative neurons/cost/request ID.
                if response.status_code >= 500:
                    # A provider 5xx does not prove inference did not complete.
                    # Leave the one-use claim unresolved for unknown hold.
                    raise ImageError('provider_http_error')
                if response.status_code == 429:
                    lifecycle.on_response()
                    raise ImageError('provider_rate_limited')
                if response.status_code != 200:
                    lifecycle.on_response()
                    raise ImageError('provider_http_error')
                if response.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
                    raise ImageError('provider_content_type')
                if response.headers.get('content-encoding', 'identity').lower() != 'identity':
                    raise ImageError('compressed_response_forbidden')
                length = response.headers.get('content-length')
                if length is not None and (not length.isdigit() or int(length) > MAX_RESPONSE):
                    raise ImageError('response_size')
                raw = bytearray()
                for chunk in response.iter_bytes(chunk_size=65536):
                    if time.monotonic() - started > HTTP_DEADLINE:
                        raise ImageError('provider_deadline')
                    if len(raw) + len(chunk) > MAX_RESPONSE:
                        raise ImageError('response_size')
                    raw.extend(chunk)
                lifecycle.on_response()
                _log('callback_observed', lifecycle, started=started)
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ImageError('duplicate_json_key')
                result[key] = value
            return result
        def invalid_constant(_):
            raise ImageError('non_finite_json')
        envelope = json.loads(raw.decode('utf-8'), object_pairs_hook=unique, parse_constant=invalid_constant)
        if (not isinstance(envelope, dict) or envelope.get('success') is not True or
                envelope.get('errors') != [] or not isinstance(envelope.get('result'), dict)):
            raise ImageError('provider_envelope')
        image = decode_payload(envelope['result'].get('image'))
        _log('response_decoded', lifecycle, started=started)
        metadata = inspect_image(image, perceptual_hash=False)
        _log('image_validated', lifecycle, started=started)
        return {'image': image, 'metadata': metadata, 'provider': 'cloudflare', 'model': MODEL,
                'parameters': {'steps': request['steps']}, 'provider_request_id': None,
                'latency_ms': max(0, int((time.monotonic() - started) * 1000))}
    except ImageError as error:
        _log('failed', lifecycle, started=started, error_code=error.code)
        raise
    except httpx.ConnectTimeout:
        _log('failed', lifecycle, started=started, error_code='provider_connect_timeout')
        raise ImageError('provider_timeout') from None
    except httpx.ReadTimeout:
        _log('failed', lifecycle, started=started, error_code='provider_read_timeout')
        raise ImageError('provider_timeout') from None
    except httpx.TimeoutException:
        _log('failed', lifecycle, started=started, error_code='provider_timeout')
        raise ImageError('provider_timeout') from None
    except httpx.HTTPError:
        _log('failed', lifecycle, started=started, error_code='provider_transport_error')
        raise ImageError('provider_transport_error') from None
    except (UnicodeError, ValueError, KeyError, TypeError, RecursionError):
        _log('failed', lifecycle, started=started, error_code='invalid_provider_response')
        raise ImageError('invalid_provider_response') from None
