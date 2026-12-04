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


def último_día_del_mes(primer_día):
    return sumar_meses(primer_día, 1) - datetime.timedelta(days=1)


# Las columnas del resumen del mes, siempre las mismas aunque estén vacías, para comparar
# un mes con otro. El pago único y la clase suelta van juntos: los dos se pagan de una vez.
COLUMNAS_DEL_RESUMEN = {
    'MENSUAL': 'Mensual',
    'TRIMESTRAL': 'Trimestral',
    'ANUAL': 'Anual',
    'SUELTO': 'Pago único / una clase',
}
COLUMNA_DEL_RESUMEN = {
    Modalidad.MENSUAL: 'MENSUAL',
    Modalidad.TRIMESTRAL: 'TRIMESTRAL',
    Modalidad.ANUAL: 'ANUAL',
    Modalidad.PUNTUAL: 'SUELTO',
    Modalidad.CLASE: 'SUELTO',
}


def resumen_del_mes(primer_día):
    """El dinero que genera cada curso en el mes que empieza en «primer_día».

    Cuenta todos los pagos que cubren algún día del mes, da igual cuándo se cobraran:
    las clases sueltas y los mensuales, enteros; los trimestrales, anuales y pagos únicos,
    en la parte que le toca al mes (véase parte_proporcional). Por curso y columna
    (COLUMNAS_DEL_RESUMEN), cuántos pagos y cuánto dinero.
    """
    último_día = último_día_del_mes(primer_día)
    # Ninguno por meses dura más de un año; el pago único dura lo que el curso.
    candidatos = Pago.objects.filter(
        models.Q(modalidad=Modalidad.PUNTUAL) | models.Q(desde__gt=sumar_meses(primer_día, -12)),
        desde__lte=último_día,
    ).select_related('curso').prefetch_related('curso__sesiones').order_by('curso__nombre')

    por_curso, cubren = {}, set()
    for pago in candidatos:
        if pago.hasta < primer_día:
            continue
        parte = parte_proporcional(pago, primer_día, último_día)
        if not parte:
            continue
        fila = por_curso.setdefault(pago.curso_id, {
            'curso': pago.curso, 'pagos': defaultdict(int), 'importes': defaultdict(Decimal)})
        cubren.add(pago.pk)
        columna = COLUMNA_DEL_RESUMEN[pago.modalidad]
        fila['pagos'][columna] += 1
        fila['importes'][columna] += parte

    def celdas(pagos, importes):
        return [{'pagos': pagos[columna], 'importe': importes[columna]} for columna in COLUMNAS_DEL_RESUMEN]

    filas = [{'curso': fila['curso'], 'celdas': celdas(fila['pagos'], fila['importes']),
              'importe': sum(fila['importes'].values(), Decimal('0'))}
             for fila in por_curso.values()]
    pagos_totales, importes_totales = defaultdict(int), defaultdict(Decimal)
    for fila in por_curso.values():
        for columna in fila['pagos']:
            pagos_totales[columna] += fila['pagos'][columna]
            importes_totales[columna] += fila['importes'][columna]
    # Lo que entró en caja en el mes, por fecha de pago: cada pago entero, sea del mes que sea.
    pagos_ingresados, importes_ingresados = defaultdict(int), defaultdict(Decimal)
    for pago in Pago.objects.filter(fecha__range=(primer_día, último_día)).only('modalidad', 'importe'):
        columna = COLUMNA_DEL_RESUMEN[pago.modalidad]
        pagos_ingresados[columna] += 1
        importes_ingresados[columna] += pago.importe
    return {
        'modalidades': list(COLUMNAS_DEL_RESUMEN.values()),
        'filas': filas,
        'totales': celdas(pagos_totales, importes_totales),
        'importe': sum((fila['importe'] for fila in filas), Decimal('0')),
        # Los pagos que cuentan en la tabla, para listarlos.
        'cubren': cubren,
        'ingresado': celdas(pagos_ingresados, importes_ingresados),
        'importe_ingresado': sum(importes_ingresados.values(), Decimal('0')),
    }


def parte_proporcional(pago, primer_día, último_día):
    """Lo que le toca del pago al mes que va de «primer_día» a «último_día».

    El pago se reparte entre las clases del curso que cubre: así el verano, en que no hay
    clase, no se lleva nada de un anual, y un mes con menos clases se lleva menos. Si lo
    que cubre no tiene ninguna clase, se reparte por días.
    """
    curso = pago.curso
    días = [pago.desde + datetime.timedelta(days=n) for n in range((pago.hasta - pago.desde).days + 1)]
    # se_imparte_el ya descarta los días fuera de las fechas del curso.
    clases = [día for día in días if curso.se_imparte_el(día)] \
        if curso.primer_día and curso.último_día else []
    contados = clases or días
    del_mes = sum(1 for día in contados if primer_día <= día <= último_día)
    return (pago.importe * del_mes / len(contados)).quantize(Decimal('0.01'))
