from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse


class AccesoJuntaDirectivaTests(TestCase):
    """Cursos, matrículas, pagos y ventas son de la junta directiva, sea o no staff."""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.junta = User.objects.create_user(email='junta@botarate.es', password='x', is_active=True,
                                             junta_directiva=True)
        cls.administrativo = User.objects.create_user(email='admin@botarate.es', password='x', is_active=True,
                                                      is_staff=True)

    def test_la_junta_lo_gestiona_todo_aunque_no_sea_staff(self):
        self.client.force_login(self.junta)

        for vista in ('pagos', 'pago_nuevo', 'ventas_bebidas', 'ventas_camisetas', 'matriculas', 'curso_nuevo',
                      'alumno_matricular'):
            with self.subTest(vista=vista):
                self.assertEqual(self.client.get(reverse(vista)).status_code, 200)
        menú = self.client.get(reverse('dashboard'))
        self.assertContains(menú, f'href="{reverse("pagos")}"')
        self.assertContains(menú, f'href="{reverse("ventas_bebidas")}"')

    def test_el_staff_sin_ser_de_la_junta_no_gestiona_nada(self):
        """Ser staff solo da entrada al admin de Django: la gestión es de la junta directiva."""
        self.client.force_login(self.administrativo)

        for vista in ('pagos', 'pago_nuevo', 'ventas_bebidas', 'ventas_camisetas', 'matriculas', 'curso_nuevo',
                      'alumno_matricular'):
            with self.subTest(vista=vista):
                self.assertEqual(self.client.get(reverse(vista)).status_code, 403)
        menú = self.client.get(reverse('dashboard'))
        for vista in ('pagos', 'ventas_bebidas', 'matriculas', 'curso_nuevo'):
            with self.subTest(enlace=vista):
                self.assertNotContains(menú, f'href="{reverse(vista)}"')
