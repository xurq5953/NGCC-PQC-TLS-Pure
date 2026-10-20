"""Generate the additive increment with Tortoise, using an isolated old database."""

from __future__ import annotations

import asyncio

from tests.business.pqc import fixtures


async def main():
    from tortoise import Tortoise
    from tortoise.migrations.autodetector import MigrationAutodetector

    await fixtures.open_test_database("experiment_migration_generation")
    try:
        detector = MigrationAutodetector(Tortoise.apps, fixtures._LAST_ORM_CONFIG["apps"])
        writers = await detector.changes()
        if len(writers) != 1:
            raise RuntimeError("Expected exactly one business migration")
        writer = writers[0]
        writer.name = "0003_experiment_settings"
        target = fixtures.ROOT / "app/business/pqc/business/migrations/0003_experiment_settings.py"
        if target.exists():
            raise RuntimeError("Refusing to overwrite an existing migration")
        target.write_text(writer.as_string(), encoding="utf-8")
        print(target.relative_to(fixtures.ROOT).as_posix())
        print([type(op).__name__ for op in writer.operations])
    finally:
        await fixtures.close_test_database()


if __name__ == "__main__":
    asyncio.run(main())
