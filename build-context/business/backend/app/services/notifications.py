"""Best-effort, idempotent customer notification events."""
from datetime import datetime, timezone
from sqlalchemy.dialects.postgresql import insert as pg_insert
from app.models import Notification


def create(db, customer_id, event_type, title, message, reference_type, reference_id):
    """Add one event without allowing notification persistence to break business work."""
    values = dict(customer_id=customer_id, type=event_type, title=title, message=message,
                  reference_type=reference_type, reference_id=str(reference_id))
    try:
        with db.begin_nested():
            stmt = pg_insert(Notification).values(**values).on_conflict_do_nothing(
                constraint="uq_notifications_event")
            db.execute(stmt)
    except Exception:
        # Notification delivery is secondary to the already validated business action.
        pass


ORDER_EVENTS = {
    "confirmed": ("order_confirmed", "Đơn hàng đã được xác nhận", "LUMIÈRE đã xác nhận đơn hàng của bạn."),
    "packing": ("order_packing", "Đơn hàng đang được chuẩn bị", "Đơn hàng của bạn đang được chuẩn bị và hoàn thiện."),
    "shipping": ("order_shipping", "Đơn hàng đang được giao", "Đơn hàng của bạn đã được bàn giao cho đơn vị vận chuyển."),
    "delivered": ("order_delivered", "Đơn hàng đã giao thành công", "Đơn hàng của bạn đã được giao thành công."),
    "cancelled": ("order_cancelled", "Đơn hàng đã bị hủy", "Đơn hàng của bạn đã được hủy."),
}


def order_status(db, order):
    event = ORDER_EVENTS.get(order.status)
    if event:
        create(db, order.user_id, *event, "order", order.id)


def payment_confirmed(db, order):
    create(db, order.user_id, "payment_confirmed", "Thanh toán đã được xác nhận",
           "Thanh toán cho đơn hàng của bạn đã được xác nhận.", "order", order.id)


def design_decision(db, design, decision):
    label = "được duyệt" if decision == "approved" else "bị từ chối"
    create(db, design.user_id, "design_" + decision, "Yêu cầu thiết kế đã " + label,
           "Yêu cầu AI Design Atelier của bạn đã " + label + ".", "design", design.id)


def quote_received(db, design):
    create(db, design.user_id, "new_quote", "Bạn đã nhận được báo giá mới",
           "LUMIÈRE đã cập nhật báo giá cho thiết kế của bạn.", "design", design.id)
