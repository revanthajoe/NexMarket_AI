"""Server-to-server endpoints used by the frontend's owner login for lockout state.

Called only by the Next.js login route (with the app key), never by the browser.
"""
from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import require_app_api_key
from app.db.session import get_db
from app.services import auth_attempts

router = APIRouter(
    prefix="/auth/attempts",
    tags=["Auth"],
    dependencies=[Depends(require_app_api_key)],
)


class AttemptKeys(BaseModel):
    keys: List[str] = Field(min_length=1, max_length=4)

    @field_validator("keys")
    @classmethod
    def _keys_are_bounded(cls, keys: List[str]) -> List[str]:
        bad = [k for k in keys if not auth_attempts.valid_key(k)]
        if bad:
            raise ValueError("invalid attempt key")
        return list(dict.fromkeys(keys))


class AttemptStatus(BaseModel):
    locked: bool
    retry_after: int = 0


@router.post("/check", response_model=AttemptStatus)
async def check_attempts(payload: AttemptKeys, db: AsyncSession = Depends(get_db)):
    locked, retry_after = await auth_attempts.check(db, payload.keys)
    return AttemptStatus(locked=locked, retry_after=retry_after)


@router.post("/failure", response_model=AttemptStatus)
async def record_failed_attempt(payload: AttemptKeys, db: AsyncSession = Depends(get_db)):
    locked, retry_after = await auth_attempts.record_failure(db, payload.keys)
    return AttemptStatus(locked=locked, retry_after=retry_after)


@router.post("/success", response_model=AttemptStatus)
async def record_successful_login(payload: AttemptKeys, db: AsyncSession = Depends(get_db)):
    await auth_attempts.record_success(db, payload.keys)
    return AttemptStatus(locked=False, retry_after=0)
