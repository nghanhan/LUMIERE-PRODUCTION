"""Read-only Business tool. No LLM, SQL generation, mutations or AI credentials."""
import re
import unicodedata
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo
from sqlalchemy import select
from app.models import AtelierDesign as Design, Order
from app.services.atelier_review import LABELS
from shared.conversation import STORE, normalized, normalize_utterance


VIETNAM = ZoneInfo('Asia/Ho_Chi_Minh')
DATE_PATTERN = r'(?:\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{1,2}-\d{1,2})'
TIME_HINT = re.compile(
    r'\b(?:hom|tuan|thang)\b|\b(?:hom nay|hom qua|tuan nay|tuan truoc|thang nay|thang truoc|'
    r'ngay|tu\s+ngay|den\s+ngay|' + DATE_PATTERN + r')\b')


def _parse_date(value):
    if '/' in value:
        day, month, year = (int(part) for part in value.split('/'))
    else:
        year, month, day = (int(part) for part in value.split('-'))
    return date(year, month, day)


def _time_filter(query, *, now=None):
    """Return UTC bounds for an explicit customer order time filter."""

    text = str(query).lower().replace('đ', 'd')
    text = unicodedata.normalize('NFD', text)
    text = ''.join(
        c for c in text
        if not unicodedata.combining(c)
    )
    text = re.sub(r'\s+', ' ', text).strip()

    if not TIME_HINT.search(text):
        return None

    today = (now or datetime.now(VIETNAM)).astimezone(VIETNAM).date()
    try:
        range_match = re.search(
            r'\b(?:tu\s+ngay\s+)?(' + DATE_PATTERN + r')\s+den\s+(?:ngay\s+)?('
            + DATE_PATTERN + r')\b', text)
        if range_match:
            start_date = _parse_date(range_match[1])
            end_date = _parse_date(range_match[2])
        else:
            date_match = re.search(r'\b(?:ngay\s+)?(' + DATE_PATTERN + r')\b', text)
            if date_match:
                start_date = end_date = _parse_date(date_match[1])
            elif re.search(r'\bhom\s+nay\b', text):
                start_date = end_date = today
            elif re.search(r'\bhom\s+qua\b', text):
                start_date = end_date = today - timedelta(days=1)
            elif re.search(r'\btuan\s+nay\b', text):
                start_date = today - timedelta(days=today.weekday())
                end_date = start_date + timedelta(days=6)
            elif re.search(r'\btuan\s+truoc\b', text):
                end_date = today - timedelta(days=today.weekday() + 1)
                start_date = end_date - timedelta(days=6)
            elif re.search(r'\bthang\s+nay\b', text):
                start_date = today.replace(day=1)
                end_date = (start_date.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            elif re.search(r'\bthang\s+truoc\b', text):
                end_date = today.replace(day=1) - timedelta(days=1)
                start_date = end_date.replace(day=1)
            else:
                raise ValueError
        if start_date > end_date:
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        return 'invalid'

    start_utc = datetime.combine(start_date, time.min, tzinfo=VIETNAM).astimezone(timezone.utc)
    end_utc = datetime.combine(end_date + timedelta(days=1), time.min,
                               tzinfo=VIETNAM).astimezone(timezone.utc)
    return start_utc, end_utc, start_date, end_date


def retrieve(db, owner_id, *, design_id=None, order_id=None, order_code=None,
             start_at=None, end_at=None):
    designs = select(Design).where(Design.user_id==owner_id)
    orders = select(Order).where(Order.user_id==owner_id,Order.source=='custom')
    if start_at is not None and end_at is not None:
        orders = orders.where(Order.created_at>=start_at,Order.created_at<end_at)
    if design_id:
        designs = designs.where(Design.id==design_id)
        orders = orders.where(Order.custom_design_id==design_id)
    if order_id or order_code:
        match = Order.id==order_id if order_id else Order.code==order_code
        orders = orders.where(match)
    if (start_at is not None and end_at is not None) or order_id or order_code:
        design_orders = select(Order.custom_design_id).where(
            Order.user_id==owner_id,Order.source=='custom')
        if start_at is not None and end_at is not None:
            design_orders = design_orders.where(Order.created_at>=start_at,Order.created_at<end_at)
        if order_id or order_code:
            design_orders = design_orders.where(match)
        designs = designs.where(Design.id.in_(design_orders))
    rows = db.scalars(designs.order_by(Design.created_at.desc(),Design.id).limit(21)).all()
    purchases = db.scalars(orders.order_by(Order.id.desc()).limit(21)).all()
    def design_fields(d):
        from app.services.atelier_pricing import official_amount
        from shared.atelier_dispatch import digest
        q = d.confirmed_pricing_snapshot or {}
        try:
            official = (d.status=='approved' and q.get('schema_version')=='atelier-official-price-v1'
                and q.get('currency')=='VND' and q.get('design_id')==str(d.id)
                and q.get('submission_revision')==d.submission_revision
                and q.get('submission_sha256')==digest(d.submission_snapshot)
                and q.get('reviewer_id')==d.reviewed_by and d.reviewed_role=='admin'
                and official_amount(q.get('amount_vnd'))==d.confirmed_price_vnd)
        except ValueError:
            official = False
        return dict(id=str(d.id),name=(d.validated_proposal or {}).get('design_name','Thiết kế riêng'),
            status=d.status,status_label=LABELS.get(d.status,d.status),
            official_price_vnd=q['amount_vnd'] if official else None,currency='VND' if official else None,
            rejection_reason=d.review_note if d.status=='rejected' else None)
    return dict(designs=[design_fields(d) for d in rows[:20]],orders=[dict(id=o.id,code=o.code,
        design_id=str(o.custom_design_id),status=o.status,payment_status=o.payment_status,
        total_vnd=str(o.total_vnd)) for o in purchases[:20]],has_more=len(rows)>20 or len(purchases)>20)


ORDER_LABELS = {'pending':'Chờ xác nhận','confirmed':'Đã xác nhận','packing':'Đang chuẩn bị giao',
    'shipping':'Đang giao','delivered':'Đã giao','cancelled':'Đã hủy'}
PAYMENT_LABELS = {'unpaid':'Chưa xác nhận thanh toán','paid':'Đã xác nhận thanh toán','refunded':'Đã ghi nhận hoàn tiền'}


def answer(db, actor, query, conversation_id, session_scope):
    token,row = STORE.resolve(conversation_id,('customer_atelier',actor.id,session_scope))
    if not row['lock'].acquire(blocking=False):
        return dict(handled=True,success=False,answer='Câu trước đang xử lý. Vui lòng chờ.',conversation_id=token)
    try:
        text = normalized(query)
        explicit = any(s in text for s in ('thiet ke','atelier','custom','don hang','don nay','don nay','thanh toan','da dat mua'))
        explicit = explicit or bool(re.search(r'\b(?:don|order)\s+(?:lm[0-9]{10}|[0-9]{1,10})\b',text))
        followup = bool(row.get('atelier_selected')) and any(s in text for s in ('gia','duyet','tu choi','trang thai','don nay','don do','da tra','ly do'))
        if not explicit and not followup:
            row.pop('atelier_selected',None)
            return dict(handled=False,conversation_id=token)
        if any(s in text for s in ('dat hang giup','huy don','thanh toan giup','approve','phe duyet giup')):
            return dict(handled=True,success=True,products=[],conversation_id=token,
                answer='Tôi chỉ tra cứu. Vui lòng xác nhận thao tác tại trang thiết kế hoặc đơn hàng.')
        ids = re.findall(r'\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b',query,re.I)
        order_match = re.search(r'(?:#|\b(?:don(?: hang)?|order)\s+(?:so\s+)?)([0-9]{1,10})\b',text)
        order_id = int(order_match[1]) if order_match else None
        order_code_match = re.search(r'\bLM[0-9]{10}\b',query,re.I)
        order_code = order_code_match[0].upper() if order_code_match else None
        design_id = UUID(ids[0]) if len(ids)==1 else None
        if len(ids)>1:
            return dict(handled=True,success=True,products=[],conversation_id=token,answer='Vui lòng chọn một mã thiết kế để tra cứu.')
        if not ids and order_id is None and order_code is None and followup:
            selected = row['atelier_selected']
            design_id = UUID(selected) if selected else None
        period = _time_filter(query)
        if period == 'invalid':
            return dict(handled=True,success=True,products=[],conversation_id=token,
                answer='Thời gian chưa hợp lệ hoặc chưa xác định được. Vui lòng cung cấp lại ngày hoặc khoảng thời gian (ví dụ: 01/12/2026 đến 08/12/2026).')
        bounds = period[:2] if period else (None, None)
        data = retrieve(db,actor.id,design_id=design_id,order_id=order_id,order_code=order_code,
                        start_at=bounds[0],end_at=bounds[1])
        row.pop('atelier_selected',None)
        if len(data['designs'])==1:
            row['atelier_selected']=data['designs'][0]['id']
        lines=[]
        if len(data['designs'])>1:
            lines.append('Có nhiều thiết kế. Hãy gửi mã thiết kế hoặc mã đơn để chọn rõ:')
        for d in data['designs']:
            lines.append(f"{d['name']} ({d['id']}): {d['status_label']}. " +
                (f"Giá chính thức: {d['official_price_vnd']} VND." if d['official_price_vnd'] is not None
                 else 'Chưa có giá chính thức đã duyệt.'))
            if d['rejection_reason']:
                lines.append('Lý do từ chối: '+d['rejection_reason'])
        for o in data['orders']:
            lines.append(f"Đơn #{o['id']} ({o['code']}): {ORDER_LABELS[o['status']]}; "
                f"{PAYMENT_LABELS[o['payment_status']]}; tổng {o['total_vnd']} VND.")
        if not data['designs'] and not data['orders']:
            if period:
                lines.append('Không tìm thấy đơn hàng thiết kế trong khoảng thời gian yêu cầu.')
            else:
                lines.append('Chưa có dữ liệu phù hợp trong tài khoản của bạn.')
        elif not data['orders']:
            lines.append('Chưa có đơn mua thiết kế phù hợp.')
        if data['has_more']:
            lines.append('Đang hiển thị tối đa 20 mục; xem đầy đủ tại trang tài khoản.')
        return dict(handled=True,success=True,products=[],conversation_id=token,
            intent='customer_atelier_read',answer='\n'.join(lines),data=data)
    finally:
        row['lock'].release()
