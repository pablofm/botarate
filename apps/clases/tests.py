import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.pagos.context_processors import matrículas_por_pagar
from apps.pagos.models import FormaPago, Modalidad, Pago
from apps.socios.models import Socio

from .forms import CursoForm
from .models import Alumno, Clase, Curso, DíaSemana, Matrícula, Sesión, TipoCurso

# Lo que se pide siempre en el formulario del curso: cómo se reparten los ingresos.
REPARTO = {'porcentaje_botarate': 30, 'porcentaje_profesor': 70}


class MatricularAlumnaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.administrativo = get_user_model().objects.create_user(
            email='admin@botarate.es', password='x', is_active=True, is_staff=True, junta_directiva=True)
        cls.profesor = get_user_model().objects.create_user(
            email='profe@botarate.es', password='x', is_active=True)
        cls.curso = Curso.objects.create(
            nombre='Acrobacia',
            mes_inicio=datetime.date(2026, 9, 1),
            mes_fin=datetime.date(2027, 6, 1),
            días_semana=[DíaSemana.MARTES],
            hora_inicio=datetime.time(18, 0),
            hora_fin=datetime.time(19, 30),
            profesor_principal=cls.profesor)
        cls.otro_curso = Curso.objects.create(
            nombre='Esgrima escénica',
            mes_inicio=datetime.date(2026, 9, 1),
            mes_fin=datetime.date(2027, 6, 1),
            días_semana=[DíaSemana.VIERNES],
            hora_inicio=datetime.time(18, 0),
            hora_fin=datetime.time(19, 30),
            profesor_principal=cls.profesor)
        cls.socia = Socio.objects.create(
            nombre='Ana Ruiz', documento='12345678Z', teléfono='600 123 456', email='ana@example.com')

    def setUp(self):
        self.client.force_login(self.administrativo)

    def test_se_matricula_eligiendo_socia_sin_repetir_sus_datos(self):
        respuesta = self.client.post(
            reverse('alumno_matricular'), {'socio': self.socia.pk, 'curso': self.curso.pk})

        self.assertRedirects(respuesta, reverse('curso_detalle', args=[self.curso.pk]))
        alumna = Alumno.objects.get(socio=self.socia)
        self.assertQuerySetEqual(alumna.cursos.all(), [self.curso])

    def test_se_puede_matricular_exenta_de_pago(self):
        self.client.post(reverse('alumno_matricular'), {'socio': self.socia.pk, 'curso': self.curso.pk})
        self.client.post(
            reverse('alumno_matricular'), {'socio': self.socia.pk, 'curso': self.otro_curso.pk, 'exento_pago': 'on'})

        self.assertQuerySetEqual(
            Matrícula.objects.order_by('curso__nombre').values_list('curso__nombre', 'exento_pago'),
            [('Acrobacia', False), ('Esgrima escénica', True)])
        # En el listado se ve qué matrícula no paga.
        html = self.client.get(reverse('matriculas')).content.decode().split('<main', 1)[1]
        self.assertIn('Esgrima escénica · exenta de pago', html)
        self.assertNotIn('Acrobacia · exenta de pago', html)

    def test_la_misma_socia_puede_ir_a_varios_cursos_con_una_sola_ficha(self):
        for curso in (self.curso, self.otro_curso):
            self.client.post(reverse('alumno_matricular'), {'socio': self.socia.pk, 'curso': curso.pk})

        self.assertEqual(Alumno.objects.count(), 1)
        self.assertQuerySetEqual(
            Alumno.objects.get().cursos.order_by('nombre'), [self.curso, self.otro_curso])

    def test_no_se_puede_matricular_dos_veces_en_el_mismo_curso(self):
        datos = {'socio': self.socia.pk, 'curso': self.curso.pk}
        self.client.post(reverse('alumno_matricular'), datos)

        respuesta = self.client.post(reverse('alumno_matricular'), datos)

        self.assertContains(respuesta, 'ya está matriculada en Acrobacia')
        self.assertEqual(Alumno.objects.get().cursos.count(), 1)

    def test_el_formulario_sabe_qué_socias_ya_están_en_cada_curso_para_quitarlas_de_la_lista(self):
        otra = Socio.objects.create(
            nombre='Eva Gil', documento='X1234567L', teléfono='600 999 888', email='eva@example.com')
        self.client.post(reverse('alumno_matricular'), {'socio': self.socia.pk, 'curso': self.curso.pk})

        respuesta = self.client.get(reverse('alumno_matricular'), {'curso': self.curso.pk})

        self.assertEqual(respuesta.context['form'].socias_por_curso(), {self.curso.pk: [self.socia.pk]})
        self.assertContains(respuesta, 'id="socias-por-curso"')
        self.assertContains(respuesta, 'select2.min.js')
        # Sin JavaScript siguen saliendo todas; si se elige a una que ya está, lo dice al guardar.
        self.assertContains(respuesta, f'<option value="{otra.pk}">')

    def test_el_profesorado_no_matricula_ni_desmatricula_ni_en_sus_cursos(self):
        alumna = Alumno.objects.create(socio=self.socia)
        alumna.cursos.add(self.curso)
        self.client.force_login(self.profesor)

        self.assertEqual(self.client.get(reverse('alumno_matricular')).status_code, 403)
        respuesta = self.client.post(
            reverse('alumno_matricular'), {'socio': self.socia.pk, 'curso': self.otro_curso.pk})
        self.assertEqual(respuesta.status_code, 403)
        respuesta = self.client.post(reverse('alumno_desmatricular', args=[self.curso.pk, alumna.pk]))
        self.assertEqual(respuesta.status_code, 403)
        self.assertQuerySetEqual(alumna.cursos.all(), [self.curso])

        self.assertEqual(self.client.get(reverse('matriculas')).status_code, 403)
        self.assertNotContains(self.client.get(reverse('dashboard')), 'Matrículas')
        ficha = self.client.get(reverse('curso_detalle', args=[self.curso.pk]))
        self.assertNotContains(ficha, 'Matricular alumna')
        self.assertNotContains(ficha, 'Eliminar matrícula')

    def test_en_el_curso_la_alumna_lleva_a_su_matrícula_y_solo_para_la_administración(self):
        alumna = Alumno.objects.create(socio=self.socia)
        alumna.cursos.add(self.curso)
        detalle = reverse('curso_detalle', args=[self.curso.pk])
        matrícula = reverse('matricula_editar', args=[Matrícula.objects.get().pk])

        respuesta = self.client.get(detalle)
        self.assertContains(respuesta, f'<a href="{matrícula}">Ana Ruiz</a>', html=True)
        # La ficha de socia ya no se abre desde el curso, sino desde la matrícula.
        self.assertNotContains(respuesta, reverse('socio_editar', args=[self.socia.pk]))

        self.client.force_login(self.profesor)
        respuesta = self.client.get(detalle)
        self.assertContains(respuesta, 'Ana Ruiz')
        self.assertNotContains(respuesta, f'href="{matrícula}"')
        self.assertEqual(self.client.get(matrícula).status_code, 403)
        self.assertEqual(self.client.post(matrícula, {'exento_pago': 'on'}).status_code, 403)

    def test_en_la_matrícula_se_exime_de_pago(self):
        alumna = Alumno.objects.create(socio=self.socia)
        alumna.cursos.add(self.curso)
        matrícula = Matrícula.objects.get()
        url = reverse('matricula_editar', args=[matrícula.pk])

        self.assertContains(self.client.get(url), reverse('socio_editar', args=[self.socia.pk]))
        respuesta = self.client.post(url, {'exento_pago': 'on'})

        self.assertRedirects(respuesta, reverse('curso_detalle', args=[self.curso.pk]))
        matrícula.refresh_from_db()
        self.assertTrue(matrícula.exento_pago)
        self.assertContains(self.client.get(reverse('curso_detalle', args=[self.curso.pk])), 'exenta de pago')

    def test_el_listado_agrupa_los_cursos_bajo_el_nombre_de_cada_alumna(self):
        alumna = Alumno.objects.create(socio=self.socia)
        alumna.cursos.add(self.curso, self.otro_curso)

        respuesta = self.client.get(reverse('matriculas'))

        self.assertQuerySetEqual(respuesta.context['object_list'], [alumna])
        # El nombre aparece una sola vez en el listado, con sus dos cursos al lado (en la
        # cabecera vuelve a salir, en el aviso de pagos, porque no ha pagado ninguno).
        self.assertEqual(respuesta.content.decode().split('<main', 1)[1].count('Ana Ruiz'), 1)
        self.assertContains(respuesta, 'Acrobacia')
        self.assertContains(respuesta, 'Esgrima escénica')
        # El botón lleva al formulario de siempre.
        self.assertContains(respuesta, reverse('alumno_matricular'))

    def test_el_listado_no_saca_a_quien_se_ha_desmatriculado_de_todo(self):
        alumna = Alumno.objects.create(socio=self.socia)
        alumna.cursos.add(self.curso)
        alumna.cursos.remove(self.curso)

        respuesta = self.client.get(reverse('matriculas'))

        self.assertQuerySetEqual(respuesta.context['object_list'], [])
        self.assertNotContains(respuesta, 'Ana Ruiz')

    def test_la_navegacion_conoce_el_rol_en_cualquier_pagina(self):
        """El context processor da el rol también donde la vista no lo calcula."""
        clases = reverse('clases')

        self.assertContains(self.client.get(clases), 'Matrículas')

        self.client.force_login(self.profesor)
        self.assertNotContains(self.client.get(clases), 'Matrículas')


