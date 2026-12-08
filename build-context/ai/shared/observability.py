"""Opt-in ASGI metrics and correlation IDs; never logs query strings or bodies."""
from contextlib import contextmanager
from contextvars import ContextVar
import hmac
import json
import logging
import os
import time
from uuid import UUID, uuid4

_current_metrics = ContextVar('lumiere_metrics', default=None)
_request_id = ContextVar('lumiere_request_id', default=None)
logger = logging.getLogger('lumiere.requests')


def correlation_headers():
    value = _request_id.get()
    return {'X-Request-ID': value} if value else {}


def source_failure_details(error):
    """Controlled diagnostics only: never serialize exception text or arguments."""
    from shared.retrieval_limits import SourceUnavailable
    details = {'error_type': type(error).__name__}
    if isinstance(error, SourceUnavailable):
        reasons = {'Source is cooling down': 'cooldown',
                   'Source already has a retrieval in flight': 'in_flight',
                   'Retrieval exceeded its source time budget': 'timeout'}
        details['reason'] = reasons.get(str(error), 'unavailable')
    elif isinstance(error, TimeoutError) or any(base.__name__ in {
            'Timeout', 'ReadTimeout', 'ConnectTimeout', 'WriteTimeout', 'PoolTimeout'
    } for base in type(error).__mro__):
        details['reason'] = 'timeout'
    return details


def log_source_failure(source, error, elapsed):
    if source not in {'dense', 'graph', 'business-catalog'}:
        raise ValueError('Unknown retrieval source')
    details = source_failure_details(error)
    logging.getLogger('lumiere.retrieval').warning(json.dumps({
        'event': 'retrieval_source_failure', 'source': source,
        **details, 'reason': details.get('reason', 'exception'),
        'duration_seconds': round(elapsed, 6),
        'request_id': _request_id.get(),
    }))
    return details


def record_intent(intent):
    metrics = _current_metrics.get()
    if metrics is None:
        return
    allowed = {'product_search', 'greeting', 'restricted_request', 'shipping_policy',
               'unverified_policy', 'customer_order_guidance', 'out_of_scope'}
    metrics.intent.labels(metrics.service, intent if intent in allowed else 'other').inc()


@contextmanager
def measure(stage):
    metrics = _current_metrics.get()
    if metrics is None:
        yield
        return
    allowed = {'parse', 'catalog', 'lexical', 'dense', 'graph', 'fusion', 'rerank', 'verification',
               'embedding', 'vector'}
    if stage not in allowed:
        raise ValueError('Unbounded metric stage')
    start, outcome = time.perf_counter(), 'ok'
    try:
        yield
    except BaseException:
        outcome = 'error'
        raise
    finally:
        metrics.stage.labels(metrics.service, stage, outcome).observe(time.perf_counter() - start)


class Metrics:
    def __init__(self, service):
        from prometheus_client import CollectorRegistry, Counter, Histogram, ProcessCollector
        self.service = service
        self.registry = CollectorRegistry()
        # Linux containers expose process CPU/RAM through /proc; unsupported
        # platforms may omit these families without failing HTTP instrumentation.
        ProcessCollector(namespace='lumiere', registry=self.registry)
        self.http = Counter('lumiere_http_requests_total', 'Completed HTTP requests',
                            ['service', 'method', 'route', 'status'], registry=self.registry)
        self.duration = Histogram('lumiere_http_duration_seconds', 'HTTP duration in seconds',
                                  ['service', 'method', 'route'], registry=self.registry,
                                  buckets=(.005, .025, .1, .25, .5, 1, 2.5, 5, 10, 30, 60))
        self.stage = Histogram('lumiere_ai_stage_seconds', 'AI stage duration and outcome',
                               ['service', 'stage', 'outcome'], registry=self.registry,
                               buckets=(.005, .025, .1, .25, .5, 1, 2.5, 5, 10, 30, 60))
        self.intent = Counter('lumiere_ai_requests_total', 'Public AI requests by bounded intent',
                              ['service', 'intent'], registry=self.registry)


