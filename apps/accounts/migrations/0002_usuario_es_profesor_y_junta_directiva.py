from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='botarateuser',
            name='junta_directiva',
            field=models.BooleanField(default=False, verbose_name='junta directiva'),
        ),
        migrations.AddField(
            model_name='botarateuser',
            name='es_profesor',
            field=models.BooleanField(default=False, verbose_name='es profesor'),
        ),
    ]
