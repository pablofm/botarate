import datetime
from collections import defaultdict

from django.utils import timezone

from apps.clases.models import Matrícula

from .models import Modalidad, Pago

# Con cuántos días de antelación se avisa de que a una matrícula se le acaba lo pagado.
DÍAS_DE_AVISO = 5


def matrículas_por_pagar(hoy):
    """Las matrículas sin un pago que cubra hoy («sin_pagar») y aquellas a las que
    se les acaba lo pagado en los próximos DÍAS_DE_AVISO días («por_pagar»).

    Cada curso se paga aparte, así que cuenta la matrícula y no la alumna: si va a
    dos cursos y ha pagado uno, el otro sale. Y se mira el día, no si hay clase:
    con una clase suelta, al día siguiente ya no está cubierta. Las matrículas exentas
    de pago no se miran, ni las de cursos finalizados o cancelados.

    Un curso puntual se paga de una vez: sin su pago único la matrícula sale sin pagar,
    sea antes, durante o después del curso, y con él ya no vuelve a salir.
    """
    periodos = defaultdict(list)
    pagados_enteros = set()
    for pago in Pago.objects.only('alumno_id', 'curso_id', 'modalidad', 'desde'):
        if pago.modalidad == Modalidad.PUNTUAL:
            pagados_enteros.add((pago.alumno_id, pago.curso_id))
        else:
            periodos[pago.alumno_id, pago.curso_id].append((pago.desde, pago.hasta, pago))

    sin_pagar, por_pagar = [], []
    matrículas = Matrícula.objects.filter(exento_pago=False, curso__finalizado=False).select_related(
        'alumno__socio', 'curso').order_by('alumno__socio__nombre', 'curso__nombre')
    for matrícula in matrículas:
        if matrícula.curso.es_puntual:
            if (matrícula.alumno_id, matrícula.curso_id) not in pagados_enteros:
                sin_pagar.append({'matrícula': matrícula, 'cubierto_hasta': None, 'último_pago': None})
            continue
        cubiertos = periodos[matrícula.alumno_id, matrícula.curso_id]
        # Se encadenan los pagos que vienen seguidos para saber el primer día sin cubrir.
        día = hoy
        while hasta := max((h for d, h, _ in cubiertos if d <= día <= h), default=None):
            día = hasta + datetime.timedelta(days=1)
        if día == hoy:
            # El último pago que tuvo, para decir qué cubría (un mes, un trimestre...) y no solo hasta qué día.
            último = max(((h, pago.pk, pago) for d, h, pago in cubiertos if h < hoy), default=None)
            sin_pagar.append({'matrícula': matrícula, 'cubierto_hasta': último and último[0],
                              'último_pago': último and último[2]})
        elif (día - hoy).days <= DÍAS_DE_AVISO:
            por_pagar.append({'matrícula': matrícula, 'vence': día})
    # Por vencimiento, para agruparlas en el aviso; dentro de cada día siguen por nombre.
    por_pagar.sort(key=lambda pendiente: pendiente['vence'])
    return sin_pagar, por_pagar


def pagos_pendientes(request):
    """Como el de falta de stock, este aviso va en la barra de navegación de todas las páginas."""
    # Los pagos solo los ve y los registra la junta directiva. Sin sesión (el login, el
    # calendario público) el usuario es anónimo y no tiene el campo.
    if not (request.user.is_authenticated and request.user.junta_directiva):
        return {}
    sin_pagar, por_pagar = matrículas_por_pagar(timezone.localdate())
    return {'sin_pagar': sin_pagar, 'por_pagar': por_pagar}