class ObservabilityMiddleware:
    def __init__(self, app, metrics, token):
        self.app, self.metrics, self.token = app, metrics, token

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        headers = dict(scope.get('headers', []))
        if scope['path'] == '/internal/metrics':
            supplied = headers.get(b'authorization', b'')
            authorized = self.token and hmac.compare_digest(supplied, b'Bearer ' + self.token.encode())
            if not authorized:
                await send({'type': 'http.response.start', 'status': 404, 'headers': []})
                await send({'type': 'http.response.body', 'body': b''})
                return
            from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
            await send({'type': 'http.response.start', 'status': 200,
                        'headers': [(b'content-type', CONTENT_TYPE_LATEST.encode())]})
            await send({'type': 'http.response.body', 'body': generate_latest(self.metrics.registry)})
            return
        try:
            request_id = str(UUID(headers.get(b'x-request-id', b'').decode('ascii')))
        except (ValueError, UnicodeError):
            request_id = str(uuid4())
        request_token = _request_id.set(request_id)
        metrics_token = _current_metrics.set(self.metrics)
        start, status = time.perf_counter(), 500

        async def wrapped_send(message):
            nonlocal status
            if message['type'] == 'http.response.start':
                status = message['status']
                message = {**message, 'headers': [*message.get('headers', []),
                                                  (b'x-request-id', request_id.encode())]}
            await send(message)
        try:
            await self.app(scope, receive, wrapped_send)
        finally:
            duration = time.perf_counter() - start
            route = getattr(scope.get('route'), 'path', 'unmatched')
            method = scope.get('method', 'OTHER')
            if method not in {'GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'}:
                method = 'OTHER'
            self.metrics.http.labels(self.metrics.service, method, route, str(status)).inc()
            self.metrics.duration.labels(self.metrics.service, method, route).observe(duration)
            logger.info(json.dumps({'service': self.metrics.service, 'request_id': request_id,
                                    'method': method, 'route': route, 'status': status,
                                    'duration_seconds': round(duration, 6)}))
            _current_metrics.reset(metrics_token)
            _request_id.reset(request_token)


def install(app, service):
    if os.getenv('LUMIERE_METRICS_ENABLED', 'false').lower() != 'true':
        return None
    metrics = Metrics(service)
    app.add_middleware(ObservabilityMiddleware, metrics=metrics,
                       token=os.getenv('LUMIERE_METRICS_TOKEN', ''))
    return metrics


