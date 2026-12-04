import datetime
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.clases.models import Alumno, Curso, DíaSemana, Matrícula
from apps.pagos.models import FormaPago, Modalidad, Pago

from .models import MENSAJE_WHATSAPP, Nota, Socio, TipoDocumento

ALTA = {
    'nombre': 'Ana Ruiz',
    'tipo_documento': TipoDocumento.NIF,
    'documento': '12345678Z',
    'teléfono': '600 123 456',
    'email': 'ana@example.com',
    'acepta_tratamiento_datos': 'on',
    'acepta_inscripción': 'on',
}


class PortadaPúblicaTests(TestCase):
    """La portada es el alta de socios: se llega por el QR, sin cuenta ninguna."""

    def test_cualquiera_puede_ver_el_formulario_de_alta(self):
        respuesta = self.client.get(reverse('portada'))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Hazte socia de Botarate')

    def test_el_alta_sin_cuenta_acaba_en_la_página_de_gracias(self):
        respuesta = self.client.post(reverse('portada'), ALTA)

        self.assertRedirects(respuesta, reverse('alta_hecha'))
        self.assertEqual(Socio.objects.get().nombre, 'Ana Ruiz')
        self.assertContains(self.client.get(reverse('alta_hecha')), 'Ya eres socia')

    def test_quien_ya_ha_entrado_va_directa_a_los_cursos(self):
        self.client.force_login(get_user_model().objects.create_user(
            email='profe@botarate.es', password='x', is_active=True))

        self.assertRedirects(self.client.get(reverse('portada')), reverse('dashboard'))
        self.assertRedirects(self.client.post(reverse('portada'), ALTA), reverse('dashboard'))
        self.assertFalse(Socio.objects.exists())

    def test_el_resto_de_la_aplicación_sigue_pidiendo_entrar(self):
        for nombre in ('dashboard', 'socios', 'socio_nuevo', 'alumno_matricular'):
            with self.subTest(url=nombre):
                respuesta = self.client.get(reverse(nombre))
                self.assertRedirects(
                    respuesta, f'{reverse("login")}?next={reverse(nombre)}')


class SocioTests(TestCase):
    def setUp(self):
        self.junta = get_user_model().objects.create_user(
            email='junta@botarate.es', password='x', is_active=True, junta_directiva=True)
        self.client.force_login(self.junta)

    def test_alta_de_socia_con_dni_normalizado(self):
        respuesta = self.client.post(reverse('socio_nuevo'), {**ALTA, 'documento': 'x1234567-l'})

        self.assertRedirects(respuesta, reverse('socios'))
        self.assertEqual(Socio.objects.get().documento, 'X1234567L')

    def test_rechaza_el_dni_con_letra_incorrecta(self):
        respuesta = self.client.post(reverse('socio_nuevo'), {**ALTA, 'documento': '12345678A'})

        self.assertContains(respuesta, 'NIF')
        self.assertFalse(Socio.objects.exists())

    def test_rechaza_un_documento_ya_registrado(self):
        self.client.post(reverse('socio_nuevo'), ALTA)

        respuesta = self.client.post(reverse('socio_nuevo'), {**ALTA, 'nombre': 'Ana R.'})

        self.assertContains(respuesta, 'Ya hay un socio dado de alta con este documento')
        self.assertEqual(Socio.objects.count(), 1)

    def test_alta_de_extranjera_con_pasaporte(self):
        """Quien no tiene DNI ni NIE se da de alta con otro documento, sin letra que valga."""
        respuesta = self.client.post(
            reverse('socio_nuevo'),
            {**ALTA, 'tipo_documento': TipoDocumento.PASAPORTE, 'documento': '547302118'})

        self.assertRedirects(respuesta, reverse('socios'))
        self.assertEqual(Socio.objects.get().documento, '547302118')

    def test_el_documento_repetido_lo_es_aunque_cambie_el_tipo(self):
        self.client.post(reverse('socio_nuevo'), ALTA)

        respuesta = self.client.post(
            reverse('socio_nuevo'),
            {**ALTA, 'nombre': 'Otra Ana', 'tipo_documento': TipoDocumento.OTRO})

        self.assertContains(respuesta, 'Ya hay un socio dado de alta con este documento')
        self.assertEqual(Socio.objects.count(), 1)


class BuscadorSociosTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.junta = get_user_model().objects.create_user(
            email='junta@botarate.es', password='x', is_active=True, junta_directiva=True)
        Socio.objects.create(
            nombre='Ana Ruiz', documento='12345678Z', teléfono='600 123 456', email='ana@example.com')
        Socio.objects.create(
            nombre='Eva Gil', documento='X1234567L', teléfono='611 999 888', email='eva@correo.es')

    def setUp(self):
        self.client.force_login(self.junta)

    def nombres(self, búsqueda):
        respuesta = self.client.get(reverse('socios'), {'q': búsqueda})
        return [socia.nombre for socia in respuesta.context['object_list']]

    def test_busca_por_nombre_documento_teléfono_o_email(self):
        for búsqueda in ('ruiz', '12345678z', '600 123', 'ana@example'):
            with self.subTest(búsqueda=búsqueda):
                self.assertEqual(self.nombres(búsqueda), ['Ana Ruiz'])

    def test_no_distingue_tildes_ni_en_la_socia_ni_en_la_búsqueda(self):
        Socio.objects.create(
            nombre='Lucía Martínez', documento='Y1234567X', teléfono='622 333 444', email='lucía@example.com')

        for búsqueda in ('lucia martinez', 'MARTÍNEZ', 'lucia@'):
            with self.subTest(búsqueda=búsqueda):
                self.assertEqual(self.nombres(búsqueda), ['Lucía Martínez'])
        self.assertEqual(self.nombres('Ruíz'), ['Ana Ruiz'])

    def test_el_teléfono_se_encuentra_con_o_sin_separadores(self):
        # Sin pasar por clean(): así queda como lo guardaría quien lo escriba con puntos.
        Socio.objects.create(
            nombre='Eva Luna', documento='Y7654321G', teléfono='+34 622.333.444', email='luna@example.com')

        for búsqueda in ('600123456', '600-123', '600.123.456'):
            with self.subTest(búsqueda=búsqueda):
                self.assertEqual(self.nombres(búsqueda), ['Ana Ruiz'])
        self.assertEqual(self.nombres('622 333 444'), ['Eva Luna'])

    def test_una_búsqueda_de_solo_separadores_no_saca_a_todas(self):
        self.assertEqual(self.nombres('-'), [])

    def test_sin_búsqueda_salen_todas(self):
        self.assertEqual(self.nombres('  '), ['Ana Ruiz', 'Eva Gil'])

    def test_avisa_cuando_no_hay_ninguna_coincidencia(self):
        respuesta = self.client.get(reverse('socios'), {'q': 'Zoe'})

        self.assertContains(respuesta, 'Ninguna socia coincide con «Zoe»')
        self.assertContains(respuesta, 'Ver todas')


class OrdenSociosTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.junta = get_user_model().objects.create_user(
            email='junta@botarate.es', password='x', is_active=True, junta_directiva=True)
        cls.ana = Socio.objects.create(
            nombre='Ana Ruiz', documento='12345678Z', teléfono='600 123 456', email='ana@example.com')
        cls.eva = Socio.objects.create(
            nombre='Eva Gil', documento='X1234567L', teléfono='611 999 888', email='eva@correo.es')
        cls.zoe = Socio.objects.create(
            nombre='Zoe Paz', documento='Y1234567X', teléfono='622 333 444', email='zoe@example.com')
        # auto_now_add no deja elegir la fecha al crear: Eva es la más antigua y Ana la más reciente.
        for socia, día in ((cls.eva, 1), (cls.zoe, 2), (cls.ana, 3)):
            Socio.objects.filter(pk=socia.pk).update(
                fecha_alta=datetime.datetime(2026, 9, día, tzinfo=datetime.timezone.utc))

        horario = {'días_semana': [DíaSemana.LUNES], 'hora_inicio': datetime.time(18, 0),
                   'hora_fin': datetime.time(20, 0), 'profesor_principal': cls.junta,
                   'mes_inicio': datetime.date(2026, 9, 1), 'mes_fin': datetime.date(2027, 6, 1)}
        acrobacia = Curso.objects.create(nombre='Acrobacia', **horario)
        clown = Curso.objects.create(nombre='Clown', **horario)
        Alumno.objects.create(socio=cls.zoe).cursos.set([acrobacia, clown])
        Alumno.objects.create(socio=cls.ana).cursos.set([clown])

        for _ in range(2):
            Nota.objects.create(socio=cls.eva, texto='Llamó.')
        Nota.objects.create(socio=cls.zoe, texto='Llamó.')

        Socio.objects.filter(pk=cls.zoe.pk).update(quiere_comunicaciones=True)
        Socio.objects.filter(pk=cls.eva.pk).update(quiere_whatsapp=True)
        Socio.objects.filter(pk=cls.zoe.pk).update(invitada_comunidad=True)

    def setUp(self):
        self.client.force_login(self.junta)

    def nombres(self, orden, búsqueda=''):
        respuesta = self.client.get(reverse('socios'), {'orden': orden, 'q': búsqueda})
        return [socia.nombre for socia in respuesta.context['object_list']]

    def test_ordena_por_cada_columna_en_los_dos_sentidos(self):
        casos = {
            'nombre': ['Ana Ruiz', 'Eva Gil', 'Zoe Paz'],
            '-nombre': ['Zoe Paz', 'Eva Gil', 'Ana Ruiz'],
            'fecha_alta': ['Eva Gil', 'Zoe Paz', 'Ana Ruiz'],
            '-fecha_alta': ['Ana Ruiz', 'Zoe Paz', 'Eva Gil'],
            'notas': ['Ana Ruiz', 'Zoe Paz', 'Eva Gil'],
            '-notas': ['Eva Gil', 'Zoe Paz', 'Ana Ruiz'],
            # Por el primer curso de cada una; quien no va a clase, siempre al final.
            'cursos': ['Zoe Paz', 'Ana Ruiz', 'Eva Gil'],
            '-cursos': ['Ana Ruiz', 'Zoe Paz', 'Eva Gil'],
            # Por los consentimientos; a igualdad, por nombre.
            'comunicacion': ['Ana Ruiz', 'Eva Gil', 'Zoe Paz'],
            '-comunicacion': ['Zoe Paz', 'Ana Ruiz', 'Eva Gil'],
            'comunidad': ['Ana Ruiz', 'Zoe Paz', 'Eva Gil'],
            '-comunidad': ['Eva Gil', 'Ana Ruiz', 'Zoe Paz'],
            'invitada': ['Ana Ruiz', 'Eva Gil', 'Zoe Paz'],
            '-invitada': ['Zoe Paz', 'Ana Ruiz', 'Eva Gil'],
        }
        for orden, nombres in casos.items():
            with self.subTest(orden=orden):
                self.assertEqual(self.nombres(orden), nombres)

    def test_un_orden_desconocido_ordena_por_nombre(self):
        self.assertEqual(self.nombres('documento'), ['Ana Ruiz', 'Eva Gil', 'Zoe Paz'])

    def test_ordena_también_los_resultados_de_una_búsqueda(self):
        self.assertEqual(self.nombres('-notas', búsqueda='example'), ['Zoe Paz', 'Ana Ruiz'])

    def test_la_cabecera_indica_el_orden_y_le_da_la_vuelta(self):
        respuesta = self.client.get(reverse('socios'), {'orden': 'notas', 'q': 'example'})

        self.assertContains(respuesta, 'aria-sort="ascending"', count=1)
        self.assertEqual(respuesta.context['columnas']['notas']['url'], '?q=example&orden=-notas')
        # Las demás columnas empiezan por su sentido natural.
        self.assertEqual(respuesta.context['columnas']['fecha_alta']['url'], '?q=example&orden=-fecha_alta')
        self.assertEqual(respuesta.context['columnas']['nombre']['url'], '?q=example&orden=nombre')
        self.assertEqual(respuesta.context['columnas']['comunidad']['url'], '?q=example&orden=-comunidad')


