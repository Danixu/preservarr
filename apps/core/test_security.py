
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.models import ApiKey, AppSetting, Passkey, UserProfile
from apps.core.roles import is_admin, is_last_admin
from apps.core.totp import generate_secret, totp_code
from apps.history.models import HistoryEvent
from apps.platforms.models import Platform

User = get_user_model()


class SecurityHeaderTests(TestCase):
    def test_csp_is_report_only_by_default(self):
        response = self.client.get(reverse("core:login"))

        self.assertEqual(response.status_code, 200)
        self.assertIn("camera=()", response.headers["Permissions-Policy"])
        policy = response.headers["Content-Security-Policy-Report-Only"]
        self.assertIn("default-src 'self'", policy)
        self.assertNotIn("Content-Security-Policy", response.headers)

    @override_settings(PRESERVARR_CSP_REPORT_ONLY=False)
    def test_csp_can_be_enforced(self):
        response = self.client.get(reverse("core:login"))

        self.assertIn(
            "default-src 'self'",
            response.headers["Content-Security-Policy"],
        )
        self.assertNotIn(
            "Content-Security-Policy-Report-Only", response.headers
        )


class RoleTestCase(TestCase):
    def make_user(self, username, role=UserProfile.Role.EDITOR, staff=False):
        user = User.objects.create_user(
            username=username, password="Sup3rSecret!", is_staff=staff
        )
        profile, _created = UserProfile.objects.get_or_create(user=user)
        profile.role = role
        profile.save(update_fields=["role"])
        return user


class RoleAccessTests(RoleTestCase):
    def setUp(self):
        self.platform = Platform.objects.create(name="Security test console")

    def test_viewer_cannot_open_settings(self):
        self.client.force_login(
            self.make_user("viewer", UserProfile.Role.VIEWER)
        )
        response = self.client.get(reverse("core:settings"))
        self.assertEqual(response.status_code, 403)

    def test_editor_can_open_library_but_not_settings(self):
        self.client.force_login(
            self.make_user("editor", UserProfile.Role.EDITOR)
        )
        self.assertEqual(
            self.client.get(reverse("games:list")).status_code, 200
        )
        self.assertEqual(
            self.client.get(reverse("core:settings")).status_code, 403
        )
        self.assertEqual(
            self.client.get(reverse("core:users")).status_code, 403
        )

    def test_viewer_cannot_change_library(self):
        self.client.force_login(
            self.make_user("viewer", UserProfile.Role.VIEWER)
        )
        response = self.client.post(
            reverse("games:bulk_monitor"),
            {"game_ids": "1", "monitored": "1"},
        )
        self.assertEqual(response.status_code, 403)

    def test_read_only_mode_blocks_editors_but_not_admins(self):
        app_settings = AppSetting.get_solo()
        app_settings.read_only_mode = True
        app_settings.save(update_fields=["read_only_mode"])

        self.client.force_login(
            self.make_user("editor", UserProfile.Role.EDITOR)
        )
        response = self.client.post(
            reverse("platforms:enable", args=[self.platform.pk])
        )
        self.assertEqual(response.status_code, 403)

        self.client.force_login(self.make_user("maintainer", staff=True))
        response = self.client.post(
            reverse("platforms:enable", args=[self.platform.pk])
        )
        self.assertEqual(response.status_code, 302)

    def test_staff_users_are_administrators(self):
        user = self.make_user("staff", UserProfile.Role.VIEWER, staff=True)
        self.assertTrue(is_admin(user))


