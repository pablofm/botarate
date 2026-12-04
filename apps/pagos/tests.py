import datetime
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.clases.models import Alumno, Clase, Curso, DíaSemana, Matrícula, Sesión, TipoCurso
from apps.socios.models import Socio

from .context_processors import matrículas_por_pagar
from .models import FormaPago, Modalidad, Pago, previsión_de_ingresos, resumen_del_mes, sumar_meses


class PagoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.administrativo = User.objects.create_user(
            email='admin@botarate.es', password='x', is_active=True, is_staff=True, junta_directiva=True)
        cls.profesor = User.objects.create_user(email='profe@botarate.es', password='x', is_active=True)
        cls.curso = Curso.objects.create(
            nombre='Bufón',
            mes_inicio=datetime.date(2026, 9, 1),
            mes_fin=datetime.date(2027, 6, 1),
            días_semana=[DíaSemana.MIÉRCOLES],
            hora_inicio=datetime.time(19, 45),
            hora_fin=datetime.time(21, 15),
            profesor_principal=cls.profesor)
        cls.otro_curso = Curso.objects.create(
            nombre='Melodrama',
            mes_inicio=datetime.date(2026, 9, 1),
            mes_fin=datetime.date(2027, 6, 1),
            días_semana=[DíaSemana.VIERNES],
            hora_inicio=datetime.time(18, 0),
            hora_fin=datetime.time(19, 30),
            profesor_principal=cls.profesor)
        socia = Socio.objects.create(
            nombre='Ana Ruiz', documento='12345678Z', teléfono='600 123 456', email='ana@example.com')
        cls.alumna = Alumno.objects.create(socio=socia)
        cls.alumna.cursos.add(cls.curso)
        cls.matrícula = Matrícula.objects.get(alumno=cls.alumna, curso=cls.curso)

    def setUp(self):
        self.client.force_login(self.administrativo)

    def datos(self, **cambios):
        return {
            'alumno': self.alumna.pk,
            'curso': self.curso.pk,
            'modalidad': Modalidad.MENSUAL,
            'desde': '2026-10-01',
            'importe': '45.00',
            'forma_pago': FormaPago.EFECTIVO,
            'fecha': '2026-09-11',
            **cambios,
        }

    def test_registra_un_pago_mensual_de_una_alumna(self):
        respuesta = self.client.post(reverse('pago_nuevo'), self.datos())

        self.assertRedirects(respuesta, reverse('pagos'))
        pago = Pago.objects.get()
        self.assertEqual((pago.alumno, pago.curso), (self.alumna, self.curso))
        self.assertEqual(pago.importe, Decimal('45.00'))
        self.assertEqual(pago.registrado_por, self.administrativo)
        self.assertEqual(pago.hasta, datetime.date(2026, 10, 31))

    def test_desde_se_elige_por_mes_y_se_guarda_su_día_1(self):
        formulario = self.client.get(reverse('pago_nuevo'))
        self.assertContains(formulario, 'datepicker-widget.js')

        self.client.post(reverse('pago_nuevo'), self.datos(modalidad=Modalidad.TRIMESTRAL, desde='2026-11-01'))

        pago = Pago.objects.get()
        self.assertEqual((pago.desde, pago.hasta), (datetime.date(2026, 11, 1), datetime.date(2027, 1, 31)))

    def test_por_meses_hay_que_elegir_el_mes(self):
        respuesta = self.client.post(reverse('pago_nuevo'), self.datos(desde=''))

        self.assertFormError(respuesta.context['form'], 'desde', 'Elige el mes en que empieza lo que cubre el pago.')
        self.assertFalse(Pago.objects.exists())

    def test_la_clase_suelta_cubre_el_día_del_pago(self):
        self.client.post(reverse('pago_nuevo'), self.datos(modalidad=Modalidad.CLASE, desde='', fecha='2026-10-14'))

        pago = Pago.objects.get()
        self.assertEqual((pago.desde, pago.hasta), (datetime.date(2026, 10, 14), datetime.date(2026, 10, 14)))

    def test_por_meses_no_se_puede_empezar_a_mitad_de_mes(self):
        pago = Pago(modalidad=Modalidad.MENSUAL, desde=datetime.date(2026, 10, 15))

        with self.assertRaisesMessage(ValidationError, 'Los pagos por meses empiezan el día 1 del mes.'):
            pago.clean()

    def test_cada_modalidad_cubre_su_periodo(self):
        esperado = {
            Modalidad.CLASE: datetime.date(2026, 10, 1),
            Modalidad.MENSUAL: datetime.date(2026, 10, 31),
            Modalidad.TRIMESTRAL: datetime.date(2026, 12, 31),
            Modalidad.ANUAL: datetime.date(2027, 9, 30),
        }
        for modalidad, hasta in esperado.items():
            with self.subTest(modalidad=modalidad):
                pago = Pago(modalidad=modalidad, desde=datetime.date(2026, 10, 1))
                self.assertEqual(pago.hasta, hasta)

    def test_el_trimestre_de_septiembre_llega_hasta_diciembre(self):
        # En septiembre solo hay clase medio mes, así que va con el primer trimestre.
        pago = Pago(modalidad=Modalidad.TRIMESTRAL, desde=datetime.date(2026, 9, 1))
        self.assertEqual(pago.hasta, datetime.date(2026, 12, 31))

        siguiente = Pago(modalidad=Modalidad.TRIMESTRAL, desde=datetime.date(2027, 1, 1))
        self.assertEqual(siguiente.hasta, datetime.date(2027, 3, 31))

    def test_septiembre_suelto_sigue_siendo_un_mes(self):
        pago = Pago(modalidad=Modalidad.MENSUAL, desde=datetime.date(2026, 9, 1))
        self.assertEqual(pago.hasta, datetime.date(2026, 9, 30))

    def test_admite_las_formas_de_pago_activas(self):
        for forma in (FormaPago.TRANSFERENCIA, FormaPago.EFECTIVO, FormaPago.DATÁFONO):
            with self.subTest(forma=forma):
                respuesta = self.client.post(reverse('pago_nuevo'), self.datos(forma_pago=forma))
                self.assertRedirects(respuesta, reverse('pagos'))
        self.assertEqual(Pago.objects.count(), 3)

    def test_las_formas_de_pago_van_por_orden_de_uso_y_sin_bizum(self):
        html = self.client.get(reverse('pago_nuevo')).content.decode()

        posiciones = [html.index(f'value="{valor}"') for valor in ('DATAFONO', 'EFECTIVO', 'TRANSFERENCIA')]
        self.assertEqual(posiciones, sorted(posiciones))
        self.assertNotIn('Bizum', html)

        respuesta = self.client.post(reverse('pago_nuevo'), self.datos(forma_pago='BIZUM'))

        self.assertIn('forma_pago', respuesta.context['form'].errors)
        self.assertFalse(Pago.objects.exists())

    def test_solo_se_cobra_a_matriculadas_en_ese_curso(self):
        formulario = self.client.get(reverse('pago_nuevo')).context['form']

        self.assertQuerySetEqual(formulario.fields['alumno'].queryset, [self.alumna])
        self.assertQuerySetEqual(formulario.fields['curso'].queryset, [self.curso])

    def test_el_curso_se_limita_a_los_de_la_alumna_elegida(self):
        otra = Alumno.objects.create(socio=Socio.objects.create(
            nombre='Eva Gil', documento='X1234567L', teléfono='600 999 888', email='eva@example.com'))
        otra.cursos.add(self.otro_curso)

        respuesta = self.client.get(reverse('pago_nuevo'))

        self.assertEqual(respuesta.context['form'].cursos_por_alumna,
                         {self.alumna.pk: [self.curso.pk], otra.pk: [self.otro_curso.pk]})
        self.assertContains(respuesta, 'id="cursos-por-alumna"')

    def test_no_se_cobra_un_curso_al_que_la_alumna_no_va(self):
        otra = Alumno.objects.create(socio=Socio.objects.create(
            nombre='Eva Gil', documento='X1234567L', teléfono='600 999 888', email='eva@example.com'))
        otra.cursos.add(self.otro_curso)

        respuesta = self.client.post(reverse('pago_nuevo'), self.datos(curso=self.otro_curso.pk))

        self.assertFormError(respuesta.context['form'], 'curso', 'Ana Ruiz no está matriculada en Melodrama.')
        self.assertFalse(Pago.objects.exists())

    def test_rechaza_un_importe_de_cero(self):
        respuesta = self.client.post(reverse('pago_nuevo'), self.datos(importe='0'))

        self.assertFormError(
            respuesta.context['form'], 'importe', 'Asegúrese de que este valor es mayor o igual a 0.01.')
        self.assertFalse(Pago.objects.exists())

    def test_desde_la_ficha_del_curso_llega_elegida_la_alumna(self):
        ficha = self.client.get(reverse('curso_detalle', args=[self.curso.pk]))
        enlace = f'{reverse("pago_nuevo")}?alumno={self.alumna.pk}&amp;curso={self.curso.pk}'
        self.assertContains(ficha, enlace)

        formulario = self.client.get(
            reverse('pago_nuevo'), {'alumno': self.alumna.pk, 'curso': self.curso.pk}).context['form']

        self.assertEqual((formulario.initial['alumno'], formulario.initial['curso']), (self.alumna.pk, self.curso.pk))

    def test_la_ficha_del_curso_resume_sus_ingresos(self):
        self.client.post(reverse('pago_nuevo'), self.datos())
        self.client.post(reverse('pago_nuevo'), self.datos(desde='2026-11-01', forma_pago=FormaPago.DATÁFONO))
        self.client.post(reverse('pago_nuevo'), self.datos(
            modalidad=Modalidad.TRIMESTRAL, desde='2026-12-01', importe='120.00', forma_pago=FormaPago.DATÁFONO))
        otra = Alumno.objects.create(socio=Socio.objects.create(
            nombre='Eva Gil', documento='X1234567L', teléfono='600 999 888', email='eva@example.com'))
        otra.cursos.add(self.otro_curso)
        self.client.post(reverse('pago_nuevo'), self.datos(alumno=otra.pk, curso=self.otro_curso.pk))

        ingresos = self.client.get(reverse('curso_detalle', args=[self.curso.pk])).context['ingresos']

        self.assertEqual((ingresos['pagos'], ingresos['importe']), (3, Decimal('210.00')))
        self.assertEqual(
            [(fila['nombre'], fila['pagos'], fila['importe']) for fila in ingresos['por_modalidad']],
            [('Mensual', 2, Decimal('90.00')), ('Trimestral', 1, Decimal('120.00'))])
        self.assertEqual(ingresos['total'], ingresos['importe'] + ingresos['quedan']['importe'])

    def nueva_alumna(self, nombre, documento, **matrícula):
        alumna = Alumno.objects.create(socio=Socio.objects.create(
            nombre=nombre, documento=documento, teléfono='600 000 000', email=f'{documento}@example.com'))
        Matrícula.objects.create(alumno=alumna, curso=self.curso, **matrícula)
        return alumna

    def pagar(self, alumna, modalidad, desde, importe):
        Pago.objects.create(alumno=alumna, curso=self.curso, modalidad=modalidad, desde=desde,
                            importe=Decimal(importe), forma_pago=FormaPago.EFECTIVO,
                            registrado_por=self.administrativo)

    def test_lo_que_queda_supone_que_cada_alumna_paga_como_en_su_último_pago(self):
        # Ana pasó de mensual a trimestral: le quedan de marzo a junio, dos trimestres.
        self.pagar(self.alumna, Modalidad.MENSUAL, datetime.date(2026, 11, 1), '45')
        self.pagar(self.alumna, Modalidad.TRIMESTRAL, datetime.date(2026, 12, 1), '120')
        # Eva paga clases sueltas: le quedan los 31 miércoles desde hoy hasta junio.
        eva = self.nueva_alumna('Eva Gil', 'X1234567L')
        self.pagar(eva, Modalidad.CLASE, datetime.date(2026, 11, 25), '15')
        # Lola pagó septiembre y nada más: se le cuentan también los meses que debe.
        lola = self.nueva_alumna('Lola Paz', '00000000T')
        self.pagar(lola, Modalidad.MENSUAL, datetime.date(2026, 9, 1), '45')
        # Sin pagos no se sabe cómo pagará; exenta, no paga.
        self.nueva_alumna('Rosa Sanz', '11111111H')
        exenta = self.nueva_alumna('Inés Mar', '22222222J', exento_pago=True)
        self.pagar(exenta, Modalidad.MENSUAL, datetime.date(2026, 9, 1), '45')

        quedan = previsión_de_ingresos(self.curso, datetime.date(2026, 12, 1))

        self.assertEqual(
            [(fila['nombre'], fila['pagos'], fila['importe']) for fila in quedan['por_modalidad']],
            [('Una clase', 31, Decimal('465')), ('Mensual', 9, Decimal('405')), ('Trimestral', 2, Decimal('240'))])
        self.assertEqual((quedan['pagos'], quedan['importe'], quedan['sin_pagos']), (42, Decimal('1110'), 1))

    def test_quien_pagó_el_trimestre_de_septiembre_tiene_hasta_diciembre_cubierto(self):
        # Le quedan enero-marzo y abril-junio; no se le cuenta diciembre como pendiente.
        self.pagar(self.alumna, Modalidad.TRIMESTRAL, datetime.date(2026, 9, 1), '120')

        quedan = previsión_de_ingresos(self.curso, datetime.date(2026, 12, 1))

        self.assertEqual((quedan['pagos'], quedan['importe']), (2, Decimal('240')))

    def test_a_un_curso_finalizado_no_le_queda_nada(self):
        self.pagar(self.alumna, Modalidad.MENSUAL, datetime.date(2026, 9, 1), '45')
        self.curso.finalizado = True

        self.assertEqual(previsión_de_ingresos(self.curso, datetime.date(2026, 10, 1))['importe'], 0)

    def test_el_profesorado_no_ve_los_ingresos_del_curso(self):
        self.client.post(reverse('pago_nuevo'), self.datos())
        self.client.force_login(self.profesor)

        ficha = self.client.get(reverse('curso_detalle', args=[self.curso.pk]))

        self.assertNotIn('ingresos', ficha.context)
        self.assertNotContains(ficha, 'Ingresos')

    def test_el_pago_se_conserva_aunque_se_desmatricule(self):
        self.client.post(reverse('pago_nuevo'), self.datos())

        self.client.post(reverse('alumno_desmatricular', args=[self.curso.pk, self.alumna.pk]))

        self.assertContains(self.client.get(reverse('pagos')), 'Ana Ruiz')

    def test_elimina_un_pago_duplicado_sin_tocar_el_bueno(self):
        self.client.post(reverse('pago_nuevo'), self.datos())
        self.client.post(reverse('pago_nuevo'), self.datos())
        bueno, duplicado = Pago.objects.order_by('pk')

        respuesta = self.client.post(reverse('pago_eliminar', args=[duplicado.pk]))

        self.assertRedirects(respuesta, reverse('pagos'))
        self.assertQuerySetEqual(Pago.objects.all(), [bueno])

    def test_el_listado_ofrece_eliminar_cada_pago(self):
        self.client.post(reverse('pago_nuevo'), self.datos())
        pago = Pago.objects.get()

        self.assertContains(self.client.get(reverse('pagos'), {'mes': '2026-09'}),
                            reverse('pago_eliminar', args=[pago.pk]))

    def test_eliminar_un_pago_no_se_hace_por_GET(self):
        self.client.post(reverse('pago_nuevo'), self.datos())
        pago = Pago.objects.get()

        self.assertEqual(self.client.get(reverse('pago_eliminar', args=[pago.pk])).status_code, 405)
        self.assertTrue(Pago.objects.exists())

    def test_el_profesorado_no_ve_los_pagos(self):
        self.client.post(reverse('pago_nuevo'), self.datos())
        pago = Pago.objects.get()
        self.client.force_login(self.profesor)

        for nombre in ('pagos', 'pago_nuevo'):
            with self.subTest(url=nombre):
                self.assertEqual(self.client.get(reverse(nombre)).status_code, 403)
        self.assertNotContains(self.client.get(reverse('curso_detalle', args=[self.curso.pk])), 'Registrar pago')

        self.assertEqual(
            self.client.post(reverse('pago_eliminar', args=[pago.pk])).status_code, 403)
        self.assertTrue(Pago.objects.exists())
        editar = reverse('pago_editar', args=[pago.pk])
        self.assertEqual(self.client.get(editar).status_code, 403)
        self.assertEqual(self.client.post(editar, self.datos(recibo_enviado='on')).status_code, 403)
        self.assertFalse(Pago.objects.get().recibo_enviado)

    def test_el_recibo_empieza_sin_enviar_salvo_que_se_marque(self):
        self.client.post(reverse('pago_nuevo'), self.datos())
        self.client.post(reverse('pago_nuevo'), self.datos(recibo_enviado='on'))

        self.assertEqual([pago.recibo_enviado for pago in Pago.objects.order_by('pk')], [False, True])

    def test_el_listado_ofrece_editar_cada_pago_y_muestra_el_recibo_sin_cambiarlo(self):
        self.client.post(reverse('pago_nuevo'), self.datos())
        pago = Pago.objects.get()

        listado = self.client.get(reverse('pagos'), {'mes': '2026-09'})

        self.assertContains(listado, reverse('pago_editar', args=[pago.pk]))
        self.assertContains(listado, 'Recibo pendiente')
        self.assertNotContains(listado, f'action="/pagos/{pago.pk}/recibo/"')

    def test_edita_un_pago_y_marca_el_recibo_enviado(self):
        self.client.post(reverse('pago_nuevo'), self.datos())
        pago = Pago.objects.get()
        editar = reverse('pago_editar', args=[pago.pk])
        formulario = self.client.get(editar).context['form']
        self.assertEqual((formulario.initial['alumno'], formulario.initial['curso']), (self.alumna.pk, self.curso.pk))

        respuesta = self.client.post(editar, self.datos(importe='50.00', recibo_enviado='on'))

        self.assertRedirects(respuesta, reverse('pagos'))
        pago.refresh_from_db()
        self.assertEqual(pago.importe, Decimal('50.00'))
        self.assertTrue(pago.recibo_enviado)
        self.assertEqual(pago.registrado_por, self.administrativo)
        self.assertContains(self.client.get(reverse('pagos'), {'mes': '2026-09'}), 'Recibo enviado')

    def test_edita_el_pago_de_una_alumna_ya_desmatriculada(self):
        self.client.post(reverse('pago_nuevo'), self.datos())
        pago = Pago.objects.get()
        self.client.post(reverse('alumno_desmatricular', args=[self.curso.pk, self.alumna.pk]))
        editar = reverse('pago_editar', args=[pago.pk])
        campos = self.client.get(editar).context['form'].fields
        self.assertNotIn('alumno', campos)
        self.assertNotIn('curso', campos)

        datos = self.datos(recibo_enviado='on')
        del datos['alumno'], datos['curso']
        self.assertRedirects(self.client.post(editar, datos), reverse('pagos'))

        pago.refresh_from_db()
        self.assertEqual((pago.alumno, pago.curso), (self.alumna, self.curso))
        self.assertTrue(pago.recibo_enviado)


class ResumenDelMesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        # Los mismos cursos y alumna que en PagoTests.
        PagoTests.setUpTestData.__func__(cls)

    def setUp(self):
        self.client.force_login(self.administrativo)

    def pago(self, **campos):
        return Pago.objects.create(**{
            'alumno': self.alumna, 'curso': self.curso, 'modalidad': Modalidad.MENSUAL,
            'desde': datetime.date(2026, 11, 1), 'importe': Decimal('45'),
            'forma_pago': FormaPago.EFECTIVO, 'fecha': datetime.date(2026, 11, 3),
            'registrado_por': self.administrativo, **campos})

    def test_suma_por_curso_y_modalidad_lo_que_genera_el_mes(self):
        self.alumna.cursos.add(self.otro_curso)
        # Pagado en octubre, pero es de noviembre.
        self.pago(fecha=datetime.date(2026, 10, 28))
        self.pago(modalidad=Modalidad.CLASE, importe=Decimal('10'),
                  desde=datetime.date(2026, 11, 4), fecha=datetime.date(2026, 11, 4))
        self.pago(curso=self.otro_curso, importe=Decimal('40'))
        # Pagado en noviembre, pero es de diciembre.
        self.pago(desde=datetime.date(2026, 12, 1))

        resumen = resumen_del_mes(datetime.date(2026, 11, 1))

        self.assertEqual(resumen['modalidades'], ['Mensual', 'Trimestral', 'Anual', 'Pago único / una clase'])
        nada = (0, Decimal('0'))
        self.assertEqual(
            [(fila['curso'], [(celda['pagos'], celda['importe']) for celda in fila['celdas']], fila['importe'])
             for fila in resumen['filas']],
            [(self.curso, [(1, Decimal('45')), nada, nada, (1, Decimal('10'))], Decimal('55')),
             (self.otro_curso, [(1, Decimal('40')), nada, nada, nada], Decimal('40'))])
        self.assertEqual([(celda['pagos'], celda['importe']) for celda in resumen['totales']],
                         [(2, Decimal('85')), nada, nada, (1, Decimal('10'))])
        self.assertEqual(resumen['importe'], Decimal('95'))
        # En caja entró lo que se pagó en noviembre, entero y sea del mes que sea.
        self.assertEqual([(celda['pagos'], celda['importe']) for celda in resumen['ingresado']],
                         [(2, Decimal('85')), nada, nada, (1, Decimal('10'))])
        self.assertEqual(resumen['importe_ingresado'], Decimal('95'))

    def test_el_total_ingresado_cuenta_los_pagos_enteros_aunque_cubran_otros_meses(self):
        self.pago(modalidad=Modalidad.ANUAL, desde=datetime.date(2026, 9, 1), importe=Decimal('400'),
                  fecha=datetime.date(2026, 8, 20))

        resumen = resumen_del_mes(datetime.date(2026, 8, 1))

        self.assertFalse(resumen['filas'])
        self.assertEqual([celda['importe'] for celda in resumen['ingresado']],
                         [Decimal('0'), Decimal('0'), Decimal('400'), Decimal('0')])
        self.assertEqual(resumen['importe_ingresado'], Decimal('400'))
        respuesta = self.client.get(reverse('pagos'), {'mes': '2026-08'})
        self.assertContains(respuesta, 'Total ingresado')
        self.assertContains(respuesta, '400,00 €')

    def test_reparte_trimestrales_y_anuales_entre_las_clases_que_cubren(self):
        # Octubre a diciembre: 4 + 4 + 5 miércoles.
        self.pago(modalidad=Modalidad.TRIMESTRAL, desde=datetime.date(2026, 10, 1),
                  importe=Decimal('130'), fecha=datetime.date(2026, 10, 2))
        self.pago(desde=datetime.date(2026, 12, 1))

        resumen = resumen_del_mes(datetime.date(2026, 12, 1))

        self.assertEqual([(celda['pagos'], celda['importe']) for celda in resumen['totales']],
                         [(1, Decimal('45')), (1, Decimal('50.00')), (0, Decimal('0')), (0, Decimal('0'))])
        self.assertEqual(resumen['importe'], Decimal('95.00'))

    def test_un_pago_anual_no_cubre_los_meses_sin_curso(self):
        self.pago(modalidad=Modalidad.ANUAL, desde=datetime.date(2026, 9, 1), importe=Decimal('400'))

        self.assertTrue(resumen_del_mes(datetime.date(2027, 6, 1))['filas'])
        self.assertFalse(resumen_del_mes(datetime.date(2027, 7, 1))['filas'])
        self.assertFalse(resumen_del_mes(datetime.date(2026, 8, 1))['filas'])

    def test_la_página_de_pagos_enseña_el_resumen_del_mes_elegido(self):
        self.pago(importe=Decimal('37.50'))

        respuesta = self.client.get(reverse('pagos'), {'mes': '2026-11'})

        self.assertContains(respuesta, '37,50 €')
        self.assertEqual(respuesta.context['mes'], datetime.date(2026, 11, 1))
        self.assertContains(respuesta, 'Resumen de <span class="text-lowercase">noviembre 2026')
        self.assertContains(respuesta, '?mes=2026-10')
        self.assertContains(respuesta, '?mes=2026-12')

    def test_el_listado_solo_trae_los_pagos_cobrados_en_el_mes_o_que_lo_cubren(self):
        cobrado_en_el_mes = self.pago(desde=datetime.date(2026, 12, 1))
        del_mes_pagado_antes = self.pago(fecha=datetime.date(2026, 10, 28))
        trimestral = self.pago(modalidad=Modalidad.TRIMESTRAL, desde=datetime.date(2026, 10, 1),
                               importe=Decimal('130'), fecha=datetime.date(2026, 10, 2))
        self.pago(desde=datetime.date(2026, 10, 1), fecha=datetime.date(2026, 10, 1))

        respuesta = self.client.get(reverse('pagos'), {'mes': '2026-11'})

        self.assertQuerySetEqual(respuesta.context['object_list'], [cobrado_en_el_mes, del_mes_pagado_antes, trimestral],
                                 ordered=False)

    def test_sin_mes_o_con_uno_que_no_vale_enseña_el_actual(self):
        with mock.patch('django.utils.timezone.localdate', return_value=datetime.date(2026, 11, 20)):
            for parámetros in ({}, {'mes': '2026-13'}, {'mes': 'abc'}):
                respuesta = self.client.get(reverse('pagos'), parámetros)
                self.assertEqual(respuesta.context['mes'], datetime.date(2026, 11, 1))


