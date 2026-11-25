"""Authentication and route work must share one database transaction."""

import pytest
from sqlalchemy import create_engine

from conftest import login


@pytest.mark.parametrize("endpoint", [
    "business-matters",
    "mail-attachment-routes",
    "position-import-jobs",
    "position-changes",
])
def test_authenticated_request_uses_one_connection(env, endpoint):
    app, client, ids = env
    if app.state.engine.dialect.name != "sqlite":
        pytest.skip("local SQLite connection lifecycle regression")
    login(client)
    engine = create_engine(
        app.state.settings.database_url,
        connect_args={"check_same_thread": False},
        pool_size=1,
        max_overflow=0,
        pool_timeout=0.1,
    )
    app.state.factory.configure(bind=engine)
    try:
        for _ in range(3):
            response = client.get(f"/api/managers/{ids['a']}/{endpoint}")
            assert response.status_code == 200, response.text
            assert engine.pool.checkedout() == 0
        # Permission failures must release the same connection too.
        assert client.get(f"/api/managers/{ids['c']}/{endpoint}").status_code == 403
        assert engine.pool.checkedout() == 0
    finally:
        app.state.factory.configure(bind=app.state.engine)
        engine.dispose()
