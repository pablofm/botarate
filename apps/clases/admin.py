from django.contrib import admin

from .forms import ClaseForm, CursoForm
from .models import Alumno, Clase, Curso, DíaSemana, Matrícula, Sesión


class MatrículaInline(admin.TabularInline):
    """Las alumnas del curso, con su matrícula."""

    model = Matrícula
    fields = ('alumno', 'exento_pago')
    verbose_name = 'alumna'
    verbose_name_plural = 'alumnas'
    autocomplete_fields = ('alumno',)
    extra = 1


class SesiónInline(admin.TabularInline):
    """Las fechas de un curso puntual, cada una con su horario."""

    model = Sesión
    fields = ('fecha', 'hora_inicio', 'hora_fin')
    extra = 1


class CursoDeLaAlumnaInline(admin.TabularInline):
    """Los cursos de la alumna, con su matrícula."""

    model = Matrícula
    fields = ('curso', 'exento_pago')
    verbose_name = 'curso'
    verbose_name_plural = 'cursos'
    extra = 1


class DíaSemanaFilter(admin.SimpleListFilter):
    title = 'día de la semana'
    parameter_name = 'día'

    def lookups(self, request, model_admin):
        return DíaSemana.choices

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(días_semana__contains=[int(self.value())])
        return queryset


@admin.register(Curso)
class CursoAdmin(admin.ModelAdmin):
    form = CursoForm
    list_display = ('nombre', 'tipo', 'periodo_display', 'horario_display',
                    'profesor_principal', 'total_alumnos')
    list_filter = ('tipo', DíaSemanaFilter, 'profesor_principal', 'profesores_sustitutos')
    search_fields = ('nombre',)
    filter_horizontal = ('profesores_sustitutos',)
    fieldsets = [
        (None, {'fields': ('nombre', 'tipo', 'profesor_principal', 'profesores_sustitutos')}),
        ('Curso anual', {
            'fields': ('mes_inicio', 'mes_fin', 'días_semana', 'hora_inicio', 'hora_fin'),
            'description': 'Solo para los cursos anuales. Las fechas de los puntuales van en sus sesiones, más abajo.',
        }),
    ]
    inlines = [SesiónInline, MatrículaInline]

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related('sesiones')

    @admin.display(description='Periodo')
    def periodo_display(self, curso):
        return curso.periodo_display

    @admin.display(description='Horario')
    def horario_display(self, curso):
        return curso.horario_display

    @admin.display(description='Alumnos')
    def total_alumnos(self, curso):
        return curso.alumnos.count()


@admin.register(Alumno)
class AlumnoAdmin(admin.ModelAdmin):
    list_display = ('socio', 'cursos_display')
    list_filter = ('cursos',)
    search_fields = ('socio__nombre', 'socio__documento', 'socio__teléfono', 'socio__email')
    autocomplete_fields = ('socio',)
    inlines = [CursoDeLaAlumnaInline]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('socio').prefetch_related('cursos')

    @admin.display(description='Cursos')
    def cursos_display(self, alumno):
        return ', '.join(curso.nombre for curso in alumno.cursos.all()) or '—'


@admin.register(Clase)
class ClaseAdmin(admin.ModelAdmin):
    form = ClaseForm
    list_display = ('curso', 'profesor', 'inicio', 'fin', 'total_asistentes')
    list_filter = ('curso', 'profesor')
    date_hierarchy = 'inicio'
    filter_horizontal = ('asistentes',)

    @admin.display(description='Asistentes')
    def total_asistentes(self, clase):
        return clase.asistentes.count()