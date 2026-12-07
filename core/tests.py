from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from redis.exceptions import ConnectionError as RedisConnectionError

from core.cache import (
    WELCOME_METRICS_CACHE_KEY,
    invalidate_temple_caches,
)
from core.models import CollectionRecord, CustomUser, FlowerSubmission, Temple


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class RedisIntegrationTests(TestCase):
    def setUp(self):
        invalidate_temple_caches()
        cache.delete(WELCOME_METRICS_CACHE_KEY)

        self.owner = CustomUser.objects.create_user(
            email="testowner@pushparecycle.local",
            password="Password@123",
            full_name="Test Owner",
            phone="+91 9876500099",
            role=CustomUser.Role.TEMPLE_OWNER,
        )
        self.collector = CustomUser.objects.create_user(
            email="testcollector@pushparecycle.local",
            password="Password@123",
            full_name="Test Collector",
            phone="+91 9111100099",
            role=CustomUser.Role.COLLECTOR,
        )
        self.temple = Temple.objects.create(
            name="Test Hanuman Mandir",
            city="Pune",
            state="Maharashtra",
            address="FC Road, Pune",
            contact_number="+91 20 12345678",
            contact_person="Pandit Ji",
            owner=self.owner,
        )
        # Clear caches triggered by setUp's Temple creation
        invalidate_temple_caches()
        cache.delete(WELCOME_METRICS_CACHE_KEY)

    def tearDown(self):
        invalidate_temple_caches()
        cache.delete(WELCOME_METRICS_CACHE_KEY)

    def test_redis_direct_cache_roundtrip(self):
        cache.set("test:ping", "pong", timeout=30)
        self.assertEqual(cache.get("test:ping"), "pong")
        cache.delete("test:ping")
        self.assertIsNone(cache.get("test:ping"))

    def test_temple_list_cache_miss_then_hit_zero_queries(self):
        # First GET -> Cache MISS (hits database)
        res1 = self.client.get("/api/temples/")
        self.assertEqual(res1.status_code, 200)
        self.assertEqual(res1["X-Cache"], "MISS")
        self.assertEqual(len(res1.json()), 1)
        self.assertEqual(res1.json()[0]["name"], "Test Hanuman Mandir")

        # Second GET -> Cache HIT (0 database queries)
        with self.assertNumQueries(0):
            res2 = self.client.get("/api/temples/")
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2["X-Cache"], "HIT")
        self.assertEqual(res2.json(), res1.json())

    def test_temple_detail_cache_miss_then_hit_and_invalidation(self):
        url = f"/api/temples/{self.temple.pk}/"
        res1 = self.client.get(url)
        self.assertEqual(res1.status_code, 200)
        self.assertEqual(res1["X-Cache"], "MISS")

        with self.assertNumQueries(0):
            res2 = self.client.get(url)
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2["X-Cache"], "HIT")

        # Update temple -> signal invalidates cache automatically
        self.temple.name = "Updated Hanuman Mandir"
        self.temple.save()

        res3 = self.client.get(url)
        self.assertEqual(res3.status_code, 200)
        self.assertEqual(res3["X-Cache"], "MISS")
        self.assertEqual(res3.json()["name"], "Updated Hanuman Mandir")

    def test_temple_list_cache_invalidation_on_create_and_delete(self):
        # Warm cache
        res1 = self.client.get("/api/temples/")
        self.assertEqual(res1["X-Cache"], "MISS")
        res2 = self.client.get("/api/temples/")
        self.assertEqual(res2["X-Cache"], "HIT")

        # Create a second temple -> invalidates list cache
        temple2 = Temple.objects.create(
            name="Second Temple",
            city="Mumbai",
            state="Maharashtra",
            address="Dadar, Mumbai",
            contact_number="+91 22 99998888",
            owner=self.owner,
        )
        res3 = self.client.get("/api/temples/")
        self.assertEqual(res3["X-Cache"], "MISS")
        self.assertEqual(len(res3.json()), 2)

        # Delete second temple -> invalidates list cache
        temple2.delete()
        res4 = self.client.get("/api/temples/")
        self.assertEqual(res4["X-Cache"], "MISS")
        self.assertEqual(len(res4.json()), 1)

    def test_filtered_temple_queries_use_distinct_cache_keys(self):
        Temple.objects.create(
            name="Mumbai Devi Temple",
            city="Mumbai",
            state="Maharashtra",
            address="Dadar, Mumbai",
            contact_number="+91 22 99998888",
            owner=self.owner,
        )
        res_pune = self.client.get("/api/temples/?city=Pune")
        self.assertEqual(res_pune["X-Cache"], "MISS")
        self.assertEqual(len(res_pune.json()), 1)

        res_mumbai = self.client.get("/api/temples/?city=Mumbai")
        self.assertEqual(res_mumbai["X-Cache"], "MISS")
        self.assertEqual(len(res_mumbai.json()), 1)
        self.assertEqual(res_mumbai.json()[0]["city"], "Mumbai")

        # Both remain cached independently
        self.assertEqual(self.client.get("/api/temples/?city=Pune")["X-Cache"], "HIT")
        self.assertEqual(self.client.get("/api/temples/?city=Mumbai")["X-Cache"], "HIT")

    def test_welcome_page_caches_public_metrics_and_skips_auth_redirects(self):
        res1 = self.client.get("/")
        self.assertEqual(res1.status_code, 200)
        self.assertEqual(res1["X-Cache"], "MISS")

        with self.assertNumQueries(0):
            res2 = self.client.get("/")
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(res2["X-Cache"], "HIT")

        # CollectionRecord creation invalidates welcome metrics cache
        sub = FlowerSubmission.objects.create(
            temple=self.temple,
            submitted_by=self.owner,
            flower_type="Marigold",
            weight=Decimal("25.00"),
            submission_date=date.today(),
        )
        CollectionRecord.objects.create(
            submission=sub,
            collector=self.collector,
            collected_weight=Decimal("25.00"),
        )
        res3 = self.client.get("/")
        self.assertEqual(res3["X-Cache"], "MISS")

        # Authenticated user is redirected (never served anonymous cached page)
        self.client.force_login(self.owner)
        res_auth = self.client.get("/")
        self.assertEqual(res_auth.status_code, 302)
        self.assertIn("/temple/dashboard/", res_auth["Location"])

    def test_safe_fallback_when_redis_is_unavailable(self):
        with patch("core.cache.cache.get", side_effect=RedisConnectionError("Connection refused")), \
             patch("core.cache.cache.set", side_effect=RedisConnectionError("Connection refused")), \
             self.assertLogs("core.cache", level="WARNING") as cm:
            res_api = self.client.get("/api/temples/")
            res_home = self.client.get("/")

        self.assertEqual(res_api.status_code, 200)
        self.assertEqual(res_api["X-Cache"], "BYPASS")
        self.assertEqual(len(res_api.json()), 1)

        self.assertEqual(res_home.status_code, 200)
        self.assertEqual(res_home["X-Cache"], "BYPASS")
        self.assertTrue(any("Redis unavailable" in msg for msg in cm.output))

    def test_user_specific_endpoints_not_cached(self):
        self.client.force_login(self.owner)
        res_dash = self.client.get("/temple/dashboard/")
        self.assertEqual(res_dash.status_code, 200)
        self.assertNotIn("X-Cache", res_dash)

        res_subs = self.client.get("/api/submissions/")
        self.assertEqual(res_subs.status_code, 200)
        self.assertNotIn("X-Cache", res_subs)
