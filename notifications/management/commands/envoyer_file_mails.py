from django.core.management.base import BaseCommand

from notifications import outbox


class Command(BaseCommand):
    help = "Envoie les mails groupés en attente, dans la limite du quota quotidien."

    def add_arguments(self, parser):
        parser.add_argument('--budget', type=int, default=300,
                            help='Durée maximale en secondes (défaut 300).')

    def handle(self, *args, **opts):
        sent = outbox.pump(budget_seconds=opts['budget'])
        self.stdout.write(
            f"{sent} mail(s) envoyé(s) ; {outbox.pending_count()} en attente ; "
            f"{outbox.remaining_today()} restant(s) sur le quota du jour ({outbox.daily_limit()})."
        )
