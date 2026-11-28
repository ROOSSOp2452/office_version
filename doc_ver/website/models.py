from django.db import models


class ContactInquiry(models.Model):
    class Type(models.TextChoices):
        PRODUCT = "product", "Product question"
        SUPPORT = "support", "Technical support"
        FEEDBACK = "feedback", "Product feedback"
        OTHER = "other", "Other"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        IN_PROGRESS = "in_progress", "In Progress"
        RESOLVED = "resolved", "Resolved"

    full_name = models.CharField(max_length=120)
    email = models.EmailField()
    mobile_number = models.CharField(max_length=32, blank=True)
    subject = models.CharField(max_length=180)
    inquiry_type = models.CharField(max_length=16, choices=Type)
    message = models.TextField(max_length=5000)
    status = models.CharField(max_length=16, choices=Status, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.subject
