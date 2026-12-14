"""Pydantic schemas for authentication and user management."""
from datetime import datetime
from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.models.api_key import ApiKeyScope



class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=6, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user_id: str
    tenant_id: str
    tenant_name: str
    role: str


class RegisterRequest(BaseModel):
    tenant_name: str = Field(..., min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    email: str
    role: str
    is_active: bool
    created_at: datetime


class InviteMemberRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=8, max_length=128, description="Initial password")
    role: str = Field(default="member", description="Role: admin or member")


class UpdateRoleRequest(BaseModel):
    role: str = Field(..., description="Target role: admin or member")


class KeyCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=100, description="Friendly label for the API key")
    scope: ApiKeyScope = Field(default=ApiKeyScope.READ, description="Permission scope: read, write, or admin")
    expires_days: int | None = Field(default=None, ge=1, le=365, description="Optional key validity in days")


class KeyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    tenant_id: str
    name: str
    prefix: str
    scope: str
    is_active: bool
    expires_at: datetime | None = None
    last_used_at: datetime | None = None
    created_at: datetime


class KeyCreatedResponse(KeyResponse):
    raw_key: str = Field(..., description="Raw secret API key.")


