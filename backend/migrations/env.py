from alembic import context
from sqlalchemy import create_engine, pool
from app.config import Settings
from app.db import Base
from app import models  # noqa: F401
from app.weekly_reports import models as weekly_report_models  # noqa: F401

url = Settings().database_url
if context.is_offline_mode():
    context.configure(url=url, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
