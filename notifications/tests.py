import smtplib
from datetime import timedelta
from unittest import mock

from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from notifications import outbox
from notifications.models import EnvoiDiffere
from registrations.models import Participant


def items(n, start=0):
    return [(f'p{i}@exemple.org', 'Sujet', 'Corps') for i in range(start, start + n)]


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   BULK_EMAIL_DAILY_LIMIT=5)
class OutboxTests(TestCase):

    def test_sous_le_quota_tout_part_tout_de_suite(self):
        total, sent = outbox.enqueue('test', items(3))
        self.assertEqual((total, sent), (3, 3))
        self.assertEqual(len(mail.outbox), 3)
        self.assertEqual(outbox.pending_count(), 0)

    def test_au_dela_du_quota_le_reste_attend(self):
        total, sent = outbox.enqueue('test', items(12))
        self.assertEqual((total, sent), (12, 5))
        self.assertEqual(len(mail.outbox), 5)
        self.assertEqual(outbox.pending_count(), 7)
        # même jour : rien de plus ne part
        self.assertEqual(outbox.pump(), 0)

    def test_le_lendemain_la_suite_part(self):
        outbox.enqueue('test', items(12))
        hier = timezone.now() - timedelta(days=1)
        EnvoiDiffere.objects.filter(status=EnvoiDiffere.STATUS_SENT).update(sent_at=hier)
        self.assertEqual(outbox.pump(), 5)
        self.assertEqual(outbox.pending_count(), 2)
        self.assertEqual(len({m.to[0] for m in mail.outbox}), 10)  # aucun doublon

    def test_desabonne_entre_temps_pas_envoye(self):
        Participant.objects.create(email='p0@exemple.org', first_name='A', last_name='B', newsletter=False)
        outbox.enqueue('test', items(2), newsletter_only=True)
        self.assertEqual([m.to[0] for m in mail.outbox], ['p1@exemple.org'])
        self.assertEqual(EnvoiDiffere.objects.get(to_email='p0@exemple.org').status,
                         EnvoiDiffere.STATUS_SKIPPED)

    def test_panne_smtp_remet_en_file_et_arrete(self):
        with mock.patch('django.core.mail.backends.locmem.EmailBackend.send_messages',
                        side_effect=smtplib.SMTPServerDisconnected('quota')):
            total, sent = outbox.enqueue('test', items(4))
        self.assertEqual(sent, 0)
        self.assertEqual(outbox.pending_count(), 4)
        self.assertEqual(EnvoiDiffere.objects.get(to_email='p0@exemple.org').attempts, 1)
        # le serveur revient : tout part
        self.assertEqual(outbox.pump(), 4)

    def test_adresse_refusee_marquee_en_echec_et_on_continue(self):
        from django.core.mail.backends.locmem import EmailBackend
        real = EmailBackend.send_messages

        def fake(self_, messages):
            if messages[0].to[0] == 'p1@exemple.org':
                raise smtplib.SMTPRecipientsRefused({'p1@exemple.org': (550, b'no')})
            return real(self_, messages)

        with mock.patch('django.core.mail.backends.locmem.EmailBackend.send_messages', fake):
            total, sent = outbox.enqueue('test', items(3))
        self.assertEqual(sent, 2)
        self.assertEqual(EnvoiDiffere.objects.get(to_email='p1@exemple.org').status,
                         EnvoiDiffere.STATUS_FAILED)

    def test_envoi_bloque_depuis_longtemps_est_repris(self):
        outbox.enqueue('test', items(1), send_now=False)
        EnvoiDiffere.objects.update(status=EnvoiDiffere.STATUS_SENDING,
                                    claimed_at=timezone.now() - timedelta(hours=2))
        self.assertEqual(outbox.pump(), 1)

    def test_commande(self):
        outbox.enqueue('test', items(2), send_now=False)
        call_command('envoyer_file_mails', stdout=mock.MagicMock())
        self.assertEqual(len(mail.outbox), 2)


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   BULK_EMAIL_DAILY_LIMIT=5)
class DashboardNewsletterTests(TestCase):

    def test_message_newsletter_etale(self):
        from django.contrib.auth.models import User
        from django.contrib.messages import get_messages
        admin = User.objects.create_user('admin', password='x', is_staff=True, is_superuser=True)
        for i in range(12):
            Participant.objects.create(email=f'a{i}@exemple.org', first_name='A', last_name='B', newsletter=True)
        self.client.force_login(admin)
        r = self.client.post('/dashboard/newsletter/', {'subject': 'Bonjour', 'body': 'Texte'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(len(mail.outbox), 5)
        self.assertEqual(outbox.pending_count(), 7)
        texte = ' '.join(str(m) for m in get_messages(r.wsgi_request))
        self.assertIn('5 message(s) envoyé(s) sur 12', texte)
        page = self.client.get('/dashboard/newsletter/')
        self.assertContains(page, "7 mails en attente d")
