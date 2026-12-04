from bootstrap_datepicker_plus.widgets import DatePickerInput
from django import forms

from .models import Nota, Socio


class SocioForm(forms.ModelForm):
    CONSENTIMIENTOS_OBLIGATORIOS = ('acepta_tratamiento_datos', 'acepta_inscripción')

    class Meta:
        model = Socio
        fields = ['nombre', 'tipo_documento', 'documento', 'teléfono', 'email',
                  'acepta_tratamiento_datos', 'acepta_inscripción',
                  'quiere_comunicaciones', 'quiere_whatsapp']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Django genera los BooleanField del modelo siempre como opcionales, así que
        # los consentimientos legales hay que exigirlos aquí.
        for consentimiento in self.CONSENTIMIENTOS_OBLIGATORIOS:
            if consentimiento in self.fields:
                self.fields[consentimiento].required = True


class SocioEditarForm(SocioForm):
    """La ficha de una socia ya dada de alta: los consentimientos legales los aceptó al
    darse de alta y no se tocan, así que no salen."""

    class Meta(SocioForm.Meta):
        fields = [campo for campo in SocioForm.Meta.fields
                  if campo not in SocioForm.CONSENTIMIENTOS_OBLIGATORIOS]


class SocioChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, socio):
        return f'{socio.nombre} ({socio.documento})'


class NotaForm(forms.ModelForm):
    class Meta:
        model = Nota
        fields = ['fecha', 'texto']
        widgets = {
            'fecha': DatePickerInput,
            'texto': forms.Textarea(attrs={'rows': 5}),
        }
