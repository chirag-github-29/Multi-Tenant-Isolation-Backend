"""ApiKey ORM model for Machine-to-Machine (M2M) authentication."""
import enum
import uuid
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
)
from sqlalchemy.orm import relationship

from app.database import Base


class ApiKeyScope(str, enum.Enum):
    READ = "read"
    WRITE = "write"
    ADMIN = "admin"


class ApiKey(Base):
    __tablename__ = "api_keys"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    tenant_id = Column(
        String(36),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = Column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    name = Column(String(100), nullable=False)
    prefix = Column(String(20), nullable=False)  # e.g., "nmd_live_4a7b1c3d"
    sha256_hash = Column(String(64), unique=True, index=True, nullable=False)
    scope = Column(
        Enum(ApiKeyScope, values_callable=lambda obj: [e.value for e in obj]),
        nullable=False,
        default=ApiKeyScope.READ,
    )
    is_active = Column(Boolean, nullable=False, default=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    last_used_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    # Relationships
    tenant = relationship("Tenant", back_populates="api_keys")
    created_by_user = relationship("User", back_populates="api_keys")

    __table_args__ = (
        Index("ix_api_keys_tenant_active", "tenant_id", "is_active"),
        Index("ix_api_keys_tenant_created", "tenant_id", "created_at"),
    )

    def is_expired(self) -> bool:
        if not self.expires_at:
            return False
        exp = self.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) > exp

    def __repr__(self) -> str:
        return f"<ApiKey id={self.id} prefix={self.prefix} scope={self.scope}>"
