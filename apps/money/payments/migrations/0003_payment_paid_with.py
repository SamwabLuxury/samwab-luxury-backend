from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("payments", "0002_payments_and_refunds")]

    operations = [
        migrations.AddField(
            model_name="payment",
            name="paid_with",
            field=models.CharField(
                blank=True,
                help_text='How the buyer paid, in words ("Visa", "Apple Pay"), once it succeeded.',
                max_length=40,
            ),
        ),
    ]
