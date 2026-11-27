from django.urls import path

from .views import (
    ClaseDeleteView,
    ClaseListView,
    ClaseUpdateView,
    CursoCreateView,
    CursoDeleteView,
    CursoDetailView,
    CursoUpdateView,
    DashboardView,
    DesmatricularAlumnaView,
    IniciarClaseView,
    MatricularAlumnaView,
    MatrículaListView,
    MatrículaUpdateView,
    TerminarClaseView,
)

urlpatterns = [
    path('panel/', DashboardView.as_view(), name='dashboard'),
    path('cursos/<int:pk>/', CursoDetailView.as_view(), name='curso_detalle'),
    path('cursos/nuevo/', CursoCreateView.as_view(), name='curso_nuevo'),
    path('cursos/<int:pk>/editar/', CursoUpdateView.as_view(), name='curso_editar'),
    path('cursos/<int:pk>/eliminar/', CursoDeleteView.as_view(), name='curso_eliminar'),
    path('cursos/<int:pk>/iniciar-clase/', IniciarClaseView.as_view(), name='clase_iniciar'),
    path('clases/', ClaseListView.as_view(), name='clases'),
    path('clases/<int:pk>/editar/', ClaseUpdateView.as_view(), name='clase_editar'),
    path('clases/<int:pk>/eliminar/', ClaseDeleteView.as_view(), name='clase_eliminar'),
    path('clases/<int:pk>/terminar/', TerminarClaseView.as_view(), name='clase_terminar'),
    path('cursos/<int:pk>/alumnos/<int:alumno_pk>/desmatricular/', 
         DesmatricularAlumnaView.as_view(), name='alumno_desmatricular'),
    path('matriculas/', MatrículaListView.as_view(), name='matriculas'),
    path('matriculas/<int:pk>/editar/', MatrículaUpdateView.as_view(), name='matricula_editar'),
    path('alumnos/matricular/', MatricularAlumnaView.as_view(), name='alumno_matricular'),
]
