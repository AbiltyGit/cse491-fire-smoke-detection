import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models import User, UserDevice
from app.schemas import DeviceOut, DeviceRegisterIn

router = APIRouter(prefix="/devices", tags=["devices"])

DEFAULT_OPERATOR_EMAIL = "operator@pyroguard.local"


def _get_or_create_default_operator(db: Session) -> User:
    """Return the default operator account, creating it on first device registration."""
    user = db.scalar(select(User).where(User.email == DEFAULT_OPERATOR_EMAIL))
    if user is None:
        user = User(
            full_name="Default Operator",
            email=DEFAULT_OPERATOR_EMAIL,
            role="operator",
        )
        db.add(user)
        db.flush()
    return user


@router.post("/register", response_model=DeviceOut, status_code=status.HTTP_201_CREATED)
def register_device(body: DeviceRegisterIn, db: Session = Depends(get_db)):
    """Register or refresh a mobile device FCM token for push notifications."""
    if body.user_id is not None:
        owner = db.get(User, body.user_id)
        if owner is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
        target_user_id = owner.id
    else:
        target_user_id = _get_or_create_default_operator(db).id

    device = db.scalar(select(UserDevice).where(UserDevice.fcm_token == body.fcm_token))
    if device is not None:
        device.user_id = target_user_id
        device.platform = body.platform
        device.registered_at = datetime.now(timezone.utc)
    else:
        device = UserDevice(
            user_id=target_user_id,
            fcm_token=body.fcm_token,
            platform=body.platform,
        )
        db.add(device)

    db.commit()
    db.refresh(device)
    return device


@router.get("", response_model=list[DeviceOut])
def list_devices(user_id: uuid.UUID | None = None, db: Session = Depends(get_db)):
    """List registered FCM devices, optionally filtered by user_id."""
    q = select(UserDevice).order_by(UserDevice.registered_at.desc())
    if user_id is not None:
        q = q.where(UserDevice.user_id == user_id)
    return db.scalars(q).all()


@router.delete("/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_device(device_id: uuid.UUID, db: Session = Depends(get_db)):
    """Remove a registered device by UUID."""
    device = db.get(UserDevice, device_id)
    if device is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Device not found")
    db.delete(device)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
