"""File d'attente des envois groupés, plafonnée par jour.

Pas de worker Celery en production : la file est vidée
  - tout de suite après la mise en file (dans la requête, avec un budget de temps) ;
  - par la commande « python manage.py envoyer_file_mails » (tâche planifiée Coolify) ;
  - en secours, par un fil d'exécution lancé au plus toutes les 10 minutes
    par le middleware OutboxMiddleware.
Le marquage « sending » en base empêche qu'un même mail parte deux fois.
"""
import logging
import smtplib
import threading
import time
from datetime import timedelta

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.db import close_old_connections, transaction
from django.utils import timezone

from .models import EnvoiDiffere

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
STALE_AFTER = timedelta(hours=1)


def daily_limit():
    return int(getattr(settings, 'BULK_EMAIL_DAILY_LIMIT', 180))


def sent_today():
    debut = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    return EnvoiDiffere.objects.filter(status=EnvoiDiffere.STATUS_SENT, sent_at__gte=debut).count()


def remaining_today():
    return max(0, daily_limit() - sent_today())


def pending_count():
    return EnvoiDiffere.objects.filter(
        status__in=[EnvoiDiffere.STATUS_PENDING, EnvoiDiffere.STATUS_SENDING]
    ).count()


def enqueue(campagne, items, newsletter_only=False, send_now=True, budget_seconds=60):
    """Met en file une liste de (to_email, subject, body).

    Retourne (nombre mis en file, nombre déjà envoyé dans la foulée).
    """
    objs = [
        EnvoiDiffere(campagne=campagne[:255], to_email=to, subject=subject[:500],
                     body=body, newsletter_only=newsletter_only)
        for to, subject, body in items if to
    ]
    EnvoiDiffere.objects.bulk_create(objs)
    sent = pump(budget_seconds=budget_seconds) if send_now else 0
    return len(objs), sent


def _claim(n):
    """Réserve n mails en attente (marqués « sending ») et les renvoie."""
    if n <= 0:
        return []
    with transaction.atomic():
        qs = EnvoiDiffere.objects.filter(status=EnvoiDiffere.STATUS_PENDING).order_by('id')
        if transaction.get_connection().features.has_select_for_update_skip_locked:
            qs = qs.select_for_update(skip_locked=True)
        ids = list(qs.values_list('id', flat=True)[:n])
        if ids:
            EnvoiDiffere.objects.filter(id__in=ids).update(
                status=EnvoiDiffere.STATUS_SENDING, claimed_at=timezone.now())
    return list(EnvoiDiffere.objects.filter(id__in=ids).order_by('id'))


def _release_stale():
    EnvoiDiffere.objects.filter(
        status=EnvoiDiffere.STATUS_SENDING,
        claimed_at__lt=timezone.now() - STALE_AFTER,
    ).update(status=EnvoiDiffere.STATUS_PENDING, claimed_at=None)


def _is_unsubscribed(email):
    from registrations.models import Participant
    p = Participant.objects.filter(email__iexact=email).only('newsletter').first()
    return p is not None and not p.newsletter


def pump(budget_seconds=60, batch=20):
    """Envoie ce que le quota du jour permet. Retourne le nombre envoyé."""
    _release_stale()
    start = time.monotonic()
    sent_total = 0
    connection = None
    try:
        while time.monotonic() - start < budget_seconds:
            room = remaining_today()
            lot = _claim(min(batch, room))
            if not lot:
                break
            if connection is None:
                connection = get_connection()
                connection.open()
            stop = False
            for i, mail in enumerate(lot):
                if stop or time.monotonic() - start >= budget_seconds:
                    # rendre à la file ce qui n'a pas été tenté
                    EnvoiDiffere.objects.filter(id__in=[m.id for m in lot[i:]]).update(
                        status=EnvoiDiffere.STATUS_PENDING, claimed_at=None)
                    stop = True
                    break
                if mail.newsletter_only and _is_unsubscribed(mail.to_email):
                    mail.status = EnvoiDiffere.STATUS_SKIPPED
                    mail.save(update_fields=['status'])
                    continue
                try:
                    EmailMessage(
                        subject=mail.subject, body=mail.body,
                        from_email=settings.DEFAULT_FROM_EMAIL, to=[mail.to_email],
                        connection=connection,
                    ).send(fail_silently=False)
                except smtplib.SMTPRecipientsRefused as exc:
                    # adresse refusée : inutile de réessayer
                    mail.status = EnvoiDiffere.STATUS_FAILED
                    mail.attempts += 1
                    mail.error = str(exc)[:2000]
                    mail.save(update_fields=['status', 'attempts', 'error'])
                except Exception as exc:
                    # serveur indisponible, quota atteint… : on remet en file et on s'arrête
                    mail.attempts += 1
                    mail.error = str(exc)[:2000]
                    mail.status = (EnvoiDiffere.STATUS_FAILED if mail.attempts >= MAX_ATTEMPTS
                                   else EnvoiDiffere.STATUS_PENDING)
                    mail.claimed_at = None
                    mail.save(update_fields=['status', 'attempts', 'error', 'claimed_at'])
                    logger.warning('Envoi différé interrompu (%s) : %s', mail.to_email, exc)
                    EnvoiDiffere.objects.filter(id__in=[m.id for m in lot[i + 1:]]).update(
                        status=EnvoiDiffere.STATUS_PENDING, claimed_at=None)
                    stop = True
                    break
                else:
                    mail.status = EnvoiDiffere.STATUS_SENT
                    mail.sent_at = timezone.now()
                    mail.error = ''
                    mail.save(update_fields=['status', 'sent_at', 'error'])
                    sent_total += 1
            if stop:
                break
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass
    if sent_total:
        logger.info('Envois différés : %s mail(s) envoyé(s), %s en attente.', sent_total, pending_count())
    return sent_total


_last_kick = 0.0
_kick_lock = threading.Lock()
KICK_INTERVAL = 600  # secondes


def kick_async():
    """Lance un vidage en arrière-plan, au plus toutes les 10 minutes par processus."""
    global _last_kick
    now = time.monotonic()
    with _kick_lock:
        if now - _last_kick < KICK_INTERVAL:
            return
        _last_kick = now

    def run():
        try:
            close_old_connections()
            if remaining_today() and EnvoiDiffere.objects.filter(
                    status=EnvoiDiffere.STATUS_PENDING).exists():
                pump(budget_seconds=240)
        except Exception:
            logger.exception('Vidage de la file d\'envois en échec')
        finally:
            close_old_connections()

    threading.Thread(target=run, name='envois-differes', daemon=True).start()


class OutboxMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        try:
            kick_async()
        except Exception:
            logger.exception('Impossible de lancer le vidage de la file')
        return response