class ConsentimientosTests(TestCase):
    def test_no_deja_darse_de_alta_sin_aceptar_los_dos_obligatorios(self):
        for obligatorio in ('acepta_tratamiento_datos', 'acepta_inscripción'):
            with self.subTest(campo=obligatorio):
                respuesta = self.client.post(
                    reverse('portada'), {**ALTA, obligatorio: ''})

                self.assertFormError(
                    respuesta.context['form'], obligatorio, 'Este campo es obligatorio.')
                self.assertFalse(Socio.objects.exists())

    def test_guarda_lo_aceptado_y_lo_no_aceptado(self):
        self.client.post(reverse('portada'), {**ALTA, 'quiere_whatsapp': 'on'})

        socia = Socio.objects.get()
        self.assertTrue(socia.acepta_tratamiento_datos)
        self.assertTrue(socia.acepta_inscripción)
        self.assertTrue(socia.quiere_whatsapp)
        self.assertFalse(socia.quiere_comunicaciones)

    def test_el_formulario_enseña_los_cuatro_consentimientos(self):
        respuesta = self.client.get(reverse('portada'))

        self.assertContains(respuesta, 'Legales')
        self.assertContains(respuesta, 'Comunicaciones')
        for casilla in ('acepta_tratamiento_datos', 'acepta_inscripción',
                        'quiere_comunicaciones', 'quiere_whatsapp'):
            self.assertContains(respuesta, f'name="{casilla}"')


