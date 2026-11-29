from django.urls import path

from .views import (AltaHechaView, ComunidadWhatsappView, InvitadaComunidadView, NotaCreateView, PortadaView,
                    SocioCreateView, SocioListView, SocioUpdateView)

urlpatterns = [
    # Portada abierta: es la que se enlaza desde el QR.
    path('', PortadaView.as_view(), name='portada'),
    path('gracias/', AltaHechaView.as_view(), name='alta_hecha'),
    # A partir de aquí, solo la junta directiva: el profesorado no ve a las socias.
    path('socios/', SocioListView.as_view(), name='socios'),
    path('socios/nueva/', SocioCreateView.as_view(), name='socio_nuevo'),
    path('socios/<int:pk>/editar/', SocioUpdateView.as_view(), name='socio_editar'),
    path('socios/<int:pk>/invitada/', InvitadaComunidadView.as_view(), name='socio_invitada'),
    path('socios/<int:pk>/comunidad-whatsapp/', ComunidadWhatsappView.as_view(), name='socio_comunidad_whatsapp'),
    path('socios/<int:pk>/notas/nueva/', NotaCreateView.as_view(), name='nota_nueva'),
]
