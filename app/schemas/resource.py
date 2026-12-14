"""Pydantic schemas for Projects, Tasks, and Pagination."""
from datetime import datetime
from enum import Enum
from math import ceil
from typing import Generic, List, Optional, TypeVar
from pydantic import BaseModel, ConfigDict, Field, field_validator

T = TypeVar("T")


def _strip_or_none(v):
    """Shared strip helper used by both Project and Task text-field validators."""
    if isinstance(v, str):
        v = v.strip()
    return v


class PaginationParams(BaseModel):
    page: int = Field(default=1, ge=1, description="Page number starting from 1")
    limit: int = Field(default=10, ge=1, le=100, description="Items per page")

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.limit


class Page(BaseModel, Generic[T]):
    items: List[T]
    total: int
    page: int
    limit: int
    total_pages: int
    has_next: bool
    has_prev: bool

    @classmethod
    def build(cls, items: List[T], total: int, params: PaginationParams) -> "Page[T]":
        total_pages = ceil(total / params.limit) if total > 0 else 0
        return cls(
            items=items,
            total=total,
            page=params.page,
            limit=params.limit,
            total_pages=total_pages,
            has_next=params.page < total_pages,
            has_prev=params.page > 1,
        )


class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120, description="Project name")
    description: Optional[str] = Field(default=None, max_length=1000)
    status: Optional[str] = Field(default="in_progress")

    @field_validator("name", "description", mode="before")
    @classmethod
    def strip_text(cls, v):
        return _strip_or_none(v)


class ProjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=1000)
    status: Optional[str] = Field(default=None)

    @field_validator("name", "description", mode="before")
    @classmethod
    def strip_text(cls, v):
        return _strip_or_none(v)


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    tenant_id: str
    name: str
    description: Optional[str] = None
    status: str = "in_progress"
    created_at: datetime
    updated_at: datetime
    created_by_user_id: Optional[str] = None
    updated_by_user_id: Optional[str] = None
    updated_by_actor_type: Optional[str] = None
    updated_by_actor_id: Optional[str] = None


class TaskStatus(str, Enum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    DONE = "done"


class TaskPriority(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class TaskCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(default=None, max_length=2000)
    status: TaskStatus = Field(default=TaskStatus.TODO)
    priority: TaskPriority = Field(default=TaskPriority.MEDIUM)
    assignee_user_id: Optional[str] = None
    due_date: Optional[datetime] = None

    @field_validator("title", "description", mode="before")
    @classmethod
    def strip_text(cls, v):
        return _strip_or_none(v)


class TaskUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=255)
    description: Optional[str] = Field(default=None, max_length=2000)
    status: Optional[TaskStatus] = None
    priority: Optional[TaskPriority] = None
    assignee_user_id: Optional[str] = None
    due_date: Optional[datetime] = None
    clear_assignee: bool = False
    clear_due_date: bool = False

    @field_validator("title", "description", mode="before")
    @classmethod
    def strip_text(cls, v):
        return _strip_or_none(v)


class TaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    tenant_id: str
    project_id: Optional[int] = None
    title: str
    description: Optional[str] = None
    status: str
    priority: str
    assignee_user_id: Optional[str] = None
    due_date: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    created_by_user_id: Optional[str] = None
    updated_by_user_id: Optional[str] = None
    updated_by_actor_type: Optional[str] = None
    updated_by_actor_id: Optional[str] = None


class ActivityItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    action: str
    actor_type: str
    actor_name: str
    details: Optional[str] = None
    created_at: datetime


class ActivityPage(BaseModel):
    items: List[ActivityItem]
    total: int
    limit: int
    offset: int
    has_more: bool


class UsageSummaryItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    endpoint: str
    method: str
    total_calls: int
    error_calls: int
    avg_latency_ms: float


class UsageReport(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    tenant_id: str
    period: str
    period_start: str
    period_end: str
    total_requests: int
    endpoints: List[UsageSummaryItem]


class QuotaStatus(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    tenant_id: str
    tier: str
    current_usage: int
    quota_limit: int
    usage_percentage: float
    rate_limit_per_min: int
    remaining_quota: int
