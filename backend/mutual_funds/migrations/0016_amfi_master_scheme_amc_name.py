from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("mutual_funds", "0015_financial_precision_4dp"),
    ]

    operations = [
        migrations.AddField(
            model_name="amfimasterscheme",
            name="amc_name",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
    ]
