from logging.config import fileConfig
from alembic import context
from app.core.config import get_settings
from app.database import Base
from app import models  # noqa: F401
config = context.config
if config.config_file_name: fileConfig(config.config_file_name)
target_metadata = Base.metadata
def run_migrations_online():
    from sqlalchemy import engine_from_config, pool
    configuration = {"sqlalchemy.url": get_settings().database_url}
    connectable = engine_from_config(configuration, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction(): context.run_migrations()
run_migrations_online()

