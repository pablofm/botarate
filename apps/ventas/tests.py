import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, models
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.pagos.models import FormaPago

from .models import (
    INICIO_STOCK, Bebida, Camiseta, CategoríaBebida, Corte, FormaPagoVenta, StockBebida, StockCamiseta, Talla,
    VentaBebida, VentaCamiseta)
from .urls import urlpatterns


class StockBebidaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = get_user_model().objects.create_user(email='barra@botarate.es', password='x')
        # La data migration ya deja cargada la carta del ambigú.
        cls.cerveza = Bebida.objects.get(nombre='Cerveza con alcohol')
        cls.refresco = Bebida.objects.create(
            categoría=CategoríaBebida.objects.create(nombre='Zumos'),
            nombre='Zumo de piña', precio_venta=Decimal('2'))

    def comprar(self, bebida, cantidad, precio_compra, **cambios):
        return StockBebida.objects.create(
            bebida=bebida, cantidad=cantidad, precio_compra=Decimal(precio_compra),
            registrado_por=self.usuario, **cambios)

    def test_calcula_coste_y_beneficio_de_una_compra(self):
        compra = self.comprar(self.cerveza, 48, '0.45')

        self.assertEqual(compra.coste_total, Decimal('21.60'))
        self.assertEqual(compra.margen_unitario, Decimal('1.05'))
        self.assertEqual(compra.beneficio_previsto, Decimal('50.40'))

    def test_suma_las_unidades_compradas_de_cada_bebida(self):
        self.comprar(self.cerveza, 144, '0.45', fecha=datetime.date(2026, 9, 1))
        self.comprar(self.cerveza, 48, '0.47')
        self.comprar(self.refresco, 6, '0.80')

        self.assertEqual(self.cerveza.unidades_compradas, 192)
        self.assertEqual(self.refresco.unidades_compradas, 6)

    def test_el_stock_resta_las_ventas_desde_el_23_de_octubre(self):
        self.comprar(self.cerveza, 48, '0.45')
        self.comprar(self.cerveza, 24, '0.47')
        VentaBebida.objects.filter(bebida=self.cerveza).delete()
        for fecha, cantidad in ((datetime.date(2026, 10, 22), 100), (INICIO_STOCK, 5), (timezone.localdate(), 3)):
            VentaBebida.objects.create(
                bebida=self.cerveza, fecha=fecha, cantidad=cantidad,
                forma_pago=FormaPago.EFECTIVO, registrado_por=self.usuario)

        stock = dict(Bebida.objects.con_stock().values_list('nombre', 'stock_actual'))

        self.assertEqual(stock['Cerveza con alcohol'], 64)
        self.assertEqual(stock['Zumo de piña'], 0)

    def test_una_bebida_sin_compras_no_tiene_unidades(self):
        self.assertEqual(self.refresco.unidades_compradas, 0)

    def test_no_admite_compras_sin_unidades(self):
        with self.assertRaises(IntegrityError):
            self.comprar(self.cerveza, 0, '0.45')


class VentaBebidaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuario = get_user_model().objects.create_user(email='barra@botarate.es', password='x')
        cls.cerveza = Bebida.objects.get(nombre='Cerveza con alcohol')

    def vender(self, cantidad, forma_pago=FormaPago.EFECTIVO):
        return VentaBebida.objects.create(
            bebida=self.cerveza, cantidad=cantidad, forma_pago=forma_pago, registrado_por=self.usuario)

    def test_registra_una_venta_con_fecha_de_hoy_por_defecto(self):
        venta = self.vender(3)

        self.assertEqual(venta.fecha, timezone.localdate())
        self.assertIn(venta, self.cerveza.ventas.all())

    def test_no_admite_ventas_sin_unidades(self):
        with self.assertRaises(IntegrityError):
            self.vender(0)

    def test_una_invitación_o_merma_no_cuesta_nada(self):
        self.assertEqual(self.vender(3, FormaPagoVenta.INVITACIÓN).importe, Decimal('0.00'))

    def test_no_admite_vender_más_de_lo_comprado(self):
        StockBebida.objects.create(
            bebida=self.cerveza, cantidad=5, precio_compra=Decimal('0.45'), registrado_por=self.usuario)
        venta = self.vender(3)
        venta.full_clean()

        for cantidad in (6, 7):
            with self.subTest(cantidad=cantidad):
                # Al editarla cuentan también las 3 que ya se llevaba: llega hasta 5.
                venta.cantidad = cantidad
                with self.assertRaises(ValidationError) as error:
                    venta.full_clean()
                self.assertIn('se pueden vender 5 como mucho', error.exception.message_dict['cantidad'][0])
        venta.cantidad = 5
        venta.full_clean()

        with self.assertRaises(ValidationError):
            VentaBebida(bebida=self.cerveza, cantidad=3, forma_pago=FormaPago.EFECTIVO,
                        registrado_por=self.usuario).full_clean()

    def test_las_ventas_de_antes_del_stock_no_se_limitan(self):
        VentaBebida(bebida=self.cerveza, cantidad=50, fecha=datetime.date(2026, 10, 22),
                    forma_pago=FormaPago.EFECTIVO, registrado_por=self.usuario).full_clean()

    def test_no_admite_bizum(self):
        venta = VentaBebida(
            bebida=self.cerveza, cantidad=1, forma_pago='BIZUM', registrado_por=self.usuario)

        with self.assertRaises(ValidationError) as error:
            venta.full_clean()
        self.assertIn('forma_pago', error.exception.message_dict)


class VentasDeSeptiembreTests(TestCase):
    def test_la_data_migration_carga_las_ventas_de_virginia(self):
        ventas = VentaBebida.objects.filter(registrado_por__email='virmarch@icloud.com')

        self.assertEqual(ventas.count(), 45)
        self.assertEqual(ventas.aggregate(unidades=models.Sum('cantidad'))['unidades'], 83)
        self.assertFalse(ventas.exclude(forma_pago='').exists())


class VistasAmbigúTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.administrativo = User.objects.create_user(
            email='admin@botarate.es', password='x', is_active=True, is_staff=True, junta_directiva=True)
        cls.profesor = User.objects.create_user(email='profe@botarate.es', password='x', is_active=True)
        cls.cerveza = Bebida.objects.get(nombre='Cerveza con alcohol')
        cls.zumos = CategoríaBebida.objects.create(nombre='Zumos')

    def setUp(self):
        self.client.force_login(self.administrativo)

    def test_el_profesorado_no_entra_en_el_ambigú(self):
        self.client.force_login(self.profesor)
        for vista in ('bebidas', 'categorias_bebida', 'stock_bebidas', 'ventas_bebidas', 'ventas_bebidas_calendario',
                      'bebida_nueva', 'venta_bebida_nueva'):
            with self.subTest(vista=vista):
                self.assertEqual(self.client.get(reverse(vista)).status_code, 403)

    def test_las_ventas_son_solo_de_la_junta_directiva(self):
        """Ni siquiera un superusuario entra si no es de la junta: ni en el ambigú ni en las camisetas."""
        superusuario = get_user_model().objects.create_user(
            email='super@botarate.es', password='x', is_active=True, is_superuser=True)
        Bebida.objects.create(categoría=self.zumos, nombre='Zumo de piña', precio_venta=Decimal('2'), stock_mínimo=6)
        compra = StockBebida.objects.create(
            bebida=self.cerveza, cantidad=6, precio_compra=Decimal('0.45'), registrado_por=self.administrativo)
        self.client.force_login(superusuario)

        for patrón in urlpatterns:
            argumentos = [compra.pk] if '<int:pk>' in str(patrón.pattern) else []
            with self.subTest(vista=patrón.name):
                for método in (self.client.get, self.client.post):
                    self.assertIn(método(reverse(patrón.name, args=argumentos)).status_code, (403, 405))
        html = self.client.get(reverse('dashboard')).content.decode()
        self.assertNotIn(reverse('ventas_bebidas'), html)
        self.assertNotIn('Zumo de piña', html)

    def vender(self, fecha, cantidad, **datos):
        return VentaBebida.objects.create(bebida=self.cerveza, fecha=fecha, cantidad=cantidad,
                                          registrado_por=self.administrativo, **datos)

    def test_ventas_calendarizadas_da_el_total_y_el_de_cada_mes(self):
        self.vender(datetime.date(2025, 3, 7), 2)
        self.vender(datetime.date(2025, 3, 7), 1)
        self.vender(datetime.date(2025, 4, 2), 4)

        respuesta = self.client.get(reverse('ventas_bebidas_calendario'))

        pvp = self.cerveza.precio_venta
        meses = dict(respuesta.context['meses'])
        self.assertEqual(meses[datetime.date(2025, 3, 1)], 3 * pvp)
        self.assertEqual(meses[datetime.date(2025, 4, 1)], 4 * pvp)
        self.assertEqual(respuesta.context['total'], sum(venta.importe for venta in VentaBebida.objects.all()))
        self.assertContains(respuesta, '?mes=2025-03')
        self.assertNotIn('semanas', respuesta.context)

    def test_al_elegir_un_mes_pinta_su_calendario_con_lo_vendido_cada_día(self):
        self.vender(datetime.date(2025, 3, 7), 2)
        self.vender(datetime.date(2025, 3, 7), 1)
        self.vender(datetime.date(2025, 3, 14), 1, precio_junta=Decimal('0.55'))
        self.vender(datetime.date(2025, 3, 21), 5, forma_pago=FormaPagoVenta.INVITACIÓN)
        self.vender(datetime.date(2025, 4, 1), 4)

        respuesta = self.client.get(reverse('ventas_bebidas_calendario'), {'mes': '2025-03'})

        pvp = self.cerveza.precio_venta
        días = {día: importe for semana in respuesta.context['semanas'] for día, importe in semana}
        self.assertEqual(días[datetime.date(2025, 3, 7)], 3 * pvp)
        self.assertEqual(días[datetime.date(2025, 3, 14)], Decimal('0.55'))
        # Las invitaciones no se cobran, y los días sin ventas o de otro mes van vacíos.
        self.assertEqual(días[datetime.date(2025, 3, 21)], 0)
        self.assertIsNone(días[datetime.date(2025, 3, 8)])
        self.assertIsNone(días[datetime.date(2025, 4, 1)])
        self.assertEqual(respuesta.context['total_mes'], 3 * pvp + Decimal('0.55'))
        self.assertEqual(respuesta.context['días_con_ventas'], 3)
        self.assertContains(respuesta, '?mes=2025-02')
        self.assertContains(respuesta, '?mes=2025-04')

    def test_un_mes_mal_escrito_es_como_no_filtrar(self):
        respuesta = self.client.get(reverse('ventas_bebidas_calendario'), {'mes': 'marzo'})

        self.assertEqual(respuesta.status_code, 200)
        self.assertNotIn('semanas', respuesta.context)

    def test_las_compras_se_agrupan_por_fecha_con_el_total_del_día(self):
        StockBebida.objects.all().delete()
        zumo = Bebida.objects.create(categoría=self.zumos, nombre='Zumo de piña', precio_venta=Decimal('2'),
                                     stock_mínimo=6)
        for bebida, fecha, cantidad, precio in [(self.cerveza, datetime.date(2026, 11, 20), 24, '0.45'),
                                                (zumo, datetime.date(2026, 11, 20), 6, '0.80'),
                                                (self.cerveza, datetime.date(2026, 11, 27), 12, '0.50')]:
            StockBebida.objects.create(bebida=bebida, fecha=fecha, cantidad=cantidad,
                                       precio_compra=Decimal(precio), registrado_por=self.administrativo)

        respuesta = self.client.get(reverse('stock_bebidas'))

        días = [(día['fecha'], len(día['compras']), día['unidades'], día['coste'])
                for día in respuesta.context['días']]
        self.assertEqual(días, [(datetime.date(2026, 11, 27), 1, 12, Decimal('6.00')),
                                (datetime.date(2026, 11, 20), 2, 30, Decimal('15.60'))])
        tabla = respuesta.content.decode().split('<main', 1)[1].split('<table', 1)[1].split('</table>', 1)[0]
        self.assertEqual(tabla.count('20/11/2026'), 1)
        self.assertIn('2 compras', tabla)

    def test_la_ficha_de_una_bebida_compara_lo_invertido_con_lo_ingresado(self):
        zumo = Bebida.objects.create(categoría=self.zumos, nombre='Zumo de piña', precio_venta=Decimal('2'),
                                     stock_mínimo=6)
        for cantidad, precio in [(12, '0.80'), (6, '1.00')]:
            StockBebida.objects.create(bebida=zumo, fecha=datetime.date(2026, 11, 1), cantidad=cantidad,
                                       precio_compra=Decimal(precio), registrado_por=self.administrativo)
        for cantidad, datos in [(5, {}), (2, {'precio_junta': Decimal('0.90')}),
                                (1, {'forma_pago': FormaPagoVenta.INVITACIÓN})]:
            VentaBebida.objects.create(bebida=zumo, fecha=datetime.date(2026, 11, 20), cantidad=cantidad,
                                       registrado_por=self.administrativo, **datos)
        # De antes de apuntar las compras: se enseña aparte y no entra en el balance.
        VentaBebida.objects.create(bebida=zumo, fecha=INICIO_STOCK - datetime.timedelta(days=1), cantidad=3,
                                   registrado_por=self.administrativo)

        respuesta = self.client.get(reverse('bebida_detalle', args=[zumo.pk]))

        contexto = respuesta.context
        self.assertEqual((contexto['unidades_compradas'], contexto['invertido']), (18, Decimal('15.60')))
        self.assertEqual([(fila['nombre'], fila['unidades'], fila['importe']) for fila in contexto['ventas']],
                         [('Vendidas a PVP', 5, Decimal('10')), ('Vendidas a la junta directiva', 2, Decimal('1.80')),
                          ('Invitaciones/mermas', 1, Decimal('0'))])
        self.assertEqual(contexto['ingresado'], Decimal('11.80'))
        self.assertEqual(contexto['balance'], Decimal('-3.80'))
        self.assertEqual(contexto['object'].stock_actual, 10)
        self.assertEqual(contexto['valor_stock'], Decimal('20'))
        self.assertEqual((contexto['anteriores']['unidades'], contexto['anteriores']['importe']), (3, Decimal('6')))
        self.assertContains(respuesta, '-3,80 €')

    def test_el_listado_de_bebidas_resume_las_cuentas_de_todas(self):
        zumo = Bebida.objects.create(categoría=self.zumos, nombre='Zumo de piña', precio_venta=Decimal('2'),
                                     stock_mínimo=6)
        for bebida in (zumo, self.cerveza):
            StockBebida.objects.create(bebida=bebida, fecha=datetime.date(2026, 11, 1), cantidad=10,
                                       precio_compra=Decimal('0.50'), registrado_por=self.administrativo)
            VentaBebida.objects.create(bebida=bebida, fecha=datetime.date(2026, 11, 20), cantidad=4,
                                       registrado_por=self.administrativo)

        contexto = self.client.get(reverse('bebidas')).context

        compras = StockBebida.objects.all()
        ventas = VentaBebida.objects.filter(fecha__gte=INICIO_STOCK)
        self.assertEqual(contexto['invertido'], sum(compra.coste_total for compra in compras))
        self.assertEqual(contexto['ingresado'], sum(venta.importe for venta in ventas))
        self.assertEqual(contexto['balance'], contexto['ingresado'] - contexto['invertido'])
        self.assertEqual(contexto['unidades_salidas'], sum(venta.cantidad for venta in ventas))
        self.assertEqual(contexto['stock_actual'], sum(bebida.stock_actual for bebida in contexto['object_list']))
        # Cada bebida suma en el total lo mismo que en su ficha.
        ficha = self.client.get(reverse('bebida_detalle', args=[zumo.pk])).context
        self.assertEqual((ficha['invertido'], ficha['ingresado']), (Decimal('5.00'), Decimal('8.00')))

    def test_el_listado_de_bebidas_enlaza_a_su_ficha(self):
        self.assertContains(self.client.get(reverse('bebidas')), reverse('bebida_detalle', args=[self.cerveza.pk]))

    def test_la_portada_de_ventas_abre_las_del_ambigú(self):
        self.assertRedirects(self.client.get('/ventas/'), reverse('ventas_bebidas'))

    def test_avisa_de_las_bebidas_por_debajo_del_stock_mínimo(self):
        Bebida.objects.update(stock_mínimo=0)
        zumo = Bebida.objects.create(categoría=self.zumos, nombre='Zumo de piña', precio_venta=Decimal('2'),
                                     stock_mínimo=6)
        StockBebida.objects.create(
            bebida=self.cerveza, cantidad=6, precio_compra=Decimal('0.45'), registrado_por=self.administrativo)
        self.cerveza.stock_mínimo = 6
        self.cerveza.save()

        respuesta = self.client.get(reverse('bebidas'))

        # La cerveza está justo en el mínimo, así que solo falta el zumo.
        bebidas = [apartado['artículos'] for apartado in respuesta.context['por_reponer']
                   if apartado['producto'] == 'bebida']
        self.assertEqual(bebidas, [[zumo]])
        self.assertContains(respuesta, 'class="text-end text-danger fw-semibold">0</td>', count=1)
        # Sale en cualquier página, no solo en las del ambigú.
        for vista in ('bebidas', 'categorias_bebida', 'stock_bebidas', 'ventas_bebidas', 'venta_bebida_nueva',
                      'ventas_camisetas', 'dashboard', 'socios', 'clases', 'calendario', 'pagos'):
            with self.subTest(vista=vista):
                html = self.client.get(reverse(vista)).content.decode()
                # El aviso va en un modal que abre el botón rojo de la barra de navegación.
                self.assertRegex(html, r'(?s)<button[^>]*btn-danger[^>]*data-bs-target="#avisos"[^>]*>!!!!</button>')
                self.assertIn('Hay que comprar esta bebida', html)
                self.assertIn('id="avisos-titulo">¡Importante!</h1>', html)
                self.assertRegex(html, r'<h2[^>]*>Bebidas</h2>')
                self.assertRegex(html, r'(?s)<td[^>]*>Zumo de piña</td>\s*<td[^>]*>0</td>\s*<td[^>]*>6</td>')

    def test_el_profesorado_no_ve_el_aviso_de_stock(self):
        Bebida.objects.create(categoría=self.zumos, nombre='Zumo de piña', precio_venta=Decimal('2'), stock_mínimo=6)
        self.client.force_login(self.profesor)

        respuesta = self.client.get(reverse('dashboard'))

        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'id="avisos"')

    def test_los_listados_se_ven(self):
        StockBebida.objects.create(
            bebida=self.cerveza, cantidad=48, precio_compra=Decimal('0.45'), registrado_por=self.administrativo)
        for vista in ('bebidas', 'categorias_bebida', 'stock_bebidas', 'ventas_bebidas'):
            with self.subTest(vista=vista):
                self.assertContains(self.client.get(reverse(vista)), 'Cerveza con alcohol')

    def test_los_formularios_se_ven(self):
        compra = StockBebida.objects.create(
            bebida=self.cerveza, cantidad=48, precio_compra=Decimal('0.45'), registrado_por=self.administrativo)
        venta = VentaBebida.objects.first()
        urls = [reverse(vista) for vista in (
            'bebida_nueva', 'categoria_bebida_nueva', 'stock_bebida_nuevo', 'venta_bebida_nueva')]
        urls += [
            reverse('bebida_editar', args=[self.cerveza.pk]),
            reverse('categoria_bebida_editar', args=[self.zumos.pk]),
            reverse('stock_bebida_editar', args=[compra.pk]),
            reverse('venta_bebida_editar', args=[venta.pk]),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_registra_y_edita_una_categoría(self):
        respuesta = self.client.post(reverse('categoria_bebida_nueva'), {'nombre': 'Vinos'})
        self.assertRedirects(respuesta, reverse('categorias_bebida'))

        vinos = CategoríaBebida.objects.get(nombre='Vinos')
        self.client.post(reverse('categoria_bebida_editar', args=[vinos.pk]), {'nombre': 'Vino'})
        vinos.refresh_from_db()
        self.assertEqual(vinos.nombre, 'Vino')

    def test_registra_y_edita_una_bebida(self):
        datos = {'categoría': self.zumos.pk, 'nombre': 'Zumo de piña', 'precio_venta': '2', 'stock_mínimo': 3}
        respuesta = self.client.post(reverse('bebida_nueva'), datos)
        self.assertRedirects(respuesta, reverse('bebidas'))

        zumo = Bebida.objects.get(nombre='Zumo de piña')
        self.client.post(reverse('bebida_editar', args=[zumo.pk]), {**datos, 'stock_mínimo': 6})
        zumo.refresh_from_db()
        self.assertEqual(zumo.stock_mínimo, 6)

    def test_no_borra_una_categoría_con_bebidas(self):
        respuesta = self.client.post(
            reverse('categoria_bebida_eliminar', args=[self.cerveza.categoría.pk]), follow=True)

        self.assertContains(respuesta, 'todavía tiene bebidas')
        self.assertTrue(CategoríaBebida.objects.filter(pk=self.cerveza.categoría.pk).exists())

    def test_borra_una_categoría_vacía(self):
        respuesta = self.client.post(reverse('categoria_bebida_eliminar', args=[self.zumos.pk]))

        self.assertRedirects(respuesta, reverse('categorias_bebida'))
        self.assertFalse(CategoríaBebida.objects.filter(pk=self.zumos.pk).exists())

    def test_no_borra_una_bebida_con_ventas(self):
        respuesta = self.client.post(reverse('bebida_eliminar', args=[self.cerveza.pk]), follow=True)

        self.assertContains(respuesta, 'tiene compras o ventas registradas')
        self.assertTrue(Bebida.objects.filter(pk=self.cerveza.pk).exists())

    def test_el_formulario_de_compra_va_en_cuatro_columnas(self):
        html = self.client.get(reverse('stock_bebida_nuevo')).content.decode()

        campos = ('fecha', 'bebida', 'cantidad', 'precio_compra')
        posiciones = [html.index(f'id="id_{campo}"') for campo in campos]
        self.assertEqual(posiciones, sorted(posiciones))
        self.assertEqual(html.count('class="col-12 col-md-6 col-lg-3"'), len(campos))

    def test_registra_una_compra_a_nombre_de_quien_la_apunta(self):
        respuesta = self.client.post(reverse('stock_bebida_nuevo'), {
            'bebida': self.cerveza.pk, 'fecha': '2026-10-01', 'cantidad': 48, 'precio_compra': '0.45'})

        self.assertRedirects(respuesta, reverse('stock_bebidas'))
        compra = StockBebida.objects.get()
        self.assertEqual((compra.cantidad, compra.registrado_por), (48, self.administrativo))

    def datos_venta(self, **cambios):
        return {'bebida': self.cerveza.pk, 'fecha': '2026-10-01', 'cantidad': 2,
                'forma_pago': FormaPago.EFECTIVO, 'tarifa': 'SOCIA', **cambios}

    def datos_venta_ambigú(self, líneas=None, **cambios):
        """Una venta en barra: la fecha y la forma de pago, y una línea por bebida."""
        if líneas is None:
            líneas = [(self.cerveza.pk, 2)]
        datos = {'fecha': '2026-10-01', 'forma_pago': FormaPago.EFECTIVO, 'tarifa': 'SOCIA',
                 'lineas-TOTAL_FORMS': str(len(líneas)), 'lineas-INITIAL_FORMS': '0', **cambios}
        for índice, (bebida, cantidad) in enumerate(líneas):
            datos[f'lineas-{índice}-bebida'] = bebida
            datos[f'lineas-{índice}-cantidad'] = cantidad
        return datos

    def test_registra_una_venta_a_nombre_de_quien_la_apunta(self):
        respuesta = self.client.post(reverse('venta_bebida_nueva'), self.datos_venta_ambigú())

        self.assertRedirects(respuesta, reverse('ventas_bebidas'))
        venta = VentaBebida.objects.get(registrado_por=self.administrativo)
        self.assertEqual((venta.cantidad, venta.importe), (2, Decimal('3.00')))

    def test_registra_varias_bebidas_con_la_misma_fecha_y_forma_de_pago(self):
        agua = Bebida.objects.create(categoría=self.zumos, nombre='Agua', precio_venta=Decimal('1'))
        StockBebida.objects.create(
            bebida=agua, cantidad=10, precio_compra=Decimal('0.20'), registrado_por=self.administrativo)

        respuesta = self.client.post(reverse('venta_bebida_nueva'), self.datos_venta_ambigú(
            [(self.cerveza.pk, 2), (agua.pk, 3)], fecha='2026-10-01', forma_pago=FormaPago.DATÁFONO), follow=True)

        ventas = VentaBebida.objects.filter(registrado_por=self.administrativo)
        self.assertEqual(
            set(ventas.values_list('bebida__nombre', 'cantidad', 'fecha', 'forma_pago')),
            {('Cerveza con alcohol', 2, datetime.date(2026, 10, 1), FormaPago.DATÁFONO),
             ('Agua', 3, datetime.date(2026, 10, 1), FormaPago.DATÁFONO)})
        importe = sum(venta.importe for venta in ventas)
        self.assertContains(respuesta, f'registrada: {importe:.2f} €'.replace('.', ','))

    def test_las_líneas_vacías_no_cuentan(self):
        datos = self.datos_venta_ambigú([(self.cerveza.pk, 2), ('', '')])

        self.assertRedirects(self.client.post(reverse('venta_bebida_nueva'), datos), reverse('ventas_bebidas'))
        self.assertEqual(VentaBebida.objects.filter(registrado_por=self.administrativo).count(), 1)

    def test_una_venta_necesita_al_menos_una_bebida(self):
        respuesta = self.client.post(reverse('venta_bebida_nueva'), self.datos_venta_ambigú([('', '')]))

        self.assertEqual(respuesta.context['líneas'].non_form_errors(), ['Añade al menos una bebida.'])
        self.assertFalse(VentaBebida.objects.filter(registrado_por=self.administrativo).exists())

    def test_no_admite_la_misma_bebida_en_dos_líneas(self):
        respuesta = self.client.post(
            reverse('venta_bebida_nueva'), self.datos_venta_ambigú([(self.cerveza.pk, 2), (self.cerveza.pk, 1)]))

        self.assertIn('sale en más de una línea', respuesta.context['líneas'].non_form_errors()[0])
        self.assertFalse(VentaBebida.objects.filter(registrado_por=self.administrativo).exists())

    def test_si_una_bebida_no_tiene_stock_no_se_guarda_ninguna(self):
        agua = Bebida.objects.create(categoría=self.zumos, nombre='Agua', precio_venta=Decimal('1'))
        StockBebida.objects.create(
            bebida=self.cerveza, cantidad=10, precio_compra=Decimal('0.45'), registrado_por=self.administrativo)

        respuesta = self.client.post(reverse('venta_bebida_nueva'), self.datos_venta_ambigú(
            [(self.cerveza.pk, 2), (agua.pk, 1)], fecha=timezone.localdate().isoformat()))

        self.assertContains(respuesta, 'se pueden vender 0 como mucho')
        self.assertFalse(VentaBebida.objects.filter(registrado_por=self.administrativo).exists())

    def test_la_junta_directiva_paga_la_última_compra_más_10_céntimos(self):
        for fecha, precio in (('2026-10-24', '0.45'), ('2026-11-01', '0.50'), ('2026-12-01', '0.70')):
            StockBebida.objects.create(bebida=self.cerveza, cantidad=24, fecha=fecha, precio_compra=Decimal(precio),
                                       registrado_por=self.administrativo)

        respuesta = self.client.post(reverse('venta_bebida_nueva'), self.datos_venta_ambigú(
            [(self.cerveza.pk, 3)], fecha='2026-11-15', tarifa='JUNTA'))

        self.assertRedirects(respuesta, reverse('ventas_bebidas'))
        venta = VentaBebida.objects.get(registrado_por=self.administrativo)
        # La compra de diciembre es posterior a la venta: no cuenta.
        self.assertEqual((venta.precio_junta, venta.importe), (Decimal('0.60'), Decimal('1.80')))
        StockBebida.objects.filter(fecha='2026-11-01').update(precio_compra=Decimal('9'))
        venta.refresh_from_db()
        self.assertEqual(venta.importe, Decimal('1.80'))
        self.assertContains(self.client.get(reverse('ventas_bebidas')), 'Junta directiva</span>')

    def test_por_defecto_cobra_la_tarifa_de_socia(self):
        StockBebida.objects.create(bebida=self.cerveza, cantidad=24, precio_compra=Decimal('0.45'),
                                   registrado_por=self.administrativo)

        self.client.post(reverse('venta_bebida_nueva'), self.datos_venta_ambigú())

        venta = VentaBebida.objects.get(registrado_por=self.administrativo)
        self.assertEqual((venta.precio_junta, venta.importe), (None, Decimal('3.00')))

    def test_sin_compras_no_hay_precio_junta(self):
        respuesta = self.client.post(
            reverse('venta_bebida_nueva'), self.datos_venta_ambigú(tarifa='JUNTA'))

        self.assertContains(respuesta, 'no tiene compras hasta el 01/10/2026: no hay precio de junta directiva')
        self.assertFalse(VentaBebida.objects.filter(registrado_por=self.administrativo).exists())

    def test_una_invitación_a_precio_junta_sigue_siendo_gratis(self):
        StockBebida.objects.create(bebida=self.cerveza, cantidad=24, fecha='2026-09-01',
                                   precio_compra=Decimal('0.45'), registrado_por=self.administrativo)

        self.client.post(reverse('venta_bebida_nueva'), self.datos_venta_ambigú(
            tarifa='JUNTA', forma_pago=FormaPagoVenta.INVITACIÓN))

        self.assertEqual(VentaBebida.objects.get(registrado_por=self.administrativo).importe, Decimal('0.00'))

    def test_el_desplegable_lleva_el_precio_junta_de_hoy(self):
        StockBebida.objects.create(bebida=self.cerveza, cantidad=24, precio_compra=Decimal('0.45'),
                                   registrado_por=self.administrativo)

        respuesta = self.client.get(reverse('venta_bebida_nueva'))

        self.assertContains(respuesta, f'value="{self.cerveza.pk}" data-precio="1.50" data-precio-junta="0.55"')
        self.assertContains(respuesta, 'Tarifa')
        self.assertContains(respuesta, 'Junta directiva')
        self.assertContains(respuesta, 'Socia')

    def test_al_editar_se_pasa_a_junta_directiva_y_se_vuelve_a_socia(self):
        StockBebida.objects.create(bebida=self.cerveza, cantidad=24, fecha='2026-09-01',
                                   precio_compra=Decimal('0.45'), registrado_por=self.administrativo)
        venta = VentaBebida.objects.create(bebida=self.cerveza, cantidad=2, fecha='2026-10-01',
                                           forma_pago=FormaPago.EFECTIVO, registrado_por=self.administrativo)
        url = reverse('venta_bebida_editar', args=[venta.pk])

        self.assertRedirects(self.client.post(url, self.datos_venta(tarifa='JUNTA')), reverse('ventas_bebidas'))
        venta.refresh_from_db()
        self.assertEqual(venta.importe, Decimal('1.10'))
        self.assertEqual(self.client.get(url).context['form']['tarifa'].value(), 'JUNTA')

        self.client.post(url, self.datos_venta(tarifa='SOCIA'))
        venta.refresh_from_db()
        self.assertEqual((venta.precio_junta, venta.importe), (None, Decimal('3.00')))

    def test_una_venta_nueva_necesita_forma_de_pago(self):
        respuesta = self.client.post(reverse('venta_bebida_nueva'), self.datos_venta_ambigú(forma_pago=''))

        self.assertFormError(respuesta.context['form'], 'forma_pago', 'Este campo es obligatorio.')

    def test_registra_una_invitación_o_merma_gratis(self):
        respuesta = self.client.post(
            reverse('venta_bebida_nueva'), self.datos_venta_ambigú(forma_pago=FormaPagoVenta.INVITACIÓN))

        self.assertRedirects(respuesta, reverse('ventas_bebidas'))
        venta = VentaBebida.objects.get(registrado_por=self.administrativo)
        self.assertEqual(venta.importe, Decimal('0.00'))

    def test_la_invitación_o_merma_no_es_una_forma_de_pago_de_clases(self):
        self.assertNotIn('INVITACION', FormaPago.values)

    def test_una_venta_nueva_no_admite_bizum(self):
        respuesta = self.client.post(
            reverse('venta_bebida_nueva'), self.datos_venta_ambigú(forma_pago='BIZUM'))

        self.assertIn('forma_pago', respuesta.context['form'].errors)
        self.assertFalse(VentaBebida.objects.filter(registrado_por=self.administrativo).exists())

    def test_las_formas_de_pago_van_por_orden_de_uso_y_sin_bizum(self):
        html = self.client.get(reverse('venta_bebida_nueva')).content.decode()

        valores = ('DATAFONO', 'EFECTIVO', 'TRANSFERENCIA', 'INVITACION')
        posiciones = [html.index(f'value="{valor}"') for valor in valores]
        self.assertEqual(posiciones, sorted(posiciones))
        self.assertNotIn('Bizum', html)

    def test_una_venta_antigua_se_edita_sin_forma_de_pago(self):
        venta = VentaBebida.objects.filter(forma_pago='').first()

        respuesta = self.client.post(
            reverse('venta_bebida_editar', args=[venta.pk]), self.datos_venta(cantidad=5, forma_pago='', tarifa='SOCIA'))

        self.assertRedirects(respuesta, reverse('ventas_bebidas'))
        venta.refresh_from_db()
        self.assertEqual((venta.cantidad, venta.registrado_por.email), (5, 'virmarch@icloud.com'))

    def test_borra_una_venta(self):
        venta = VentaBebida.objects.first()

        respuesta = self.client.post(reverse('venta_bebida_eliminar', args=[venta.pk]))

        self.assertRedirects(respuesta, reverse('ventas_bebidas'))
        self.assertFalse(VentaBebida.objects.filter(pk=venta.pk).exists())

    def test_el_formulario_de_venta_lleva_el_pvp_para_calcular_el_importe(self):
        respuesta = self.client.get(reverse('venta_bebida_nueva'))

        self.assertContains(respuesta, f'value="{self.cerveza.pk}" data-precio="1.50"')
        self.assertContains(respuesta, 'id="importe-venta"')

    def test_el_formulario_de_venta_pide_una_vez_la_forma_de_pago_y_deja_añadir_bebidas(self):
        html = self.client.get(reverse('venta_bebida_nueva')).content.decode()

        self.assertEqual(html.count('name="forma_pago"'), len(FormaPagoVenta.choices))
        self.assertIn('name="lineas-0-bebida"', html)
        self.assertIn('name="lineas-__prefix__-bebida"', html)
        self.assertIn('id="añadir-línea"', html)
        posiciones = [html.index(f'id="{campo}"') for campo in ('id_fecha', 'id_forma_pago_0', 'id_lineas-0-bebida')]
        self.assertEqual(posiciones, sorted(posiciones))

    def test_editar_una_venta_sigue_siendo_de_una_bebida(self):
        venta = VentaBebida.objects.first()

        html = self.client.get(reverse('venta_bebida_editar', args=[venta.pk])).content.decode()

        self.assertIn('id="id_bebida"', html)
        self.assertNotIn('lineas-TOTAL_FORMS', html)


class AppRenombradaTests(TestCase):
    def test_las_tablas_y_los_content_types_son_de_ventas(self):
        from django.contrib.contenttypes.models import ContentType
        from django.db import connection

        tablas = connection.introspection.table_names()
        self.assertIn('ventas_bebida', tablas)
        self.assertFalse([tabla for tabla in tablas if tabla.startswith('ambigu_')])
        self.assertFalse(ContentType.objects.filter(app_label='ambigu').exists())


class CamisetasDeBotarateTests(TestCase):
    def test_las_data_migrations_dan_de_alta_las_camisetas_a_13_euros_y_su_primera_compra(self):
        camisetas = Camiseta.objects.con_stock()
        stock = {(camiseta.corte, camiseta.talla): camiseta.stock_actual for camiseta in camisetas}

        self.assertEqual(len(stock), 12)
        self.assertEqual(sum(stock.values()), 24)
        self.assertEqual(stock['MUJER', 'M'], 5)
        self.assertEqual(stock['HOMBRE', 'XXL'], 1)
        self.assertEqual(stock['HOMBRE', 'XS'], 0)
        self.assertEqual(
            set(camisetas.values_list('precio_compra', 'precio_venta')), {(Decimal('7.25'), Decimal('13'))})
        self.assertEqual(
            set(StockCamiseta.objects.values_list('fecha', 'registrado_por__email')),
            {(datetime.date(2026, 9, 8), 'pablofm@mailbox.org')})


class CamisetaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        # Sin las camisetas de la data migration, para que cada test cuente solo las suyas.
        StockCamiseta.objects.all().delete()
        Camiseta.objects.all().delete()
        cls.usuario = get_user_model().objects.create_user(email='barra@botarate.es', password='x')
        cls.camiseta = Camiseta.objects.create(
            corte=Corte.MUJER, talla=Talla.M, precio_compra=Decimal('6.50'), precio_venta=Decimal('15'))

    def comprar(self, cantidad, camiseta=None):
        return StockCamiseta.objects.create(
            camiseta=camiseta or self.camiseta, cantidad=cantidad, registrado_por=self.usuario)

    def vender(self, cantidad, forma_pago=FormaPago.EFECTIVO):
        return VentaCamiseta.objects.create(
            camiseta=self.camiseta, cantidad=cantidad, forma_pago=forma_pago, registrado_por=self.usuario)

    def test_se_ordenan_por_corte_y_de_la_talla_más_pequeña_a_la_más_grande(self):
        for talla in (Talla.XXL, Talla.S, Talla.XL, Talla.XS, Talla.L):
            Camiseta.objects.create(corte=Corte.MUJER, talla=talla, precio_compra=1, precio_venta=2)
        Camiseta.objects.create(corte=Corte.HOMBRE, talla=Talla.XXL, precio_compra=1, precio_venta=2)

        self.assertEqual(
            [(camiseta.corte, camiseta.talla) for camiseta in Camiseta.objects.all()],
            [('HOMBRE', 'XXL'), *(('MUJER', talla) for talla in ('XS', 'S', 'M', 'L', 'XL', 'XXL'))])

    def test_no_admite_dos_camisetas_del_mismo_corte_y_talla(self):
        with self.assertRaises(IntegrityError):
            Camiseta.objects.create(corte=Corte.MUJER, talla=Talla.M, precio_compra=1, precio_venta=2)

    def test_el_stock_resta_lo_vendido_de_lo_comprado(self):
        self.comprar(10)
        self.comprar(5)
        self.vender(3)
        self.vender(1, FormaPagoVenta.INVITACIÓN)

        self.assertEqual(Camiseta.objects.con_stock().get(pk=self.camiseta.pk).stock_actual, 11)

    def test_el_coste_y_el_importe_salen_de_los_precios_de_la_camiseta(self):
        self.assertEqual(self.comprar(10).coste_total, Decimal('65.00'))
        self.assertEqual(self.vender(2).importe, Decimal('30.00'))
        self.assertEqual(self.vender(2, FormaPagoVenta.INVITACIÓN).importe, Decimal('0.00'))
        self.assertEqual(self.camiseta.margen_unitario, Decimal('8.50'))

    def test_no_admite_vender_más_de_lo_comprado(self):
        self.comprar(5)
        venta = self.vender(3)
        venta.cantidad = 6
        with self.assertRaises(ValidationError) as error:
            venta.full_clean()
        self.assertIn('se pueden vender 5 como mucho', error.exception.message_dict['cantidad'][0])
        venta.cantidad = 5
        venta.full_clean()

    def test_una_venta_necesita_forma_de_pago(self):
        self.comprar(5)
        venta = VentaCamiseta(camiseta=self.camiseta, cantidad=1, registrado_por=self.usuario)

        with self.assertRaises(ValidationError) as error:
            venta.full_clean()
        self.assertIn('forma_pago', error.exception.message_dict)


class VistasCamisetasTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        # Sin las camisetas de la data migration, para que cada test cuente solo las suyas.
        StockCamiseta.objects.all().delete()
        Camiseta.objects.all().delete()
        User = get_user_model()
        cls.administrativo = User.objects.create_user(
            email='admin@botarate.es', password='x', is_active=True, is_staff=True, junta_directiva=True)
        cls.profesor = User.objects.create_user(email='profe@botarate.es', password='x', is_active=True)
        cls.camiseta = Camiseta.objects.create(
            corte=Corte.HOMBRE, talla=Talla.XL, precio_compra=Decimal('6.50'), precio_venta=Decimal('15'),
            stock_mínimo=3)

    def setUp(self):
        self.client.force_login(self.administrativo)

    def test_el_profesorado_no_entra_en_las_camisetas(self):
        self.client.force_login(self.profesor)
        for vista in ('camisetas', 'stock_camisetas', 'ventas_camisetas', 'stock_camiseta_nuevo',
                      'venta_camiseta_nueva'):
            with self.subTest(vista=vista):
                self.assertEqual(self.client.get(reverse(vista)).status_code, 403)

    def test_las_páginas_se_ven_y_avisan_del_stock_mínimo(self):
        compra = StockCamiseta.objects.create(camiseta=self.camiseta, cantidad=2, registrado_por=self.administrativo)
        venta = VentaCamiseta.objects.create(
            camiseta=self.camiseta, cantidad=1, forma_pago=FormaPago.EFECTIVO, registrado_por=self.administrativo)
        urls = [reverse(vista) for vista in (
            'camisetas', 'stock_camisetas', 'ventas_camisetas', 'stock_camiseta_nuevo', 'venta_camiseta_nueva')]
        urls += [reverse('stock_camiseta_editar', args=[compra.pk]),
                 reverse('venta_camiseta_editar', args=[venta.pk])]
        for url in urls:
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertContains(respuesta, 'Hay que comprar esta camiseta')
                self.assertContains(respuesta, 'Camiseta de hombre, talla XL')

    def test_el_menú_de_ventas_lleva_al_ambigú_y_a_las_camisetas(self):
        for vista, activa, inactiva in (('ventas_bebidas', 'Ambigú', 'Camisetas'),
                                        ('stock_camisetas', 'Camisetas', 'Ambigú')):
            with self.subTest(vista=vista):
                html = self.client.get(reverse(vista)).content.decode()
                self.assertIn('data-bs-toggle="dropdown"', html)
                self.assertRegex(html, rf'class="dropdown-item active"\s*aria-current="page"\s*href="[^"]+">{activa}<')
                self.assertRegex(html, rf'class="dropdown-item"\s*href="[^"]+">{inactiva}<')

    def test_el_aviso_junta_las_bebidas_y_las_camisetas(self):
        Bebida.objects.update(stock_mínimo=0)

        # Desde el ambigú también se ve que faltan camisetas, pero no bebidas.
        respuesta = self.client.get(reverse('ventas_bebidas'))
        self.assertContains(respuesta, 'Hay que comprar esta camiseta')
        self.assertNotContains(respuesta, 'Hay que comprar esta bebida')

        cerveza = Bebida.objects.get(nombre='Cerveza con alcohol')
        cerveza.stock_mínimo = 1
        cerveza.save()
        respuesta = self.client.get(reverse('dashboard'))
        self.assertContains(respuesta, 'Hay que comprar esta bebida')
        self.assertContains(respuesta, 'Hay que comprar esta camiseta')
        self.assertContains(respuesta, 'id="avisos"', count=1)

    def test_sin_nada_que_comprar_no_hay_botón(self):
        Bebida.objects.update(stock_mínimo=0)
        Camiseta.objects.update(stock_mínimo=0)

        respuesta = self.client.get(reverse('dashboard'))
        self.assertNotContains(respuesta, 'Hay que comprar')
        self.assertNotContains(respuesta, 'id="avisos"')

    def test_registra_una_compra_y_una_venta(self):
        respuesta = self.client.post(reverse('stock_camiseta_nuevo'), {
            'camiseta': self.camiseta.pk, 'fecha': '2026-10-29', 'cantidad': 10})
        self.assertRedirects(respuesta, reverse('stock_camisetas'))

        respuesta = self.client.post(reverse('venta_camiseta_nueva'), {
            'camiseta': self.camiseta.pk, 'fecha': '2026-10-29', 'cantidad': 2, 'forma_pago': FormaPago.EFECTIVO})
        self.assertRedirects(respuesta, reverse('ventas_camisetas'))
        venta = VentaCamiseta.objects.get()
        self.assertEqual((venta.importe, venta.registrado_por), (Decimal('30.00'), self.administrativo))
        self.assertContains(self.client.get(reverse('camisetas')), '>8</td>')

    def test_no_vende_más_camisetas_de_las_que_hay(self):
        respuesta = self.client.post(reverse('venta_camiseta_nueva'), {
            'camiseta': self.camiseta.pk, 'fecha': '2026-10-29', 'cantidad': 1, 'forma_pago': FormaPago.EFECTIVO})

        self.assertContains(respuesta, 'se pueden vender 0 como mucho')

    def test_el_formulario_de_venta_lleva_el_pvp_para_calcular_el_importe(self):
        respuesta = self.client.get(reverse('venta_camiseta_nueva'))

        self.assertContains(respuesta, f'value="{self.camiseta.pk}" data-precio="15.00"')
        self.assertContains(respuesta, "getElementById('id_camiseta')")
        self.assertNotContains(respuesta, '---------')

    def test_borra_una_venta(self):
        StockCamiseta.objects.create(camiseta=self.camiseta, cantidad=2, registrado_por=self.administrativo)
        venta = VentaCamiseta.objects.create(
            camiseta=self.camiseta, cantidad=1, forma_pago=FormaPago.EFECTIVO, registrado_por=self.administrativo)

        respuesta = self.client.post(reverse('venta_camiseta_eliminar', args=[venta.pk]))

        self.assertRedirects(respuesta, reverse('ventas_camisetas'))
        self.assertFalse(VentaCamiseta.objects.exists())
