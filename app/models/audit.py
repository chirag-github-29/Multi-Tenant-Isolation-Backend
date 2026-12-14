"""AuditLog and UsageEvent ORM models for telemetry and security tracing."""
from datetime import datetime, timezone
from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import relationship

from app.database import Base


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(
        String(36),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    actor_type = Column(String(20), nullable=False)  # "user", "api_key", "system"
    actor_id = Column(String(64), nullable=False)
    action = Column(String(100), nullable=False)      # e.g., "project:create", "key:revoke"
    resource_type = Column(String(50), nullable=False)
    resource_id = Column(String(64), nullable=False)
    details = Column(Text, nullable=True)
    ip_address = Column(String(45), nullable=True)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    # Relationships
    tenant = relationship("Tenant", back_populates="audit_logs")

    __table_args__ = (
        Index("ix_audit_logs_tenant_created", "tenant_id", "created_at"),
        Index("ix_audit_logs_tenant_action", "tenant_id", "action"),
    )

    def __repr__(self) -> str:
        return f"<AuditLog id={self.id} action={self.action} tenant_id={self.tenant_id}>"


class UsageEvent(Base):
    __tablename__ = "usage_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(
        String(36),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    endpoint = Column(String(255), nullable=False)
    method = Column(String(10), nullable=False)
    status_code = Column(Integer, nullable=False)
    response_time_ms = Column(Float, nullable=True)
    timestamp = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        index=True,
    )

    # Relationships
    tenant = relationship("Tenant", back_populates="usage_events")

    __table_args__ = (
        Index("ix_usage_events_tenant_timestamp", "tenant_id", "timestamp"),
        Index("ix_usage_events_tenant_endpoint", "tenant_id", "endpoint"),
    )

    def __repr__(self) -> str:
        return f"<UsageEvent tenant={self.tenant_id} {self.method} {self.endpoint} -> {self.status_code}>"
