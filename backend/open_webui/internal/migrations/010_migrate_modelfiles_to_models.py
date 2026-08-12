"""Retained migration identifier for databases that already applied migration 010."""

import peewee as pw
from peewee_migrate import Migrator


def migrate(migrator: Migrator, database: pw.Database, *, fake=False):
    pass


def rollback(migrator: Migrator, database: pw.Database, *, fake=False):
    pass
