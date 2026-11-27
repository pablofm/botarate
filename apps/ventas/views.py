from django.contrib import messages
from django.contrib.messages.views import SuccessMessageMixin
from django.db import transaction
from django.db.models import ProtectedError
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.utils.formats import number_format
from django.views.generic import CreateView, DeleteView, ListView, RedirectView, UpdateView

from apps.accounts.mixins import SoloJuntaDirectivaMixin

from .forms import (
    BebidaForm, CategoríaBebidaForm, LíneasVentaFormSet, StockBebidaForm, StockCamisetaForm, VentaAmbigúForm,
    VentaBebidaForm, VentaCamisetaForm)
from .models import Bebida, Camiseta, CategoríaBebida, StockBebida, StockCamiseta, VentaBebida, VentaCamiseta


class ApartadoMixin(SoloJuntaDirectivaMixin):
    """Las ventas se dividen en apartados (el ambigú, las camisetas), cada uno con su
    producto. El aviso de lo que hay que comprar no es cosa suya: sale en todas las
    páginas (ventas.context_processors.por_reponer)."""

    producto = None
    apartado = ''
    # La página de entrada del apartado, que es la de sus ventas.
    portada = ''

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['producto'] = self.producto._meta.model_name
        context['apartado'] = self.apartado
        context['portada'] = self.portada
        return context


class AmbigúMixin(ApartadoMixin):
    producto = Bebida
    apartado = 'Ambigú'
    portada = 'ventas_bebidas'


class CamisetasMixin(ApartadoMixin):
    producto = Camiseta
    apartado = 'Camisetas'
    portada = 'ventas_camisetas'


class PortadaVentasView(SoloJuntaDirectivaMixin, RedirectView):
    """La portada de ventas es la del ambigú."""

    pattern_name = 'ventas_bebidas'


class FormularioMixin(SuccessMessageMixin):
    """Alta y edición comparten plantilla: cambian el título y el botón."""

    template_name = 'ventas/form.html'
    # Lo que se da de alta o se edita, con artículo: «una bebida».
    nombre = ''
    sección = ''

    def get_success_url(self):
        return reverse_lazy(self.sección)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.object:
            context['título'] = f'Editar {self.object}'
            context['botón'] = 'Guardar cambios'
        else:
            context['título'] = f'Registrar {self.nombre}'
            context['botón'] = 'Registrar'
        context['sección'] = self.sección
        return context


class RegistradoPorMixin:
    """Quien da de alta el registro queda apuntado; al editarlo no cambia."""

    def form_valid(self, form):
        if not form.instance.pk:
            form.instance.registrado_por = self.request.user
        return super().form_valid(form)


class EliminarMixin(SoloJuntaDirectivaMixin):
    # Se confirma en el diálogo del listado, así que no hay página propia que servir por GET.
    http_method_names = ['post']
    sección = ''
    en_uso = ''

    def get_success_url(self):
        return reverse_lazy(self.sección)

    def form_valid(self, form):
        descripción = str(self.object)
        try:
            respuesta = super().form_valid(form)
        except ProtectedError:
            messages.error(self.request, f'No se puede eliminar «{descripción}»: {self.en_uso}.')
            return redirect(self.sección)
        messages.success(self.request, f'Se ha eliminado «{descripción}».')
        return respuesta


class BebidaListView(AmbigúMixin, ListView):
    """La carta del ambigú."""

    model = Bebida
    template_name = 'ventas/bebida_list.html'

    def get_queryset(self):
        return super().get_queryset().select_related('categoría').con_stock()


class BebidaCreateView(AmbigúMixin, FormularioMixin, CreateView):
    model = Bebida
    form_class = BebidaForm
    nombre = 'una bebida'
    sección = 'bebidas'
    success_message = 'Bebida %(nombre)s registrada.'


