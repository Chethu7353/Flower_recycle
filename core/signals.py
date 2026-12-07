from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .cache import invalidate_temple_caches, invalidate_welcome_metrics_cache
from .models import Collection, CollectionRecord, Temple


@receiver(post_save, sender=Temple)
def on_temple_saved(sender, instance, **kwargs):
    invalidate_temple_caches(temple_id=instance.pk)


@receiver(post_delete, sender=Temple)
def on_temple_deleted(sender, instance, **kwargs):
    invalidate_temple_caches(temple_id=instance.pk)


@receiver(post_save, sender=CollectionRecord)
@receiver(post_delete, sender=CollectionRecord)
def on_collection_record_changed(sender, instance, **kwargs):
    invalidate_welcome_metrics_cache()


@receiver(post_save, sender=Collection)
@receiver(post_delete, sender=Collection)
def on_legacy_collection_changed(sender, instance, **kwargs):
    invalidate_welcome_metrics_cache()