class UserManagementTests(RoleTestCase):
    def setUp(self):
        self.admin = self.make_user(
            "manager", UserProfile.Role.ADMIN, staff=True
        )
        self.client.force_login(self.admin)

    def test_user_list_is_available_to_admins(self):
        response = self.client.get(reverse("core:users"))
        self.assertEqual(response.status_code, 200)

    def test_new_users_default_to_viewer(self):
        response = self.client.post(
            reverse("core:user_add"),
            {
                "username": "new-viewer",
                "first_name": "",
                "last_name": "",
                "email": "viewer@example.com",
                "is_active": "on",
                "role": UserProfile.Role.VIEWER,
                "password1": "Sup3rSecret!",
                "password2": "Sup3rSecret!",
            },
        )
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username="new-viewer")
        self.assertEqual(user.preservarr_profile.role, UserProfile.Role.VIEWER)
        self.assertTrue(user.check_password("Sup3rSecret!"))

    def test_created_user_form_defaults_to_viewer(self):
        response = self.client.get(reverse("core:user_add"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["form"].fields["role"].initial,
            UserProfile.Role.VIEWER,
        )

    def test_edit_can_change_role(self):
        user = self.make_user("promoted", UserProfile.Role.VIEWER)
        response = self.client.post(
            reverse("core:user_edit", args=[user.pk]),
            {
                "username": user.username,
                "first_name": "",
                "last_name": "",
                "email": "",
                "is_active": "on",
                "role": UserProfile.Role.EDITOR,
                "password1": "",
                "password2": "",
            },
        )
        self.assertEqual(response.status_code, 302)
        user.refresh_from_db()
        self.assertEqual(user.preservarr_profile.role, UserProfile.Role.EDITOR)

    def test_last_admin_cannot_be_demoted(self):
        profile = self.admin.preservarr_profile
        profile.role = UserProfile.Role.ADMIN
        profile.save(update_fields=["role"])
        for other in User.objects.filter(is_active=True).exclude(pk=self.admin.pk):
            other.is_active = False
            other.save(update_fields=["is_active"])
        self.assertTrue(is_last_admin(self.admin))

        response = self.client.post(
            reverse("core:user_edit", args=[self.admin.pk]),
            {
                "username": self.admin.username,
                "first_name": "",
                "last_name": "",
                "email": "",
                "is_active": "on",
                "role": UserProfile.Role.EDITOR,
                "password1": "",
                "password2": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.admin.refresh_from_db()
        self.assertTrue(is_admin(self.admin))


class SessionHygieneTests(RoleTestCase):
    def test_session_age_is_configurable(self):
        self.make_user("age-user", UserProfile.Role.VIEWER)
        with override_settings(SESSION_COOKIE_AGE=1800):
            self.client.post(
                reverse("core:login"),
                {
                    "username": "age-user",
                    "password": "Sup3rSecret!",
                    "remember_me": "on",
                },
            )
            self.assertTrue(self.client.session.get_expiry_age() <= 1800)

    def test_self_password_change_rotates_current_session(self):
        from django.contrib.sessions.models import Session

        admin = self.make_user(
            "self-password", UserProfile.Role.ADMIN, staff=True
        )
        other = Client()
        other.force_login(admin)
        other_key = other.session.session_key
        self.client.force_login(admin)
        old_key = self.client.session.session_key

        response = self.client.post(
            reverse("core:user_edit", args=[admin.pk]),
            {
                "username": admin.username,
                "first_name": "",
                "last_name": "",
                "email": "",
                "is_active": "on",
                "role": UserProfile.Role.ADMIN,
                "password1": "NewSup3rSecret!",
                "password2": "NewSup3rSecret!",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertNotEqual(self.client.session.session_key, old_key)
        self.assertEqual(self.client.get(reverse("core:profile")).status_code, 200)
        self.assertFalse(Session.objects.filter(session_key=other_key).exists())
        self.assertRedirects(
            other.get(reverse("core:profile")),
            f"{reverse('core:login')}?next={reverse('core:profile')}",
        )
        admin.refresh_from_db()
        self.assertTrue(admin.check_password("NewSup3rSecret!"))

    def test_admin_password_change_signs_out_target_user(self):
        from django.contrib.sessions.models import Session

        admin = self.make_user(
            "admin-password", UserProfile.Role.ADMIN, staff=True
        )
        target = self.make_user("target-password", UserProfile.Role.EDITOR)
        other = Client()
        other.force_login(target)
        other_key = other.session.session_key
        self.client.force_login(admin)

        response = self.client.post(
            reverse("core:user_edit", args=[target.pk]),
            {
                "username": target.username,
                "first_name": "",
                "last_name": "",
                "email": "",
                "is_active": "on",
                "role": UserProfile.Role.EDITOR,
                "password1": "TargetNewSecret!",
                "password2": "TargetNewSecret!",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(Session.objects.filter(session_key=other_key).exists())
        self.assertRedirects(
            other.get(reverse("core:profile")),
            f"{reverse('core:login')}?next={reverse('core:profile')}",
        )

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"
    )
    def test_password_reset_invalidates_existing_sessions(self):
        from django.contrib.auth.tokens import default_token_generator
        from django.contrib.sessions.models import Session
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode

        user = self.make_user("reset-sessions", UserProfile.Role.VIEWER)
        other = Client()
        other.force_login(user)
        other_key = other.session.session_key
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        token = default_token_generator.make_token(user)
        url = reverse("core:password_reset_confirm", args=[uid, token])

        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        response = self.client.post(
            response.url,
            {
                "new_password1": "ResetNewSecret!",
                "new_password2": "ResetNewSecret!",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(Session.objects.filter(session_key=other_key).exists())
        self.assertRedirects(
            other.get(reverse("core:profile")),
            f"{reverse('core:login')}?next={reverse('core:profile')}",
        )
        user.refresh_from_db()
        self.assertTrue(user.check_password("ResetNewSecret!"))

    def test_enabling_two_factor_rotates_sessions(self):
        from django.contrib.sessions.models import Session

        user = self.make_user("mfa-sessions", UserProfile.Role.EDITOR)
        other = Client()
        other.force_login(user)
        other_key = other.session.session_key
        self.client.force_login(user)
        old_key = self.client.session.session_key

        self.client.post(
            reverse("core:profile"), {"action": "start_2fa"}
        )
        pending = self.client.session["preservarr_totp_secret"]
        response = self.client.post(
            reverse("core:profile"),
            {"action": "enable_2fa", "code": totp_code(pending)},
        )

        self.assertEqual(response.status_code, 302)
        self.assertNotEqual(self.client.session.session_key, old_key)
        self.assertFalse(Session.objects.filter(session_key=other_key).exists())


class ApiKeyAdminTests(RoleTestCase):
    def setUp(self):
        self.admin = self.make_user(
            "manager", UserProfile.Role.ADMIN, staff=True
        )
        self.client.force_login(self.admin)

    def test_create_key_uses_requested_scope_and_expiry(self):
        response = self.client.post(
            reverse("core:api_key_create"),
            {"name": "media", "scope": "read", "expires_days": "30"},
        )
        self.assertEqual(response.status_code, 200)
        key = ApiKey.objects.get(name="media")
        self.assertEqual(key.scopes, ["read"])
        self.assertEqual(key.user, self.admin)
        self.assertIsNotNone(key.expires_at)
        self.assertGreater(key.expires_at, timezone.now())

    def test_created_key_is_shown_once(self):
        response = self.client.post(
            reverse("core:api_key_create"),
            {"name": "visible", "scope": "write", "expires_days": ""},
        )
        self.assertContains(response, ApiKey.objects.get(name="visible").key)

    def test_admin_can_revoke_key(self):
        key = ApiKey.objects.create(name="old", scopes=["read"])
        response = self.client.post(
            reverse("core:api_key_delete", args=[key.pk])
        )
        self.assertRedirects(response, reverse("core:settings"))
        self.assertFalse(ApiKey.objects.filter(pk=key.pk).exists())

    def test_admin_can_rotate_key_without_changing_scope_or_expiry(self):
        expires = timezone.now() + timedelta(days=30)
        key = ApiKey.objects.create(
            name="rotatable",
            scopes=["write"],
            expires_at=expires,
            last_used_at=timezone.now(),
            last_used_ip="127.0.0.1",
            last_used_origin="https://old.example",
        )
        old_secret = key.key

        response = self.client.post(
            reverse("core:api_key_rotate", args=[key.pk])
        )

        self.assertEqual(response.status_code, 200)
        key.refresh_from_db()
        self.assertNotEqual(key.key, old_secret)
        self.assertEqual(key.scopes, ["write"])
        self.assertEqual(key.expires_at, expires)
        self.assertIsNone(key.last_used_at)
        self.assertEqual(key.last_used_ip, "")
        self.assertEqual(key.last_used_origin, "")
        self.assertContains(response, key.key)
        api_client = Client()
        self.assertEqual(
            api_client.get(
                "/api/v1/status/", HTTP_X_API_KEY=old_secret
            ).status_code,
            401,
        )
        self.assertEqual(
            api_client.get(
                "/api/v1/status/", HTTP_X_API_KEY=key.key
            ).status_code,
            200,
        )


class TwoFactorLoginTests(RoleTestCase):
    def setUp(self):
        self.user = self.make_user("twofactor", UserProfile.Role.EDITOR)
        self.user.email = "twofactor@example.com"
        self.user.save(update_fields=["email"])
        self.secret = generate_secret()
        profile = self.user.preservarr_profile
        profile.totp_secret = self.secret
        profile.totp_enabled = True
        profile.save(update_fields=["totp_secret", "totp_enabled"])

    def test_login_requires_a_second_step(self):
        response = self.client.post(
            reverse("core:login"),
            {"username": "twofactor", "password": "Sup3rSecret!"},
        )
        self.assertRedirects(response, reverse("core:login_2fa"))
        self.assertNotIn("_auth_user_id", self.client.session)

        response = self.client.post(
            reverse("core:login_2fa"), {"code": totp_code(self.secret)}
        )
        self.assertRedirects(response, reverse("core:home"))
        self.assertEqual(
            int(self.client.session["_auth_user_id"]), self.user.pk
        )
        self.assertTrue(
            HistoryEvent.objects.filter(
                user=self.user, event_type=HistoryEvent.EventType.LOGIN
            ).exists()
        )

    def test_wrong_code_does_not_sign_in(self):
        self.client.post(
            reverse("core:login"),
            {"username": "twofactor", "password": "Sup3rSecret!"},
        )
        response = self.client.post(
            reverse("core:login_2fa"), {"code": "000000"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_recovery_code_can_be_used_once(self):
        from apps.core.totp import (
            generate_recovery_codes,
            hash_recovery_codes,
        )

        codes = generate_recovery_codes(2)
        profile = self.user.preservarr_profile
        profile.totp_recovery_codes = hash_recovery_codes(codes)
        profile.save(update_fields=["totp_recovery_codes"])

        self.client.post(
            reverse("core:login"),
            {"username": "twofactor", "password": "Sup3rSecret!"},
        )
        response = self.client.post(
            reverse("core:login_2fa"), {"code": codes[0]}
        )
        self.assertRedirects(response, reverse("core:home"))
        profile.refresh_from_db()
        self.assertEqual(len(profile.totp_recovery_codes), 1)

    def test_profile_can_enable_two_factor(self):
        profile = self.user.preservarr_profile
        profile.totp_enabled = False
        profile.totp_secret = ""
        profile.save(update_fields=["totp_enabled", "totp_secret"])
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("core:profile"), {"action": "start_2fa"}
        )
        self.assertRedirects(response, reverse("core:profile"))
        pending = self.client.session["preservarr_totp_secret"]

        response = self.client.post(
            reverse("core:profile"),
            {"action": "enable_2fa", "code": totp_code(pending)},
        )
        self.assertRedirects(response, reverse("core:profile"))
        profile.refresh_from_db()
        self.assertTrue(profile.totp_enabled)
        self.assertEqual(len(profile.totp_recovery_codes), 8)


class SecurityHardeningTests(RoleTestCase):
    def setUp(self):
        cache.clear()
        self.user = self.make_user("security", UserProfile.Role.EDITOR)

    def test_login_is_rate_limited(self):
        with override_settings(
            PRESERVARR_LOGIN_MAX_ATTEMPTS=2,
            PRESERVARR_LOGIN_WINDOW_SECONDS=300,
        ):
            for _index in range(2):
                response = self.client.post(
                    reverse("core:login"),
                    {
                        "username": "security",
                        "password": "wrong-password",
                    },
                )
                self.assertEqual(response.status_code, 200)
            response = self.client.post(
                reverse("core:login"),
                {"username": "security", "password": "Sup3rSecret!"},
            )
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("_auth_user_id", self.client.session)

    def test_two_factor_is_rate_limited(self):
        profile = self.user.preservarr_profile
        profile.totp_secret = generate_secret()
        profile.totp_enabled = True
        profile.save(update_fields=["totp_secret", "totp_enabled"])
        self.client.post(
            reverse("core:login"),
            {"username": "security", "password": "Sup3rSecret!"},
        )
        with override_settings(
            PRESERVARR_2FA_MAX_ATTEMPTS=2,
            PRESERVARR_2FA_WINDOW_SECONDS=300,
        ):
            for _index in range(2):
                self.client.post(
                    reverse("core:login_2fa"), {"code": "000000"}
                )
            response = self.client.post(
                reverse("core:login_2fa"), {"code": "000000"}
            )
            self.assertContains(response, "Too many invalid codes")

    def test_password_policy_is_configurable(self):
        setting = AppSetting.get_solo()
        setting.password_min_length = 12
        setting.password_require_digit = True
        setting.save(
            update_fields=["password_min_length", "password_require_digit"]
        )
        with self.assertRaises(ValidationError):
            validate_password("short")
        with self.assertRaises(ValidationError):
            validate_password("LongEnoughPassword")
        validate_password("LongEnoughPassw0rd")

    def test_optional_admin_2fa_requirement_defaults_off(self):
        admin = self.make_user(
            "admin-security", UserProfile.Role.ADMIN, staff=True
        )
        self.client.force_login(admin)

        response = self.client.get(reverse("games:list"))

        self.assertEqual(response.status_code, 200)
        self.assertFalse(AppSetting.get_solo().require_2fa_admins)

    def test_admin_2fa_requirement_can_be_enabled(self):
        admin = self.make_user(
            "admin-security", UserProfile.Role.ADMIN, staff=True
        )
        setting = AppSetting.get_solo()
        setting.require_2fa_admins = True
        setting.save(update_fields=["require_2fa_admins"])
        self.client.force_login(admin)

        response = self.client.get(reverse("games:list"))

        self.assertRedirects(response, reverse("core:profile"))

    def test_passkey_satisfies_the_admin_requirement(self):
        admin = self.make_user(
            "admin-security", UserProfile.Role.ADMIN, staff=True
        )
        Passkey.objects.create(
            user=admin,
            name="Phone",
            credential_id="test-credential",
            public_key="test-key",
        )
        setting = AppSetting.get_solo()
        setting.require_2fa_admins = True
        setting.save(update_fields=["require_2fa_admins"])
        self.client.force_login(admin)

        response = self.client.get(reverse("games:list"))

        self.assertEqual(response.status_code, 200)

    def test_login_records_session_metadata(self):
        self.client.post(
            reverse("core:login"),
            {"username": "security", "password": "Sup3rSecret!"},
        )

        self.assertEqual(
            self.client.session.get("preservarr_session_ip"), "127.0.0.1"
        )
        self.assertIn(
            "preservarr_session_device", self.client.session
        )

    def test_passkey_options_are_available(self):
        response = self.client.get(reverse("core:passkey_login_options"))

        self.assertEqual(response.status_code, 200)
        self.assertIn("challenge", response.json())

    def test_passkey_registration_options_require_login(self):
        response = self.client.get(reverse("core:passkey_register_options"))
        self.assertIn(response.status_code, {302, 403})

        self.client.force_login(self.user)
        response = self.client.get(reverse("core:passkey_register_options"))
        self.assertEqual(response.status_code, 200)
        self.assertIn("challenge", response.json())


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"
)
class PasswordResetTests(RoleTestCase):
    def test_reset_request_sends_email(self):
        user = self.make_user("reset", UserProfile.Role.VIEWER)
        user.email = "reset@example.com"
        user.save(update_fields=["email"])

        response = self.client.post(
            reverse("core:password_reset"), {"email": "reset@example.com"}
        )
        self.assertRedirects(response, reverse("core:password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("password-reset", mail.outbox[0].body)

    def test_reset_form_is_public(self):
        response = self.client.get(reverse("core:password_reset"))
        self.assertEqual(response.status_code, 200)
