from open_webui.env import OPEN_WEBUI_DIR, log, ENABLE_DB_MIGRATIONS


# Function to run the alembic migrations
def run_migrations():
    log.info("Running migrations")
    try:
        from alembic import command
        from alembic.config import Config

        alembic_cfg = Config(OPEN_WEBUI_DIR / "alembic.ini")

        # Set the script location dynamically
        migrations_path = OPEN_WEBUI_DIR / "migrations"
        alembic_cfg.set_main_option("script_location", str(migrations_path))

        command.upgrade(alembic_cfg, "head")
    except Exception as e:
        log.exception(f"Error running migrations: {e}")
        raise


def run_extra_migrations() -> None:
    """Deprecated compatibility entrypoint.

    The Alembic revision graph is the sole source of truth.  Older code used
    this function to stamp the database to unrelated revisions before running
    partial upgrades, which could move the version pointer backwards on every
    startup.  Keep the symbol for external callers, but make it deliberately
    inert; :func:`run_migrations` already upgrades to ``head``.
    """
    log.debug("run_extra_migrations is deprecated; Alembic head is authoritative")


if __name__ == "__main__":
    if ENABLE_DB_MIGRATIONS:
        run_migrations()
