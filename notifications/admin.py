from django.contrib import admin

from .models import EnvoiDiffere


@admin.register(EnvoiDiffere)
class EnvoiDiffereAdmin(admin.ModelAdmin):
    list_display = ('campagne', 'to_email', 'status', 'attempts', 'created_at', 'sent_at')
    list_filter = ('status', 'campagne')
    search_fields = ('to_email', 'campagne', 'subject')
    readonly_fields = ('created_at', 'claimed_at', 'sent_at')
