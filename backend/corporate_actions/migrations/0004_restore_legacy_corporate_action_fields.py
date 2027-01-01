"""Restore legacy corporate-action fields while tolerating databases that already have them.

Some deployed databases applied historical 0004/0005 migrations that are no longer
present on the current branch. The columns must be represented in model state, but
must only be created when absent so existing data and schema are preserved.
"""
from django.db import migrations, models


def add_missing_legacy_columns(apps, schema_editor):
    CorporateAction = apps.get_model("corporate_actions", "CorporateAction")
    table_name = CorporateAction._meta.db_table
    connection = schema_editor.connection

    with connection.cursor() as cursor:
        existing_columns = {
            column.name
            for column in connection.introspection.get_table_description(cursor, table_name)
        }

    fields = (
        models.DecimalField(
            max_digits=20, decimal_places=8, null=True, blank=True,
        ),
        models.DecimalField(
            max_digits=12, decimal_places=8, null=True, blank=True,
        ),
        models.CharField(max_length=255, blank=True, default=""),
    )
    names = (
        "cash_in_lieu_price",
        "cost_allocation_ratio",
        "resulting_security_name",
    )
    for name, field in zip(names, fields):
        if name in existing_columns:
            continue
        field.set_attributes_from_name(name)
        schema_editor.add_field(CorporateAction, field)


class Migration(migrations.Migration):
    dependencies = [
        ("corporate_actions", "0003_user_approved_identity_fallback"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(
                    add_missing_legacy_columns,
                    reverse_code=migrations.RunPython.noop,
                ),
            ],
            state_operations=[
                migrations.AddField(
                    model_name="corporateaction",
                    name="cash_in_lieu_price",
                    field=models.DecimalField(
                        max_digits=20, decimal_places=8, null=True, blank=True,
                    ),
                ),
                migrations.AddField(
                    model_name="corporateaction",
                    name="cost_allocation_ratio",
                    field=models.DecimalField(
                        max_digits=12, decimal_places=8, null=True, blank=True,
                    ),
                ),
                migrations.AddField(
                    model_name="corporateaction",
                    name="resulting_security_name",
                    field=models.CharField(max_length=255, blank=True, default=""),
                ),
            ],
        ),
    ]
