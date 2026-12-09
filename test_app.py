import asyncio
from collections.abc import AsyncIterator, Iterator
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app import AssetDB, Base, DepartmentDB, EmployeeDB, app, get_db

HEADERS = {"X-Project-Id": "1"}


@pytest.fixture(scope="module")
def session_factory() -> Iterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def seed() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with factory() as session:
            session.add_all(
                [
                    DepartmentDB(id=1, project_id=1, name="Legacy Platform"),
                    DepartmentDB(id=2, project_id=1, name="Core Engineering"),
                    DepartmentDB(id=3, project_id=2, name="External Ops"),
                    EmployeeDB(id=1, project_id=1, full_name="Ada Lovelace", department_id=1),
                    EmployeeDB(id=2, project_id=1, full_name="Alan Turing", department_id=1),
                    AssetDB(id=1, project_id=1, title="Standing desk", department_id=1),
                    AssetDB(id=2, project_id=1, title="Laptop dock", department_id=1),
                ]
            )
            await session.commit()

    asyncio.run(seed())
    yield factory
    asyncio.run(engine.dispose())


@pytest.fixture(scope="module")
def client(session_factory: async_sessionmaker[AsyncSession]) -> Iterator[TestClient]:
    async def override_db() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def test_merge_departments(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.httpx.post", lambda *args, **kwargs: MagicMock(status_code=200))
    response = client.post(
        "/departments/merge",
        headers=HEADERS,
        json={"source_id": 1, "target_id": 2},
    )
    assert response.status_code == 200
    assert "completed" in response.text


def test_source_department_deleted(client: TestClient) -> None:
    response = client.get("/departments/1", headers=HEADERS)
    assert response.status_code == 404


def test_target_department_has_reassigned_records(client: TestClient) -> None:
    response = client.get("/departments/2", headers=HEADERS)
    assert response.status_code == 200
    body = response.json()
    assert body["employees_count"] == 2
    assert body["assets_count"] == 2


def test_merge_missing_source(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.httpx.post", lambda *args, **kwargs: MagicMock(status_code=200))
    response = client.post(
        "/departments/merge",
        headers=HEADERS,
        json={"source_id": 1, "target_id": 2},
    )
    assert response.status_code == 404
