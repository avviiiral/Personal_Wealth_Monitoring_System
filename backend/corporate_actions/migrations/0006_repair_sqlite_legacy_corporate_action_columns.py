"""Restore nullable legacy fields after SQLite's non-null field table remake.

Migration 0004 adds these nullable DecimalFields before a non-null CharField.
SQLite rebuilds the table for the CharField default. Because 0004 runs before
its state operations, that rebuild does not know about the nullable fields and
can omit them from the rebuilt table. At this migration the complete model
state includes all legacy fields, so the missing nullable columns can be added
with a normal ALTER TABLE operation without another table remake.
"""
from django.db import migrations


def restore_missing_legacy_numeric_columns(apps, schema_editor):
    CorporateAction = apps.get_model("corporate_actions", "CorporateAction")
    table_name = CorporateAction._meta.db_table
    connection = schema_editor.connection

    with connection.cursor() as cursor:
        existing_columns = {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, table_name
            )
        }

    for field_name in ("cash_in_lieu_price", "cost_allocation_ratio"):
        if field_name in existing_columns:
            continue

        # Both fields are nullable and have no default. SQLite can add them
        # directly without rebuilding the table or dropping sibling columns.
        schema_editor.add_field(
            CorporateAction,
            CorporateAction._meta.get_field(field_name),
        )
        existing_columns.add(field_name)


class Migration(migrations.Migration):
    dependencies = [
        ("corporate_actions", "0005_restore_legacy_reconciliation_fields"),
    ]

    operations = [
        migrations.RunPython(
            restore_missing_legacy_numeric_columns,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
