from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("investments", "0110_temporal_security_identity"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="SecurityIdentifierRelationship",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("from_identifier", models.CharField(max_length=100)),
                ("to_identifier", models.CharField(max_length=100)),
                ("identifier_type", models.CharField(max_length=24, choices=[("ISIN", "ISIN"), ("NSE_SYMBOL", "NSE symbol"), ("BSE_SYMBOL", "BSE symbol"), ("DEPOSITORY_ISIN", "Depository ISIN")], default="ISIN")),
                ("relationship_type", models.CharField(max_length=32, choices=[("IDENTIFIER_CHANGE", "Identifier change"), ("FACE_VALUE_SUBDIVISION", "Face-value subdivision"), ("MERGER", "Merger"), ("DEMERGER", "Demerger"), ("SPIN_OFF", "Spin-off"), ("SECURITY_CONVERSION", "Security conversion"), ("NAME_CHANGE", "Name change")])),
                ("effective_date", models.DateField(blank=True, null=True)),
                ("conversion_numerator", models.DecimalField(blank=True, decimal_places=8, max_digits=20, null=True)),
                ("conversion_denominator", models.DecimalField(blank=True, decimal_places=8, max_digits=20, null=True)),
                ("review_status", models.CharField(max_length=16, choices=[("PENDING", "Pending review"), ("VERIFIED", "Verified"), ("REJECTED", "Rejected"), ("CONFLICT", "Conflict")], default="PENDING")),
                ("source", models.CharField(max_length=80)),
                ("source_reference", models.URLField(max_length=1500)),
                ("source_document_hash", models.CharField(blank=True, default="", max_length=64)),
                ("evidence", models.JSONField(blank=True, default=dict)),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("asset", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="identifier_relationships", to="investments.asset")),
                ("reviewed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="reviewed_identifier_relationships", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["-effective_date", "id"],
                "indexes": [
                    models.Index(fields=["from_identifier", "to_identifier"], name="sec_ident_rel_pair_idx"),
                    models.Index(fields=["review_status", "effective_date"], name="sec_ident_rel_review_idx"),
                ],
            },
        ),
        migrations.AddConstraint(
            model_name="securityidentifierrelationship",
            constraint=models.UniqueConstraint(fields=("asset", "identifier_type", "from_identifier", "to_identifier", "relationship_type", "effective_date"), name="sec_ident_rel_edge_uniq"),
        ),
        migrations.AddConstraint(
            model_name="securityidentifierrelationship",
            constraint=models.CheckConstraint(condition=~models.Q(from_identifier=models.F("to_identifier")), name="sec_ident_rel_distinct_ids"),
        ),
        migrations.AddConstraint(
            model_name="securityidentifierrelationship",
            constraint=models.CheckConstraint(condition=(models.Q(conversion_numerator__isnull=True, conversion_denominator__isnull=True) | models.Q(conversion_numerator__gt=0, conversion_denominator__gt=0)), name="sec_ident_rel_positive_ratio"),
        ),
    ]