class SumarMesesTests(SimpleTestCase):
    def test_si_el_día_no_existe_se_queda_en_el_último_del_mes(self):
        self.assertEqual(sumar_meses(datetime.date(2027, 1, 31), 1), datetime.date(2027, 2, 28))
        self.assertEqual(sumar_meses(datetime.date(2026, 11, 30), 3), datetime.date(2027, 2, 28))
        self.assertEqual(sumar_meses(datetime.date(2026, 12, 15), 12), datetime.date(2027, 12, 15))


class AvisoDePagosTests(TestCase):
    HOY = datetime.date(2026, 10, 30)

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.administrativo = User.objects.create_user(
            email='admin@botarate.es', password='x', is_active=True, is_staff=True, junta_directiva=True)
        cls.profesor = User.objects.create_user(email='profe@botarate.es', password='x', is_active=True)
        cls.curso = Curso.objects.create(
            nombre='Bufón', días_semana=[DíaSemana.MIÉRCOLES], hora_inicio=datetime.time(19, 45),
            mes_inicio=datetime.date(2026, 9, 1),
            mes_fin=datetime.date(2027, 6, 1),
            hora_fin=datetime.time(21, 15), profesor_principal=cls.profesor)
        cls.otro_curso = Curso.objects.create(
            nombre='Melodrama', días_semana=[DíaSemana.VIERNES], hora_inicio=datetime.time(18, 0),
            mes_inicio=datetime.date(2026, 9, 1),
            mes_fin=datetime.date(2027, 6, 1),
            hora_fin=datetime.time(19, 30), profesor_principal=cls.profesor)
        socia = Socio.objects.create(
            nombre='Ana Ruiz', documento='12345678Z', teléfono='600 123 456', email='ana@example.com')
        cls.alumna = Alumno.objects.create(socio=socia)
        cls.alumna.cursos.add(cls.curso)

    def pagar(self, modalidad, desde, curso=None):
        return Pago.objects.create(
            alumno=self.alumna, curso=curso or self.curso, modalidad=modalidad, desde=desde,
            importe=Decimal('45'), forma_pago=FormaPago.EFECTIVO, registrado_por=self.administrativo)

    def avisos(self):
        sin_pagar, por_pagar = matrículas_por_pagar(self.HOY)
        return ([(p['matrícula'].curso.nombre, p['cubierto_hasta']) for p in sin_pagar],
                [(p['matrícula'].curso.nombre, p['vence']) for p in por_pagar])

    def test_sin_ningún_pago_no_está_al_corriente(self):
        self.assertEqual(self.avisos(), ([('Bufón', None)], []))

    def test_con_lo_pagado_vencido_dice_hasta_cuándo_pagó(self):
        self.pagar(Modalidad.MENSUAL, datetime.date(2026, 9, 1))

        self.assertEqual(self.avisos(), ([('Bufón', datetime.date(2026, 9, 30))], []))

    def test_el_aviso_dice_qué_cubría_el_último_pago_y_no_una_fecha(self):
        self.pagar(Modalidad.MENSUAL, datetime.date(2026, 8, 1))
        último = self.pagar(Modalidad.MENSUAL, datetime.date(2026, 9, 1))

        sin_pagar, _ = matrículas_por_pagar(self.HOY)
        self.assertEqual(sin_pagar[0]['último_pago'], último)

        self.client.force_login(self.administrativo)
        with mock.patch('apps.pagos.context_processors.timezone.localdate', return_value=self.HOY):
            html = self.client.get(reverse('dashboard')).content.decode()
        aviso = html.split('No tienen ningún pago que cubra hoy', 1)[1].split('</table>', 1)[0]
        self.assertIn('Septiembre', aviso)
        self.assertNotIn('30/09/2026', aviso)

    def cursos_marcados(self, usuario):
        self.client.force_login(usuario)
        with mock.patch('apps.clases.views.timezone.localdate', return_value=self.HOY):
            cursos = self.client.get(reverse('dashboard')).context['object_list']
        return {curso.nombre for curso in cursos if curso.pagos_pendientes}

    def test_en_la_lista_de_cursos_se_marcan_los_que_tienen_pagos_pendientes(self):
        # Ana no ha pagado Bufón; Melodrama no tiene a nadie.
        self.assertEqual(self.cursos_marcados(self.administrativo), {'Bufón'})
        self.assertContains(self.client.get(reverse('dashboard')), 'Hay alumnas sin un pago que cubra hoy')

        self.pagar(Modalidad.MENSUAL, datetime.date(2026, 10, 1))

        self.assertEqual(self.cursos_marcados(self.administrativo), set())

    def test_el_profesorado_no_ve_la_marca_de_pagos_pendientes(self):
        self.assertEqual(self.cursos_marcados(self.profesor), set())

    def alumnas_marcadas(self, usuario):
        self.client.force_login(usuario)
        with mock.patch('apps.clases.views.timezone.localdate', return_value=self.HOY):
            curso = self.client.get(reverse('curso_detalle', args=[self.curso.pk])).context['object']
        return {matrícula.alumno.socio.nombre for matrícula in curso.matrículas.all()
                if getattr(matrícula, 'pago_pendiente', False)}

    def test_en_el_curso_se_marcan_las_alumnas_con_pagos_pendientes(self):
        self.assertEqual(self.alumnas_marcadas(self.administrativo), {'Ana Ruiz'})
        self.assertContains(self.client.get(reverse('curso_detalle', args=[self.curso.pk])),
                            'No tiene un pago que cubra hoy')

        self.pagar(Modalidad.MENSUAL, datetime.date(2026, 10, 1))

        self.assertEqual(self.alumnas_marcadas(self.administrativo), set())

    def test_el_profesorado_no_ve_la_marca_de_pago_pendiente_de_las_alumnas(self):
        self.assertEqual(self.alumnas_marcadas(self.profesor), set())

    def asistencias_en_gris(self, usuario):
        inicio = timezone.make_aware(datetime.datetime(2026, 10, 28, 19, 45))
        clase = Clase.objects.create(curso=self.curso, profesor=self.profesor, inicio=inicio,
                                     fin=inicio + datetime.timedelta(hours=1))
        clase.asistentes.add(self.alumna)
        self.client.force_login(usuario)
        with mock.patch('apps.clases.views.timezone.localdate', return_value=self.HOY):
            curso = self.client.get(reverse('curso_detalle', args=[self.curso.pk])).context['object']
        return {alumno.socio.nombre for clase in curso.clases.all() for alumno in clase.asistentes.all()
                if getattr(alumno, 'pago_pendiente', False)}

    def test_las_asistencias_de_quien_tiene_un_pago_pendiente_van_en_gris(self):
        self.assertEqual(self.asistencias_en_gris(self.administrativo), {'Ana Ruiz'})
        self.assertContains(self.client.get(reverse('curso_detalle', args=[self.curso.pk])),
                            'Ana Ruiz<span class="visually-hidden"> (pago pendiente)</span>')

    def test_con_el_pago_al_día_las_asistencias_no_van_en_gris(self):
        self.pagar(Modalidad.MENSUAL, datetime.date(2026, 10, 1))
        self.assertEqual(self.asistencias_en_gris(self.administrativo), set())

    def test_el_profesorado_no_ve_las_asistencias_en_gris(self):
        self.assertEqual(self.asistencias_en_gris(self.profesor), set())

    def test_el_modal_de_avisos_tiene_las_tres_columnas_aunque_alguna_esté_vacía(self):
        # Sin pagos hay aviso de hoy; no hay nada próximo.
        self.client.force_login(self.administrativo)
        with mock.patch('apps.pagos.context_processors.timezone.localdate', return_value=self.HOY):
            html = self.client.get(reverse('dashboard')).content.decode()

        self.assertIn('modal-fullscreen', html)
        for título in ('Pagos a día de hoy', 'Pagos próximos', 'Bebidas</h2>'):
            self.assertIn(título, html)
        self.assertIn('Nadie tiene que pagar en los próximos días.', html)

    def test_las_que_deben_pagar_el_mismo_mes_van_juntas_y_con_el_mes(self):
        self.pagar(Modalidad.MENSUAL, datetime.date(2026, 10, 1))
        self.alumna.cursos.add(self.otro_curso)
        self.pagar(Modalidad.MENSUAL, datetime.date(2026, 10, 1), curso=self.otro_curso)

        self.client.force_login(self.administrativo)
        with mock.patch('apps.pagos.context_processors.timezone.localdate', return_value=self.HOY):
            html = self.client.get(reverse('dashboard')).content.decode()

        aviso = html.split('Pagos próximos</h2>', 1)[1].split('</section>', 1)[0]
        self.assertEqual(aviso.count('<h3'), 1)
        self.assertIn('Noviembre', aviso)
        self.assertIn('Bufón', aviso)
        self.assertIn('Melodrama', aviso)
        self.assertNotIn('01/11/2026', aviso)

    def test_avisa_cinco_días_antes_de_que_se_acabe_lo_pagado(self):
        # Octubre se acaba mañana, así que el 1 de noviembre ya tiene que estar pagado.
        self.pagar(Modalidad.MENSUAL, datetime.date(2026, 10, 1))
        self.assertEqual(self.avisos(), ([], [('Bufón', datetime.date(2026, 11, 1))]))

    def test_no_avisa_si_aún_queda_más_de_cinco_días(self):
        self.pagar(Modalidad.MENSUAL, datetime.date(2026, 10, 4))  # Hay que pagar el 4 de noviembre.
        self.assertEqual(self.avisos(), ([], [('Bufón', datetime.date(2026, 11, 4))]))
        Pago.objects.all().delete()
        self.pagar(Modalidad.MENSUAL, datetime.date(2026, 10, 5))  # El 5, dentro de seis días.
        self.assertEqual(self.avisos(), ([], []))

    def test_el_mes_siguiente_ya_pagado_cuenta(self):
        self.pagar(Modalidad.MENSUAL, datetime.date(2026, 10, 1))
        self.pagar(Modalidad.MENSUAL, datetime.date(2026, 11, 1))

        self.assertEqual(self.avisos(), ([], []))

    def test_una_clase_suelta_solo_cubre_su_día(self):
        self.pagar(Modalidad.CLASE, datetime.date(2026, 10, 28))
        self.assertEqual(self.avisos(), ([('Bufón', datetime.date(2026, 10, 28))], []))
        self.pagar(Modalidad.CLASE, self.HOY)
        self.assertEqual(self.avisos()[1], [('Bufón', datetime.date(2026, 10, 31))])

    def test_cada_curso_se_paga_aparte(self):
        self.alumna.cursos.add(self.otro_curso)
        self.pagar(Modalidad.TRIMESTRAL, datetime.date(2026, 10, 1))
        # Lo pagado de otro curso no cuenta para este.
        self.pagar(Modalidad.ANUAL, datetime.date(2026, 1, 1), curso=self.curso)

        self.assertEqual(self.avisos(), ([('Melodrama', None)], []))

    def test_la_matrícula_exenta_de_pago_no_sale(self):
        self.alumna.cursos.add(self.otro_curso)
        Matrícula.objects.filter(curso=self.curso).update(exento_pago=True)

        # Solo es exenta la de Bufón: la de Melodrama sigue sin pagar.
        self.assertEqual(self.avisos(), ([('Melodrama', None)], []))

    def test_desmatriculada_no_sale(self):
        self.alumna.cursos.clear()
        self.assertEqual(self.avisos(), ([], []))

    def test_sale_en_el_modal_de_avisos_de_cualquier_página(self):
        self.client.force_login(self.administrativo)
        for vista in ('dashboard', 'socios', 'pagos', 'ventas_bebidas'):
            with self.subTest(vista=vista):
                html = self.client.get(reverse(vista)).content.decode()
                self.assertIn('data-bs-target="#avisos"', html)
                self.assertRegex(html, r'(?s)<td[^>]*text-danger[^>]*>Ana Ruiz</td>\s*<td>Bufón</td>')
                self.assertIn('Nunca ha pagado', html)

    def test_el_profesorado_no_ve_los_pagos(self):
        self.client.force_login(self.profesor)
        self.assertNotContains(self.client.get(reverse('dashboard')), 'Ana Ruiz')


class PagoDeCursoPuntualTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.administrativo = User.objects.create_user(
            email='admin@botarate.es', password='x', is_active=True, is_staff=True, junta_directiva=True)
        profesor = User.objects.create_user(email='profe@botarate.es', password='x', is_active=True)
        cls.anual = Curso.objects.create(
            nombre='Bufón', mes_inicio=datetime.date(2026, 9, 1), mes_fin=datetime.date(2027, 6, 1),
            días_semana=[DíaSemana.MIÉRCOLES], hora_inicio=datetime.time(19, 45),
            hora_fin=datetime.time(21, 15), profesor_principal=profesor)
        cls.puntual = Curso.objects.create(
            nombre='Taller de máscaras', tipo=TipoCurso.PUNTUAL, profesor_principal=profesor)
        for fecha in (datetime.date(2026, 11, 14), datetime.date(2026, 11, 28)):
            Sesión.objects.create(curso=cls.puntual, fecha=fecha,
                                  hora_inicio=datetime.time(10), hora_fin=datetime.time(14))
        socia = Socio.objects.create(
            nombre='Ana Ruiz', documento='12345678Z', teléfono='600 123 456', email='ana@example.com')
        cls.alumna = Alumno.objects.create(socio=socia)
        cls.alumna.cursos.add(cls.anual, cls.puntual)

    def setUp(self):
        self.client.force_login(self.administrativo)

    def datos(self, curso, **cambios):
        return {
            'alumno': self.alumna.pk,
            'curso': curso.pk,
            'modalidad': Modalidad.PUNTUAL,
            'desde': '',
            'importe': '60.00',
            'forma_pago': FormaPago.EFECTIVO,
            'fecha': '2026-11-02',
            **cambios,
        }

    def pagar(self, curso, modalidad, desde):
        return Pago.objects.create(
            alumno=self.alumna, curso=curso, modalidad=modalidad, desde=desde,
            importe=Decimal('60'), forma_pago=FormaPago.EFECTIVO, registrado_por=self.administrativo)

    def test_el_pago_único_cubre_el_curso_entero(self):
        respuesta = self.client.post(reverse('pago_nuevo'), self.datos(self.puntual))

        self.assertRedirects(respuesta, reverse('pagos'))
        pago = Pago.objects.get()
        self.assertEqual((pago.desde, pago.hasta), (datetime.date(2026, 11, 14), datetime.date(2026, 11, 28)))

    def test_un_curso_puntual_no_se_paga_por_meses(self):
        respuesta = self.client.post(
            reverse('pago_nuevo'), self.datos(self.puntual, modalidad=Modalidad.MENSUAL, desde='2026-11-01'))

        self.assertFormError(respuesta.context['form'], 'modalidad',
                             'Taller de máscaras es un curso puntual: se paga con un pago único.')
        self.assertFalse(Pago.objects.exists())

    def test_un_curso_anual_no_admite_el_pago_único(self):
        respuesta = self.client.post(reverse('pago_nuevo'), self.datos(self.anual))

        self.assertFormError(respuesta.context['form'], 'modalidad',
                             'Bufón es un curso anual: el pago único es para los puntuales.')
        self.assertFalse(Pago.objects.exists())

    def test_el_curso_anual_sigue_admitiendo_el_pago_anual(self):
        respuesta = self.client.post(
            reverse('pago_nuevo'), self.datos(self.anual, modalidad=Modalidad.ANUAL, desde='2026-09-01'))

        self.assertRedirects(respuesta, reverse('pagos'))

    def test_sin_el_pago_único_sale_sin_pagar_y_con_él_ya_no(self):
        self.pagar(self.anual, Modalidad.ANUAL, datetime.date(2026, 9, 1))
        # Mucho antes de que empiece y cuando ya se ha acabado: lo que cuenta es si lo ha pagado.
        for hoy in (datetime.date(2026, 10, 1), datetime.date(2027, 3, 1)):
            with self.subTest(hoy=hoy):
                sin_pagar, por_pagar = matrículas_por_pagar(hoy)
                self.assertEqual([p['matrícula'].curso for p in sin_pagar], [self.puntual])
                self.assertEqual(por_pagar, [])

        self.pagar(self.puntual, Modalidad.PUNTUAL, datetime.date(2026, 11, 14))

        self.assertEqual(matrículas_por_pagar(datetime.date(2027, 3, 1)), ([], []))