class NotasTests(TestCase):
    """La bitácora de cada socia: anotaciones con fecha de las interacciones con ella."""

    @classmethod
    def setUpTestData(cls):
        cls.junta = get_user_model().objects.create_user(
            email='junta@botarate.es', password='x', is_active=True, junta_directiva=True)
        cls.socia = Socio.objects.create(
            nombre='Ana Ruiz', documento='12345678Z', teléfono='600 123 456', email='ana@example.com')

    def setUp(self):
        self.client.force_login(self.junta)

    def test_el_listado_y_la_ficha_ofrecen_añadir_nota(self):
        añadir = reverse('nota_nueva', args=[self.socia.pk])

        self.assertContains(self.client.get(reverse('socios')), añadir)
        self.assertContains(self.client.get(reverse('socio_editar', args=[self.socia.pk])), añadir)

    def test_el_listado_muestra_las_notas_previas(self):
        Nota.objects.create(socio=self.socia, autor=self.junta, texto='Pregunta por el curso de clown.')

        listado = self.client.get(reverse('socios'))

        self.assertContains(listado, f'id="notas-{self.socia.pk}"')
        self.assertContains(listado, 'Pregunta por el curso de clown.')
        self.assertNotContains(listado, 'Sin notas')

    def test_el_listado_indica_que_no_hay_notas(self):
        listado = self.client.get(reverse('socios'))

        self.assertContains(listado, 'Sin notas')
        self.assertNotContains(listado, f'id="notas-{self.socia.pk}"')

    def test_el_teléfono_del_listado_no_es_un_enlace(self):
        listado = self.client.get(reverse('socios'))

        self.assertContains(listado, '600 123 456')
        self.assertNotContains(listado, 'href="tel:')

    def test_el_listado_enlaza_a_whatsapp_web(self):
        self.assertContains(self.client.get(reverse('socios')),
                            'href="https://web.whatsapp.com/send?phone=34600123456&amp;text=')

    def test_whatsapp_se_abre_siempre_en_la_misma_pestaña(self):
        listado = self.client.get(reverse('socios'))

        # Con nombre, y sin noopener, que impediría al navegador reutilizar la pestaña.
        self.assertContains(listado, 'target="whatsapp"')
        self.assertNotContains(listado, 'rel="noopener"')

    def test_el_enlace_de_whatsapp_respeta_el_prefijo(self):
        for teléfono, número in (('600 123 456', '34600123456'),
                                 ('+351 912.345.678', '351912345678'),
                                 ('0044 7700 900123', '447700900123')):
            with self.subTest(teléfono=teléfono):
                self.assertEqual(parse_qs(urlsplit(Socio(teléfono=teléfono).enlace_whatsapp).query)['phone'],
                                 [número])

    def test_el_enlace_de_whatsapp_lleva_la_invitación_escrita(self):
        enlace = urlsplit(Socio(teléfono='600 123 456').enlace_whatsapp)

        self.assertEqual((enlace.netloc, enlace.path), ('web.whatsapp.com', '/send'))
        self.assertEqual(parse_qs(enlace.query)['text'], [MENSAJE_WHATSAPP])
        self.assertNotIn('+', enlace.query)

    def test_a_quien_ya_está_en_la_comunidad_se_le_escribe_con_el_mensaje_en_blanco(self):
        enlace = urlsplit(Socio(teléfono='600 123 456', comunidad_whatsapp=True).enlace_whatsapp)

        self.assertEqual(parse_qs(enlace.query), {'phone': ['34600123456']})

    def test_el_listado_muestra_los_consentimientos_de_comunicación_y_comunidad(self):
        Socio.objects.filter(pk=self.socia.pk).update(quiere_comunicaciones=True)

        listado = self.client.get(reverse('socios'))

        self.assertContains(listado, 'Comunicación: sí')
        self.assertContains(listado, 'Comunidad: no')

    def test_el_listado_muestra_la_fecha_de_alta_en_hora_de_madrid(self):
        # A las 23:30 UTC del 31 de diciembre ya es 1 de enero en Madrid.
        Socio.objects.filter(pk=self.socia.pk).update(
            fecha_alta=datetime.datetime(2025, 12, 31, 23, 30, tzinfo=datetime.timezone.utc))

        self.assertContains(self.client.get(reverse('socios')), '01/01/2026')

    def test_añade_una_nota_con_fecha_y_texto(self):
        respuesta = self.client.post(
            reverse('nota_nueva', args=[self.socia.pk]),
            {'fecha': '2026-09-10', 'texto': 'Llamó para preguntar por el curso de clown.'})

        ficha = reverse('socio_editar', args=[self.socia.pk])
        self.assertRedirects(respuesta, ficha)
        nota = Nota.objects.get()
        self.assertEqual((nota.socio, nota.autor), (self.socia, self.junta))
        self.assertEqual(nota.fecha, datetime.date(2026, 9, 10))
        self.assertContains(self.client.get(ficha), 'Llamó para preguntar por el curso de clown.')

    def test_la_nota_necesita_texto(self):
        respuesta = self.client.post(
            reverse('nota_nueva', args=[self.socia.pk]), {'fecha': '2026-09-10', 'texto': ''})

        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(Nota.objects.exists())

    def test_la_fecha_propone_hoy_y_usa_el_selector(self):
        respuesta = self.client.get(reverse('nota_nueva', args=[self.socia.pk]))

        self.assertContains(respuesta, 'id="id_fecha" data-dbdp-config')
        self.assertContains(respuesta, timezone.localdate().isoformat())

    def test_la_bitácora_va_de_la_nota_más_reciente_a_la_más_antigua(self):
        Nota.objects.create(socio=self.socia, fecha=datetime.date(2026, 1, 5), texto='Antigua')
        Nota.objects.create(socio=self.socia, fecha=datetime.date(2026, 9, 1), texto='Reciente')

        respuesta = self.client.get(reverse('socio_editar', args=[self.socia.pk]))

        contenido = respuesta.content.decode()
        self.assertLess(contenido.index('Reciente'), contenido.index('Antigua'))


