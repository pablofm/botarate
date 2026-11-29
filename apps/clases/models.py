import datetime

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.db import models
from django.utils.formats import date_format

from apps.socios.models import Socio


class DíaSemana(models.IntegerChoices):
    LUNES = 1, 'Lunes'
    MARTES = 2, 'Martes'
    MIÉRCOLES = 3, 'Miércoles'
    JUEVES = 4, 'Jueves'
    VIERNES = 5, 'Viernes'
    SÁBADO = 6, 'Sábado'
    DOMINGO = 7, 'Domingo'


class TipoCurso(models.TextChoices):
    ANUAL = 'ANUAL', 'Anual'
    PUNTUAL = 'PUNTUAL', 'Puntual'


# Lo que pide cada tipo de curso: el anual va de un mes a otro, unos días de la semana
# y a una hora fija; el puntual, en sus sesiones, cada una con su fecha y su horario.
CAMPOS_ANUAL = ('mes_inicio', 'mes_fin', 'días_semana', 'hora_inicio', 'hora_fin')


# La cuenta comodín para los cursos que da alguien de fuera sin cuenta propia: con ella
# como profesor principal, el nombre de quien da el curso se escribe en el propio curso.
PROFESOR_EXTERNO_EMAIL = 'externo@externo.com'

# «septiembre de 2026»
FORMATO_MES = r'F \d\e Y'


def último_día_del_mes(fecha):
    siguiente = (fecha.replace(day=1) + datetime.timedelta(days=31)).replace(day=1)
    return siguiente - datetime.timedelta(days=1)


class CursoQuerySet(models.QuerySet):
    def gestionables_por(self, usuario):
        """Cursos que este usuario puede dar y gestionar.

        La junta directiva, todos; el resto, aquellos de los que son profesor
        principal o sustituto.
        """
        if usuario.junta_directiva:
            return self
        return self.filter(
            models.Q(profesor_principal=usuario) | models.Q(profesores_sustitutos=usuario)
        ).distinct()


