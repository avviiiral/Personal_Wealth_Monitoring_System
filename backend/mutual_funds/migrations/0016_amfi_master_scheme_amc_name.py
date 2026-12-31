from django.db import migrations, models


def add_amc_name_column_if_missing(apps, schema_editor):
    """Add the column only when it is absent from the existing database.

    Some PWMS databases already have this column from a parallel branch.
    Keeping this migration conditional lets the feature branch reconcile
    Django's migration state without attempting to add the same column twice.
    """
    AMFIMasterScheme = apps.get_model("mutual_funds", "AMFIMasterScheme")
    table_name = AMFIMasterScheme._meta.db_table

    with schema_editor.connection.cursor() as cursor:
        columns = schema_editor.connection.introspection.get_table_description(
            cursor,
            table_name,
        )

    if any(column.name == "amc_name" for column in columns):
        return

    field = models.CharField(max_length=200, blank=True, default="")
    field.set_attributes_from_name("amc_name")
    schema_editor.add_field(AMFIMasterScheme, field)


class Migration(migrations.Migration):

    dependencies = [
        ("mutual_funds", "0015_financial_precision_4dp"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(
                    add_amc_name_column_if_missing,
                    migrations.RunPython.noop,
                ),
            ],
            state_operations=[
                migrations.AddField(
                    model_name="amfimasterscheme",
                    name="amc_name",
                    field=models.CharField(blank=True, default="", max_length=200),
                ),
            ],
        ),
    ]
