"""One Notification per certificate (duplicates were merged in 0015)."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('certificates', '0015_alert_lifecycle'),
    ]

    operations = [
        migrations.AddConstraint(
            model_name='notification',
            constraint=models.UniqueConstraint(fields=('certificate',), name='unique_notification_per_certificate'),
        ),
    ]
