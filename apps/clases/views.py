from collections import defaultdict
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.mixins import UserPassesTestMixin
from django.contrib.messages.views import SuccessMessageMixin
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Prefetch, ProtectedError, Sum
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.generic import CreateView, DeleteView, DetailView, FormView, ListView, UpdateView, View

from apps.accounts.mixins import SoloJuntaDirectivaMixin
from apps.pagos.context_processors import matrículas_por_pagar
from apps.pagos.models import Modalidad, previsión_de_ingresos

from .forms import ClaseForm, CursoForm, MatricularAlumnaForm, SesiónFormSet, TerminarClaseForm
from .models import Alumno, Clase, Curso, Matrícula


class DashboardView(ListView):
    model = Curso
    template_name = 'dashboard.html'

    def get_queryset(self):
        # Primero los que están en curso y luego los finalizados; dentro de cada grupo, por
        # nombre en orden alfabético, con anuales y puntuales mezclados.
        # El profesorado solo ve los cursos que da; la junta directiva, todos.
        return (Curso.objects.gestionables_por(self.request.user)
                .select_related('profesor_principal')
                .prefetch_related('sesiones')
                .annotate(total_alumnos=Count('alumnos', distinct=True))
                .order_by('finalizado', 'nombre'))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        usuario = self.request.user
        # Solo puede haber una clase abierta por profesor, así que basta con buscarla una vez.
        abierta = Clase.objects.filter(profesor=usuario, fin__isnull=True).first()

        # Los cursos con alguna matrícula sin un pago que cubra hoy, los mismos del aviso de pagos.
        # Los pagos son cosa de la junta directiva: el profesorado no los ve.
        con_pagos_pendientes = set()
        if usuario.junta_directiva:
            sin_pagar, _ = matrículas_por_pagar(timezone.localdate())
            con_pagos_pendientes = {pendiente['matrícula'].curso_id for pendiente in sin_pagar}

        cursos = list(context['object_list'])
        for curso in cursos:
            curso.clase_abierta = abierta if abierta and abierta.curso_id == curso.pk else None
            curso.puede_iniciar_clase = abierta is None and not curso.finalizado
            curso.pagos_pendientes = curso.pk in con_pagos_pendientes

        context['object_list'] = cursos
        return context


