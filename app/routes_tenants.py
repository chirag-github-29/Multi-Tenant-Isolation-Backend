from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Tenant

router = APIRouter()


class TenantCreate(BaseModel):
    name: str
    tier: str = "free"  # "free" or "pro"


class TenantOut(BaseModel):
    id: str
    name: str
    api_key: str
    tier: str

    model_config = ConfigDict(from_attributes=True)

@router.post("/tenants", response_model=TenantOut)
def create_tenant(payload: TenantCreate, db: Session = Depends(get_db)):
    if payload.tier not in ("free", "pro"):
        raise HTTPException(status_code=400, detail="tier must be 'free' or 'pro'")

    tenant = Tenant(name=payload.name, tier=payload.tier)
    db.add(tenant)
    db.commit()
    db.refresh(tenant)

    return tenant