from datetime import datetime, timezone
from typing import Annotated
from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.private_routes import PrivateRoute
from app.models import Notification, User
from app.routers.auth import get_current_user
from app.schemas.notification import NotificationPage

router = APIRouter(tags=["Notifications"], route_class=PrivateRoute)
Database = Annotated[Session, Depends(get_db)]
Customer = Annotated[User, Depends(get_current_user)]


def customer(user: Customer):
    from fastapi import HTTPException
    if user.role.name != "customer":
        raise HTTPException(403, "Chỉ khách hàng được sử dụng thông báo")
    return user


@router.get("/notifications", response_model=NotificationPage)
def list_notifications(user: Annotated[User, Depends(customer)], db: Database,
                       page: Annotated[int, Query(ge=1, le=100000)] = 1,
                       page_size: Annotated[int, Query(ge=1, le=50)] = 20,
                       unread_only: bool = False):
    filters = [Notification.customer_id == user.id]
    if unread_only:
        filters.append(Notification.is_read.is_(False))
    total = db.scalar(select(func.count()).select_from(Notification).where(*filters)) or 0
    items = db.scalars(select(Notification).where(*filters).order_by(Notification.created_at.desc(), Notification.id.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return {"items": items, "page": page, "page_size": page_size, "total": total}


@router.get("/notifications/unread-count")
def unread_count(user: Annotated[User, Depends(customer)], db: Database):
    return {"count": db.scalar(select(func.count()).select_from(Notification).where(Notification.customer_id == user.id, Notification.is_read.is_(False))) or 0}


@router.patch("/notifications/read-all")
def mark_all_read(user: Annotated[User, Depends(customer)], db: Database):
    db.execute(update(Notification).where(Notification.customer_id == user.id, Notification.is_read.is_(False)).values(is_read=True, read_at=datetime.now(timezone.utc)))
    db.commit()
    return {"ok": True}


@router.patch("/notifications/{notification_id}/read")
def mark_read(notification_id: int, user: Annotated[User, Depends(customer)], db: Database):
    from fastapi import HTTPException
    result = db.execute(update(Notification).where(Notification.id == notification_id, Notification.customer_id == user.id, Notification.is_read.is_(False)).values(is_read=True, read_at=datetime.now(timezone.utc)))
    db.commit()
    if result.rowcount == 0 and db.scalar(select(Notification.id).where(Notification.id == notification_id, Notification.customer_id == user.id)) is None:
        raise HTTPException(404, "Không tìm thấy thông báo")
    return {"ok": True}
