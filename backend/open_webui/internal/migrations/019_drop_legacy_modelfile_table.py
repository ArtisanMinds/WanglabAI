import peewee as pw
from peewee_migrate import Migrator


def migrate(migrator: Migrator, database: pw.Database, *, fake=False):
    migrator.sql('DROP TABLE IF EXISTS "modelfile"')


def rollback(migrator: Migrator, database: pw.Database, *, fake=False):
    pass
