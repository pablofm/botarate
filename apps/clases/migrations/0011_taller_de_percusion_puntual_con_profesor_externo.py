import datetime

from django.db import migrations

PROFESOR_EXTERNO_EMAIL = 'externo@externo.com'
TALLER = 'Taller de percusión y ritmo con señas'


def arreglar(apps, schema_editor):
    """El profesor externo vuelve a ser profesor, y el taller de percusión pasa a lo que es:
    un curso puntual, de una sesión, que da Drang y se paga de una vez."""
    User = apps.get_model('accounts', 'BotarateUser')
    Curso = apps.get_model('clases', 'Curso')
    Sesión = apps.get_model('clases', 'Sesión')
    Pago = apps.get_model('pagos', 'Pago')

    # Al pasar de los grupos a es_profesor se quedó sin marcar, y no salía para elegirlo.
    User.objects.filter(email=PROFESOR_EXTERNO_EMAIL).update(es_profesor=True)
    externo = User.objects.filter(email=PROFESOR_EXTERNO_EMAIL).first()

    curso = Curso.objects.filter(nombre=TALLER).first()
    if not curso:
        return
    fecha = datetime.date(2026, 11, 21)
    cambios = dict(tipo='PUNTUAL', mes_inicio=None, mes_fin=None, días_semana=None)
    if externo:
        cambios.update(profesor_principal=externo, nombre_profesor_externo='Drang')
    Sesión.objects.get_or_create(
        curso=curso, fecha=fecha, hora_inicio=curso.hora_inicio or datetime.time(9),
        defaults={'hora_fin': curso.hora_fin or datetime.time(15)})
    Curso.objects.filter(pk=curso.pk).update(hora_inicio=None, hora_fin=None, **cambios)
    Pago.objects.filter(curso=curso).update(modalidad='PUNTUAL', desde=fecha)


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0002_usuario_es_profesor_y_junta_directiva'),
        ('clases', '0010_cursos_anuales_y_puntuales'),
        ('pagos', '0003_pago_unico_de_cursos_puntuales'),
    ]

    operations = [
        migrations.RunPython(arreglar, migrations.RunPython.noop),
    ]
