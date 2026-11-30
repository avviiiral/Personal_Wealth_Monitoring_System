from django.db import migrations, models


def add_resulting_security_name_if_missing(apps, schema_editor):
    CorporateAction = apps.get_model("corporate_actions", "CorporateAction")
    table_name = CorporateAction._meta.db_table

    with schema_editor.connection.cursor() as cursor:
        columns = schema_editor.connection.introspection.get_table_description(
            cursor,
            table_name,
        )

    if any(column.name == "resulting_security_name" for column in columns):
        return

    field = models.CharField(max_length=255, blank=True, default="")
    field.set_attributes_from_name("resulting_security_name")
    schema_editor.add_field(CorporateAction, field)


class Migration(migrations.Migration):

    dependencies = [
        ("corporate_actions", "0003_user_approved_identity_fallback"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(
                    add_resulting_security_name_if_missing,
                    migrations.RunPython.noop,
                ),
            ],
            state_operations=[
                migrations.AddField(
                    model_name="corporateaction",
                    name="resulting_security_name",
                    field=models.CharField(blank=True, default="", max_length=255),
                ),
            ],
        ),
    ]