class CursoDetailView(DetailView):
    model = Curso
    template_name = 'clases/curso_detail.html'

    def get_queryset(self):
        clases = Clase.objects.select_related('profesor').prefetch_related('asistentes__socio')
        # Un curso que no da es, para un profesor, como si no existiera: 404.
        return (Curso.objects.gestionables_por(self.request.user)
                .select_related('profesor_principal')
                .prefetch_related(
                    'sesiones',
                    Prefetch('matrículas', queryset=Matrícula.objects.select_related('alumno__socio').order_by(
                        'alumno__socio__nombre')),
                    Prefetch('clases', queryset=clases)))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.request.user.junta_directiva:
            # Para el diálogo de eliminar: los pagos impiden borrar el curso, así que se enseñan.
            context['pagos'] = self.object.pagos.select_related('alumno__socio')
            context['total_asistencias'] = sum(len(clase.asistentes.all()) for clase in self.object.clases.all())
            context['ingresos'] = self.resumen_de_ingresos()
            # Los pagos de cada alumna, del más antiguo al más reciente, para el listado de alumnas.
            pagos_por_alumna = defaultdict(list)
            for pago in self.object.pagos.order_by('fecha', 'pk'):
                pagos_por_alumna[pago.alumno_id].append(pago)
            # Las que no tienen un pago que cubra hoy, igual que en el aviso y en la lista de cursos.
            sin_pagar, _ = matrículas_por_pagar(timezone.localdate())
            pendientes = {pendiente['matrícula'].pk for pendiente in sin_pagar}
            for matrícula in self.object.matrículas.all():
                matrícula.pago_pendiente = matrícula.pk in pendientes
                matrícula.pagos_hechos = pagos_por_alumna[matrícula.alumno_id]
                # El pago único cubre el curso puntual entero: después no queda nada que pagar.
                matrícula.pagado_entero = any(pago.modalidad == Modalidad.PUNTUAL for pago in matrícula.pagos_hechos)
            # Las asistencias de quien tiene un pago pendiente van en gris: así se ve si sigue
            # viniendo o si ha dejado el curso sin darse de baja.
            alumnas_pendientes = {matrícula.alumno_id for matrícula in self.object.matrículas.all()
                                  if matrícula.pago_pendiente}
            for clase in self.object.clases.all():
                for alumno in clase.asistentes.all():
                    alumno.pago_pendiente = alumno.pk in alumnas_pendientes
        return context

    def resumen_de_ingresos(self):
        """Lo cobrado por el curso, por modalidad, y lo que potencialmente queda por cobrar."""
        pagos = self.object.pagos.order_by()
        filas = {fila['modalidad']: fila for fila in pagos.values('modalidad').annotate(
            pagos=Count('pk'), importe=Sum('importe'))}
        quedan = previsión_de_ingresos(self.object, timezone.localdate())
        cobrado = pagos.aggregate(pagos=Count('pk'), importe=Sum('importe'))
        total = (cobrado['importe'] or 0) + quedan['importe']
        return {
            'por_modalidad': [{'nombre': modalidad.label, **filas[modalidad.value]}
                              for modalidad in Modalidad if modalidad.value in filas],
            **cobrado,
            'quedan': quedan,
            'total': total,
            'reparto': self.reparto(cobrado['importe'] or Decimal('0'), total),
        }

    def reparto(self, cobrado, total):
        """Lo que le toca a Botarate y al profesor de lo cobrado y del total a final de curso,
        según los porcentajes del curso; None si el curso aún no los tiene."""
        curso = self.object
        if curso.porcentaje_botarate is None:
            return None

        def para_botarate(importe):
            return (importe * curso.porcentaje_botarate / 100).quantize(Decimal('0.01'))

        # Al profesor, lo que queda: así las dos partes suman siempre el importe, sin perder céntimos.
        return [
            {'nombre': 'Botarate', 'porcentaje': curso.porcentaje_botarate,
             'cobrado': para_botarate(cobrado), 'total': para_botarate(total)},
            {'nombre': curso.profesor_display, 'porcentaje': curso.porcentaje_profesor,
             'cobrado': cobrado - para_botarate(cobrado), 'total': total - para_botarate(total)},
        ]


class CursoFormMixin(SoloJuntaDirectivaMixin):
    """El formulario del curso con sus sesiones, que solo cuentan si el curso es puntual."""

    model = Curso
    form_class = CursoForm
    template_name = 'clases/curso_form.html'

    def get_formset(self):
        return SesiónFormSet(self.request.POST or None, instance=self.object, prefix='sesiones')

    def get_context_data(self, **kwargs):
        kwargs.setdefault('sesiones', self.get_formset())
        return super().get_context_data(**kwargs)

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        form = self.get_form()
        sesiones = self.get_formset()
        # Primero el curso: así las sesiones ya saben si es puntual. Un anual no las mira.
        if form.is_valid() and (not form.instance.es_puntual or self._sesiones_válidas(sesiones, form)):
            return self.form_valid(form, sesiones)
        return self.render_to_response(self.get_context_data(form=form, sesiones=sesiones))

    def _sesiones_válidas(self, sesiones, form):
        sesiones.instance = form.instance
        return sesiones.is_valid()

    @transaction.atomic
    def form_valid(self, form, sesiones):
        self.object = form.save()
        if self.object.es_puntual:
            sesiones.instance = self.object
            sesiones.save()
        else:
            # Si era puntual y pasa a anual, sus sesiones ya no pintan nada.
            self.object.sesiones.all().delete()
        messages.success(self.request, self.mensaje % self.object.nombre)
        return redirect('curso_detalle', pk=self.object.pk)


class CursoCreateView(CursoFormMixin, CreateView):
    mensaje = 'Se ha creado el curso %s.'

    def get_object(self, queryset=None):
        return None