class ClaseListTests(TestCase):
    """El listado de clases enseña a cada cual las de los cursos que le tocan."""

    @classmethod
    def setUpTestData(cls):
        cls.administrativo = get_user_model().objects.create_user(
            email='admin@botarate.es', password='x', is_active=True, is_staff=True, junta_directiva=True)
        cls.profesor = get_user_model().objects.create_user(
            email='profe@botarate.es', password='x', is_active=True)
        cls.otro_profesor = get_user_model().objects.create_user(
            email='otro@botarate.es', password='x', is_active=True)
        cls.curso = Curso.objects.create(
            nombre='Acrobacia',
            mes_inicio=datetime.date(2026, 9, 1),
            mes_fin=datetime.date(2027, 6, 1),
            días_semana=[DíaSemana.MARTES],
            hora_inicio=datetime.time(18, 0),
            hora_fin=datetime.time(19, 30),
            profesor_principal=cls.profesor)
        cls.curso_ajeno = Curso.objects.create(
            nombre='Esgrima escénica',
            mes_inicio=datetime.date(2026, 9, 1),
            mes_fin=datetime.date(2027, 6, 1),
            días_semana=[DíaSemana.VIERNES],
            hora_inicio=datetime.time(18, 0),
            hora_fin=datetime.time(19, 30),
            profesor_principal=cls.otro_profesor)

        inicio = timezone.now() - datetime.timedelta(days=1)
        cls.clase = Clase.objects.create(
            curso=cls.curso, profesor=cls.profesor,
            inicio=inicio, fin=inicio + datetime.timedelta(hours=1))
        cls.clase_ajena = Clase.objects.create(
            curso=cls.curso_ajeno, profesor=cls.otro_profesor,
            inicio=inicio, fin=inicio + datetime.timedelta(hours=1),
            reporte='Se rompió un florete.')

    def test_el_profesorado_solo_ve_las_clases_de_sus_cursos(self):
        self.client.force_login(self.profesor)

        respuesta = self.client.get(reverse('clases'))

        self.assertQuerySetEqual(respuesta.context['object_list'], [self.clase])
        self.assertNotContains(respuesta, 'Se rompió un florete.')

    def test_la_administración_ve_todas_las_clases(self):
        self.client.force_login(self.administrativo)

        respuesta = self.client.get(reverse('clases'))

        self.assertQuerySetEqual(
            respuesta.context['object_list'], [self.clase, self.clase_ajena], ordered=False)

    def test_solo_la_administración_ve_y_usa_el_enlace_de_editar(self):
        editar = reverse('clase_editar', args=[self.clase.pk])

        self.client.force_login(self.administrativo)
        self.assertContains(self.client.get(reverse('clases')), editar)
        self.assertEqual(self.client.get(editar).status_code, 200)

        self.client.force_login(self.profesor)
        self.assertNotContains(self.client.get(reverse('clases')), editar)
        self.assertEqual(self.client.get(editar).status_code, 403)

    def test_la_administración_corrige_los_datos_de_una_clase(self):
        self.client.force_login(self.administrativo)

        respuesta = self.client.post(reverse('clase_editar', args=[self.clase.pk]), {
            'curso': self.curso.pk,
            'profesor': self.profesor.pk,
            'inicio': self.clase.inicio.isoformat(),
            'fin': self.clase.fin.isoformat(),
            'reporte': 'Se corrigió la hora.'})

        self.assertRedirects(respuesta, reverse('clases'))
        self.clase.refresh_from_db()
        self.assertEqual(self.clase.reporte, 'Se corrigió la hora.')

    def alumna_de_acrobacia(self, documento):
        alumna = Alumno.objects.create(socio=Socio.objects.create(
            nombre='Marta Ruiz', documento=documento, teléfono='600111222'))
        Matrícula.objects.create(alumno=alumna, curso=self.curso)
        return alumna

    def editar_clase(self, **datos):
        return self.client.post(reverse('clase_editar', args=[self.clase.pk]), {
            'curso': self.curso.pk,
            'profesor': self.profesor.pk,
            'inicio': self.clase.inicio.isoformat(),
            'fin': self.clase.fin.isoformat(),
            'reporte': 'Se corrigió la hora.',
            **datos})

    def test_al_editar_la_clase_se_conserva_la_asistencia_de_quien_se_desmatriculó(self):
        alumna = self.alumna_de_acrobacia('12345678Z')
        self.clase.asistentes.add(alumna)
        self.client.force_login(self.administrativo)

        self.client.post(reverse('alumno_desmatricular', args=[self.curso.pk, alumna.pk]))
        self.assertFalse(Matrícula.objects.filter(alumno=alumna).exists())
        self.assertQuerySetEqual(self.clase.asistentes.all(), [alumna])

        respuesta = self.editar_clase(asistentes=[alumna.pk])

        self.assertRedirects(respuesta, reverse('clases'))
        self.clase.refresh_from_db()
        self.assertEqual(self.clase.reporte, 'Se corrigió la hora.')
        self.assertQuerySetEqual(self.clase.asistentes.all(), [alumna])

    def test_no_se_añade_a_la_clase_a_quien_no_está_matriculada_ni_asistió(self):
        alumna = self.alumna_de_acrobacia('12345678Z')
        alumna.cursos.remove(self.curso)
        self.client.force_login(self.administrativo)

        self.assertContains(self.editar_clase(asistentes=[alumna.pk]), 'no están matriculados en Acrobacia')
        self.assertFalse(self.clase.asistentes.exists())

    def test_al_cambiar_la_clase_de_curso_no_valen_las_asistentes_del_anterior(self):
        alumna = self.alumna_de_acrobacia('12345678Z')
        self.clase.asistentes.add(alumna)
        self.client.force_login(self.administrativo)

        respuesta = self.editar_clase(curso=self.curso_ajeno.pk, asistentes=[alumna.pk])

        self.assertContains(respuesta, 'no están matriculados en Esgrima escénica')

    def test_la_administración_elimina_una_clase_terminada(self):
        eliminar = reverse('clase_eliminar', args=[self.clase.pk])
        self.client.force_login(self.administrativo)
        self.assertContains(self.client.get(reverse('clases')), eliminar)

        respuesta = self.client.post(eliminar)

        self.assertRedirects(respuesta, reverse('clases'))
        self.assertFalse(Clase.objects.filter(pk=self.clase.pk).exists())

    def test_no_se_elimina_una_clase_sin_terminar(self):
        abierta = Clase.objects.create(curso=self.curso, profesor=self.profesor, inicio=timezone.now())
        eliminar = reverse('clase_eliminar', args=[abierta.pk])
        self.client.force_login(self.administrativo)
        self.assertNotContains(self.client.get(reverse('clases')), eliminar)

        self.assertEqual(self.client.post(eliminar).status_code, 404)
        self.assertTrue(Clase.objects.filter(pk=abierta.pk).exists())

    def test_el_profesorado_no_elimina_clases_ni_las_suyas(self):
        eliminar = reverse('clase_eliminar', args=[self.clase.pk])
        self.assertEqual(self.clase.profesor, self.profesor)
        self.client.force_login(self.profesor)
        self.assertNotContains(self.client.get(reverse('clases')), eliminar)

        self.assertEqual(self.client.post(eliminar).status_code, 403)
        self.assertTrue(Clase.objects.filter(pk=self.clase.pk).exists())

    def test_la_administración_elimina_clases_que_dio_otro(self):
        eliminar = reverse('clase_eliminar', args=[self.clase_ajena.pk])
        self.client.force_login(self.administrativo)

        self.assertRedirects(self.client.post(eliminar), reverse('clases'))
        self.assertFalse(Clase.objects.filter(pk=self.clase_ajena.pk).exists())

    def test_el_formulario_de_editar_usa_el_selector_de_fecha_y_hora(self):
        self.client.force_login(self.administrativo)

        respuesta = self.client.get(reverse('clase_editar', args=[self.clase.pk]))

        self.assertContains(respuesta, 'id="id_inicio" data-dbdp-config')
        self.assertContains(respuesta, 'id="id_fin" data-dbdp-config')
        self.assertContains(respuesta, 'datepicker-widget.js')

    def test_un_sustituto_ve_las_clases_del_curso_que_sustituye(self):
        self.curso_ajeno.profesores_sustitutos.add(self.profesor)
        self.client.force_login(self.profesor)

        respuesta = self.client.get(reverse('clases'))

        self.assertQuerySetEqual(
            respuesta.context['object_list'], [self.clase, self.clase_ajena], ordered=False)


