import datetime

from django.contrib import messages
from django.db.models import Q
from django.urls import reverse_lazy
from django.utils import timezone
from django.views.generic import CreateView, DeleteView, ListView, UpdateView

from apps.accounts.mixins import SoloJuntaDirectivaMixin
from apps.clases.models import Matrícula

from .forms import PagoForm
from .models import Pago, resumen_del_mes, sumar_meses


class PagoListView(SoloJuntaDirectivaMixin, ListView):
    model = Pago
    template_name = 'pagos/pago_list.html'

    def get_queryset(self):
        """Los pagos del mes elegido: los cobrados en él y los que cuentan en su resumen."""
        self.mes = self.mes_elegido()
        self.resumen = resumen_del_mes(self.mes)
        return super().get_queryset().filter(
            Q(fecha__range=(self.mes, sumar_meses(self.mes, 1) - datetime.timedelta(days=1)))
            | Q(pk__in=self.resumen['cubren'])
        ).select_related('alumno__socio', 'curso', 'registrado_por')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['mes'] = self.mes
        context['mes_anterior'] = sumar_meses(self.mes, -1)
        context['mes_siguiente'] = sumar_meses(self.mes, 1)
        context['resumen'] = self.resumen
        return context

    def mes_elegido(self):
        """El día 1 del mes del resumen: el de «?mes=AAAA-MM» o, si no viene o no vale, el actual."""
        try:
            return datetime.datetime.strptime(self.request.GET.get('mes', ''), '%Y-%m').date()
        except ValueError:
            return timezone.localdate().replace(day=1)


class PagoCreateView(SoloJuntaDirectivaMixin, CreateView):
    model = Pago
    form_class = PagoForm
    template_name = 'pagos/pago_form.html'
    success_url = reverse_lazy('pagos')

    def get_initial(self):
        initial = super().get_initial()
        # Lo normal es pagar el mes en curso.
        initial['desde'] = timezone.localdate().replace(day=1)
        # Desde la ficha del curso llega ya elegida la alumna a la que se cobra.
        alumno, curso = self.request.GET.get('alumno'), self.request.GET.get('curso')
        if alumno and curso:
            matrícula = Matrícula.objects.filter(alumno=alumno, curso=curso).first()
            if matrícula:
                initial['alumno'], initial['curso'] = matrícula.alumno_id, matrícula.curso_id
        return initial

    def form_valid(self, form):
        form.instance.registrado_por = self.request.user
        respuesta = super().form_valid(form)
        pago = self.object
        messages.success(
            self.request,
            f'Pago de {pago.importe} € de {pago.alumno} para {pago.curso.nombre} registrado.')
        return respuesta


class PagoUpdateView(SoloJuntaDirectivaMixin, UpdateView):
    """Corrige un pago ya registrado, o apunta que se le envió el recibo."""

    model = Pago
    form_class = PagoForm
    template_name = 'pagos/pago_form.html'
    success_url = reverse_lazy('pagos')

    def get_queryset(self):
        return super().get_queryset().select_related('alumno__socio', 'curso')

    def form_valid(self, form):
        respuesta = super().form_valid(form)
        pago = self.object
        messages.success(
            self.request,
            f'Pago de {pago.importe} € de {pago.alumno} para {pago.curso.nombre} guardado.')
        return respuesta


class PagoDeleteView(SoloJuntaDirectivaMixin, DeleteView):
    """Borra un pago mal registrado, normalmente un duplicado."""

    model = Pago
    success_url = reverse_lazy('pagos')
    # Se confirma en el diálogo del listado, así que no hay página propia que servir por GET.
    http_method_names = ['post']

    def get_queryset(self):
        return super().get_queryset().select_related('alumno__socio', 'curso')

    def form_valid(self, form):
        pago = self.object
        messages.success(
            self.request,
            f'Pago de {pago.importe} € de {pago.alumno} para {pago.curso.nombre} eliminado.')
        return super().form_valid(form)

