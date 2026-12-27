from django.db import models


class EnvoiDiffere(models.Model):
    """Mail groupé (annonce, newsletter, message aux inscrits) mis en file.

    Le plan gratuit de Brevo plafonne à 300 mails par jour, tous expéditeurs
    confondus (plateforme Global Africa comprise). Les envois groupés passent
    donc par cette file et partent au plus BULK_EMAIL_DAILY_LIMIT par jour ;
    les mails individuels (confirmations, rappels) restent envoyés tout de suite.
    """

    STATUS_PENDING = 'pending'
    STATUS_SENDING = 'sending'
    STATUS_SENT = 'sent'
    STATUS_FAILED = 'failed'
    STATUS_SKIPPED = 'skipped'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'En attente'),
        (STATUS_SENDING, "En cours d'envoi"),
        (STATUS_SENT, 'Envoyé'),
        (STATUS_FAILED, 'Échec'),
        (STATUS_SKIPPED, 'Annulé (désabonné)'),
    ]

    campagne = models.CharField(max_length=255)
    to_email = models.EmailField()
    subject = models.CharField(max_length=500)
    body = models.TextField()
    newsletter_only = models.BooleanField(
        default=False,
        help_text="Ne pas envoyer si la personne s'est désabonnée entre-temps.",
    )
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    claimed_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ['id']
        verbose_name = 'Envoi différé'
        verbose_name_plural = 'Envois différés'

    def __str__(self):
        return f'{self.campagne} → {self.to_email} ({self.get_status_display()})'