class PáginasTests(TestCase):
    """Las plantillas cogen los datos personales del socio, no del alumno."""

    @classmethod
    def setUpTestData(cls):
        cls.profesor = get_user_model().objects.create_user(
            email='profe@botarate.es', password='x', is_active=True)
        cls.curso = Curso.objects.create(
            nombre='Títeres',
            mes_inicio=datetime.date(2026, 9, 1),
            mes_fin=datetime.date(2027, 6, 1),
            días_semana=[DíaSemana.MIÉRCOLES],
            hora_inicio=datetime.time(19, 45),
            hora_fin=datetime.time(21, 15),
            profesor_principal=cls.profesor)
        socia = Socio.objects.create(
            nombre='Ana Ruiz', documento='12345678Z', teléfono='600 123 456', email='ana@example.com')
        Alumno.objects.create(socio=socia).cursos.add(cls.curso)

    def setUp(self):
        self.client.force_login(self.profesor)

    def test_la_ficha_del_curso_lista_a_las_alumnas_por_su_nombre(self):
        respuesta = self.client.get(reverse('curso_detalle', args=[self.curso.pk]))

        self.assertContains(respuesta, 'Ana Ruiz')

    def test_el_listado_de_socias_indica_a_qué_cursos_van(self):
        Socio.objects.create(
            nombre='Eva Gil', documento='X1234567L', teléfono='600 999 888', email='eva@example.com')
        self.client.force_login(get_user_model().objects.create_user(
            email='admin@botarate.es', password='x', is_active=True, junta_directiva=True))

        respuesta = self.client.get(reverse('socios'))

        self.assertContains(respuesta, 'Títeres')
        self.assertContains(respuesta, 'Eva Gil')
        self.assertContains(respuesta, 'No va a clase')

    def test_el_dashboard_cuenta_las_alumnas_del_curso(self):
        respuesta = self.client.get(reverse('dashboard'))

        cursos = {curso.pk: curso for curso in respuesta.context['object_list']}
        self.assertEqual(cursos[self.curso.pk].total_alumnos, 1)


class TiposDeCursoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.profesor = get_user_model().objects.create_user(
            email='profe@botarate.es', password='x', is_active=True, es_profesor=True)
        cls.anual = Curso.objects.create(
            nombre='Bufón', mes_inicio=datetime.date(2026, 9, 1), mes_fin=datetime.date(2027, 6, 1),
            días_semana=[DíaSemana.MIÉRCOLES], hora_inicio=datetime.time(19, 45),
            hora_fin=datetime.time(21, 15), profesor_principal=cls.profesor)
        cls.puntual = Curso.objects.create(
            nombre='Taller de máscaras', tipo=TipoCurso.PUNTUAL, profesor_principal=cls.profesor)
        for fecha, inicio, fin in [(datetime.date(2026, 11, 28), 10, 14),
                                   (datetime.date(2026, 11, 14), 10, 14),
                                   (datetime.date(2026, 11, 15), 16, 19)]:
            Sesión.objects.create(curso=cls.puntual, fecha=fecha,
                                  hora_inicio=datetime.time(inicio), hora_fin=datetime.time(fin))

    def test_el_anual_va_del_primer_día_del_mes_de_inicio_al_último_del_de_fin(self):
        self.assertEqual((self.anual.primer_día, self.anual.último_día),
                         (datetime.date(2026, 9, 1), datetime.date(2027, 6, 30)))
        self.assertEqual(self.anual.periodo_display, 'De septiembre de 2026 a junio de 2027')
        self.assertEqual(self.anual.horario_display, 'Miércoles, de 19:45 a 21:15')

    def test_el_anual_solo_se_imparte_sus_días_y_dentro_de_su_periodo(self):
        self.assertTrue(self.anual.se_imparte_el(datetime.date(2026, 11, 25)))  # Miércoles.
        self.assertFalse(self.anual.se_imparte_el(datetime.date(2026, 11, 26)))  # Jueves.
        self.assertFalse(self.anual.se_imparte_el(datetime.date(2027, 7, 7)))  # Miércoles de julio.

    def test_el_puntual_va_de_su_primera_sesión_a_la_última(self):
        self.assertEqual((self.puntual.primer_día, self.puntual.último_día),
                         (datetime.date(2026, 11, 14), datetime.date(2026, 11, 28)))
        self.assertEqual(self.puntual.periodo_display, 'Del 14/11/2026 al 28/11/2026')
        self.assertEqual(self.puntual.horario_display,
                         'sáb 14/11 de 10:00 a 14:00, dom 15/11 de 16:00 a 19:00, sáb 28/11 de 10:00 a 14:00')

    def test_el_puntual_solo_se_imparte_los_días_de_sus_sesiones(self):
        self.assertTrue(self.puntual.se_imparte_el(datetime.date(2026, 11, 15)))
        self.assertFalse(self.puntual.se_imparte_el(datetime.date(2026, 11, 21)))

    def test_el_anual_necesita_meses_días_y_horario(self):
        curso = Curso(nombre='Clown', profesor_principal=self.profesor)

        with self.assertRaises(ValidationError) as error:
            curso.clean()
        self.assertEqual(set(error.exception.message_dict),
                         {'mes_inicio', 'mes_fin', 'días_semana', 'hora_inicio', 'hora_fin'})

    def test_un_anual_a_medio_rellenar_se_puede_enseñar(self):
        curso = Curso(nombre='Clown', profesor_principal=self.profesor)

        self.assertEqual((str(curso), curso.horario_display, curso.periodo_display), ('Clown', '', 'Sin meses'))

    def test_el_anual_no_puede_acabar_antes_de_empezar(self):
        curso = Curso(nombre='Clown', profesor_principal=self.profesor, días_semana=[DíaSemana.LUNES],
                      hora_inicio=datetime.time(18), hora_fin=datetime.time(19),
                      mes_inicio=datetime.date(2026, 9, 1), mes_fin=datetime.date(2026, 6, 1))

        with self.assertRaisesMessage(ValidationError, 'Ha de ser el mismo mes de inicio o uno posterior.'):
            curso.clean()

    def test_la_base_de_datos_no_admite_un_anual_sin_meses(self):
        with self.assertRaises(IntegrityError):
            Curso.objects.create(nombre='Clown', días_semana=[DíaSemana.LUNES], hora_inicio=datetime.time(18),
                                 hora_fin=datetime.time(19), profesor_principal=self.profesor)

    def test_al_puntual_se_le_vacía_lo_del_anual(self):
        curso = Curso(nombre='Taller', tipo=TipoCurso.PUNTUAL, profesor_principal=self.profesor,
                      días_semana=[DíaSemana.LUNES], mes_inicio=datetime.date(2026, 9, 1))

        curso.clean()

        self.assertEqual((curso.días_semana, curso.mes_inicio), (None, None))

    def test_un_anual_no_tiene_sesiones(self):
        sesión = Sesión(curso=self.anual, fecha=datetime.date(2026, 11, 14),
                        hora_inicio=datetime.time(10), hora_fin=datetime.time(14))

        with self.assertRaisesMessage(ValidationError, 'Solo los cursos puntuales tienen sesiones.'):
            sesión.clean()

    def test_el_formulario_del_curso_pide_los_meses_por_mes_y_año(self):
        formulario = CursoForm(data={
            'nombre': 'Clown', 'tipo': TipoCurso.ANUAL, 'profesor_principal': self.profesor.pk, **REPARTO,
            'mes_inicio': '2026-09', 'mes_fin': '2027-06', 'días_semana': [DíaSemana.LUNES],
            'hora_inicio': '18:00', 'hora_fin': '19:30'})

        self.assertTrue(formulario.is_valid(), formulario.errors)
        curso = formulario.save()
        self.assertEqual((curso.mes_inicio, curso.mes_fin), (datetime.date(2026, 9, 1), datetime.date(2027, 6, 1)))

    def test_el_dashboard_enseña_las_sesiones_del_puntual(self):
        self.client.force_login(self.profesor)

        respuesta = self.client.get(reverse('dashboard'))

        self.assertContains(respuesta, 'Domingo 15/11/2026, de 16:00 a 19:00')
        self.assertContains(respuesta, 'Miércoles, de 19:45 a 21:15')
        self.assertContains(respuesta, 'De septiembre de 2026 a junio de 2027')
        self.assertNotContains(respuesta, '>Periodo<')
        self.assertContains(respuesta, '<th scope="col">Tipo</th>', html=True)
        self.assertContains(respuesta, '<td>Puntual</td>', html=True)
        self.assertContains(respuesta, '<td>Anual</td>', html=True)
        self.assertLess(respuesta.content.decode().index('>Tipo<'), respuesta.content.decode().index('>Curso<'))

    def test_el_dashboard_ordena_los_cursos_por_nombre(self):
        self.client.force_login(self.profesor)

        respuesta = self.client.get(reverse('dashboard'))

        nombres = [curso.nombre for curso in respuesta.context['object_list']]
        # Alfabético de verdad, sin poner las mayúsculas delante: «Clown avanzado» antes que «Clown Iniciación».
        self.assertEqual(nombres, sorted(nombres, key=str.casefold))
        self.assertLess(nombres.index('Bufón'), nombres.index('Taller de máscaras'))


class EliminarCursoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.administrativo = User.objects.create_user(
            email='admin@botarate.es', password='x', is_active=True, is_staff=True, junta_directiva=True)
        cls.profesor = User.objects.create_user(
            email='profe@botarate.es', password='x', is_active=True, es_profesor=True)
        cls.curso = Curso.objects.create(
            nombre='Taller de máscaras', tipo=TipoCurso.PUNTUAL, profesor_principal=cls.profesor)
        Sesión.objects.create(curso=cls.curso, fecha=datetime.date(2026, 11, 14),
                              hora_inicio=datetime.time(10), hora_fin=datetime.time(14))
        cls.socia = Socio.objects.create(
            nombre='Ana Ruiz', documento='12345678Z', teléfono='600 123 456', email='ana@example.com')
        cls.alumna = Alumno.objects.create(socio=cls.socia)
        cls.alumna.cursos.add(cls.curso)
        inicio = timezone.make_aware(datetime.datetime(2026, 11, 14, 10))
        clase = Clase.objects.create(curso=cls.curso, profesor=cls.profesor, inicio=inicio,
                                     fin=inicio + datetime.timedelta(hours=4))
        clase.asistentes.add(cls.alumna)
        cls.ficha = reverse('curso_detalle', args=[cls.curso.pk])
        cls.eliminar = reverse('curso_eliminar', args=[cls.curso.pk])

    def setUp(self):
        self.client.force_login(self.administrativo)

    def pagar(self):
        return Pago.objects.create(
            alumno=self.alumna, curso=self.curso, modalidad=Modalidad.PUNTUAL, desde=datetime.date(2026, 11, 14),
            importe=60, forma_pago=FormaPago.EFECTIVO, registrado_por=self.administrativo)

    def test_el_diálogo_lista_todo_lo_que_se_borra_con_el_curso(self):
        respuesta = self.client.get(self.ficha)

        self.assertContains(respuesta, 'Eliminar curso')
        self.assertContains(respuesta, 'Matrículas (1)')
        self.assertContains(respuesta, 'Sesiones (1)')
        self.assertContains(respuesta, 'sáb 14/11 de 10:00 a 14:00')
        self.assertContains(respuesta, 'Clases impartidas (1), con 1 asistencia')
        self.assertContains(respuesta, reverse('curso_eliminar', args=[self.curso.pk]))

    def test_el_diálogo_cubre_todas_las_relaciones_del_curso(self):
        # Si se añade otra relación al curso, hay que enseñarla también en el diálogo de eliminar.
        relaciones = {relación.get_accessor_name() for relación in Curso._meta.related_objects}
        self.assertEqual(relaciones, {'matrículas', 'alumnos', 'sesiones', 'clases', 'pagos'})

    def test_borra_el_curso_con_sus_sesiones_matrículas_y_clases_pero_no_a_las_socias(self):
        respuesta = self.client.post(self.eliminar)

        self.assertRedirects(respuesta, reverse('dashboard'))
        self.assertFalse(Curso.objects.filter(pk=self.curso.pk).exists())
        self.assertFalse(Sesión.objects.exists())
        self.assertFalse(Matrícula.objects.filter(alumno=self.alumna).exists())
        self.assertFalse(Clase.objects.exists())
        self.assertTrue(Alumno.objects.filter(pk=self.alumna.pk).exists())
        self.assertTrue(Socio.objects.filter(pk=self.socia.pk).exists())

    def test_con_pagos_no_se_puede_eliminar_y_el_diálogo_los_enseña(self):
        self.pagar()

        respuesta = self.client.get(self.ficha)
        self.assertContains(respuesta, 'No se puede eliminar: tiene 1 pago registrado.')
        self.assertContains(respuesta, 'Ana Ruiz: 60,00 €')
        self.assertNotContains(respuesta, f'action="{self.eliminar}"')

        respuesta = self.client.post(self.eliminar)
        self.assertRedirects(respuesta, self.ficha)
        self.assertTrue(Curso.objects.filter(pk=self.curso.pk).exists())

    def test_el_listado_de_alumnas_enseña_los_pagos_de_cada_una(self):
        self.assertContains(self.client.get(self.ficha), 'Sin pagos')

        self.pagar()

        respuesta = self.client.get(self.ficha)
        self.assertContains(respuesta, 'Pago único')
        self.assertContains(respuesta, '<strong>60,00 €</strong>')
        self.assertNotContains(respuesta, 'Sin pagos')

    def test_el_listado_de_alumnas_dice_qué_cubre_cada_pago_de_un_curso_anual(self):
        curso = Curso.objects.create(
            nombre='Bufón', mes_inicio=datetime.date(2026, 9, 1), mes_fin=datetime.date(2027, 6, 1),
            días_semana=[DíaSemana.MIÉRCOLES], hora_inicio=datetime.time(19, 45),
            hora_fin=datetime.time(21, 15), profesor_principal=self.profesor)
        self.alumna.cursos.add(curso)
        for modalidad, desde, importe in [(Modalidad.ANUAL, datetime.date(2026, 9, 1), 300),
                                          (Modalidad.TRIMESTRAL, datetime.date(2026, 10, 1), 90),
                                          (Modalidad.MENSUAL, datetime.date(2026, 11, 1), 35),
                                          (Modalidad.CLASE, datetime.date(2026, 11, 18), 12)]:
            Pago.objects.create(alumno=self.alumna, curso=curso, modalidad=modalidad, desde=desde,
                                importe=importe, forma_pago=FormaPago.EFECTIVO, registrado_por=self.administrativo)

        respuesta = self.client.get(reverse('curso_detalle', args=[curso.pk]))

        self.assertContains(respuesta, 'Anual')
        self.assertContains(respuesta, '<strong>300,00 €</strong>')
        self.assertContains(respuesta, 'Octubre–diciembre')
        self.assertContains(respuesta, 'Noviembre')
        self.assertContains(respuesta, 'Clase del 18/11')

    def test_a_quien_paga_se_le_puede_registrar_un_pago_desde_la_ficha(self):
        self.assertContains(self.client.get(self.ficha), f'{reverse("pago_nuevo")}?alumno={self.alumna.pk}')

    def test_con_el_pago_único_hecho_ya_no_se_registra_otro(self):
        self.pagar()

        self.assertNotContains(self.client.get(self.ficha), f'{reverse("pago_nuevo")}?alumno={self.alumna.pk}')

    def test_el_reparto_de_los_ingresos_sigue_los_porcentajes_del_curso(self):
        self.pagar()
        Curso.objects.filter(pk=self.curso.pk).update(porcentaje_botarate=30, porcentaje_profesor=70)

        reparto = self.client.get(self.ficha).context['ingresos']['reparto']

        self.assertEqual([(parte['porcentaje'], parte['cobrado'], parte['total']) for parte in reparto],
                         [(30, Decimal('18.00'), Decimal('18.00')), (70, Decimal('42.00'), Decimal('42.00'))])
        self.assertEqual(reparto[1]['nombre'], self.curso.profesor_display)

    def test_el_reparto_no_pierde_céntimos(self):
        Pago.objects.create(
            alumno=self.alumna, curso=self.curso, modalidad=Modalidad.PUNTUAL, desde=datetime.date(2026, 11, 14),
            importe=Decimal('10.01'), forma_pago=FormaPago.EFECTIVO, registrado_por=self.administrativo)
        Curso.objects.filter(pk=self.curso.pk).update(porcentaje_botarate=50, porcentaje_profesor=50)

        reparto = self.client.get(self.ficha).context['ingresos']['reparto']

        self.assertEqual(reparto[0]['cobrado'] + reparto[1]['cobrado'], Decimal('10.01'))

    def test_sin_porcentajes_avisa_de_que_falta_el_reparto(self):
        respuesta = self.client.get(self.ficha)

        self.assertIsNone(respuesta.context['ingresos']['reparto'])
        self.assertContains(respuesta, 'todavía no tiene definido cómo se reparten los ingresos')

    def test_en_la_columna_de_pagos_sale_si_la_alumna_está_exenta(self):
        Matrícula.objects.filter(alumno=self.alumna, curso=self.curso).update(exento_pago=True)

        respuesta = self.client.get(self.ficha)

        self.assertContains(respuesta, 'Exenta de pago')
        self.assertNotContains(respuesta, 'Sin pagos')
        # No paga, así que no tiene sentido registrarle un pago.
        self.assertNotContains(respuesta, f'{reverse("pago_nuevo")}?alumno={self.alumna.pk}')

    def test_el_menú_de_docencia_lleva_a_los_cursos_y_lo_marca_en_la_ficha(self):
        respuesta = self.client.get(self.ficha)

        self.assertRegex(respuesta.content.decode(),
                         rf'aria-current="page"\s+href="{reverse("dashboard")}">Cursos</a>')

    def test_el_profesorado_no_ve_los_pagos_de_las_alumnas(self):
        self.pagar()
        self.client.force_login(self.profesor)

        respuesta = self.client.get(self.ficha)
        self.assertNotContains(respuesta, '60,00 €')
        self.assertNotContains(respuesta, 'Sin pagos')

    def test_el_profesorado_ni_ve_el_botón_ni_puede_eliminar(self):
        self.client.force_login(self.profesor)

        self.assertNotContains(self.client.get(self.ficha), 'Eliminar curso')
        self.assertEqual(self.client.post(self.eliminar).status_code, 403)
        self.assertTrue(Curso.objects.filter(pk=self.curso.pk).exists())


class CrearYEditarCursoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.administrativo = User.objects.create_user(
            email='admin@botarate.es', password='x', is_active=True, is_staff=True, junta_directiva=True)
        cls.profesor = User.objects.create_user(
            email='profe@botarate.es', nombre='Falín', password='x', is_active=True, es_profesor=True)
        cls.sustituta = User.objects.create_user(
            email='sofia@botarate.es', nombre='Sofía', password='x', is_active=True, es_profesor=True)
        User.objects.create_user(email='pendiente@botarate.es', nombre='Sin activar', password='x', es_profesor=True)

    def setUp(self):
        self.client.force_login(self.administrativo)

    def sesiones(self, *filas, iniciales=0):
        datos = {'sesiones-TOTAL_FORMS': str(len(filas)), 'sesiones-INITIAL_FORMS': str(iniciales)}
        for índice, fila in enumerate(filas):
            datos.update({f'sesiones-{índice}-{campo}': valor for campo, valor in fila.items()})
        return datos

    def anual(self, **cambios):
        return {
            'nombre': 'Clown iniciación', 'tipo': TipoCurso.ANUAL, 'profesor_principal': self.profesor.pk, **REPARTO,
            'profesores_sustitutos': [self.sustituta.pk], 'mes_inicio': '2026-09', 'mes_fin': '2027-06',
            'días_semana': [DíaSemana.MARTES], 'hora_inicio': '18:00', 'hora_fin': '19:30',
            **self.sesiones(), **cambios,
        }

    def puntual(self, *filas, iniciales=0, **cambios):
        return {
            'nombre': 'Taller de máscaras', 'tipo': TipoCurso.PUNTUAL, 'profesor_principal': self.profesor.pk,
            **REPARTO,
            **self.sesiones(*filas, iniciales=iniciales), **cambios,
        }

    def test_de_principal_solo_se_ofrece_a_quien_es_profesor(self):
        sin_marcar = get_user_model().objects.create_user(email='rocio@botarate.es', nombre='Rocío', password='x')

        principales = CursoForm().fields['profesor_principal'].queryset

        self.assertIn(self.profesor, principales)
        self.assertNotIn(sin_marcar, principales)
        self.assertNotIn(self.administrativo, principales)

    def test_al_editar_se_mantiene_el_principal_aunque_no_esté_marcado_como_profesor(self):
        sin_marcar = get_user_model().objects.create_user(email='rocio@botarate.es', nombre='Rocío', password='x')
        curso = Curso.objects.create(nombre='Bufón', tipo=TipoCurso.PUNTUAL, profesor_principal=sin_marcar)

        self.assertIn(sin_marcar, CursoForm(instance=curso).fields['profesor_principal'].queryset)

    def test_de_sustituto_solo_se_ofrece_a_quien_es_profesor(self):
        sin_marcar = get_user_model().objects.create_user(email='rocio@botarate.es', nombre='Rocío', password='x')

        sustitutos = CursoForm().fields['profesores_sustitutos'].queryset

        self.assertIn(self.sustituta, sustitutos)
        self.assertNotIn(sin_marcar, sustitutos)
        self.assertNotIn(self.administrativo, sustitutos)

    def test_al_editar_se_mantienen_los_sustitutos_aunque_no_estén_marcados_como_profesores(self):
        sin_marcar = get_user_model().objects.create_user(email='rocio@botarate.es', nombre='Rocío', password='x')
        curso = Curso.objects.create(nombre='Bufón', tipo=TipoCurso.PUNTUAL, profesor_principal=self.profesor)
        curso.profesores_sustitutos.add(sin_marcar)

        sustitutos = CursoForm(instance=curso).fields['profesores_sustitutos'].queryset

        self.assertIn(sin_marcar, sustitutos)
        self.assertIn(self.sustituta, sustitutos)

    def test_el_formulario_ofrece_también_el_profesorado_sin_cuenta_activada(self):
        respuesta = self.client.get(reverse('curso_nuevo'))

        self.assertContains(respuesta, 'Falín')
        self.assertContains(respuesta, 'Sin activar')
        self.assertContains(respuesta, 'Añadir sesión')

    def test_crea_un_curso_anual(self):
        respuesta = self.client.post(reverse('curso_nuevo'), self.anual())

        curso = Curso.objects.get(nombre='Clown iniciación')
        self.assertRedirects(respuesta, reverse('curso_detalle', args=[curso.pk]))
        self.assertEqual((curso.mes_inicio, curso.mes_fin), (datetime.date(2026, 9, 1), datetime.date(2027, 6, 1)))
        self.assertEqual(curso.horario_display, 'Martes, de 18:00 a 19:30')
        self.assertEqual(list(curso.profesores_sustitutos.all()), [self.sustituta])

    def test_un_anual_sin_meses_no_se_crea(self):
        respuesta = self.client.post(reverse('curso_nuevo'), self.anual(mes_inicio='', mes_fin=''))

        self.assertFormError(respuesta.context['form'], 'mes_inicio', 'Los cursos anuales lo necesitan.')
        self.assertFalse(Curso.objects.filter(nombre='Clown iniciación').exists())

    def test_crea_un_curso_puntual_con_sus_sesiones(self):
        respuesta = self.client.post(reverse('curso_nuevo'), self.puntual(
            {'fecha': '2026-12-12', 'hora_inicio': '10:00', 'hora_fin': '14:00'},
            {'fecha': '2026-12-13', 'hora_inicio': '16:00', 'hora_fin': '19:00'},
            {'fecha': '', 'hora_inicio': '', 'hora_fin': ''},  # La fila vacía que no se ha rellenado.
            días_semana=[DíaSemana.LUNES]))

        curso = Curso.objects.get(nombre='Taller de máscaras')
        self.assertRedirects(respuesta, reverse('curso_detalle', args=[curso.pk]))
        self.assertEqual(curso.horario_display, 'sáb 12/12 de 10:00 a 14:00, dom 13/12 de 16:00 a 19:00')
        self.assertIsNone(curso.días_semana)

    def test_un_puntual_sin_sesiones_no_se_crea(self):
        respuesta = self.client.post(
            reverse('curso_nuevo'), self.puntual({'fecha': '', 'hora_inicio': '', 'hora_fin': ''}))

        self.assertEqual(respuesta.context['sesiones'].non_form_errors(),
                         ['Un curso puntual necesita al menos una sesión.'])
        self.assertFalse(Curso.objects.filter(nombre='Taller de máscaras').exists())

    def test_una_sesión_que_acaba_antes_de_empezar_no_se_admite(self):
        respuesta = self.client.post(reverse('curso_nuevo'), self.puntual(
            {'fecha': '2026-12-12', 'hora_inicio': '14:00', 'hora_fin': '10:00'}))

        self.assertContains(respuesta, 'Ha de ser posterior a la hora de inicio.')
        self.assertFalse(Curso.objects.filter(nombre='Taller de máscaras').exists())

    def test_edita_las_sesiones_de_un_puntual(self):
        curso = Curso.objects.create(
            nombre='Taller de máscaras', tipo=TipoCurso.PUNTUAL, profesor_principal=self.profesor)
        quitada = Sesión.objects.create(curso=curso, fecha=datetime.date(2026, 12, 12),
                                        hora_inicio=datetime.time(10), hora_fin=datetime.time(14))
        cambiada = Sesión.objects.create(curso=curso, fecha=datetime.date(2026, 12, 13),
                                         hora_inicio=datetime.time(10), hora_fin=datetime.time(14))

        respuesta = self.client.post(reverse('curso_editar', args=[curso.pk]), self.puntual(
            {'id': quitada.pk, 'fecha': '', 'hora_inicio': '', 'hora_fin': '', 'DELETE': 'on'},
            {'id': cambiada.pk, 'fecha': '2026-12-13', 'hora_inicio': '16:00', 'hora_fin': '19:00'},
            {'fecha': '2026-12-19', 'hora_inicio': '10:00', 'hora_fin': '14:00'},
            iniciales=2))

        self.assertRedirects(respuesta, reverse('curso_detalle', args=[curso.pk]))
        self.assertEqual(curso.horario_display, 'dom 13/12 de 16:00 a 19:00, sáb 19/12 de 10:00 a 14:00')

    def test_al_pasar_de_puntual_a_anual_se_borran_las_sesiones(self):
        curso = Curso.objects.create(
            nombre='Taller de máscaras', tipo=TipoCurso.PUNTUAL, profesor_principal=self.profesor)
        sesión = Sesión.objects.create(curso=curso, fecha=datetime.date(2026, 12, 12),
                                       hora_inicio=datetime.time(10), hora_fin=datetime.time(14))

        respuesta = self.client.post(reverse('curso_editar', args=[curso.pk]), self.anual(
            nombre='Taller de máscaras',
            **self.sesiones({'id': sesión.pk, 'fecha': '2026-12-12', 'hora_inicio': '10:00', 'hora_fin': '14:00'},
                            iniciales=1)))

        self.assertRedirects(respuesta, reverse('curso_detalle', args=[curso.pk]))
        curso.refresh_from_db()
        self.assertEqual(curso.tipo, TipoCurso.ANUAL)
        self.assertFalse(curso.sesiones.exists())

    def test_no_se_cambia_el_tipo_de_un_curso_con_pagos(self):
        curso = Curso.objects.create(
            nombre='Taller de máscaras', tipo=TipoCurso.PUNTUAL, profesor_principal=self.profesor)
        sesión = Sesión.objects.create(curso=curso, fecha=datetime.date(2026, 12, 12),
                                       hora_inicio=datetime.time(10), hora_fin=datetime.time(14))
        alumna = Alumno.objects.create(socio=Socio.objects.create(
            nombre='Ana Ruiz', documento='12345678Z', teléfono='600 123 456', email='ana@example.com'))
        alumna.cursos.add(curso)
        Pago.objects.create(
            alumno=alumna, curso=curso, modalidad=Modalidad.PUNTUAL, desde=sesión.fecha, importe=16,
            forma_pago=FormaPago.EFECTIVO, registrado_por=self.administrativo)

        respuesta = self.client.post(reverse('curso_editar', args=[curso.pk]), self.anual(
            nombre='Taller de máscaras',
            **self.sesiones({'id': sesión.pk, 'fecha': '2026-12-12', 'hora_inicio': '10:00', 'hora_fin': '14:00'},
                            iniciales=1)))

        self.assertFormError(
            respuesta.context['form'], 'tipo',
            'No se puede cambiar el tipo: el curso ya tiene pagos registrados, que se hicieron con '
            'las modalidades de un curso puntual.')
        curso.refresh_from_db()
        self.assertEqual(curso.tipo, TipoCurso.PUNTUAL)
        self.assertTrue(curso.sesiones.exists())

    def test_con_pagos_se_puede_editar_lo_demás_sin_tocar_las_sesiones(self):
        curso = Curso.objects.create(
            nombre='Taller de máscaras', tipo=TipoCurso.PUNTUAL, profesor_principal=self.profesor)
        sesión = Sesión.objects.create(curso=curso, fecha=datetime.date(2026, 12, 12),
                                       hora_inicio=datetime.time(10), hora_fin=datetime.time(14))
        alumna = Alumno.objects.create(socio=Socio.objects.create(
            nombre='Ana Ruiz', documento='12345678Z', teléfono='600 123 456', email='ana@example.com'))
        alumna.cursos.add(curso)
        Pago.objects.create(
            alumno=alumna, curso=curso, modalidad=Modalidad.PUNTUAL, desde=sesión.fecha, importe=16,
            forma_pago=FormaPago.EFECTIVO, registrado_por=self.administrativo)

        respuesta = self.client.post(reverse('curso_editar', args=[curso.pk]), self.puntual(
            {'id': sesión.pk, 'fecha': '2026-12-12', 'hora_inicio': '10:00', 'hora_fin': '14:00'},
            iniciales=1, nombre='Taller de máscaras y ritmo'))

        self.assertRedirects(respuesta, reverse('curso_detalle', args=[curso.pk]))
        curso.refresh_from_db()
        self.assertEqual(curso.nombre, 'Taller de máscaras y ritmo')

    def test_el_formulario_de_edición_trae_los_datos_del_curso(self):
        curso = Curso.objects.create(
            nombre='Bufón', mes_inicio=datetime.date(2026, 9, 1), mes_fin=datetime.date(2027, 6, 1),
            días_semana=[DíaSemana.MIÉRCOLES], hora_inicio=datetime.time(19, 45),
            hora_fin=datetime.time(21, 15), profesor_principal=self.profesor)

        respuesta = self.client.get(reverse('curso_editar', args=[curso.pk]))

        self.assertContains(respuesta, 'value="2026-09"')
        self.assertContains(respuesta, 'value="19:45"')

    def test_los_porcentajes_del_reparto_tienen_que_sumar_100(self):
        antes = Curso.objects.count()

        respuesta = self.client.post(reverse('curso_nuevo'), self.anual(porcentaje_botarate=30, porcentaje_profesor=60))

        self.assertFormError(respuesta.context['form'], 'porcentaje_profesor',
                             'Con el 30 % para Botarate, al profesor le toca el 70 %: '
                             'entre los dos tienen que sumar 100.')
        self.assertEqual(Curso.objects.count(), antes)

    def test_los_porcentajes_del_reparto_son_obligatorios(self):
        datos = self.anual()
        del datos['porcentaje_botarate'], datos['porcentaje_profesor']

        respuesta = self.client.post(reverse('curso_nuevo'), datos)

        self.assertFormError(respuesta.context['form'], 'porcentaje_botarate', 'Este campo es obligatorio.')

    def test_la_base_de_datos_no_admite_porcentajes_que_no_sumen_100(self):
        curso = Curso.objects.create(nombre='Taller', tipo=TipoCurso.PUNTUAL, profesor_principal=self.profesor)

        with self.assertRaises(IntegrityError):
            Curso.objects.filter(pk=curso.pk).update(porcentaje_botarate=30, porcentaje_profesor=30)

    def test_el_profesorado_no_puede_crear_ni_editar_cursos(self):
        curso = Curso.objects.create(nombre='Taller', tipo=TipoCurso.PUNTUAL, profesor_principal=self.profesor)
        self.client.force_login(self.profesor)

        self.assertEqual(self.client.get(reverse('curso_nuevo')).status_code, 403)
        self.assertEqual(self.client.post(reverse('curso_nuevo'), self.anual()).status_code, 403)
        self.assertEqual(self.client.get(reverse('curso_editar', args=[curso.pk])).status_code, 403)
        self.assertNotContains(self.client.get(reverse('dashboard')), 'Nuevo curso')


class CursoFinalizadoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.administrativo = User.objects.create_user(
            email='admin@botarate.es', password='x', is_active=True, is_staff=True, junta_directiva=True)
        cls.profesor = User.objects.create_user(
            email='profe@botarate.es', password='x', is_active=True, es_profesor=True)
        cls.curso = Curso.objects.create(
            nombre='Bufón', mes_inicio=datetime.date(2026, 9, 1), mes_fin=datetime.date(2027, 6, 1),
            días_semana=[DíaSemana.MIÉRCOLES], hora_inicio=datetime.time(19, 45),
            hora_fin=datetime.time(21, 15), profesor_principal=cls.profesor)
        cls.alumna = Alumno.objects.create(socio=Socio.objects.create(
            nombre='Ana Ruiz', documento='12345678Z', teléfono='600 123 456', email='ana@example.com'))
        cls.alumna.cursos.add(cls.curso)

    def finalizar(self):
        Curso.objects.filter(pk=self.curso.pk).update(finalizado=True)

    def estado_en_el_dashboard(self):
        self.client.force_login(self.profesor)
        curso = next(c for c in self.client.get(reverse('dashboard')).context['object_list'] if c.pk == self.curso.pk)
        return curso.estado_display, curso.puede_iniciar_clase

    def test_en_un_curso_terminado_no_se_matricula_a_nadie(self):
        self.finalizar()
        self.client.force_login(self.administrativo)
        otra = Socio.objects.create(
            nombre='Eva Gil', documento='X1234567L', teléfono='600 999 888', email='eva@example.com')

        respuesta = self.client.post(reverse('alumno_matricular'), {'socio': otra.pk, 'curso': self.curso.pk})

        self.assertFormError(respuesta.context['form'], 'curso',
                             'Ese curso no existe o ha terminado, y en uno terminado ya no se pueden modificar '
                             'las matrículas.')
        self.assertFalse(Matrícula.objects.filter(alumno__socio=otra).exists())
        self.assertNotIn(self.curso, respuesta.context['form'].fields['curso'].queryset)

    def test_en_un_curso_terminado_no_se_desmatricula_a_nadie(self):
        self.finalizar()
        self.client.force_login(self.administrativo)

        respuesta = self.client.post(reverse('alumno_desmatricular', args=[self.curso.pk, self.alumna.pk]))

        self.assertRedirects(respuesta, reverse('curso_detalle', args=[self.curso.pk]))
        self.assertTrue(Matrícula.objects.filter(alumno=self.alumna, curso=self.curso).exists())

    def test_en_un_curso_terminado_no_se_edita_la_matrícula(self):
        self.finalizar()
        self.client.force_login(self.administrativo)
        matrícula = Matrícula.objects.get(alumno=self.alumna, curso=self.curso)
        url = reverse('matricula_editar', args=[matrícula.pk])

        self.assertRedirects(self.client.get(url), reverse('curso_detalle', args=[self.curso.pk]))
        self.client.post(url, {'exento_pago': 'on'})
        matrícula.refresh_from_db()
        self.assertFalse(matrícula.exento_pago)

    def test_la_ficha_de_un_curso_terminado_no_ofrece_tocar_las_matrículas(self):
        self.client.force_login(self.administrativo)
        matrícula = Matrícula.objects.get(alumno=self.alumna, curso=self.curso)
        ficha = reverse('curso_detalle', args=[self.curso.pk])
        respuesta = self.client.get(ficha)
        self.assertContains(respuesta, 'Matricular alumna')
        self.assertContains(respuesta, reverse('matricula_editar', args=[matrícula.pk]))

        self.finalizar()

        respuesta = self.client.get(ficha)
        self.assertNotContains(respuesta, 'Matricular alumna')
        self.assertNotContains(respuesta, reverse('matricula_editar', args=[matrícula.pk]))
        self.assertNotContains(respuesta, 'data-bs-target="#desmatricular-')

    def test_un_curso_nuevo_está_en_curso(self):
        self.assertEqual(self.estado_en_el_dashboard(), ('En curso', True))

    def test_el_dashboard_enseña_el_estado_y_no_deja_iniciar_clase_si_está_finalizado(self):
        self.finalizar()

        self.assertEqual(self.estado_en_el_dashboard(), ('Finalizado/cancelado', False))
        respuesta = self.client.get(reverse('dashboard'))
        self.assertContains(respuesta, '<th scope="col">Estado</th>', html=True)
        self.assertContains(respuesta, 'Finalizado/cancelado')

    def test_no_se_inicia_clase_de_un_curso_finalizado(self):
        self.finalizar()
        self.client.force_login(self.profesor)

        respuesta = self.client.post(reverse('clase_iniciar', args=[self.curso.pk]))

        self.assertRedirects(respuesta, reverse('dashboard'))
        self.assertFalse(Clase.objects.exists())

    def test_se_finaliza_desde_editar_y_se_conserva_todo(self):
        self.client.force_login(self.administrativo)
        editar = reverse('curso_editar', args=[self.curso.pk])
        self.assertContains(self.client.get(editar), 'Finalizado o cancelado')

        respuesta = self.client.post(editar, {
            'nombre': 'Bufón', 'tipo': TipoCurso.ANUAL, 'finalizado': 'on', 'profesor_principal': self.profesor.pk,
            **REPARTO,
            'mes_inicio': '2026-09', 'mes_fin': '2027-06', 'días_semana': [DíaSemana.MIÉRCOLES],
            'hora_inicio': '19:45', 'hora_fin': '21:15',
            'sesiones-TOTAL_FORMS': '0', 'sesiones-INITIAL_FORMS': '0'})

        self.assertRedirects(respuesta, reverse('curso_detalle', args=[self.curso.pk]))
        self.curso.refresh_from_db()
        self.assertTrue(self.curso.finalizado)
        self.assertEqual(list(self.curso.alumnos.all()), [self.alumna])

    def test_el_profesorado_solo_ve_los_cursos_que_da(self):
        sustituto = get_user_model().objects.create_user(
            email='sustituto@botarate.es', password='x', is_active=True, es_profesor=True)
        otro = Curso.objects.create(
            nombre='Máscara', mes_inicio=datetime.date(2026, 9, 1), mes_fin=datetime.date(2027, 6, 1),
            días_semana=[DíaSemana.LUNES], hora_inicio=datetime.time(18), hora_fin=datetime.time(19),
            profesor_principal=self.administrativo)
        otro.profesores_sustitutos.add(sustituto)

        for usuario, suyos in ((self.profesor, {self.curso}), (sustituto, {otro})):
            with self.subTest(usuario=usuario):
                self.client.force_login(usuario)
                self.assertEqual(set(self.client.get(reverse('dashboard')).context['object_list']), suyos)
                for curso in (self.curso, otro):
                    estado = self.client.get(reverse('curso_detalle', args=[curso.pk])).status_code
                    self.assertEqual(estado, 200 if curso in suyos else 404)

    def test_la_junta_directiva_ve_todos_los_cursos(self):
        self.client.force_login(self.administrativo)

        self.assertEqual(len(self.client.get(reverse('dashboard')).context['object_list']), Curso.objects.count())

    def test_los_sustitutos_no_multiplican_el_número_de_alumnas(self):
        for email in ('a@botarate.es', 'b@botarate.es'):
            self.curso.profesores_sustitutos.add(get_user_model().objects.create_user(
                email=email, password='x', is_active=True, es_profesor=True))
        self.client.force_login(self.profesor)

        curso = self.client.get(reverse('dashboard')).context['object_list'][0]

        self.assertEqual(curso.total_alumnos, 1)

    def test_al_crear_no_se_ofrece_finalizarlo(self):
        self.client.force_login(self.administrativo)

        self.assertNotContains(self.client.get(reverse('curso_nuevo')), 'Finalizado o cancelado')

    def test_el_dashboard_pone_primero_los_cursos_en_curso(self):
        Curso.objects.filter(nombre__in=['Melodrama', 'Clown avanzado']).update(finalizado=True)
        self.client.force_login(self.administrativo)

        cursos = list(self.client.get(reverse('dashboard')).context['object_list'])

        estados = [curso.finalizado for curso in cursos]
        self.assertEqual(estados, sorted(estados))
        en_curso = [curso.nombre for curso in cursos if not curso.finalizado]
        finalizados = [curso.nombre for curso in cursos if curso.finalizado]
        self.assertEqual(finalizados, ['Clown avanzado', 'Melodrama'])
        self.assertEqual(en_curso, sorted(en_curso, key=str.casefold))

    def test_sus_matrículas_no_salen_en_el_aviso_de_pagos(self):
        hoy = datetime.date(2026, 10, 30)
        self.assertEqual(len(matrículas_por_pagar(hoy)[0]), 1)

        self.finalizar()

        self.assertEqual(matrículas_por_pagar(hoy), ([], []))


class ProfesorExternoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.administrativo = User.objects.create_user(
            email='admin@botarate.es', password='x', is_active=True, is_staff=True, junta_directiva=True)
        cls.externo = User.objects.create_user(
            email='externo@externo.com', password='x', nombre='Profesor externo', es_profesor=True)
        cls.profesor = User.objects.create_user(
            email='profe@botarate.es', password='x', nombre='Falín', is_active=True, es_profesor=True)

    def setUp(self):
        self.client.force_login(self.administrativo)

    def datos(self, profesor, **cambios):
        return {
            'nombre': 'Percusión', 'tipo': TipoCurso.PUNTUAL, 'profesor_principal': profesor.pk, **REPARTO,
            'sesiones-TOTAL_FORMS': '1', 'sesiones-INITIAL_FORMS': '0',
            'sesiones-0-fecha': '2026-12-12', 'sesiones-0-hora_inicio': '10:00', 'sesiones-0-hora_fin': '14:00',
            **cambios,
        }

    def test_el_formulario_sabe_cuál_es_el_profesor_externo(self):
        respuesta = self.client.get(reverse('curso_nuevo'))

        self.assertContains(respuesta, f'data-profesor-externo="{self.externo.pk}"')
        self.assertContains(respuesta, 'name="nombre_profesor_externo"')

    def test_con_el_profesor_externo_se_guarda_su_nombre_y_es_el_que_se_enseña(self):
        respuesta = self.client.post(
            reverse('curso_nuevo'), self.datos(self.externo, nombre_profesor_externo='Lucía Prieto'))

        curso = Curso.objects.get(nombre='Percusión')
        self.assertRedirects(respuesta, reverse('curso_detalle', args=[curso.pk]))
        self.assertEqual(curso.nombre_profesor_externo, 'Lucía Prieto')
        self.assertEqual(curso.profesor_display, 'Lucía Prieto')
        self.assertContains(self.client.get(reverse('dashboard')), 'Lucía Prieto')
        self.assertContains(self.client.get(reverse('curso_detalle', args=[curso.pk])), 'con Lucía Prieto')

    def test_con_el_profesor_externo_el_nombre_es_obligatorio(self):
        respuesta = self.client.post(reverse('curso_nuevo'), self.datos(self.externo, nombre_profesor_externo=' '))

        self.assertFormError(respuesta.context['form'], 'nombre_profesor_externo', 'Escribe quién da el curso.')
        self.assertFalse(Curso.objects.filter(nombre='Percusión').exists())

    def test_con_otro_profesor_el_nombre_no_se_guarda(self):
        self.client.post(reverse('curso_nuevo'), self.datos(self.profesor, nombre_profesor_externo='Lucía Prieto'))

        curso = Curso.objects.get(nombre='Percusión')
        self.assertEqual(curso.nombre_profesor_externo, '')
        self.assertEqual(curso.profesor_display, 'Falín')
