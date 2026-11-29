import re
from urllib.parse import quote, urlencode

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from localflavor.es.forms import ESIdentityCardNumberField

from .validators import validar_teléfono

# La invitación a la comunidad que queda escrita al abrir el chat de WhatsApp de una socia.
MENSAJE_WHATSAPP = (
    'Hola!\n\n'
    'En algún momento te registraste como socia de Botarate porque te interesaba estar al tanto '
    'de lo que ocurre en nuestra asociación y escuela. 💜\n\n'
    'Para que sea más fácil compartir actividades, talleres, espectáculos y novedades, hemos creado '
    'la Comunidad de WhatsApp de Botarate.\n\n'
    'Si te apetece seguir conectada y recibir la información, puedes unirte aquí: '
    '👉 https://chat.whatsapp.com/LHyUpmy4QzF52LkA2m1Tb3\n\n'
    'Y si ahora mismo no te interesa, no pasa nada. Nos alegra igualmente haberte cruzado en el camino. 😊\n\n'
    '¡Te esperamos!'
)


class TipoDocumento(models.TextChoices):
    NIF = 'NIF', 'DNI o NIE'
    PASAPORTE = 'PAS', 'Pasaporte'
    OTRO = 'OTRO', 'Otro documento'


class Socio(models.Model):
    """Toda persona dada de alta en Botarate: es de donde salen los datos personales.

    Solo algunos socios van a clase; esos tienen además su ficha de Alumno.
    """

    fecha_alta = models.DateTimeField('fecha de alta', auto_now_add=True)
    nombre = models.CharField('nombre completo', max_length=200)
    tipo_documento = models.CharField(
        'tipo de documento',
        max_length=4,
        choices=TipoDocumento,
        default=TipoDocumento.NIF)
    # Único a secas, no junto al tipo: si no, el mismo número colado como NIF y como
    # pasaporte serían dos socios distintos, que es el duplicado que se quiere evitar.
    documento = models.CharField(
        'documento de identidad',
        max_length=20,
        unique=True,
        help_text='El DNI o NIE con la letra; quien no lo tenga, su pasaporte u otro documento.',
        error_messages={'unique': 'Ya hay un socio dado de alta con este documento.'})
    teléfono = models.CharField('teléfono', max_length=20, validators=[validar_teléfono])
    email = models.EmailField('email')
    # Los dos primeros consentimientos son obligatorios: quien los exige es SocioForm.
    acepta_tratamiento_datos = models.BooleanField(
        'Acepto el tratamiento de mis datos personales',
        default=False,
        help_text='Autorizo a la Asociación Cultural Botarate a tratar mis datos personales '
                  'conforme a la normativa vigente y a almacenarlos mientras exista relación '
                  'entre la asociación y mi participación en sus actividades.')
    acepta_inscripción = models.BooleanField(
        'Acepto mi inscripción como socia/o de la asociación',
        default=False,
        help_text='Comprendo que la inscripción es un requisito administrativo para participar '
                  'en actividades y que no implica cargos de gestión ni responsabilidades internas.')
    quiere_comunicaciones = models.BooleanField(
        'Quiero recibir información sobre cursos, talleres y actividades',
        blank=True,
        default=False,
        help_text='Autorizo a Botarate a enviarme comunicaciones informativas sobre '
                  'actividades culturales.')
    quiere_whatsapp = models.BooleanField(
        'Quiero unirme a la comunidad de WhatsApp de Botarate',
        blank=True,
        default=False,
        help_text='Acepto ser añadida/o al grupo de WhatsApp para recibir avisos y participar '
                  'en la comunidad interna.')
    # Lo marca el equipo desde el listado cuando ya la ha añadido al grupo; no sale en el alta.
    invitada_comunidad = models.BooleanField('invitada a la comunidad', default=False)
    # También desde el listado: si ya está dentro de la comunidad de WhatsApp, no solo invitada.
    comunidad_whatsapp = models.BooleanField('en la comunidad de WhatsApp', default=False)

    def clean(self):
        super().clean()
        self.teléfono = ' '.join(self.teléfono.split())
        self.documento = self.documento.upper().replace(' ', '').replace('-', '')
        if self.tipo_documento == TipoDocumento.NIF:
            # La letra la comprueba localflavor; el resto de documentos son texto libre.
            try:
                ESIdentityCardNumberField(only_nif=True).clean(self.documento)
            except ValidationError as error:
                raise ValidationError({'documento': error.messages}) from error

    @property
    def enlace_whatsapp(self):
        """El enlace para escribirle por WhatsApp Web. A quien aún no está en la comunidad,
        con la invitación ya escrita; a quien ya está, con el mensaje en blanco, que la
        invitación ya no pinta nada. WhatsApp pide el número con prefijo y solo dígitos,
        así que a los que no lo traen se les supone el de España."""
        número = re.sub(r'\D', '', self.teléfono)
        if número.startswith('00'):
            número = número[2:]
        elif not self.teléfono.startswith('+'):
            número = f'34{número}'
        parámetros = {'phone': número}
        if not self.comunidad_whatsapp:
            parámetros['text'] = MENSAJE_WHATSAPP
        return 'https://web.whatsapp.com/send?' + urlencode(parámetros, quote_via=quote)

    @property
    def es_alumno(self):
        return hasattr(self, 'alumno')

    def __str__(self):
        return self.nombre

    class Meta:
        verbose_name = 'Socio'
        verbose_name_plural = 'Socios'
        ordering = ['nombre']


class Nota(models.Model):
    """Una anotación de la bitácora de un socio: una llamada, una conversación, un aviso."""

    socio = models.ForeignKey(Socio, on_delete=models.CASCADE, related_name='notas', verbose_name='socio')
    fecha = models.DateField('fecha', default=timezone.localdate)
    texto = models.TextField('nota')
    # Quien la escribió; si se borra su cuenta, la nota se queda.
    autor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='notas_socios',
        verbose_name='autor')
    creada = models.DateTimeField('creada', auto_now_add=True)

    def __str__(self):
        return f'{self.socio} — {self.fecha:%d/%m/%Y}'

    class Meta:
        verbose_name = 'Nota'
        verbose_name_plural = 'Notas'
        ordering = ['-fecha', '-creada']
