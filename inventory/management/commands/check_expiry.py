from django.core.management.base import BaseCommand

from inventory.services import generate_stock_alerts


class Command(BaseCommand):
    help = 'Check for expired and expiring products (and low-stock alerts). ' \
           'Replaces the old batch-based check now that batch fields live on Product.'

    def handle(self, *args, **options):
        created = generate_stock_alerts()
        self.stdout.write(self.style.SUCCESS(
            f'Expiry/low-stock check completed. {created} alert(s) created.'
        ))
