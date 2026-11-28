from django.contrib import admin

from .models import ContactInquiry


@admin.register(ContactInquiry)
class ContactInquiryAdmin(admin.ModelAdmin):
    list_display = ("subject", "full_name", "inquiry_type", "status", "created_at")
    list_filter = ("status", "inquiry_type")
    search_fields = ("full_name", "email", "subject", "message")
    readonly_fields = ("full_name", "email", "mobile_number", "subject", "inquiry_type",
                       "message", "created_at", "updated_at")
    ordering = ("-created_at",)
