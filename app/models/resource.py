"""Project and Task ORM models with soft-deletion and composite multi-tenant indexes."""
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import declared_attr, relationship

from app.database import Base


class SoftDeleteMixin:
    """Reusable mixin for soft-deletion support."""

    @declared_attr
    def is_deleted(cls):  # noqa: N805
        return Column(Boolean, nullable=False, default=False, index=True)

    @declared_attr
    def deleted_at(cls):  # noqa: N805
        return Column(DateTime(timezone=True), nullable=True)

    def soft_delete(self) -> None:
        """Mark record as deleted with timestamp."""
        self.is_deleted = True
        self.deleted_at = datetime.now(timezone.utc)

    def restore(self) -> None:
        """Restore soft-deleted record."""
        self.is_deleted = False
        self.deleted_at = None


class Project(Base, SoftDeleteMixin):
    __tablename__ = "projects"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(
        String(36),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name = Column(String(120), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(50), nullable=False, default="in_progress")  # in_progress, done
    created_by_user_id = Column(String(36), nullable=True)
    updated_by_user_id = Column(String(36), nullable=True)
    updated_by_actor_type = Column(String(20), nullable=True)  # "user", "api_key"
    updated_by_actor_id = Column(String(64), nullable=True)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    # Relationships
    tenant = relationship("Tenant", back_populates="projects")
    tasks = relationship("Task", back_populates="project", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_projects_tenant_deleted", "tenant_id", "is_deleted"),
        Index("ix_projects_tenant_created", "tenant_id", "created_at"),
        Index("ix_projects_tenant_name", "tenant_id", "name"),
    )

    def __repr__(self) -> str:
        return f"<Project id={self.id} name={self.name} tenant_id={self.tenant_id}>"


class ProjectMember(Base):
    __tablename__ = "project_members"
    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(String(36), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String(36), nullable=False, index=True)

    __table_args__ = (
        # Prevents the same user from being inserted as a member of the same
        # project more than once (e.g. under a double-submitted request),
        # which would otherwise silently corrupt membership-count queries.
        UniqueConstraint("project_id", "user_id", name="uq_project_member"),
    )


class Task(Base, SoftDeleteMixin):
    __tablename__ = "tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(
        String(36),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    title = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(50), nullable=False, default="todo")  # todo, in_progress, done
    priority = Column(String(20), nullable=False, default="medium")  # low, medium, high
    assignee_user_id = Column(String(36), nullable=True, index=True)
    due_date = Column(DateTime(timezone=True), nullable=True)
    created_by_user_id = Column(String(36), nullable=True)
    updated_by_user_id = Column(String(36), nullable=True)
    updated_by_actor_type = Column(String(20), nullable=True)  # "user", "api_key"
    updated_by_actor_id = Column(String(64), nullable=True)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )

    # Relationships
    tenant = relationship("Tenant", back_populates="tasks")
    project = relationship("Project", back_populates="tasks")

    __table_args__ = (
        Index("ix_tasks_tenant_project_deleted", "tenant_id", "project_id", "is_deleted"),
        Index("ix_tasks_tenant_deleted", "tenant_id", "is_deleted"),
        Index("ix_tasks_tenant_status", "tenant_id", "status"),
        Index("ix_tasks_tenant_assignee", "tenant_id", "assignee_user_id"),
        Index("ix_tasks_tenant_due_date", "tenant_id", "due_date"),
        # Backs the title/description search filter in services/tasks.py.
        # A leading-wildcard ILIKE can't use a normal B-tree index, so search
        # uses MySQL's FULLTEXT MATCH/AGAINST instead when available (falls
        # back to ILIKE on SQLite, e.g. in tests, where FULLTEXT doesn't
        # exist). MySQL only creates this index for the InnoDB/MyISAM
        # engines used here; SQLAlchemy silently skips mysql_prefix on other
        # dialects so this table_args entry is a no-op on SQLite.
        Index("ix_tasks_fulltext_search", "title", "description", mysql_prefix="FULLTEXT"),
    )

    def __repr__(self) -> str:
        return f"<Task id={self.id} title={self.title} status={self.status} project_id={self.project_id}>"
