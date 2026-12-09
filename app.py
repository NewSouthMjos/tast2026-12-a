import os
from collections.abc import AsyncIterator

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import ForeignKey, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

WEBHOOK_URL = os.environ.get("WEBHOOK_URL", "http://search-index.internal")
DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql+asyncpg://hrm:hrm@localhost:5432/hrm",
)

_session_factory: async_sessionmaker[AsyncSession] | None = None


def _sessions() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        engine = create_async_engine(DATABASE_URL)
        _session_factory = async_sessionmaker(engine, expire_on_commit=False)
    return _session_factory


class Base(DeclarativeBase):
    pass


class DepartmentDB(Base):
    __tablename__ = "departments"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int]
    name: Mapped[str]


class EmployeeDB(Base):
    __tablename__ = "employees"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int]
    full_name: Mapped[str]
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))


class AssetDB(Base):
    __tablename__ = "assets"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int]
    title: Mapped[str]
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))


class DepartmentView(BaseModel):
    id: int
    project_id: int
    name: str
    employees_count: int
    assets_count: int


class MergeBody(BaseModel):
    source_id: int
    target_id: int


app = FastAPI(title="HRM departments")


async def get_db() -> AsyncIterator[AsyncSession]:
    async with _sessions()() as session:
        yield session


async def _rows[Linked: (EmployeeDB, AssetDB)](
    session: AsyncSession, model: type[Linked], department_id: int
) -> list[Linked]:
    result = await session.execute(select(model).where(model.department_id == department_id))
    return list(result.scalars().all())


@app.get("/departments/{department_id}")
async def get_department(
    department_id: int,
    project_id: int = Header(..., alias="X-Project-Id"),
    session: AsyncSession = Depends(get_db),
) -> DepartmentView:
    department = await session.get(DepartmentDB, department_id)
    if department is None:
        raise HTTPException(status_code=404, detail="Department not found")
    employees = await _rows(session, EmployeeDB, department.id)
    assets = await _rows(session, AssetDB, department.id)
    return DepartmentView(
        id=department.id,
        project_id=project_id,
        name=department.name,
        employees_count=len(employees),
        assets_count=len(assets),
    )


@app.post("/departments/merge")
async def merge_departments(
    body: MergeBody,
    project_id: int = Header(..., alias="X-Project-Id"),
    session: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    source = await session.get(DepartmentDB, body.source_id)
    target = await session.get(DepartmentDB, body.target_id)
    if source is None or target is None:
        raise HTTPException(status_code=404, detail="Department not found")

    async def events() -> AsyncIterator[str]:
        try:
            for employee in await _rows(session, EmployeeDB, source.id):
                employee.department_id = target.id
            await session.commit()
            yield "data: employees_reassigned\n\n"

            for asset in await _rows(session, AssetDB, source.id):
                asset.department_id = target.id
            await session.commit()
            yield "data: assets_reassigned\n\n"

            httpx.post(
                f"{WEBHOOK_URL}/reindex",
                json={
                    "project_id": project_id,
                    "source_id": source.id,
                    "target_id": target.id,
                    "name": target.name,
                },
            )
            yield "data: webhook_notified\n\n"

            await session.delete(source)
            await session.commit()
            yield "data: completed\n\n"
        except Exception:
            await session.rollback()
            yield "data: failed\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")
