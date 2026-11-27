from decimal import Decimal

from django.db import migrations


def a_13_euros(apps, schema_editor):
    """Todas las camisetas, de cualquier corte y talla, se venden a 13 €."""
    apps.get_model('ventas', 'Camiseta').objects.update(precio_venta=Decimal('13.00'))


class Migration(migrations.Migration):

    dependencies = [
        ('ventas', '0007_camisetas_botarate'),
    ]

    operations = [
        migrations.RunPython(a_13_euros, migrations.RunPython.noop),
    ]
