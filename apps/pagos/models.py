import datetime
from collections import defaultdict
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone

from apps.clases.models import Alumno, Curso, Matrícula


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


def fin_del_periodo(modalidad, desde):
    """Último día que cubre un pago por clase o por meses que empieza en «desde».

    El trimestre que empieza en septiembre llega hasta diciembre: en septiembre solo hay
    clase medio mes, así que va con el primer trimestre en vez de contar como un mes entero.
    """
    meses = MESES_POR_MODALIDAD[modalidad]
    if not meses:
        return desde
    if modalidad == Modalidad.TRIMESTRAL and desde.month == 9:
        meses = 4
    return sumar_meses(desde, meses) - datetime.timedelta(days=1)


class FormaPago(models.TextChoices):
    """En el orden en que más se usan."""

    DATÁFONO = 'DATAFONO', 'Datáfono'
    EFECTIVO = 'EFECTIVO', 'Efectivo'
    TRANSFERENCIA = 'TRANSFERENCIA', 'Transferencia bancaria'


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
        return fin_del_periodo(self.modalidad, self.desde)

    def clean(self):
        super().clean()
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


def previsión_de_ingresos(curso, hoy):
    """Lo que potencialmente queda por cobrar del curso hasta su último día, si cada
    alumna sigue pagando como en su último pago.

    Se mira cada matrícula no exenta desde el primer día que no tiene cubierto. Con pagos
    por meses, cuentan también los meses que ya pasaron sin pagar, porque se deben; con
    clases sueltas, solo las clases que quedan desde hoy, porque la que no se dio no se paga.
    Un curso puntual se paga de una vez, así que a quien ya lo pagó no le queda nada.

    Devuelve las filas por modalidad, el total y cuántas alumnas no entran en la cuenta
    porque aún no han pagado nada y no hay forma de saber cómo pagarán.
    """
    vacía = {'por_modalidad': [], 'pagos': 0, 'importe': Decimal('0'), 'sin_pagos': 0}
    último_día = curso.último_día
    if curso.finalizado or not último_día:
        return vacía

    pagos_por_alumna = defaultdict(list)
    for pago in curso.pagos.order_by('fecha', 'pk'):
        pagos_por_alumna[pago.alumno_id].append(pago)

    pagos, importes, sin_pagos = defaultdict(int), defaultdict(Decimal), 0
    for matrícula in Matrícula.objects.filter(curso=curso, exento_pago=False):
        suyos = pagos_por_alumna[matrícula.alumno_id]
        if not suyos:
            sin_pagos += 1
            continue
        último = max(suyos, key=lambda pago: pago.hasta)
        if último.modalidad == Modalidad.PUNTUAL:
            continue
        desde = max(pago.hasta for pago in suyos) + datetime.timedelta(days=1)
        if último.modalidad == Modalidad.CLASE:
            desde = max(desde, hoy)
            veces = sum(1 for días in range((último_día - desde).days + 1)
                        if curso.se_imparte_el(desde + datetime.timedelta(days=días)))
        else:
            # Periodo a periodo, porque no todos duran lo mismo (el trimestre de septiembre).
            veces = 0
            while desde <= último_día:
                veces += 1
                desde = fin_del_periodo(último.modalidad, desde) + datetime.timedelta(days=1)
        if veces:
            pagos[último.modalidad] += veces
            importes[último.modalidad] += veces * último.importe

    filas = [{'nombre': modalidad.label, 'pagos': pagos[modalidad], 'importe': importes[modalidad]}
             for modalidad in Modalidad if modalidad in pagos]
    return {**vacía, 'por_modalidad': filas, 'pagos': sum(pagos.values()),
            'importe': sum(importes.values(), Decimal('0')), 'sin_pagos': sin_pagos}
