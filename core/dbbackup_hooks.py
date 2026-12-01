"""Hooks that make ``dbrestore`` safe for dumps of any schema version.

mysqldump output only contains the tables that existed when the dump was
taken.  Restoring an older dump (e.g. from before multi-company support)
into a newer database therefore leaves newer tables behind, which then
collide when ``migrate`` runs ("Table already exists").

To make restore idempotent for any dump:

* ``pre_restore`` empties the database so the import always starts from
  a clean slate (the signal fires regardless of which connector the dump
  metadata names).
* ``post_restore`` runs ``migrate`` so the restore finishes with a fully
  migrated schema, including the company backfill for data written
  before multi-company support.
"""
from django.core.management import call_command
from django.db import connections
from django.db.utils import DEFAULT_DB_ALIAS

from dbbackup.signals import post_restore, pre_restore


def drop_all_tables(sender, database_name=None, **kwargs):
    connection = connections[database_name or DEFAULT_DB_ALIAS]
    if connection.vendor != "mysql":
        return
    with connection.cursor() as cursor:
        cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
        try:
            cursor.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = %s AND table_type = %s",
                [connection.settings_dict["NAME"], "BASE TABLE"],
            )
            tables = [row[0] for row in cursor.fetchall()]
            for table in tables:
                cursor.execute("DROP TABLE IF EXISTS `%s`" % table)
        finally:
            cursor.execute("SET FOREIGN_KEY_CHECKS = 1")


def migrate_after_restore(sender, database_name=None, **kwargs):
    call_command(
        "migrate",
        database=database_name or DEFAULT_DB_ALIAS,
        interactive=False,
        verbosity=1,
    )


pre_restore.connect(drop_all_tables, dispatch_uid="core.pre_restore_drop_all_tables")
post_restore.connect(migrate_after_restore, dispatch_uid="core.post_restore_migrate")
