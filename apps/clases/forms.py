from bootstrap_datepicker_plus.widgets import DateTimePickerInput
from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q

from apps.socios.forms import SocioChoiceField
from apps.socios.models import Socio

from .models import PROFESOR_EXTERNO_EMAIL, Alumno, Clase, Curso, DíaSemana, Matrícula, Sesión


class MesInput(forms.DateInput):
    """Se elige el mes y el año; el modelo lo guarda como el día 1."""

    input_type = 'month'

    def __init__(self):
        super().__init__(format='%Y-%m', attrs={'placeholder': 'AAAA-MM'})


class CursoForm(forms.ModelForm):
    días_semana = forms.TypedMultipleChoiceField(
        label='Días de la semana',
        help_text=Curso._meta.get_field('días_semana').help_text,
        choices=DíaSemana,
        coerce=int,
        required=False,
        widget=forms.CheckboxSelectMultiple)
    mes_inicio = forms.DateField(
        label='Mes de inicio', required=False, input_formats=['%Y-%m', '%Y-%m-%d'], widget=MesInput(),
        help_text='Solo en los anuales.')
    mes_fin = forms.DateField(
        label='Mes de fin', required=False, input_formats=['%Y-%m', '%Y-%m-%d'], widget=MesInput(),
        help_text='Solo en los anuales: el último mes en que hay clase.')

    class Meta:
        model = Curso
        fields = ['nombre', 'tipo', 'finalizado', 'profesor_principal', 'nombre_profesor_externo',
                  'profesores_sustitutos',
                  'mes_inicio', 'mes_fin', 'días_semana', 'hora_inicio', 'hora_fin',
                  'porcentaje_botarate', 'porcentaje_profesor']
        widgets = {
            'tipo': forms.RadioSelect,
            'profesores_sustitutos': forms.CheckboxSelectMultiple,
            'hora_inicio': forms.TimeInput(attrs={'type': 'time'}, format='%H:%M'),
            'hora_fin': forms.TimeInput(attrs={'type': 'time'}, format='%H:%M'),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Todas las cuentas, también las que no se han activado: se crean inactivas hasta que
        # su dueño pone contraseña, y un profesor puede dar clase sin entrar nunca a la aplicación.
        profesorado = get_user_model().objects.order_by('nombre', 'email')
        # Solo quien está marcado como profesor; pero los que ya tiene el curso se quedan en
        # la lista aunque no lo estén, para poder seguir editándolo sin perderlos.
        self.fields['profesor_principal'].queryset = profesorado.filter(
            Q(es_profesor=True) | Q(pk=self.instance.profesor_principal_id))
        sustitutos_actuales = self.instance.profesores_sustitutos.all() if self.instance.pk else []
        self.fields['profesores_sustitutos'].queryset = profesorado.filter(
            Q(es_profesor=True) | Q(pk__in=sustitutos_actuales))
        self.fields['profesor_principal'].empty_label = 'Elige un profesor'
        self.fields['nombre_profesor_externo'].label = 'Nombre'
        # En el modelo pueden ir vacíos por los cursos de antes; aquí se piden siempre.
        for campo in ('porcentaje_botarate', 'porcentaje_profesor'):
            self.fields[campo].required = True
            self.fields[campo].widget.attrs.update({'min': 0, 'max': 100})

    @property
    def profesor_externo_pk(self):
        """Para enseñar el nombre solo cuando se elige el profesor externo."""
        externo = get_user_model().objects.filter(email=PROFESOR_EXTERNO_EMAIL).first()
        return externo.pk if externo else ''

    def clean_días_semana(self):
        return sorted(set(self.cleaned_data['días_semana'])) or None

    def clean_tipo(self):
        tipo = self.cleaned_data['tipo']
        # Cada tipo se paga con sus modalidades: al cambiarlo, los pagos ya hechos dejarían
        # de cuadrar y el aviso de pagos los daría por no pagados.
        if self.instance.pk and tipo != self.instance.tipo and self.instance.pagos.exists():
            raise forms.ValidationError(
                'No se puede cambiar el tipo: el curso ya tiene pagos registrados, que se '
                'hicieron con las modalidades de un curso '
                f'{self.instance.get_tipo_display().lower()}.')
        return tipo

    def clean(self):
        cleaned_data = super().clean()
        principal = cleaned_data.get('profesor_principal')
        sustitutos = cleaned_data.get('profesores_sustitutos')
        if principal and sustitutos and principal in sustitutos:
            raise forms.ValidationError(
                f'{principal} ya es el profesor principal: los sustitutos han de ser otros.')
        botarate = cleaned_data.get('porcentaje_botarate')
        profesor = cleaned_data.get('porcentaje_profesor')
        if botarate is not None and profesor is not None and botarate + profesor != 100:
            self.add_error('porcentaje_profesor', f'Con el {botarate} % para Botarate, al profesor le toca '
                                                  f'el {100 - botarate} %: entre los dos tienen que sumar 100.')
        return cleaned_data


class SesiónForm(forms.ModelForm):
    class Meta:
        model = Sesión
        fields = ['fecha', 'hora_inicio', 'hora_fin']
        widgets = {
            'fecha': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
            'hora_inicio': forms.TimeInput(attrs={'type': 'time'}, format='%H:%M'),
            'hora_fin': forms.TimeInput(attrs={'type': 'time'}, format='%H:%M'),
        }


class BaseSesiónFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        # El curso ya trae el tipo elegido en el formulario, aunque aún no se haya guardado.
        if not self.instance.es_puntual:
            return
        # Cuentan las ya guardadas aunque no se toquen, y las nuevas que se hayan rellenado.
        sesiones = [form for form in self.forms
                    if (form.instance.pk or form.has_changed()) and not self._should_delete_form(form)]
        if not sesiones:
            raise forms.ValidationError('Un curso puntual necesita al menos una sesión.')


SesiónFormSet = forms.inlineformset_factory(
    Curso, Sesión, form=SesiónForm, formset=BaseSesiónFormSet, extra=0, can_delete=True)


class MatricularAlumnaForm(forms.Form):
    """Da de alta como alumna a alguien que ya es socia: no se piden datos otra vez."""

    socio = SocioChoiceField(
        label='Socia',
        queryset=Socio.objects.all(),
        empty_label='Elige una socia',
        help_text='Si no aparece, hay que darla de alta antes como socia.')
    # En un curso terminado ya no se tocan las matrículas.
    curso = forms.ModelChoiceField(
        label='Curso', queryset=Curso.objects.filter(finalizado=False), empty_label=None,
        error_messages={'invalid_choice': 'Ese curso no existe o ha terminado, y en uno terminado ya no se '
                                          'pueden modificar las matrículas.'})
    exento_pago = forms.BooleanField(
        label='Exenta de pago', required=False, help_text=Matrícula._meta.get_field('exento_pago').help_text)

    class Media:
        css = {'all': ['https://cdn.jsdelivr.net/npm/select2@4.1.0-rc.0/dist/css/select2.min.css',
                       'https://cdn.jsdelivr.net/npm/select2-bootstrap-5-theme@1.3.0/dist/select2-bootstrap-5-theme.min.css']}
        js = ['https://cdn.jsdelivr.net/npm/select2@4.1.0-rc.0/dist/js/select2.min.js',
              'https://cdn.jsdelivr.net/npm/select2@4.1.0-rc.0/dist/js/i18n/es.js']

    def socias_por_curso(self):
        """Las socias que ya están en cada curso, para quitarlas de la lista al elegirlo."""
        socias = {}
        for curso, socia in Matrícula.objects.values_list('curso_id', 'alumno__socio_id'):
            socias.setdefault(curso, []).append(socia)
        return socias

    def clean(self):
        cleaned_data = super().clean()
        socio = cleaned_data.get('socio')
        curso = cleaned_data.get('curso')
        if socio and curso and Alumno.objects.filter(socio=socio, cursos=curso).exists():
            raise forms.ValidationError(f'{socio} ya está matriculada en {curso.nombre}.')
        return cleaned_data

    def matricular(self):
        alumno, _ = Alumno.objects.get_or_create(socio=self.cleaned_data['socio'])
        Matrícula.objects.create(
            alumno=alumno, curso=self.cleaned_data['curso'], exento_pago=self.cleaned_data['exento_pago'])
        return alumno


class TerminarClaseForm(forms.ModelForm):
    class Meta:
        model = Clase
        fields = ['asistentes', 'reporte']
        labels = {'asistentes': 'Alumnas que han asistido'}
        widgets = {'asistentes': forms.CheckboxSelectMultiple}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['asistentes'].queryset = self.instance.curso.alumnos.all()


class ClaseForm(forms.ModelForm):
    class Meta:
        model = Clase
        fields = '__all__'
        widgets = {
            'inicio': DateTimePickerInput,
            'fin': DateTimePickerInput(range_from='inicio'),
        }

    def clean(self):
        cleaned_data = super().clean()
        curso = cleaned_data.get('curso')
        asistentes = cleaned_data.get('asistentes')
        if curso and asistentes:
            admitidos = set(curso.alumnos.values_list('pk', flat=True))
            if self.instance.pk and 'curso' not in self.changed_data:
                # Quien ya constaba como asistente sigue valiendo aunque luego se desmatriculara.
                admitidos.update(self.instance.asistentes.values_list('pk', flat=True))
            ajenos = [str(alumno) for alumno in asistentes if alumno.pk not in admitidos]
            if ajenos:
                raise forms.ValidationError(
                    f"Estos alumnos no están matriculados en {curso.nombre}: {', '.join(ajenos)}")
        return cleaned_data
