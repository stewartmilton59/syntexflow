from django.core.management.base import BaseCommand

from inventory.services import generate_stock_alerts


class Command(BaseCommand):
    help = 'Generate and resolve low-stock / expiry stock alerts in bulk'

    def handle(self, *args, **options):
        created = generate_stock_alerts()
        self.stdout.write(self.style.SUCCESS(
            f'Stock alert check completed. {created} alert(s) created.'
        ))