class CursoUpdateView(CursoFormMixin, UpdateView):
    mensaje = 'Se han guardado los cambios de %s.'


class CursoDeleteView(SoloJuntaDirectivaMixin, DeleteView):
    """Borra un curso con sus sesiones, matrículas y clases. Si tiene pagos, no se puede:
    son dinero cobrado y han de quedar, así que primero habría que eliminarlos."""

    model = Curso
    success_url = reverse_lazy('dashboard')
    # Se confirma en el diálogo de la ficha del curso, que lista todo lo que se borra con él.
    http_method_names = ['post']

    def form_valid(self, form):
        curso = self.object
        try:
            respuesta = super().form_valid(form)
        except ProtectedError:
            messages.error(self.request, f'No se puede eliminar {curso.nombre}: tiene pagos registrados.')
            return redirect('curso_detalle', pk=curso.pk)
        messages.success(self.request, f'Se ha eliminado el curso {curso.nombre}.')
        return respuesta


class ClaseListView(ListView):
    """Las clases ya impartidas, de las que cada cual ve las de los cursos que le tocan."""

    model = Clase
    template_name = 'clases/clase_list.html'

    def get_queryset(self):
        # Los cursos gestionables son todos para la junta directiva, así que este
        # filtro solo acota de verdad al profesorado.
        return (super().get_queryset()
                .filter(curso__in=Curso.objects.gestionables_por(self.request.user))
                .select_related('curso')
                .prefetch_related('asistentes__socio'))

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        clases = list(context['object_list'])
        for clase in clases:
            clase.puede_eliminar = clase.eliminable_por(self.request.user)
        context['object_list'] = clases
        return context


class ClaseUpdateView(SoloJuntaDirectivaMixin, SuccessMessageMixin, UpdateView):
    model = Clase
    form_class = ClaseForm
    template_name = 'clases/clase_form.html'
    success_url = reverse_lazy('clases')
    success_message = 'Clase de %(curso)s actualizada.'

    def get_queryset(self):
        return super().get_queryset().select_related('curso')


class ClaseDeleteView(UserPassesTestMixin, DeleteView):
    model = Clase
    success_url = reverse_lazy('clases')
    # Se confirma en el diálogo del listado, así que no hay página propia que servir por GET.
    http_method_names = ['post']
    raise_exception = True

    def test_func(self):
        return self.get_object().eliminable_por(self.request.user)

    def get_queryset(self):
        # Una clase abierta aún la está dando alguien: primero hay que terminarla.
        return super().get_queryset().filter(fin__isnull=False).select_related('curso')

    def form_valid(self, form):
        clase = self.object
        messages.success(
            self.request,
            f'Clase de {clase.curso.nombre} del {timezone.localtime(clase.inicio):%d/%m/%Y} eliminada.')
        return super().form_valid(form)


class MatrículaListView(SoloJuntaDirectivaMixin, ListView):
    model = Alumno
    template_name = 'clases/matricula_list.html'

    def get_queryset(self):
        return (super().get_queryset()
                .filter(cursos__isnull=False)
                .select_related('socio')
                .prefetch_related(Prefetch(
                    'matrículas', queryset=Matrícula.objects.select_related('curso').order_by(
                        'curso__días_semana', 'curso__hora_inicio', 'curso__nombre')))
                .distinct())


class MatricularAlumnaView(SoloJuntaDirectivaMixin, FormView):
    """Matricula en un curso a alguien que ya es socia, eligiéndola de la lista."""

    form_class = MatricularAlumnaForm
    template_name = 'clases/alumno_form.html'

    def get_initial(self):
        initial = super().get_initial()
        curso = self.request.GET.get('curso')
        if curso:
            initial['curso'] = curso
        return initial

    def form_valid(self, form):
        alumno = form.matricular()
        self.curso = form.cleaned_data['curso']
        messages.success(self.request, f'{alumno} se ha matriculado en {self.curso.nombre}.')
        return super().form_valid(form)

    def get_success_url(self):
        return reverse('curso_detalle', args=[self.curso.pk])