class InvitadaComunidadTests(TestCase):
    """Desde el listado se va marcando a quién se ha invitado ya a la comunidad de WhatsApp."""

    @classmethod
    def setUpTestData(cls):
        cls.junta = get_user_model().objects.create_user(
            email='junta@botarate.es', password='x', is_active=True, junta_directiva=True)
        cls.socia = Socio.objects.create(
            nombre='Ana Ruiz', documento='12345678Z', teléfono='600 123 456', email='ana@example.com')
        cls.url = reverse('socio_invitada', args=[cls.socia.pk])

    def setUp(self):
        self.client.force_login(self.junta)

    def test_marca_y_desmarca_desde_el_listado(self):
        respuesta = self.client.post(self.url, {'invitada_comunidad': 'on'})

        self.assertEqual(respuesta.json(), {'invitada_comunidad': True})
        self.socia.refresh_from_db()
        self.assertTrue(self.socia.invitada_comunidad)

        # La casilla sin marcar no viaja en el formulario.
        respuesta = self.client.post(self.url)

        self.assertEqual(respuesta.json(), {'invitada_comunidad': False})
        self.socia.refresh_from_db()
        self.assertFalse(self.socia.invitada_comunidad)

    def test_marcar_dos_veces_no_la_desmarca(self):
        for _ in range(2):
            self.client.post(self.url, {'invitada_comunidad': 'on'})

        self.socia.refresh_from_db()
        self.assertTrue(self.socia.invitada_comunidad)

    def casilla(self, marcada):
        return (f'<input class="form-check-input" type="checkbox" name="invitada_comunidad"'
                f'{" checked" if marcada else ""} title="Invitada a la comunidad"'
                f' aria-label="Ana Ruiz invitada a la comunidad">')

    def test_el_listado_tiene_la_casilla_marcada_según_la_socia(self):
        listado = self.client.get(reverse('socios')).content.decode()

        self.assertIn(f'action="{self.url}"', listado)
        self.assertInHTML(self.casilla(marcada=False), listado)

        Socio.objects.filter(pk=self.socia.pk).update(invitada_comunidad=True)

        self.assertInHTML(self.casilla(marcada=True), self.client.get(reverse('socios')).content.decode())

    def test_solo_admite_post(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_pide_entrar(self):
        self.client.logout()

        self.client.post(self.url, {'invitada_comunidad': 'on'})

        self.socia.refresh_from_db()
        self.assertFalse(self.socia.invitada_comunidad)

    def test_no_sale_en_el_formulario_de_alta(self):
        self.assertNotContains(self.client.get(reverse('socio_nuevo')), 'invitada_comunidad')


class ComunidadWhatsappTests(TestCase):
    """Desde el listado se marca también quién está ya dentro de la comunidad de WhatsApp."""

    @classmethod
    def setUpTestData(cls):
        cls.junta = get_user_model().objects.create_user(
            email='junta@botarate.es', password='x', is_active=True, junta_directiva=True)
        cls.socia = Socio.objects.create(
            nombre='Ana Ruiz', documento='12345678Z', teléfono='600 123 456', email='ana@example.com')
        cls.url = reverse('socio_comunidad_whatsapp', args=[cls.socia.pk])

    def setUp(self):
        self.client.force_login(self.junta)

    def test_marca_y_desmarca_desde_el_listado_sin_tocar_la_invitación(self):
        respuesta = self.client.post(self.url, {'comunidad_whatsapp': 'on'})

        self.assertTrue(respuesta.json()['comunidad_whatsapp'])
        self.socia.refresh_from_db()
        self.assertEqual((self.socia.comunidad_whatsapp, self.socia.invitada_comunidad), (True, False))

        self.assertFalse(self.client.post(self.url).json()['comunidad_whatsapp'])
        self.socia.refresh_from_db()
        self.assertFalse(self.socia.comunidad_whatsapp)

    def test_al_marcarla_devuelve_el_enlace_nuevo_para_el_botón_de_whatsapp(self):
        # Ya dentro: mensaje en blanco. Fuera otra vez: vuelve la invitación.
        enlace = self.client.post(self.url, {'comunidad_whatsapp': 'on'}).json()['enlace_whatsapp']
        self.assertNotIn('text=', enlace)

        enlace = self.client.post(self.url).json()['enlace_whatsapp']
        self.assertEqual(parse_qs(urlsplit(enlace).query)['text'], [MENSAJE_WHATSAPP])

    def test_el_listado_pone_el_mensaje_según_esté_o_no_en_la_comunidad(self):
        Socio.objects.create(nombre='Zoe Paz', documento='00000000T', teléfono='600 000 000',
                             email='zoe@example.com', comunidad_whatsapp=True)

        listado = self.client.get(reverse('socios')).content.decode()

        self.assertIn(Socio.objects.get(nombre='Ana Ruiz').enlace_whatsapp.replace('&', '&amp;'), listado)
        self.assertIn('href="https://web.whatsapp.com/send?phone=34600000000"', listado)

    def test_el_listado_tiene_la_columna_con_el_logo_y_la_casilla(self):
        listado = self.client.get(reverse('socios')).content.decode()

        self.assertIn('bi-whatsapp text-success', listado)
        self.assertIn(f'action="{self.url}"', listado)
        self.assertInHTML(
            '<input class="form-check-input" type="checkbox" name="comunidad_whatsapp"'
            ' title="En la comunidad de WhatsApp" aria-label="Ana Ruiz está en la comunidad de WhatsApp">',
            listado)

    def test_se_ordena_por_la_columna(self):
        Socio.objects.create(nombre='Zoe Paz', documento='00000000T', teléfono='600 000 000',
                             email='zoe@example.com', comunidad_whatsapp=True)

        socias = self.client.get(reverse('socios'), {'orden': '-whatsapp'}).context['object_list']

        self.assertEqual([socia.nombre for socia in socias][0], 'Zoe Paz')

    def test_solo_la_junta_directiva(self):
        profesor = get_user_model().objects.create_user(
            email='profe@botarate.es', password='x', is_active=True, es_profesor=True)
        self.client.force_login(profesor)

        self.assertEqual(self.client.post(self.url, {'comunidad_whatsapp': 'on'}).status_code, 403)
        self.socia.refresh_from_db()
        self.assertFalse(self.socia.comunidad_whatsapp)


class CursosEnLaFichaTests(TestCase):
    """La ficha de cada socia lista los cursos en los que está matriculada."""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.administrativo = User.objects.create_user(
            email='admin@botarate.es', password='x', is_active=True, is_staff=True, junta_directiva=True)
        cls.profesor = User.objects.create_user(email='profe@botarate.es', password='x', is_active=True)
        cls.socia = Socio.objects.create(
            nombre='Ana Ruiz', documento='12345678Z', teléfono='600 123 456', email='ana@example.com')
        cls.acrobacia, cls.esgrima, cls.clown = (
            Curso.objects.create(
                nombre=nombre, días_semana=[DíaSemana.LUNES], hora_inicio=datetime.time(18, 0),
                hora_fin=datetime.time(19, 30), profesor_principal=cls.profesor,
                mes_inicio=datetime.date(2026, 9, 1), mes_fin=datetime.date(2027, 6, 1))
            for nombre in ('Acrobacia', 'Esgrima escénica', 'Clown'))
        alumna = Alumno.objects.create(socio=cls.socia)
        alumna.cursos.add(cls.acrobacia, cls.esgrima)
        Matrícula.objects.filter(curso=cls.esgrima).update(exento_pago=True)
        cls.ficha = reverse('socio_editar', args=[cls.socia.pk])

    def test_lista_sus_cursos_y_no_los_demás(self):
        self.client.force_login(self.administrativo)

        respuesta = self.client.get(self.ficha)

        self.assertContains(respuesta, 'Cursos (2)')
        for curso in (self.acrobacia, self.esgrima):
            with self.subTest(curso=curso.nombre):
                self.assertContains(respuesta, reverse('curso_detalle', args=[curso.pk]))
                matrícula = Matrícula.objects.get(curso=curso)
                self.assertContains(respuesta, reverse('matricula_editar', args=[matrícula.pk]))
        self.assertNotContains(respuesta, 'Clown')
        self.assertContains(respuesta, 'exenta de pago', count=1)

    def test_el_profesorado_no_ve_a_las_socias(self):
        self.client.force_login(self.profesor)
        socia = self.socia

        self.assertNotContains(self.client.get(reverse('clases')), reverse('socios'))
        for url in (reverse('socios'), reverse('socio_nuevo'), self.ficha, reverse('nota_nueva', args=[socia.pk])):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
        respuestas = (
            self.client.post(self.ficha, {'nombre': 'Otra'}),
            self.client.post(reverse('nota_nueva', args=[socia.pk]), {'fecha': '2026-11-27', 'texto': 'Hola'}),
            self.client.post(reverse('socio_invitada', args=[socia.pk]), {'invitada_comunidad': 'on'}),
        )
        self.assertEqual([respuesta.status_code for respuesta in respuestas], [403, 403, 403])
        socia.refresh_from_db()
        self.assertEqual((socia.nombre, socia.notas.count(), socia.invitada_comunidad), ('Ana Ruiz', 0, False))

    def test_la_ficha_no_deja_tocar_los_consentimientos_legales_y_dice_si_constan(self):
        self.client.force_login(self.administrativo)
        Socio.objects.filter(pk=self.socia.pk).update(acepta_tratamiento_datos=True, acepta_inscripción=True)

        respuesta = self.client.get(self.ficha)

        self.assertContains(respuesta, 'Las condiciones legales son obligatorias y la socia las ha aceptado.')
        for casilla in ('acepta_tratamiento_datos', 'acepta_inscripción'):
            self.assertNotContains(respuesta, f'name="{casilla}"')
        self.assertContains(respuesta, 'name="quiere_comunicaciones"')

        # Guardar sin las casillas no las desmarca.
        self.client.post(self.ficha, {
            'nombre': 'Ana Ruiz Gil', 'tipo_documento': 'NIF', 'documento': '12345678Z',
            'teléfono': '600 123 456', 'email': 'ana@example.com'})
        self.socia.refresh_from_db()
        self.assertEqual(self.socia.nombre, 'Ana Ruiz Gil')
        self.assertTrue(self.socia.acepta_tratamiento_datos and self.socia.acepta_inscripción)

        Socio.objects.filter(pk=self.socia.pk).update(acepta_inscripción=False)
        self.assertContains(self.client.get(self.ficha), 'no consta que la socia las haya aceptado')

    def test_lista_sus_pagos_entre_los_cursos_y_la_bitácora(self):
        self.client.force_login(self.administrativo)
        datos = {'alumno': self.socia.alumno, 'modalidad': Modalidad.MENSUAL, 'desde': datetime.date(2026, 10, 1),
                 'forma_pago': FormaPago.EFECTIVO, 'registrado_por': self.administrativo}
        Pago.objects.create(curso=self.acrobacia, importe=Decimal('45'), fecha=datetime.date(2026, 10, 2), **datos)
        Pago.objects.create(curso=self.esgrima, importe=Decimal('30.50'), fecha=datetime.date(2026, 10, 5), **datos)
        otra = Alumno.objects.create(socio=Socio.objects.create(
            nombre='Eva Gil', documento='00000000T', teléfono='600 000 000', email='eva@example.com'))
        otra.cursos.add(self.acrobacia)
        Pago.objects.create(**{**datos, 'alumno': otra}, curso=self.acrobacia, importe=Decimal('99'),
                            fecha=datetime.date(2026, 10, 3))

        respuesta = self.client.get(self.ficha)

        self.assertContains(respuesta, 'Pagos (2)')
        self.assertContains(respuesta, '75,50 €')
        self.assertNotContains(respuesta, '99,00 €')
        html = respuesta.content.decode()
        self.assertLess(html.index('Cursos (2)'), html.index('Pagos (2)'))
        self.assertLess(html.index('Pagos (2)'), html.index('Bitácora'))

    def test_sin_pagos_lo_dice(self):
        self.client.force_login(self.administrativo)

        self.assertContains(self.client.get(self.ficha), 'Ana Ruiz no ha hecho ningún pago.')

    def test_sin_matrículas_lo_dice(self):
        self.client.force_login(self.administrativo)
        otra = Socio.objects.create(
            nombre='Eva Gil', documento='00000000T', teléfono='600 000 000', email='eva@example.com')

        respuesta = self.client.get(reverse('socio_editar', args=[otra.pk]))

        self.assertContains(respuesta, 'Cursos (0)')
        self.assertContains(respuesta, 'Eva Gil no está matriculada en ningún curso.')