class BebidaUpdateView(AmbigúMixin, FormularioMixin, UpdateView):
    model = Bebida
    form_class = BebidaForm
    sección = 'bebidas'
    success_message = 'Bebida %(nombre)s actualizada.'


class BebidaDeleteView(EliminarMixin, DeleteView):
    model = Bebida
    sección = 'bebidas'
    en_uso = 'tiene compras o ventas registradas'


class CategoríaBebidaListView(AmbigúMixin, ListView):
    model = CategoríaBebida
    template_name = 'ventas/categoria_list.html'

    def get_queryset(self):
        return super().get_queryset().prefetch_related('bebidas')


class CategoríaBebidaCreateView(AmbigúMixin, FormularioMixin, CreateView):
    model = CategoríaBebida
    form_class = CategoríaBebidaForm
    nombre = 'una categoría'
    sección = 'categorias_bebida'
    success_message = 'Categoría %(nombre)s registrada.'


class CategoríaBebidaUpdateView(AmbigúMixin, FormularioMixin, UpdateView):
    model = CategoríaBebida
    form_class = CategoríaBebidaForm
    sección = 'categorias_bebida'
    success_message = 'Categoría %(nombre)s actualizada.'


class CategoríaBebidaDeleteView(EliminarMixin, DeleteView):
    model = CategoríaBebida
    sección = 'categorias_bebida'
    en_uso = 'todavía tiene bebidas'


class StockBebidaListView(AmbigúMixin, ListView):
    """Las compras de bebida, de la más reciente a la más antigua."""

    model = StockBebida
    template_name = 'ventas/stock_list.html'

    def get_queryset(self):
        return super().get_queryset().select_related('bebida', 'registrado_por')


class StockBebidaCreateView(AmbigúMixin, FormularioMixin, RegistradoPorMixin, CreateView):
    model = StockBebida
    form_class = StockBebidaForm
    template_name = 'ventas/stock_bebida_form.html'
    nombre = 'una compra de bebida'
    sección = 'stock_bebidas'
    success_message = 'Compra de %(cantidad)s × %(bebida)s registrada.'


class StockBebidaUpdateView(AmbigúMixin, FormularioMixin, UpdateView):
    model = StockBebida
    form_class = StockBebidaForm
    template_name = 'ventas/stock_bebida_form.html'
    sección = 'stock_bebidas'
    success_message = 'Compra de %(cantidad)s × %(bebida)s actualizada.'


class StockBebidaDeleteView(EliminarMixin, DeleteView):
    model = StockBebida
    sección = 'stock_bebidas'


class VentaBebidaListView(AmbigúMixin, ListView):
    """Las ventas en barra, de la más reciente a la más antigua."""

    model = VentaBebida
    template_name = 'ventas/venta_list.html'

    def get_queryset(self):
        return super().get_queryset().select_related('bebida', 'registrado_por')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['total'] = sum(venta.importe for venta in context['object_list'])
        return context


class VentaBebidaCreateView(AmbigúMixin, FormularioMixin, CreateView):
    """Una venta en barra puede llevar varias bebidas: la fecha y la forma de pago se
    piden una vez y se apuntan en cada una."""

    model = VentaBebida
    form_class = VentaAmbigúForm
    template_name = 'ventas/venta_bebida_form.html'
    nombre = 'una venta'
    sección = 'ventas_bebidas'

    def get_object(self, queryset=None):
        return None

    def get_líneas(self):
        return LíneasVentaFormSet(self.request.POST or None, prefix='lineas')

    def get_context_data(self, **kwargs):
        kwargs.setdefault('líneas', self.get_líneas())
        return super().get_context_data(**kwargs)

    def post(self, request, *args, **kwargs):
        self.object = None
        form = self.get_form()
        líneas = self.get_líneas()
        # Las líneas se validan aunque falle lo común, para enseñar todos los errores a la vez;
        # sin fecha válida, eso sí, no se mira el stock.
        válido = form.is_valid()
        líneas.aplicar(form.cleaned_data.get('fecha'), form.cleaned_data.get('forma_pago', ''),
                       form.cleaned_data.get('tarifa'))
        if líneas.is_valid() and válido:
            return self.guardar(líneas)
        return self.render_to_response(self.get_context_data(form=form, líneas=líneas))

    @transaction.atomic
    def guardar(self, líneas):
        ventas = líneas.save(commit=False)
        for venta in ventas:
            venta.registrado_por = self.request.user
            venta.save()
        importe = sum(venta.importe for venta in ventas)
        detalle = ', '.join(f'{venta.cantidad} × {venta.bebida}' for venta in ventas)
        messages.success(self.request, f'Venta de {detalle} registrada: {number_format(importe, 2)} €.')
        return redirect(self.sección)