class MatrículaUpdateView(SoloJuntaDirectivaMixin, SuccessMessageMixin, UpdateView):
    """La matrícula de una alumna en un curso: de ella solo se cambia si está exenta de pago.
    Cambiar de curso es otra matrícula, y los datos personales son de la ficha de socia."""

    model = Matrícula
    fields = ['exento_pago']
    template_name = 'clases/matricula_form.html'
    success_message = 'Se ha guardado la matrícula de %(alumna)s en %(curso)s.'

    def get_queryset(self):
        return super().get_queryset().select_related('alumno__socio', 'curso')

    def get(self, request, *args, **kwargs):
        return self.si_el_curso_sigue(request) or super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        return self.si_el_curso_sigue(request) or super().post(request, *args, **kwargs)

    def si_el_curso_sigue(self, request):
        """Con el curso terminado, la matrícula ya no se toca: vuelve a la ficha del curso."""
        curso = self.get_object().curso
        if curso.finalizado:
            messages.error(request, f'{curso.nombre} ha terminado: ya no se pueden modificar sus matrículas.')
            return redirect('curso_detalle', pk=curso.pk)
        return None

    def get_success_message(self, cleaned_data):
        return self.success_message % {'alumna': self.object.alumno, 'curso': self.object.curso.nombre}

    def get_success_url(self):
        return reverse('curso_detalle', args=[self.object.curso_id])


class DesmatricularAlumnaView(SoloJuntaDirectivaMixin, View):
    """Elimina la matrícula de una alumna en un curso, sin borrarla como socia."""

    def post(self, request, pk, alumno_pk):
        curso = get_object_or_404(Curso, pk=pk)
        alumno = get_object_or_404(curso.alumnos, pk=alumno_pk)
        if curso.finalizado:
            messages.error(request, f'{curso.nombre} ha terminado: ya no se pueden modificar sus matrículas.')
            return redirect('curso_detalle', pk=curso.pk)
        # El alumno se queda, aunque sin cursos: sus asistencias a clase son historia.
        alumno.cursos.remove(curso)
        messages.success(request, f'{alumno} ya no está matriculada en {curso.nombre}.')
        return redirect('curso_detalle', pk=curso.pk)


class IniciarClaseView(View):
    """Abre una clase del curso indicado, a nombre de quien pulsa el botón."""

    def post(self, request, pk):
        curso = get_object_or_404(Curso, pk=pk)
        if not curso.gestionable_por(request.user):
            raise PermissionDenied
        if curso.finalizado:
            messages.error(request, f'{curso.nombre} está finalizado: ya no se pueden iniciar clases.')
            return redirect('dashboard')

        abierta = Clase.objects.filter(profesor=request.user, fin__isnull=True).first()
        if abierta:
            messages.warning(
                request,
                f'Ya tienes una clase de {abierta.curso.nombre} sin terminar.')
            return redirect('clase_terminar', pk=abierta.pk)

        clase = Clase.objects.create(curso=curso, profesor=request.user, inicio=timezone.now())
        messages.success(request, f'Clase de {curso.nombre} iniciada a las {timezone.localtime(clase.inicio):%H:%M}.')
        return redirect('dashboard')


class TerminarClaseView(SuccessMessageMixin, UpdateView):
    """Cierra la clase abierta: anota las asistentes y la hora de fin."""

    model = Clase
    form_class = TerminarClaseForm
    template_name = 'clases/clase_terminar.html'
    success_url = reverse_lazy('dashboard')
    success_message = 'Clase de %(curso)s terminada.'

    def get_queryset(self):
        # Solo el profesor que la abrió puede cerrarla, y solo mientras siga abierta.
        return (super().get_queryset()
                .filter(profesor=self.request.user, fin__isnull=True)
                .select_related('curso'))

    def form_valid(self, form):
        form.instance.fin = timezone.now()
        return super().form_valid(form)

    def get_success_message(self, cleaned_data):
        asistentes = len(cleaned_data['asistentes'])
        return (f'Clase de {self.object.curso.nombre} terminada '
                f'a las {timezone.localtime(self.object.fin):%H:%M}, con {asistentes} asistentes.')
