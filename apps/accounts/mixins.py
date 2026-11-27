from django.contrib.auth.mixins import UserPassesTestMixin


class SoloJuntaDirectivaMixin(UserPassesTestMixin):
    """Restringe la vista a la junta directiva: el profesorado no entra."""

    raise_exception = True

    def test_func(self):
        return self.request.user.junta_directiva