"""Bounded catalog-only correlation; no payloads, queries, headers or credentials logged."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import logging
import os
import time
import threading
from uuid import UUID, uuid4

_phase = ContextVar('catalog_phase', default='unspecified')
_business = ContextVar('catalog_business_trace', default=None)
_events = {'catalog_call', 'catalog_snapshot', 'catalog_page', 'catalog_business'}
_event_budget = 4096  # Per process lifetime: at most 8 MiB of message bytes.
_event_lock = threading.Lock()
_fields = {'parent_id', 'read_id', 'child_id', 'phase', 'page', 'outcome', 'error_type',
           'seconds', 'queue_seconds', 'get_seconds', 'decode_seconds', 'http_status',
           'entry_to_endpoint_seconds', 'entry_to_headers_seconds', 'stages', 'pool_before',
           'pool_after', 'cooldown_seconds', 'busy', 'total', 'pages'}


def enabled():
    return os.getenv('LUMIERE_METRICS_ENABLED', 'false').lower() == 'true'


def emit(event, **fields):
    # Telemetry must never turn a valid catalog response into an error.
    global _event_budget
    try:
        if enabled() and event in _events:
            value = {'event': event, **{k: v for k, v in fields.items() if k in _fields}}
            message = json.dumps(value, separators=(',', ':'))
            if len(message.encode('utf-8')) > 2048:
                return
            with _event_lock:
                if _event_budget <= 0:
                    return
                _event_budget -= 1
            logging.getLogger('lumiere.catalog').warning(message)
    except Exception:
        pass


def error_type(error):
    # Never serialize exception text, response body, SQL or bound values.
    name = type(error).__name__
    return name if name.isidentifier() and len(name) <= 64 else 'OtherError'


@contextmanager
def catalog_phase(phase):
    token = _phase.set(phase if phase in ('initial', 'final') else 'unspecified')
    try:
        yield
    finally:
        _phase.reset(token)


def caller():
    from shared.observability import correlation_headers
    return {'parent_id': correlation_headers().get('X-Request-ID'), 'phase': _phase.get()}


def snapshot():
    return {**caller(), 'read_id': str(uuid4())}


def page_headers(trace, number, original):
    child = str(uuid4())
    if not enabled():
        return original, child
    headers = {**original, 'X-Request-ID': child, 'X-Catalog-Read-ID': trace['read_id'],
               'X-Catalog-Phase': trace['phase'], 'X-Catalog-Page': str(number)}
    if trace['parent_id']:
        headers['X-Catalog-Parent-ID'] = trace['parent_id']
    return headers, child


def endpoint_enter():
    trace = _business.get()
    if trace is not None:
        trace['entry_to_endpoint_seconds'] = round(time.perf_counter() - trace['_entry'], 6)


def pool_snapshot(db, key):
    trace = _business.get()
    if trace is None:
        return
    try:
        pool = db.get_bind().pool
        trace[key] = {'size': pool.size(), 'checkedout': pool.checkedout(), 'overflow': pool.overflow()}
    except Exception:
        trace[key] = None


def acquire_connection(db):
    if _business.get() is not None:
        pool_snapshot(db, 'pool_before')
        # Includes queue wait, new connection and pre-ping. Not pure queue time.
        with stage('connection_acquire'):
            db.connection()
        pool_snapshot(db, 'pool_after')


@contextmanager
def stage(name):
    trace = _business.get()
    if trace is None:
        yield
        return
    start = time.perf_counter()
    try:
        yield
    finally:
        trace['stages'][name] = round(time.perf_counter() - start, 6)


class CatalogTraceMiddleware:
    """Observe matching page reads only; correlation confers no authorization."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if not enabled() or scope['type'] != 'http' or scope.get('method') != 'GET' or scope.get('path') != '/products':
            return await self.app(scope, receive, send)
        try:
            headers = dict(scope.get('headers', []))
            trace = {key: str(UUID(headers[name].decode('ascii'))) for key, name in
                     (('child_id', b'x-request-id'), ('read_id', b'x-catalog-read-id'), ('parent_id', b'x-catalog-parent-id'))}
            phase = headers[b'x-catalog-phase'].decode('ascii')
            page = int(headers[b'x-catalog-page'])
            if phase not in ('initial', 'final', 'unspecified') or not 1 <= page <= 50:
                raise ValueError()
        except (ValueError, KeyError, UnicodeError):
            return await self.app(scope, receive, send)
        trace.update(phase=phase, page=page, stages={}, _entry=time.perf_counter())
        token = _business.set(trace)
        status, outcome = 500, 'error'
        async def wrapped_send(message):
            nonlocal status
            if message['type'] == 'http.response.start':
                status = message['status']
                trace['entry_to_headers_seconds'] = round(time.perf_counter() - trace['_entry'], 6)
            await send(message)
        try:
            await self.app(scope, receive, wrapped_send)
            outcome = 'ok' if status < 400 else 'error'
        except BaseException as error:
            trace['error_type'] = error_type(error)
            raise
        finally:
            trace.update(seconds=round(time.perf_counter() - trace.pop('_entry'), 6), http_status=status, outcome=outcome)
            emit('catalog_business', **trace)
            _business.reset(token)