class Curso(models.Model):
    nombre = models.CharField(max_length=200)
    tipo = models.CharField(
        'tipo', max_length=7, choices=TipoCurso, default=TipoCurso.ANUAL,
        help_text='El anual se da de un mes a otro, unos días fijos de la semana, y se paga '
                  'por clase, mes, trimestre o año. El puntual se da en unas sesiones '
                  'concretas y se paga de una vez.')
    mes_inicio = models.DateField(
        'mes de inicio', null=True, blank=True,
        help_text='Solo en los anuales. Se guarda el día 1 del mes.')
    mes_fin = models.DateField(
        'mes de fin', null=True, blank=True,
        help_text='Solo en los anuales: el último mes en que hay clase. Se guarda su día 1.')
    días_semana = ArrayField(
        models.PositiveSmallIntegerField(choices=DíaSemana),
        size=7,
        null=True,
        blank=True,
        verbose_name='días de la semana',
        help_text='Solo en los anuales: días en los que se imparte el curso')
    hora_inicio = models.TimeField('hora de inicio', null=True, blank=True, help_text='Solo en los anuales.')
    hora_fin = models.TimeField('hora de fin', null=True, blank=True, help_text='Solo en los anuales.')
    finalizado = models.BooleanField(
        'finalizado o cancelado', default=False,
        help_text='Márcalo cuando el curso se haya terminado o cancelado. No se borra nada: '
                  'sus alumnas, clases y pagos se conservan, pero ya no se pueden iniciar '
                  'clases ni sale en el aviso de pagos.')
    profesor_principal = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='cursos_impartidos',
        verbose_name='profesor principal')
    nombre_profesor_externo = models.CharField(
        'nombre del profesor externo', max_length=200, blank=True, default='',
        help_text='Quién da el curso, cuando el profesor principal es «Profesor externo».')
    profesores_sustitutos = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name='cursos_sustituidos',
        verbose_name='profesores sustitutos',
        help_text='Además del principal, quienes pueden dar este curso')

    # Cómo se reparten los ingresos del curso. Vacíos en los cursos de antes de que existieran;
    # el formulario los pide siempre, así que se rellenan al editarlos.
    porcentaje_botarate = models.PositiveSmallIntegerField(
        'porcentaje Botarate', null=True, blank=True, validators=[MaxValueValidator(100)],
        help_text='La parte de los ingresos del curso que se queda Botarate.')
    porcentaje_profesor = models.PositiveSmallIntegerField(
        'porcentaje profesor', null=True, blank=True, validators=[MaxValueValidator(100)],
        help_text='La parte de los ingresos del curso que va para el profesor.')

    objects = CursoQuerySet.as_manager()

    def gestionable_por(self, usuario):
        return (usuario.junta_directiva
                or self.profesor_principal_id == usuario.pk
                or self.profesores_sustitutos.filter(pk=usuario.pk).exists())

    @property
    def profesorado(self):
        return [self.profesor_principal, *self.profesores_sustitutos.all()]

    @property
    def tiene_profesor_externo(self):
        return bool(self.profesor_principal_id) and self.profesor_principal.email == PROFESOR_EXTERNO_EMAIL

    @property
    def profesor_display(self):
        """Quién da el curso: con el profesor externo, el nombre escrito en el curso."""
        if self.tiene_profesor_externo and self.nombre_profesor_externo:
            return self.nombre_profesor_externo
        return str(self.profesor_principal)

    @property
    def estado_display(self):
        return 'Finalizado/cancelado' if self.finalizado else 'En curso'

    @property
    def es_puntual(self):
        return self.tipo == TipoCurso.PUNTUAL

    @property
    def días_semana_display(self):
        return ', '.join(DíaSemana(día).label for día in sorted(self.días_semana or []))

    @property
    def primer_día(self):
        """El primer día de curso; en un puntual sin sesiones aún, ninguno."""
        if self.es_puntual:
            return min((sesión.fecha for sesión in self.sesiones.all()), default=None)
        return self.mes_inicio

    @property
    def último_día(self):
        if self.es_puntual:
            return max((sesión.fecha for sesión in self.sesiones.all()), default=None)
        return self.mes_fin and último_día_del_mes(self.mes_fin)

    @property
    def periodo_display(self):
        if self.es_puntual:
            primero, último = self.primer_día, self.último_día
            if not primero:
                return 'Sin sesiones'
            if primero == último:
                return f'El {primero:%d/%m/%Y}'
            return f'Del {primero:%d/%m/%Y} al {último:%d/%m/%Y}'
        if not (self.mes_inicio and self.mes_fin):
            return 'Sin meses'
        return f'De {date_format(self.mes_inicio, FORMATO_MES)} a {date_format(self.mes_fin, FORMATO_MES)}'

    @property
    def horario_display(self):
        if self.es_puntual:
            return ', '.join(map(str, self.sesiones.all())) or 'Sin sesiones'
        # Un anual a medio rellenar, en un formulario con errores, aún no tiene horas.
        if not (self.hora_inicio and self.hora_fin):
            return self.días_semana_display
        return f'{self.días_semana_display}, de {self.hora_inicio:%H:%M} a {self.hora_fin:%H:%M}'

    def se_imparte_el(self, fecha):
        if self.es_puntual:
            return any(sesión.fecha == fecha for sesión in self.sesiones.all())
        return self.primer_día <= fecha <= self.último_día and fecha.isoweekday() in self.días_semana

    def clean(self):
        super().clean()
        if not self.tiene_profesor_externo:
            self.nombre_profesor_externo = ''
        elif not self.nombre_profesor_externo.strip():
            raise ValidationError({'nombre_profesor_externo': 'Escribe quién da el curso.'})
        if self.es_puntual:
            # Lo del anual sobra: se vacía en vez de dar error por haberlo rellenado.
            for campo in CAMPOS_ANUAL:
                setattr(self, campo, None)
            return
        errores = {campo: 'Los cursos anuales lo necesitan.'
                   for campo in CAMPOS_ANUAL if getattr(self, campo) in (None, [])}
        if self.mes_inicio:
            self.mes_inicio = self.mes_inicio.replace(day=1)
        if self.mes_fin:
            self.mes_fin = self.mes_fin.replace(day=1)
        if self.mes_inicio and self.mes_fin and self.mes_fin < self.mes_inicio:
            errores['mes_fin'] = 'Ha de ser el mismo mes de inicio o uno posterior.'
        if self.hora_inicio and self.hora_fin and self.hora_fin <= self.hora_inicio:
            errores['hora_fin'] = 'Ha de ser posterior a la hora de inicio.'
        if errores:
            raise ValidationError(errores)

    def __str__(self):
        if self.es_puntual:
            return f'{self.nombre} (puntual)'
        if not self.hora_inicio:
            return self.nombre
        return f'{self.nombre} ({self.días_semana_display} {self.hora_inicio:%H:%M})'

    class Meta:
        verbose_name = 'Curso'
        verbose_name_plural = 'Cursos'
        ordering = ['días_semana', 'hora_inicio', 'nombre']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(hora_fin__gt=models.F('hora_inicio')),
                name='curso_hora_fin_posterior_a_inicio'),
            models.CheckConstraint(
                condition=(
                    models.Q(porcentaje_botarate__isnull=True, porcentaje_profesor__isnull=True)
                    | models.Q(porcentaje_botarate=100 - models.F('porcentaje_profesor'))),
                name='curso_porcentajes_suman_100',
                violation_error_message='El porcentaje de Botarate y el del profesor tienen que sumar 100.'),
            models.CheckConstraint(
                condition=(
                    # Explícito que no son nulos: con un nulo, el CHECK no falla, sale «desconocido».
                    models.Q(tipo=TipoCurso.ANUAL,
                             mes_inicio__isnull=False, mes_fin__isnull=False,
                             mes_inicio__day=1, mes_fin__day=1, mes_fin__gte=models.F('mes_inicio'),
                             días_semana__isnull=False, hora_inicio__isnull=False, hora_fin__isnull=False)
                    | models.Q(tipo=TipoCurso.PUNTUAL,
                               mes_inicio__isnull=True, mes_fin__isnull=True,
                               días_semana__isnull=True, hora_inicio__isnull=True, hora_fin__isnull=True)),
                name='curso_campos_según_tipo'),
        ]


