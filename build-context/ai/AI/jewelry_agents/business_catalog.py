"""Read-only authoritative product snapshot from the existing Business API."""
import os
import requests
import time
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
from queue import Empty, Queue
from shared.observability import correlation_headers, log_source_failure
from shared.verified_attributes import PublicAttribute
from shared.retrieval_limits import SharedReadGate
from shared import observability as trace

_catalog_gate=SharedReadGate('business-catalog',timeout=4,cooldown=10)
_last_catalog_failure=None


def catalog_source_status():
    return {'last_failure':_last_catalog_failure}


class CatalogUnavailable(RuntimeError):
    pass


def fetch_shipping_policy():
    base = os.getenv('BUSINESS_API_URL', 'http://127.0.0.1:8001').rstrip('/')
    try:
        response = requests.get(base + '/checkout/payment-methods', timeout=3, headers=correlation_headers())
        response.raise_for_status()
        values = response.json()['shipping']
        policy = {key: Decimal(str(values[key])) for key in ('flat_fee_vnd', 'free_from_vnd')}
        if any(not value.is_finite() or value < 0 for value in policy.values()):
            raise ValueError('Invalid policy amounts')
        return policy
    except (requests.RequestException, ValueError, ArithmeticError, TypeError, KeyError):
        raise CatalogUnavailable('Current shipping policy unavailable') from None


def fetch_catalog():
    global _last_catalog_failure
    if os.getenv('LUMIERE_RETRIEVAL_LIMITS_ENABLED','false').lower()=='true':
        started = time.perf_counter()
        try:
            value=_catalog_gate.call(_fetch_catalog)
            trace.emit("catalog_call", **trace.caller(), outcome="ok", seconds=round(time.perf_counter()-started,6))
            _last_catalog_failure=None
            return value
        except Exception as error:
            cause=error.__context__ if isinstance(error,CatalogUnavailable) else error
            log_source_failure('business-catalog', cause or error, time.perf_counter() - started)
            _last_catalog_failure={'type':type(cause).__name__}
            from shared.retrieval_limits import SourceUnavailable
            if isinstance(error,SourceUnavailable):
                reasons={'Source is cooling down':'cooldown','Source already has a retrieval in flight':'busy',
                         'Retrieval exceeded its source time budget':'timeout'}
                _last_catalog_failure['reason']=reasons.get(str(error),'unavailable')
            state=_catalog_gate.availability()
            trace.emit("catalog_call", **trace.caller(), outcome="error", error_type=trace.error_type(cause or error), seconds=round(time.perf_counter()-started,6), cooldown_seconds=state["cooldown_seconds"], busy=state["busy"])
            raise CatalogUnavailable('Current catalog source unavailable within deadline') from None
    return _fetch_catalog()


def _fetch_catalog():
    base = os.getenv("BUSINESS_API_URL", "http://127.0.0.1:8001").rstrip("/")
    products = {}
    headers=correlation_headers()
    snapshot=trace.snapshot()
    snapshot_started=time.perf_counter()
    queued={1:snapshot_started}
    def page(number, client):
        page_started=time.perf_counter()
        child_headers,child_id=trace.page_headers(snapshot,number,headers)
        outcome,error_name,http_status='error',None,None
        get_seconds=decode_seconds=None
        try:
            # Reuse only transport, never cookies from a preceding public page.
            client.cookies.clear()
            get_started=time.perf_counter()
            try:
                response=client.get(base+'/products',params={'page':number,'page_size':100},timeout=3,headers=child_headers)
            finally:
                get_seconds=time.perf_counter()-get_started
            try:
                http_status=response.status_code
                response.raise_for_status()
                decode_started=time.perf_counter()
                payload=response.json()
                decode_seconds=time.perf_counter()-decode_started
                items,total=payload['items'],payload['total']
                if type(total) is not int or not 0<=total<=5000 or not isinstance(items,list):
                    raise ValueError('Invalid catalog page')
                expected=min(100,max(0,total-(number-1)*100))
                if len(items)!=expected:raise ValueError('Incomplete catalog page')
                outcome="ok"
                return items,total
            finally:
                response.close()
        except BaseException as error:
            error_name=trace.error_type(error)
            raise
        finally:
            trace.emit('catalog_page', **snapshot, child_id=child_id, page=number,
                outcome=outcome, error_type=error_name, http_status=http_status,
                seconds=round(time.perf_counter()-page_started,6),
                queue_seconds=round(page_started-queued[number],6),
                get_seconds=get_seconds, decode_seconds=decode_seconds)
    try:
        with requests.Session() as client:
            client.trust_env=False
            first,total=page(1,client)
        pages=[(first,total)]
        remaining=Queue()
        for number in range(2,(total+99)//100+1):
            queued[number]=time.perf_counter()
            remaining.put_nowait(number)

        def read_pages(_):
            # Each worker creates, uses and closes its own Session. Nothing is
            # retained across snapshots; executor shutdown drains active reads.
            result=[]
            with requests.Session() as client:
                client.trust_env=False
                while True:
                    try:
                        number=remaining.get_nowait()
                    except Empty:
                        return result
                    result.append((number,page(number,client)))

        workers=min(2,remaining.qsize())
        if workers:
            with ThreadPoolExecutor(max_workers=workers,thread_name_prefix='lumiere-catalog-page') as pool:
                groups=list(pool.map(read_pages,range(workers)))
            pages.extend(value for _,value in sorted(entry for group in groups for entry in group))
        for items,page_total in pages:
            if page_total!=total:raise ValueError('Catalog changed during pagination')
            for item in items:
                pid = item["id"]
                if type(pid) is not int or pid in products:
                    raise ValueError("invalid or duplicate product identity")
                products[pid] = {
                    "ProductID": pid, "ProductName": item["name"], "SKU": item["sku"],
                    "Price": item["price_vnd"], "Stock": item["stock"],
                    "Category": item["category"]["name"], "CategoryID": item["category"]["id"],
                    "Brand": item["brand"]["name"], "Material": item["material"]["name"],
                    "MaterialID": item["material"]["id"],
                    "Gemstone": item["gemstone"]["name"], "GemstoneID": item["gemstone"]["id"],
                    "Collection": item["collection"]["name"],
                    "verified_source": "business_api",
                }
                if 'verified_attributes' in item:
                    products[pid]['verified_attributes'] = [PublicAttribute.model_validate(fact).model_dump()
                                                           for fact in item['verified_attributes']]
        if len(products)!=total:raise ValueError('Catalog identity count changed')
        trace.emit("catalog_snapshot", **snapshot, outcome="ok", total=total, pages=(total+99)//100, seconds=round(time.perf_counter()-snapshot_started,6))
        return products
    except (requests.RequestException, ValueError, TypeError, KeyError) as exc:
        trace.emit("catalog_snapshot", **snapshot, outcome="error", error_type=trace.error_type(exc), seconds=round(time.perf_counter()-snapshot_started,6))
        raise CatalogUnavailable("Cannot verify current product price and stock") from None
