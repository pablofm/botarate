import datetime
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from apps.clases.models import Alumno, Curso


class Modalidad(models.TextChoices):
    CLASE = 'CLASE', 'Una clase'
    MENSUAL = 'MENSUAL', 'Mensual'
    TRIMESTRAL = 'TRIMESTRAL', 'Trimestral'
    ANUAL = 'ANUAL', 'Anual'
    PUNTUAL = 'PUNTUAL', 'Pago único'


# Lo que se puede pagar en cada tipo de curso: el puntual se paga entero, de una vez.
MODALIDADES_ANUAL = {Modalidad.CLASE, Modalidad.MENSUAL, Modalidad.TRIMESTRAL, Modalidad.ANUAL}
MODALIDADES_PUNTUAL = {Modalidad.PUNTUAL}

# Meses que cubre cada modalidad; la clase suelta cubre solo el día de la clase, y el
# pago único de un curso puntual, del primer día del curso al último.
MESES_POR_MODALIDAD = {
    Modalidad.CLASE: 0,
    Modalidad.MENSUAL: 1,
    Modalidad.TRIMESTRAL: 3,
    Modalidad.ANUAL: 12,
}


class FormaPago(models.TextChoices):
    TRANSFERENCIA = 'TRANSFERENCIA', 'Transferencia bancaria'
    EFECTIVO = 'EFECTIVO', 'Efectivo'
    BIZUM = 'BIZUM', 'Bizum'
    DATÁFONO = 'DATAFONO', 'Datáfono'


# Aún no se aceptan: salen en el formulario, pero sin poder elegirse. Para activar
# una basta con quitarla de aquí.
FORMAS_PAGO_PENDIENTES = {FormaPago.BIZUM}


def sumar_meses(fecha, meses):
    """La misma fecha, tantos meses después; si ese día no existe, el último del mes."""
    año, mes = divmod(fecha.month - 1 + meses, 12)
    año, mes = fecha.year + año, mes + 1
    siguiente = datetime.date(año + mes // 12, mes % 12 + 1, 1)
    último_día = (siguiente - datetime.timedelta(days=1)).day
    return datetime.date(año, mes, min(fecha.day, último_día))


class Pago(models.Model):
    """Lo que paga una alumna por un curso: una clase suelta, un periodo entero o, en un
    curso puntual, el curso completo."""

    # Alumna y curso por separado, y no la matrícula: si se desmatricula, el pago se queda.
    alumno = models.ForeignKey(
        Alumno, on_delete=models.PROTECT, related_name='pagos', verbose_name='alumna')
    curso = models.ForeignKey(
        Curso, on_delete=models.PROTECT, related_name='pagos', verbose_name='curso')
    modalidad = models.CharField('modalidad', max_length=10, choices=Modalidad)
    desde = models.DateField(
        'desde',
        help_text='Primer día que cubre el pago: el 1 del mes en que empieza, porque se paga '
                  'por meses naturales; en una clase suelta, el día de la clase; en un curso '
                  'puntual, su primer día.')
    importe = models.DecimalField(
        'importe (€)', max_digits=7, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    forma_pago = models.CharField('forma de pago', max_length=13, choices=FormaPago)
    fecha = models.DateField('fecha de pago', default=timezone.localdate)
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='pagos_registrados',
        verbose_name='registrado por')
    recibo_enviado = models.BooleanField(
        'recibo enviado',
        default=False,
        help_text='Márcalo cuando se le haya enviado el recibo a la alumna.')

    @property
    def hasta(self):
        """Último día que cubre el pago."""
        if self.modalidad == Modalidad.PUNTUAL:
            return self.curso.último_día or self.desde
        meses = MESES_POR_MODALIDAD[self.modalidad]
        if not meses:
            return self.desde
        return sumar_meses(self.desde, meses) - datetime.timedelta(days=1)

    def clean(self):
        super().clean()
        # Solo al registrarlo: si se activa y luego se desactiva, los pagos viejos siguen valiendo.
        if self._state.adding and self.forma_pago in FORMAS_PAGO_PENDIENTES:
            raise ValidationError(
                {'forma_pago': f'{self.get_forma_pago_display()} está pendiente de activar.'})
        if self.modalidad in MESES_POR_MODALIDAD and self.modalidad != Modalidad.CLASE \
                and self.desde and self.desde.day != 1:
            raise ValidationError({'desde': 'Los pagos por meses empiezan el día 1 del mes.'})
        if self.curso_id and self.modalidad:
            if self.curso.es_puntual and self.modalidad not in MODALIDADES_PUNTUAL:
                raise ValidationError(
                    {'modalidad': f'{self.curso.nombre} es un curso puntual: se paga con un pago único.'})
            if not self.curso.es_puntual and self.modalidad not in MODALIDADES_ANUAL:
                raise ValidationError(
                    {'modalidad': f'{self.curso.nombre} es un curso anual: el pago único es para los puntuales.'})

    def __str__(self):
        return f'{self.alumno} — {self.curso.nombre}: {self.importe} € ({self.get_modalidad_display()})'

    class Meta:
        verbose_name = 'Pago'
        verbose_name_plural = 'Pagos'
        ordering = ['-fecha', '-pk']
        constraints = [
            models.CheckConstraint(condition=models.Q(importe__gt=0), name='pago_importe_positivo'),
        ]
