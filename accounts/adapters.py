from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from django.contrib.auth import get_user_model
from django.urls import reverse

User = get_user_model()


class SocialAccountAdapter(DefaultSocialAccountAdapter):
    """Custom adapter for social login with the project's User model."""

    def is_ajax(self, request):
        return request.headers.get('X-Requested-With') == 'XMLHttpRequest'

    def get_logout_redirect_url(self, request):
        return reverse('accounts:login')

    def pre_social_login(self, request, sociallogin):
        """Connect existing account if email matches."""
        if sociallogin.is_existing:
            return

        email = sociallogin.user.email
        if not email:
            return

        try:
            user = User.objects.get(email=email)
        except User.DoesNotExist:
            return

        sociallogin.connect(request, user)

    def save_user(self, request, sociallogin, form=None):
        """Save user with default role."""
        user = super().save_user(request, sociallogin, form)
        if not user.role:
            user.role = 'sales'
            user.save(update_fields=['role'])
        return user
