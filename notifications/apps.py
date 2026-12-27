from django.apps import AppConfig
from django.core import checks


class NotificationsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'notifications'
    verbose_name = 'Notifications'

    def ready(self):
        checks.register(check_smtp_credentials, checks.Tags.compatibility)


def check_smtp_credentials(app_configs, **kwargs):
    """Signale, au démarrage et au déploiement, l'absence des identifiants SMTP.

    Ils ne sont plus écrits dans le code : ils doivent venir des variables
    d'environnement (Coolify). Sans eux, aucun mail ne part.
    """
    from django.conf import settings
    if 'smtp' not in settings.EMAIL_BACKEND:
        return []
    manquants = [nom for nom in ('EMAIL_HOST_USER', 'EMAIL_HOST_PASSWORD')
                 if not getattr(settings, nom, '')]
    if not manquants:
        return []
    return [checks.Warning(
        f"Identifiants SMTP absents : {', '.join(manquants)}. Aucun mail ne partira.",
        hint="Les définir dans les variables d'environnement de l'application (Coolify).",
        id='notifications.W001',
    )]
