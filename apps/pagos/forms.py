from collections import defaultdict

from bootstrap_datepicker_plus.widgets import MonthPickerInput
from django import forms

from apps.clases.models import Alumno, Curso, Matrícula

from .models import FORMAS_PAGO_PENDIENTES, Modalidad, Pago


class FormaPagoSelect(forms.RadioSelect):
    """Enseña también las formas de pago aún sin activar, pero sin dejar elegirlas."""

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        if value in FORMAS_PAGO_PENDIENTES:
            option['attrs']['disabled'] = True
            option['label'] = f'{label} (pendiente de activar)'
        return option


class AlumnaChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, alumno):
        return f'{alumno.socio.nombre} ({alumno.socio.documento})'


class CursoChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, curso):
        return curso.nombre


class PagoForm(forms.ModelForm):
    # Primero la alumna y luego el curso, que se limita a aquellos en los que está
    # matriculada: no se le puede cobrar a nadie un curso al que no va.
    alumno = AlumnaChoiceField(
        label='Alumna',
        queryset=Alumno.objects.filter(pk__in=Matrícula.objects.values('alumno'))
        .select_related('socio').order_by('socio__nombre'),
        empty_label='Elige una alumna',
        help_text='Solo aparecen las alumnas matriculadas en algún curso.')
    curso = CursoChoiceField(
        label='Curso',
        queryset=Curso.objects.filter(pk__in=Matrícula.objects.values('curso')).order_by('nombre'),
        empty_label='Elige un curso',
        help_text='Solo los cursos en los que está matriculada la alumna.')
    # Se paga por meses naturales: basta con elegir el mes, y se guarda su día 1. La
    # clase suelta no lo necesita, porque cubre el día del pago.
    desde = forms.DateField(
        label='Desde',
        required=False,
        widget=MonthPickerInput,
        help_text='Mes en que empieza lo que cubre el pago. En una clase suelta o un pago '
                  'único no hace falta.')

    class Meta:
        model = Pago
        fields = ['alumno', 'curso', 'modalidad', 'desde', 'importe', 'forma_pago', 'fecha', 'recibo_enviado']
        widgets = {
            'modalidad': forms.RadioSelect,
            'forma_pago': FormaPagoSelect,
            'fecha': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
        }

    # En el mismo orden que la venta de bebidas: fecha, a quién, importe y forma de pago.
    field_order = ['fecha', 'alumno', 'curso', 'importe', 'forma_pago', 'modalidad', 'desde',
                   'recibo_enviado']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Las opciones van como botones de radio: el guion de «sin elegir» sobra.
        for campo in ('modalidad', 'forma_pago'):
            self.fields[campo].choices = self.fields[campo].choices[1:]
        if self.instance.pk and not Matrícula.objects.filter(
                alumno=self.instance.alumno_id, curso=self.instance.curso_id).exists():
            # Se desmatriculó: el pago sigue siendo suyo, pero ya no se puede elegir en
            # la lista, así que no se deja cambiar a quién se cobró.
            del self.fields['alumno']
            del self.fields['curso']

    @property
    def cursos_por_alumna(self):
        """Para encadenar los dos desplegables en el navegador: los cursos de cada alumna."""
        cursos = defaultdict(list)
        for alumno, curso in Matrícula.objects.values_list('alumno', 'curso'):
            cursos[alumno].append(curso)
        return cursos

    def clean(self):
        cleaned_data = super().clean()
        modalidad, desde = cleaned_data.get('modalidad'), cleaned_data.get('desde')
        alumno = cleaned_data.get('alumno')
        curso = cleaned_data.get('curso') or (self.instance.curso if self.instance.pk else None)
        if alumno and cleaned_data.get('curso') and not Matrícula.objects.filter(alumno=alumno, curso=curso).exists():
            self.add_error('curso', f'{alumno.socio.nombre} no está matriculada en {curso.nombre}.')
        if modalidad == Modalidad.CLASE:
            cleaned_data['desde'] = cleaned_data.get('fecha')
        elif modalidad == Modalidad.PUNTUAL:
            # Cubre el curso entero: empieza con él, o el día del pago si aún no tiene sesiones.
            cleaned_data['desde'] = (curso and curso.primer_día) or cleaned_data.get('fecha')
        elif modalidad and not desde:
            self.add_error('desde', 'Elige el mes en que empieza lo que cubre el pago.')
        elif desde:
            cleaned_data['desde'] = desde.replace(day=1)
        return cleaned_data
