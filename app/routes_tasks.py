from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_tenant
from app.models import Tenant, Task

router = APIRouter()


class TaskCreate(BaseModel):
    title: str

class TaskOut(BaseModel):
    id: int
    title: str
    done: bool

    model_config = ConfigDict(from_attributes=True)


@router.post("/tasks", response_model=TaskOut)
def create_task(
    payload: TaskCreate,
    tenant: Tenant = Depends(get_current_tenant),
    db: Session = Depends(get_db),
):
    task = Task(tenant_id=tenant.id, title=payload.title)
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


@router.get("/tasks", response_model=list[TaskOut])
def list_tasks(
    tenant: Tenant = Depends(get_current_tenant),
    db: Session = Depends(get_db),
):
    # The one line that matters most in this entire project:
    # every query is filtered by the tenant resolved from the API key,
    # never from anything the client claims in the request itself.
    tasks = db.query(Task).filter(Task.tenant_id == tenant.id).all()
    return tasks