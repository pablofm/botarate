from django.db import migrations, models


def a_pago_único(apps, schema_editor):
    """Los pagos de cursos puntuales registrados con otra modalidad pasan a pago único.

    Se registraron cuando el curso aún era anual, antes de que existieran los puntuales,
    y el aviso de pagos no los reconocía: solo cuenta el pago único.
    """
    Pago = apps.get_model('pagos', 'Pago')
    Sesión = apps.get_model('clases', 'Sesión')
    for pago in Pago.objects.filter(curso__tipo='PUNTUAL').exclude(modalidad='PUNTUAL'):
        primera = Sesión.objects.filter(curso=pago.curso_id).order_by('fecha').first()
        pago.modalidad = 'PUNTUAL'
        if primera:
            pago.desde = primera.fecha
        pago.save(update_fields=['modalidad', 'desde'])


class Migration(migrations.Migration):
    """El pago único de los cursos puntuales, y el arreglo de los que se pagaron de otra forma."""

    dependencies = [
        ('clases', '0010_cursos_anuales_y_puntuales'),
        ('pagos', '0002_recibo_enviado_y_desde_por_meses'),
    ]

    operations = [
        migrations.AlterField(
            model_name='pago',
            name='desde',
            field=models.DateField(help_text='Primer día que cubre el pago: el 1 del mes en que empieza, porque se paga por meses naturales; en una clase suelta, el día de la clase; en un curso puntual, su primer día.', verbose_name='desde'),
        ),
        migrations.AlterField(
            model_name='pago',
            name='modalidad',
            field=models.CharField(choices=[('CLASE', 'Una clase'), ('MENSUAL', 'Mensual'), ('TRIMESTRAL', 'Trimestral'), ('ANUAL', 'Anual'), ('PUNTUAL', 'Pago único')], max_length=10, verbose_name='modalidad'),
        ),
        migrations.RunPython(a_pago_único, migrations.RunPython.noop),
    ]
