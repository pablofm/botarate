import datetime

import django.contrib.postgres.fields
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def cursos_existentes_son_del_curso_26_27(apps, schema_editor):
    """Hasta ahora todos los cursos eran anuales, y los que hay son los de este año."""
    apps.get_model('clases', 'Curso').objects.update(
        mes_inicio=datetime.date(2026, 9, 1), mes_fin=datetime.date(2027, 6, 1))


class Migration(migrations.Migration):
    """Distingue los cursos anuales, de un mes a otro, de los puntuales, que van en sesiones
    sueltas; y añade si el curso está finalizado y el nombre de quien lo da si es externo."""

    dependencies = [
        ('clases', '0009_matricula_exento_pago'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='Sesión',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('fecha', models.DateField(verbose_name='fecha')),
                ('hora_inicio', models.TimeField(verbose_name='hora de inicio')),
                ('hora_fin', models.TimeField(verbose_name='hora de fin')),
            ],
            options={
                'verbose_name': 'Sesión',
                'verbose_name_plural': 'Sesiones',
                'ordering': ['fecha', 'hora_inicio'],
            },
        ),
        migrations.AddField(
            model_name='curso',
            name='mes_fin',
            field=models.DateField(blank=True, help_text='Solo en los anuales: el último mes en que hay clase. Se guarda su día 1.', null=True, verbose_name='mes de fin'),
        ),
        migrations.AddField(
            model_name='curso',
            name='mes_inicio',
            field=models.DateField(blank=True, help_text='Solo en los anuales. Se guarda el día 1 del mes.', null=True, verbose_name='mes de inicio'),
        ),
        migrations.AddField(
            model_name='curso',
            name='tipo',
            field=models.CharField(choices=[('ANUAL', 'Anual'), ('PUNTUAL', 'Puntual')], default='ANUAL', help_text='El anual se da de un mes a otro, unos días fijos de la semana, y se paga por clase, mes, trimestre o año. El puntual se da en unas sesiones concretas y se paga de una vez.', max_length=7, verbose_name='tipo'),
        ),
        migrations.AddField(
            model_name='curso',
            name='finalizado',
            field=models.BooleanField(default=False, help_text='Márcalo cuando el curso se haya terminado o cancelado. No se borra nada: sus alumnas, clases y pagos se conservan, pero ya no se pueden iniciar clases ni sale en el aviso de pagos.', verbose_name='finalizado o cancelado'),
        ),
        migrations.AddField(
            model_name='curso',
            name='nombre_profesor_externo',
            field=models.CharField(blank=True, default='', help_text='Quién da el curso, cuando el profesor principal es «Profesor externo».', max_length=200, verbose_name='nombre del profesor externo'),
        ),
        migrations.AlterField(
            model_name='curso',
            name='días_semana',
            field=django.contrib.postgres.fields.ArrayField(base_field=models.PositiveSmallIntegerField(choices=[(1, 'Lunes'), (2, 'Martes'), (3, 'Miércoles'), (4, 'Jueves'), (5, 'Viernes'), (6, 'Sábado'), (7, 'Domingo')]), blank=True, help_text='Solo en los anuales: días en los que se imparte el curso', null=True, size=7, verbose_name='días de la semana'),
        ),
        migrations.AlterField(
            model_name='curso',
            name='hora_fin',
            field=models.TimeField(blank=True, help_text='Solo en los anuales.', null=True, verbose_name='hora de fin'),
        ),
        migrations.AlterField(
            model_name='curso',
            name='hora_inicio',
            field=models.TimeField(blank=True, help_text='Solo en los anuales.', null=True, verbose_name='hora de inicio'),
        ),
        migrations.RunPython(cursos_existentes_son_del_curso_26_27, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='curso',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('días_semana__isnull', False), ('hora_fin__isnull', False), ('hora_inicio__isnull', False), ('mes_fin__day', 1), ('mes_fin__gte', models.F('mes_inicio')), ('mes_fin__isnull', False), ('mes_inicio__day', 1), ('mes_inicio__isnull', False), ('tipo', 'ANUAL')), models.Q(('días_semana__isnull', True), ('hora_fin__isnull', True), ('hora_inicio__isnull', True), ('mes_fin__isnull', True), ('mes_inicio__isnull', True), ('tipo', 'PUNTUAL')), _connector='OR'), name='curso_campos_según_tipo'),
        ),
        migrations.AddField(
            model_name='sesión',
            name='curso',
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='sesiones', to='clases.curso', verbose_name='curso'),
        ),
        migrations.AddConstraint(
            model_name='sesión',
            constraint=models.CheckConstraint(condition=models.Q(('hora_fin__gt', models.F('hora_inicio'))), name='sesión_hora_fin_posterior_a_inicio'),
        ),
        migrations.AddConstraint(
            model_name='sesión',
            constraint=models.UniqueConstraint(fields=('curso', 'fecha', 'hora_inicio'), name='sesión_única_por_curso_y_hora', violation_error_message='Este curso ya tiene una sesión ese día a esa hora.'),
        ),
    ]