class Sesión(models.Model):
    curso = models.ForeignKey(Curso, on_delete=models.CASCADE, related_name='sesiones', verbose_name='curso')
    fecha = models.DateField('fecha')
    hora_inicio = models.TimeField('hora de inicio')
    hora_fin = models.TimeField('hora de fin')

    def clean(self):
        super().clean()
        if self.curso_id and not self.curso.es_puntual:
            raise ValidationError('Solo los cursos puntuales tienen sesiones.')
        if self.hora_inicio and self.hora_fin and self.hora_fin <= self.hora_inicio:
            raise ValidationError({'hora_fin': 'Ha de ser posterior a la hora de inicio.'})

    def __str__(self):
        return f'{date_format(self.fecha, "D d/m")} de {self.hora_inicio:%H:%M} a {self.hora_fin:%H:%M}'

    class Meta:
        verbose_name = 'Sesión'
        verbose_name_plural = 'Sesiones'
        ordering = ['fecha', 'hora_inicio']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(hora_fin__gt=models.F('hora_inicio')),
                name='sesión_hora_fin_posterior_a_inicio'),
            models.UniqueConstraint(
                fields=['curso', 'fecha', 'hora_inicio'],
                name='sesión_única_por_curso_y_hora',
                violation_error_message='Este curso ya tiene una sesión ese día a esa hora.'),
        ]


class Alumno(models.Model):
    socio = models.OneToOneField(
        Socio,
        on_delete=models.PROTECT,
        related_name='alumno',
        verbose_name='socio')
    cursos = models.ManyToManyField(Curso, through='Matrícula', related_name='alumnos', verbose_name='cursos')

    def __str__(self):
        return str(self.socio)

    class Meta:
        verbose_name = 'Alumno'
        verbose_name_plural = 'Alumnos'
        ordering = ['socio__nombre']


class Matrícula(models.Model):
    alumno = models.ForeignKey(Alumno, on_delete=models.CASCADE, related_name='matrículas', verbose_name='alumna')
    curso = models.ForeignKey(Curso, on_delete=models.CASCADE, related_name='matrículas', verbose_name='curso')
    exento_pago = models.BooleanField(
        'exenta de pago', default=False,
        help_text='No paga este curso, así que no sale en el aviso de pagos pendientes.')

    def __str__(self):
        return f'{self.alumno} — {self.curso.nombre}'

    class Meta:
        db_table = 'clases_alumno_cursos'
        verbose_name = 'Matrícula'
        verbose_name_plural = 'Matrículas'
        unique_together = [('alumno', 'curso')]


class Clase(models.Model):
    curso = models.ForeignKey(Curso, on_delete=models.CASCADE, related_name='clases')
    profesor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='clases_impartidas',
        verbose_name='profesor')
    inicio = models.DateTimeField('hora de inicio')
    fin = models.DateTimeField('Fin de la clase', null=True, blank=True)
    asistentes = models.ManyToManyField(Alumno, blank=True, related_name='clases_asistidas')
    reporte = models.TextField(null=True, blank=True, help_text='Indica aquí cualquier cosa extraordinaria que haya pasado en clase')

    @property
    def está_abierta(self):
        return self.fin is None

    def eliminable_por(self, usuario):
        """Una clase terminada solo la puede borrar la junta directiva, nunca el profesorado."""
        return not self.está_abierta and usuario.junta_directiva

    @property
    def duración_display(self):
        if self.está_abierta:
            return ''
        horas, minutos = divmod(int((self.fin - self.inicio).total_seconds() // 60), 60)
        return f'{horas} h {minutos:02d} min' if horas else f'{minutos} min'

    def __str__(self):
        return f'{self.curso.nombre} — {self.inicio}'

    class Meta:
        verbose_name = 'Clase'
        verbose_name_plural = 'Clases'
        ordering = ['-inicio']
        constraints = [
            models.UniqueConstraint(
                fields=['profesor'],
                condition=models.Q(fin__isnull=True),
                name='una_clase_abierta_por_profesor',
                violation_error_message='Este profesor ya tiene una clase empezada sin terminar.'),
        ]
