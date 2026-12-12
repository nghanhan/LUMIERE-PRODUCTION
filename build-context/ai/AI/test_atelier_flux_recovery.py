"""Runtime regression tests for the real Cloudflare FLUX transport.

These tests stop at the HTTP and lifecycle boundaries.  They never contact a
provider and use only synthetic image/JSON fixtures.
"""
import base64
import io
import json
import os
import unittest
from unittest.mock import patch

import httpx
from PIL import Image

import atelier_flux
from shared.atelier_image import ImageError


class FakeLifecycle:
    def __init__(self, *, reject_claim=False, reject_observation=False):
        self.body = {'run_id': 'run-test', 'usage_id': 'usage-test'}
        self.reject_claim = reject_claim
        self.reject_observation = reject_observation
        self.events = []

    def before_dispatch(self, wire):
        self.events.append(('claim', len(wire)))
        if self.reject_claim:
            raise RuntimeError('Durable dispatch not claimed')

    def on_response(self, *args, **kwargs):
        self.events.append(('observe', args, kwargs))
        if self.reject_observation:
            raise RuntimeError('Durable invocation callback rejected')


class AtelierFluxTransportRegressionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.valid_image = cls._png_fixture()
        cls.valid_image_b64 = base64.b64encode(cls.valid_image).decode('ascii')

    def setUp(self):
        self.env = patch.dict(os.environ, {
            'LUMIERE_ATELIER_IMAGE_GENERATION_ENABLED': 'true',
            'LUMIERE_ATELIER_PERSISTENT_DISPATCH_ENABLED': 'true',
            'CLOUDFLARE_ACCOUNT_ID': '0123456789abcdef0123456789abcdef',
            'CLOUDFLARE_API_TOKEN': 'synthetic-test-token',
        }, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.flag = patch.object(atelier_flux, 'LIVE_IMAGE_GENERATION_VALIDATED', True)
        self.flag.start()
        self.addCleanup(self.flag.stop)

    @staticmethod
    def _png_fixture():
        output = io.BytesIO()
        Image.new('RGB', (2, 2), (20, 40, 60)).save(output, format='PNG')
        return output.getvalue()

    def _inputs(self):
        return {'prompt': 'synthetic Atelier ring product image', 'steps': 4}

    def _envelope(self, image=None):
        return {
            'success': True,
            'errors': [],
            'result': {'image': self.valid_image_b64 if image is None else image},
        }

    def _transport(self, response, calls=None):
        def handler(request):
            if calls is not None:
                calls.append(request)
            if isinstance(response, BaseException):
                raise response
            return response
        return httpx.MockTransport(handler)

    def _json_response(self, status_code=200, payload=None, content_type='application/json'):
        body = json.dumps(self._envelope() if payload is None else payload).encode()
        return httpx.Response(status_code, headers={'content-type': content_type}, content=body)

    def test_http_200_valid_response_returns_validated_image(self):
        calls = []
        lifecycle = FakeLifecycle()
        result = atelier_flux.generate(
            self._inputs(), lifecycle,
            transport=self._transport(self._json_response(), calls),
        )

        self.assertEqual(result['provider'], 'cloudflare')
        self.assertEqual(result['model'], atelier_flux.MODEL)
        self.assertEqual(result['parameters'], {'steps': 4})
        self.assertEqual(result['metadata']['mime'], 'image/png')
        self.assertEqual(result['metadata']['width'], 2)
        self.assertEqual(lifecycle.events[0][0], 'claim')
        self.assertEqual(lifecycle.events[1][0], 'observe')
        self.assertEqual(len(calls), 1)

    def test_connect_timeout_maps_to_provider_timeout_and_logs_only_safe_code(self):
        lifecycle = FakeLifecycle()
        with self.assertLogs('atelier.image.provider', level='INFO') as logs:
            with self.assertRaises(ImageError) as raised:
                atelier_flux.generate(
                    self._inputs(), lifecycle,
                    transport=self._transport(httpx.ConnectTimeout('synthetic connect timeout')),
                )
        self.assertEqual(raised.exception.code, 'provider_timeout')
        self.assertIn('provider_connect_timeout', '\n'.join(logs.output))
        self.assertEqual(len(lifecycle.events), 1)
        self.assertEqual(lifecycle.events[0][0], 'claim')

    def test_read_timeout_maps_to_provider_timeout(self):
        lifecycle = FakeLifecycle()
        with self.assertRaises(ImageError) as raised:
            atelier_flux.generate(
                self._inputs(), lifecycle,
                transport=self._transport(httpx.ReadTimeout('synthetic read timeout')),
            )
        self.assertEqual(raised.exception.code, 'provider_timeout')
        self.assertEqual(len(lifecycle.events), 1)
        self.assertEqual(lifecycle.events[0][0], 'claim')

    def test_http_transport_error_maps_to_provider_transport_error(self):
        lifecycle = FakeLifecycle()
        with self.assertRaises(ImageError) as raised:
            atelier_flux.generate(
                self._inputs(), lifecycle,
                transport=self._transport(httpx.NetworkError('synthetic transport error')),
            )
        self.assertEqual(raised.exception.code, 'provider_transport_error')

    def test_http_429_maps_to_rate_limited_and_observes_response(self):
        lifecycle = FakeLifecycle()
        with self.assertRaises(ImageError) as raised:
            atelier_flux.generate(
                self._inputs(), lifecycle,
                transport=self._transport(self._json_response(429, {'errors': ['synthetic']})),
            )
        self.assertEqual(raised.exception.code, 'provider_rate_limited')
        self.assertEqual([event[0] for event in lifecycle.events], ['claim', 'observe'])

    def test_http_500_and_503_keep_unknown_claim_unobserved(self):
        for status_code in (500, 503):
            with self.subTest(status_code=status_code):
                lifecycle = FakeLifecycle()
                with self.assertRaises(ImageError) as raised:
                    atelier_flux.generate(
                        self._inputs(), lifecycle,
                        transport=self._transport(self._json_response(status_code, {'errors': ['synthetic']})),
                    )
                self.assertEqual(raised.exception.code, 'provider_http_error')
                self.assertEqual([event[0] for event in lifecycle.events], ['claim'])

    def test_invalid_json_maps_to_invalid_provider_response(self):
        lifecycle = FakeLifecycle()
        response = httpx.Response(200, headers={'content-type': 'application/json'}, content=b'{invalid')
        with self.assertRaises(ImageError) as raised:
            atelier_flux.generate(self._inputs(), lifecycle, transport=self._transport(response))
        self.assertEqual(raised.exception.code, 'invalid_provider_response')
        self.assertEqual([event[0] for event in lifecycle.events], ['claim', 'observe'])

    def test_missing_or_invalid_image_is_rejected(self):
        cases = (
            ('missing', self._envelope(image=None) | {'result': {}}),
            ('invalid', self._envelope(image=base64.b64encode(b'not-an-image').decode('ascii'))),
        )
        for label, payload in cases:
            with self.subTest(label=label):
                lifecycle = FakeLifecycle()
                with self.assertRaises(ImageError):
                    atelier_flux.generate(
                        self._inputs(), lifecycle,
                        transport=self._transport(self._json_response(payload=payload)),
                    )
                self.assertEqual([event[0] for event in lifecycle.events], ['claim', 'observe'])

    def test_rejected_claim_does_not_send_provider_request(self):
        calls = []
        lifecycle = FakeLifecycle(reject_claim=True)
        with self.assertRaises(RuntimeError) as raised:
            atelier_flux.generate(
                self._inputs(), lifecycle,
                transport=self._transport(self._json_response(), calls),
            )
        self.assertEqual(str(raised.exception), 'Durable dispatch not claimed')
        self.assertEqual([event[0] for event in lifecycle.events], ['claim'])
        self.assertEqual(calls, [])

    def test_observation_callback_failure_never_returns_provider_result(self):
        lifecycle = FakeLifecycle(reject_observation=True)
        with self.assertRaises(RuntimeError) as raised:
            atelier_flux.generate(
                self._inputs(), lifecycle,
                transport=self._transport(self._json_response()),
            )
        self.assertEqual(str(raised.exception), 'Durable invocation callback rejected')
        self.assertEqual([event[0] for event in lifecycle.events], ['claim', 'observe'])

    def test_one_claim_one_dispatch_one_observation_without_retry(self):
        calls = []
        lifecycle = FakeLifecycle()
        atelier_flux.generate(
            self._inputs(), lifecycle,
            transport=self._transport(self._json_response(), calls),
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual([event[0] for event in lifecycle.events], ['claim', 'observe'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
