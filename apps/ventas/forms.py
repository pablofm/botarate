from django import forms

from .models import MARGEN_JUNTA, Bebida, Camiseta, CategoríaBebida, StockBebida, StockCamiseta, VentaBebida, VentaCamiseta


class PrecioSelect(forms.Select):
    """Cada opción lleva el PVP del producto, para calcular el importe en el navegador."""

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        if value:
            option['attrs']['data-precio'] = str(value.instance.precio_venta)
            # Solo en las bebidas: lo añade Bebida.objects.con_precio_junta().
            precio_junta = getattr(value.instance, 'precio_junta', None)
            if precio_junta is not None:
                option['attrs']['data-precio-junta'] = str(precio_junta)
        return option


def elegir_bebida(widget=forms.Select):
    return forms.ModelChoiceField(
        label='Bebida', queryset=Bebida.objects.con_precio_junta().order_by('nombre'),
        empty_label='Elige una bebida', widget=widget)


SOCIA, JUNTA = 'SOCIA', 'JUNTA'


def elegir_tarifa():
    return forms.ChoiceField(
        label='Tarifa', initial=SOCIA, widget=forms.RadioSelect,
        choices=[(SOCIA, 'Socia'), (JUNTA, 'Junta directiva')],
        help_text=f'Socia, el PVP; junta directiva, el precio de compra más {MARGEN_JUNTA} €.'.replace('.', ',', 1))


def error_sin_precio_junta(bebida, fecha):
    return f'{bebida} no tiene compras hasta el {fecha:%d/%m/%Y}: no hay precio de junta directiva.'


class CategoríaBebidaForm(forms.ModelForm):
    class Meta:
        model = CategoríaBebida
        fields = ['nombre']


class BebidaForm(forms.ModelForm):
    class Meta:
        model = Bebida
        fields = ['categoría', 'nombre', 'precio_venta', 'stock_mínimo']
        labels = {'categoría': 'Categoría', 'stock_mínimo': 'Stock mínimo'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['categoría'].empty_label = 'Elige una categoría'


class StockBebidaForm(forms.ModelForm):
    bebida = elegir_bebida()

    class Meta:
        model = StockBebida
        fields = ['fecha', 'bebida', 'cantidad', 'precio_compra']
        widgets = {
            'fecha': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
        }


class FormaPagoEnBotonesMixin:
    """La forma de pago va como botones de radio, sin la opción de «sin elegir»."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        forma_pago = self.fields['forma_pago']
        forma_pago.choices = [opción for opción in forma_pago.choices if opción[0]]


class VentaBebidaForm(FormaPagoEnBotonesMixin, forms.ModelForm):
    bebida = elegir_bebida(widget=PrecioSelect)

    class Meta:
        model = VentaBebida
        fields = ['fecha', 'bebida', 'cantidad', 'forma_pago']
        widgets = {
            'forma_pago': forms.RadioSelect,
            'fecha': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
        }

    tarifa = elegir_tarifa()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.precio_junta is not None:
            self.fields['tarifa'].initial = JUNTA
        # En el modelo puede quedar en blanco por las ventas antiguas, que no la
        # apuntaban; las nuevas sí tienen que decir cómo se han pagado.
        self.fields['forma_pago'].required = self.instance._state.adding

    def clean(self):
        cleaned_data = super().clean()
        # Se recalcula al guardar: el de la última compra hasta el día de la venta.
        self.instance.precio_junta = None
        bebida, fecha = cleaned_data.get('bebida'), cleaned_data.get('fecha')
        if cleaned_data.get('tarifa') == JUNTA and bebida and fecha:
            self.instance.precio_junta = bebida.precio_junta_en(fecha)
            if self.instance.precio_junta is None:
                self.add_error('tarifa', error_sin_precio_junta(bebida, fecha))
        return cleaned_data


class VentaAmbigúForm(FormaPagoEnBotonesMixin, forms.ModelForm):
    """Lo común a todas las bebidas de una venta en barra: el día, cómo se ha pagado y si
    se cobra con la tarifa de socia o con la de junta directiva."""

    tarifa = elegir_tarifa()

    class Meta:
        model = VentaBebida
        fields = ['fecha', 'forma_pago']
        widgets = {
            'forma_pago': forms.RadioSelect,
            'fecha': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['forma_pago'].required = True


class LíneaVentaBebidaForm(forms.ModelForm):
    """Una bebida de la venta, con sus unidades; la fecha y la forma de pago son las de la venta."""

    bebida = elegir_bebida(widget=PrecioSelect)

    class Meta:
        model = VentaBebida
        fields = ['bebida', 'cantidad']


class BaseLíneasVentaFormSet(forms.BaseModelFormSet):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault('queryset', VentaBebida.objects.none())
        super().__init__(*args, **kwargs)

    def aplicar(self, fecha, forma_pago, tarifa):
        """Antes de validar: el stock y el precio de junta directiva dependen de la fecha, que es la de la venta."""
        self.fecha, self.tarifa = fecha, tarifa
        for form in self.forms:
            form.instance.fecha = fecha
            form.instance.forma_pago = forma_pago

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        rellenas = [form for form in self.forms if form.has_changed()]
        if not rellenas:
            raise forms.ValidationError('Añade al menos una bebida.')
        if self.tarifa == JUNTA and self.fecha:
            for form in rellenas:
                bebida = form.cleaned_data['bebida']
                form.instance.precio_junta = bebida.precio_junta_en(self.fecha)
                if form.instance.precio_junta is None:
                    form.add_error('bebida', error_sin_precio_junta(bebida, self.fecha))
        bebidas = [form.cleaned_data['bebida'] for form in rellenas if 'bebida' in form.cleaned_data]
        repetidas = {str(bebida) for bebida in bebidas if bebidas.count(bebida) > 1}
        if repetidas:
            # Cada línea mira el stock por su cuenta: juntas podrían pasarse de lo que hay.
            raise forms.ValidationError(
                f'{", ".join(sorted(repetidas))} sale en más de una línea: suma sus unidades en una sola.')


LíneasVentaFormSet = forms.modelformset_factory(
    VentaBebida, form=LíneaVentaBebidaForm, formset=BaseLíneasVentaFormSet, extra=1)


class CamisetaChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, camiseta):
        return f'{camiseta} — {camiseta.precio_venta} €'


def elegir_camiseta(widget=forms.Select):
    return CamisetaChoiceField(
        label='Camiseta', queryset=Camiseta.objects.all(), empty_label='Elige una camiseta', widget=widget)


class StockCamisetaForm(forms.ModelForm):
    camiseta = elegir_camiseta()

    class Meta:
        model = StockCamiseta
        fields = ['camiseta', 'fecha', 'cantidad']
        widgets = {
            'fecha': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
        }


class VentaCamisetaForm(FormaPagoEnBotonesMixin, forms.ModelForm):
    camiseta = elegir_camiseta(widget=PrecioSelect)

    class Meta:
        model = VentaCamiseta
        fields = ['fecha', 'camiseta', 'cantidad', 'forma_pago']
        widgets = {
            'forma_pago': forms.RadioSelect,
            'fecha': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
        }
