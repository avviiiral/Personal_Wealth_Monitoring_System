"""Restore legacy reconciliation columns without disturbing deployed schemas."""
from django.db import migrations, models


def add_missing_reconciliation_columns(apps, schema_editor):
    Reconciliation = apps.get_model(
        "corporate_actions", "CorporateActionReconciliation"
    )
    table_name = Reconciliation._meta.db_table
    connection = schema_editor.connection

    with connection.cursor() as cursor:
        existing_columns = {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, table_name
            )
        }

    fields = (
        models.CharField(max_length=64, blank=True, default=""),
        models.DateTimeField(null=True, blank=True),
    )
    names = ("proposal_fingerprint", "last_reconciled_at")

    for name, field in zip(names, fields):
        if name in existing_columns:
            continue
        field.set_attributes_from_name(name)
        schema_editor.add_field(Reconciliation, field)


class Migration(migrations.Migration):
    dependencies = [
        ("corporate_actions", "0004_restore_legacy_corporate_action_fields"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(
                    add_missing_reconciliation_columns,
                    reverse_code=migrations.RunPython.noop,
                ),
            ],
            state_operations=[
                migrations.AddField(
                    model_name="corporateactionreconciliation",
                    name="proposal_fingerprint",
                    field=models.CharField(
                        max_length=64, blank=True, default=""
                    ),
                ),
                migrations.AddField(
                    model_name="corporateactionreconciliation",
                    name="last_reconciled_at",
                    field=models.DateTimeField(null=True, blank=True),
                ),
            ],
        ),
    ]