class VentaBebidaUpdateView(AmbigúMixin, FormularioMixin, UpdateView):
    model = VentaBebida
    form_class = VentaBebidaForm
    template_name = 'ventas/venta_form.html'
    sección = 'ventas_bebidas'
    success_message = 'Venta de %(cantidad)s × %(bebida)s actualizada.'


class VentaBebidaDeleteView(EliminarMixin, DeleteView):
    model = VentaBebida
    sección = 'ventas_bebidas'


class CamisetaListView(CamisetasMixin, ListView):
    """Las camisetas que se venden, con lo que queda de cada una."""

    model = Camiseta
    template_name = 'ventas/camiseta_list.html'

    def get_queryset(self):
        return super().get_queryset().con_stock()


class StockCamisetaListView(CamisetasMixin, ListView):
    """Las compras de camisetas, de la más reciente a la más antigua."""

    model = StockCamiseta
    template_name = 'ventas/stock_camiseta_list.html'

    def get_queryset(self):
        return super().get_queryset().select_related('camiseta', 'registrado_por')


class StockCamisetaCreateView(CamisetasMixin, FormularioMixin, RegistradoPorMixin, CreateView):
    model = StockCamiseta
    form_class = StockCamisetaForm
    nombre = 'una compra de camisetas'
    sección = 'stock_camisetas'
    success_message = 'Compra de %(cantidad)s × %(camiseta)s registrada.'


class StockCamisetaUpdateView(CamisetasMixin, FormularioMixin, UpdateView):
    model = StockCamiseta
    form_class = StockCamisetaForm
    sección = 'stock_camisetas'
    success_message = 'Compra de %(cantidad)s × %(camiseta)s actualizada.'


class StockCamisetaDeleteView(EliminarMixin, DeleteView):
    model = StockCamiseta
    sección = 'stock_camisetas'


class VentaCamisetaListView(CamisetasMixin, ListView):
    """Las ventas de camisetas, de la más reciente a la más antigua."""

    model = VentaCamiseta
    template_name = 'ventas/venta_camiseta_list.html'

    def get_queryset(self):
        return super().get_queryset().select_related('camiseta', 'registrado_por')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['total'] = sum(venta.importe for venta in context['object_list'])
        return context


class VentaCamisetaCreateView(CamisetasMixin, FormularioMixin, RegistradoPorMixin, CreateView):
    model = VentaCamiseta
    form_class = VentaCamisetaForm
    template_name = 'ventas/venta_form.html'
    nombre = 'una venta de camisetas'
    sección = 'ventas_camisetas'
    success_message = 'Venta de %(cantidad)s × %(camiseta)s registrada.'


class VentaCamisetaUpdateView(CamisetasMixin, FormularioMixin, UpdateView):
    model = VentaCamiseta
    form_class = VentaCamisetaForm
    template_name = 'ventas/venta_form.html'
    sección = 'ventas_camisetas'
    success_message = 'Venta de %(cantidad)s × %(camiseta)s actualizada.'


class VentaCamisetaDeleteView(EliminarMixin, DeleteView):
    model = VentaCamiseta
    sección = 'ventas_camisetas'
