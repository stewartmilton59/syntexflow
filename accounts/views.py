from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, authenticate, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages
from django.utils import timezone
from django.core.paginator import Paginator
from django.core.signing import Signer, BadSignature
from django.core.mail import send_mail
from django.db.models import Q
from django.http import JsonResponse, HttpResponseForbidden
from django.conf import settings
from .models import User, UserProfile, UserActivityLog, LoginAttempt, sync_user_companies
from .forms import (LoginForm, UserRegistrationForm, ProfileUpdateForm,
                   UserProfileForm, CustomPasswordChangeForm, UserUpdateForm,
                   UserAdminUpdateForm)
from .decorators import (
    admin_required, manager_required, role_required, permission_required
)
from accounts.permissions import normalize_role, has_permission
from core.models import Company
import json
import urllib.request
import urllib.parse


def _post_login_url(user):
    return 'core:welcome'


def login_view(request):
    """Custom login view"""
    if request.user.is_authenticated:
        return redirect(_post_login_url(request.user))

    login_attempts_count = 0
    ip_address = request.META.get('REMOTE_ADDR', '127.0.0.1')

    if request.method == 'POST':
        form = LoginForm(data=request.POST)
        if form.is_valid():
            login_id = form.cleaned_data.get('username')
            password = form.cleaned_data.get('password')

            # Resolve username to email since USERNAME_FIELD is 'email'
            email = login_id
            if '@' not in login_id:
                try:
                    email = User.objects.get(username=login_id).email
                except User.DoesNotExist:
                    pass

            # Check if account is locked
            attempt_record = LoginAttempt.objects.filter(username=email, ip_address=ip_address).first()
            if attempt_record and attempt_record.is_locked():
                messages.error(request, 'Account is temporarily locked due to too many failed attempts. Please try again later.')
                return render(request, 'accounts/login.html', {'form': form, 'login_attempts_count': attempt_record.attempt_count, 'google_login_enabled': settings.GOOGLE_LOGIN_ENABLED})

            user = authenticate(request, username=email, password=password)

            if user is not None:
                if user.is_active:
                    login(request, user)
                    user.last_activity = timezone.now()
                    user.is_online = True
                    user.save()

                    # Clear login attempts on successful login
                    LoginAttempt.objects.filter(username=email, ip_address=ip_address).delete()

                    UserActivityLog.objects.create(
                        user=user,
                        action='login',
                        description=f'User logged in from IP {ip_address}',
                        ip_address=ip_address,
                        user_agent=request.META.get('HTTP_USER_AGENT', '')
                    )

                    messages.success(request, f'Welcome back, {user.get_full_name()}!')

                    return redirect(_post_login_url(user))
                else:
                    messages.error(request, 'Your account is disabled.')
            else:
                # Record failed login attempt
                attempt_record, created = LoginAttempt.objects.get_or_create(
                    username=email,
                    ip_address=ip_address,
                    defaults={'attempt_count': 1}
                )
                if not created:
                    attempt_record.attempt_count += 1
                    # Lock account after 5 failed attempts for 30 minutes
                    if attempt_record.attempt_count >= 5:
                        attempt_record.locked_until = timezone.now() + timezone.timedelta(minutes=30)
                    attempt_record.save()

                login_attempts_count = attempt_record.attempt_count
                remaining = max(0, 5 - login_attempts_count)
                if remaining > 0:
                    messages.error(request, f'Invalid email or password. {remaining} attempts remaining before lockout.')
                else:
                    messages.error(request, 'Account locked due to too many failed attempts. Try again in 30 minutes.')
        else:
            messages.error(request, 'Invalid email or password.')
    else:
        form = LoginForm()

    return render(request, 'accounts/login.html', {'form': form, 'login_attempts_count': login_attempts_count, 'google_login_enabled': settings.GOOGLE_LOGIN_ENABLED})


@login_required
def logout_view(request):
    """Custom logout view"""
    UserActivityLog.objects.create(
        user=request.user,
        action='logout',
        description='User logged out',
        ip_address=request.META.get('REMOTE_ADDR'),
        user_agent=request.META.get('HTTP_USER_AGENT', '')
    )

    request.user.is_online = False
    request.user.save()
    logout(request)
    messages.info(request, 'You have been logged out successfully.')
    return redirect('accounts:login')


def google_login_view(request):
    """Redirect to Google OAuth consent screen."""
    client_id = settings.GOOGLE_OAUTH_CLIENT_ID
    redirect_uri = settings.GOOGLE_OAUTH_REDIRECT_URI
    if not client_id:
        messages.error(request, 'Google login is not configured yet.')
        return redirect('accounts:login')
    if not getattr(settings, 'GOOGLE_LOGIN_ENABLED', True):
        messages.error(
            request,
            'Google sign-in is only available over HTTPS. Use your username and password instead.'
        )
        return redirect('accounts:login')
    params = urllib.parse.urlencode({
        'client_id': client_id,
        'redirect_uri': redirect_uri,
        'response_type': 'code',
        'scope': 'openid email profile',
        'access_type': 'offline',
        'prompt': 'consent',
    })
    return redirect(f'https://accounts.google.com/o/oauth2/auth?{params}')


def google_callback_view(request):
    """Handle Google OAuth callback."""
    code = request.GET.get('code')
    error = request.GET.get('error')
    if error or not code:
        messages.error(request, 'Google login was cancelled or failed.')
        return redirect('accounts:login')

    client_id = settings.GOOGLE_OAUTH_CLIENT_ID
    client_secret = settings.GOOGLE_OAUTH_CLIENT_SECRET
    redirect_uri = settings.GOOGLE_OAUTH_REDIRECT_URI

    token_data = urllib.parse.urlencode({
        'code': code,
        'client_id': client_id,
        'client_secret': client_secret,
        'redirect_uri': redirect_uri,
        'grant_type': 'authorization_code',
    }).encode()
    req = urllib.request.Request(
        'https://oauth2.googleapis.com/token',
        data=token_data,
        headers={'Content-Type': 'application/x-www-form-urlencoded'},
    )
    try:
        with urllib.request.urlopen(req) as resp:
            token_info = json.loads(resp.read().decode())
    except Exception:
        messages.error(request, 'Google login failed. Could not exchange authorization code.')
        return redirect('accounts:login')

    access_token = token_info.get('access_token')
    req = urllib.request.Request(
        'https://www.googleapis.com/oauth2/v2/userinfo',
        headers={'Authorization': f'Bearer {access_token}'},
    )
    try:
        with urllib.request.urlopen(req) as resp:
            user_info = json.loads(resp.read().decode())
    except Exception:
        messages.error(request, 'Google login failed. Could not retrieve user info.')
        return redirect('accounts:login')

    email = user_info.get('email')
    name = user_info.get('name', '')
    if not email:
        messages.error(request, 'Google login failed. No email found in Google account.')
        return redirect('accounts:login')

    try:
        user = User.objects.get(email=email)
    except User.DoesNotExist:
        first_name = name.split()[0] if name else ''
        last_name = ' '.join(name.split()[1:]) if name and len(name.split()) > 1 else ''
        user = User.objects.create_user(
            username=email,
            email=email,
            first_name=first_name,
            last_name=last_name,
            role='cashier',
            is_active=False,
            email_verified=False,
        )
        signer = Signer()
        approve_token = signer.sign(f'{user.id}:approve')
        reject_token = signer.sign(f'{user.id}:reject')

        site_url = f'https://{settings.ALLOWED_HOSTS[0]}'
        if not site_url.startswith('http'):
            site_url = f'https://{site_url}'

        approve_url = f'{site_url}/accounts/approve-user/{approve_token}/'
        reject_url = f'{site_url}/accounts/reject-user/{reject_token}/'

        admin_email = getattr(settings, 'ADMIN_APPROVAL_EMAIL', '')
        if admin_email:
            subject = f'New User Approval Required: {user.get_full_name() or user.email}'
            message = (
                f'A new user has signed up via Google and requires your approval.\n\n'
                f'Name: {user.get_full_name()}\n'
                f'Email: {user.email}\n'
                f'Requested Role: Cashier\n\n'
                f'To approve this user, click the link below:\n'
                f'{approve_url}\n\n'
                f'To reject this user, click the link below:\n'
                f'{reject_url}\n\n'
                f'This is an automated message from SyntexFlow.'
            )
            try:
                send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, [admin_email])
            except Exception:
                pass

        request.session['pending_google_user'] = {
            'email': user.email,
            'first_name': user.first_name,
            'last_name': user.last_name,
        }
        return redirect('accounts:pending_approval')

    if not user.is_active:
        return redirect('accounts:pending_approval')

    login(request, user, backend='django.contrib.auth.backends.ModelBackend')
    user.last_activity = timezone.now()
    user.is_online = True
    user.save()

    UserActivityLog.objects.create(
        user=user,
        action='login',
        description='User logged in via Google OAuth',
        ip_address=request.META.get('REMOTE_ADDR', '127.0.0.1'),
        user_agent=request.META.get('HTTP_USER_AGENT', ''),
    )
    messages.success(request, f'Welcome back, {user.get_full_name() or user.email}!')
    return redirect(_post_login_url(user))

@login_required
def profile_view(request):
    """User profile view - All authenticated users can access"""
    profile, created = UserProfile.objects.get_or_create(user=request.user)

    if request.method == 'POST':
        user_form = ProfileUpdateForm(request.POST, request.FILES, instance=request.user)
        profile_form = UserProfileForm(request.POST, instance=profile)

        if user_form.is_valid() and profile_form.is_valid():
            user_form.save()
            profile_form.save()

            UserActivityLog.objects.create(
                user=request.user,
                action='update',
                model_name='UserProfile',
                description='Updated profile information',
                ip_address=request.META.get('REMOTE_ADDR')
            )

            messages.success(request, 'Your profile has been updated successfully!')
            return redirect('accounts:profile')
    else:
        user_form = ProfileUpdateForm(instance=request.user)
        profile_form = UserProfileForm(instance=profile)

    context = {
        'user_form': user_form,
        'profile_form': profile_form,
        'profile': profile,
    }
    return render(request, 'accounts/profile.html', context)

@login_required
def change_password_view(request):
    """Change password view - All authenticated users can access"""
    if request.method == 'POST':
        form = CustomPasswordChangeForm(request.user, request.POST)
        if form.is_valid():
            user = form.save()
            update_session_auth_hash(request, user)

            UserActivityLog.objects.create(
                user=request.user,
                action='update',
                description='Changed password',
                ip_address=request.META.get('REMOTE_ADDR')
            )

            messages.success(request, 'Your password has been changed successfully!')
            return redirect('accounts:profile')
        else:
            messages.error(request, 'Please correct the errors below.')
    else:
        form = CustomPasswordChangeForm(request.user)

    return render(request, 'accounts/change_password.html', {'form': form})

# User Management - Admins and Managers may add/delete users; other roles view only.
MANAGER_CREATABLE_ROLES = ('manager', 'pharmacist', 'cashier', 'auditor', 'sales')


def _is_admin_user(user):
    """True for superusers and users with the administrator role."""
    return user.is_superuser or normalize_role(getattr(user, 'role', None)) == 'admin'


def _managed_companies(user):
    """Companies a non-admin manager is allowed to manage users for."""
    return Company.objects.filter(memberships__user=user, is_active=True)


@login_required
@role_required(['admin', 'manager', 'cashier', 'auditor'])
def user_list_view(request):
    """List all users - Admins, Managers, Cashiers and Auditors"""
    is_admin = request.user.is_superuser or normalize_role(request.user.role) == 'admin'
    users = User.objects.all()
    if not is_admin:
        company = getattr(request, 'company', None)
        users = users.filter(company_memberships__company_id=company.pk).distinct() if company else User.objects.none()
    scoped_users = users

    search_query = request.GET.get('search', '')
    if search_query:
        users = users.filter(
            Q(username__icontains=search_query) |
            Q(first_name__icontains=search_query) |
            Q(last_name__icontains=search_query) |
            Q(email__icontains=search_query)
        )

    # Role filter
    role_filter = request.GET.get('role', '')
    if role_filter:
        users = users.filter(role=role_filter)

    # Pagination
    paginator = Paginator(users, 20)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    context = {
        'users': page_obj,
        'search_query': search_query,
        'role_filter': role_filter,
        'can_create_users': has_permission(request.user, 'can_create_users'),
        'can_delete_users': has_permission(request.user, 'can_delete_users'),
        'total_users': scoped_users.count(),
        'active_users': scoped_users.filter(is_active=True).count(),
        'role_counts': {
            'admin': scoped_users.filter(role='admin').count(),
            'manager': scoped_users.filter(role='manager').count(),
            'pharmacist': scoped_users.filter(role='pharmacist').count(),
            'cashier': scoped_users.filter(role='cashier').count(),
            'auditor': scoped_users.filter(role='auditor').count(),
            'sales': scoped_users.filter(Q(role='sales') | Q(role='saler')).count(),
        },
    }
    return render(request, 'accounts/user_list.html', context)

@login_required
@role_required(['admin', 'manager', 'cashier', 'auditor'])
def user_detail_view(request, pk):
    """View user details - Admins, Managers, Cashiers and Auditors"""
    user_qs = User.objects.all()
    if not (request.user.is_superuser or normalize_role(request.user.role) == 'admin'):
        company = getattr(request, 'company', None)
        user_qs = user_qs.filter(company_memberships__company_id=company.pk).distinct() if company else User.objects.none()
    user = get_object_or_404(user_qs, id=pk)

    # Get or create profile (to avoid DoesNotExist error)
    profile, created = UserProfile.objects.get_or_create(user=user)

    # If profile was just created, set a default role
    if created:
        profile.role = 'cashier'
        profile.save()

    activity_logs = UserActivityLog.objects.filter(user=user)[:20]

    context = {
        'user_detail': user,
        'profile': profile,
        'activity_logs': activity_logs,
    }
    return render(request, 'accounts/user_detail.html', context)

@login_required
@permission_required('can_create_users')
def user_create_view(request):
    """Create new user - Admins and Managers"""
    form_kwargs = {}
    if not _is_admin_user(request.user):
        # Managers cannot create admins or add users to other companies.
        form_kwargs['allowed_roles'] = MANAGER_CREATABLE_ROLES
        form_kwargs['allowed_companies'] = _managed_companies(request.user)

    if request.method == 'POST':
        form = UserRegistrationForm(request.POST, **form_kwargs)
        if form.is_valid():
            user = form.save(commit=False)
            user.set_password(form.cleaned_data['password1'])
            user.save()
            sync_user_companies(user, form.cleaned_data['companies'])

            # Use get_or_create instead of create to avoid IntegrityError
            UserProfile.objects.get_or_create(
                user=user,
                defaults={'role': user.role}  # Set default role from user if available
            )

            UserActivityLog.objects.create(
                user=request.user,
                action='create',
                model_name='User',
                object_id=str(user.id),
                description=f'Created user: {user.email}',
                ip_address=request.META.get('REMOTE_ADDR')
            )

            messages.success(request, f'User {user.email} has been created successfully!')
            return redirect('accounts:user_list')
        else:
            # Display form errors
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f"{field}: {error}")
    else:
        form = UserRegistrationForm(**form_kwargs)

    return render(request, 'accounts/user_form.html', {'form': form, 'title': 'Create User'})


@login_required
@admin_required
def user_edit_view(request, pk):
    """Edit user - Admins only"""
    user = get_object_or_404(User, id=pk)

    # Get or create profile
    profile, created = UserProfile.objects.get_or_create(user=user)
    if created:
        profile.role = 'cashier'
        profile.save()

    if request.method == 'POST':
        user_form = UserAdminUpdateForm(request.POST, request.FILES, instance=user)
        profile_form = UserProfileForm(request.POST, instance=profile)

        if user_form.is_valid() and profile_form.is_valid():
            user_form.save()
            profile_form.save()

            UserActivityLog.objects.create(
                user=request.user,
                action='update',
                model_name='User',
                object_id=str(user.id),
                description=f'Edited user: {user.email}',
                ip_address=request.META.get('REMOTE_ADDR')
            )

            messages.success(request, f'User {user.email} has been updated successfully!')
            return redirect('accounts:user_list')
    else:
        user_form = UserAdminUpdateForm(instance=user)
        profile_form = UserProfileForm(instance=profile)

    context = {
        'user_form': user_form,
        'profile_form': profile_form,
        'user_edit': user,
        'title': 'Edit User',
    }
    return render(request, 'accounts/user_form.html', context)

@login_required
@permission_required('can_delete_users')
def user_delete_view(request, pk):
    """Delete user - Admins and Managers (non-admin accounts only)."""
    user = get_object_or_404(User, id=pk)

    if not _is_admin_user(request.user):
        if user.is_superuser or normalize_role(getattr(user, 'role', None)) == 'admin':
            messages.error(request, 'You do not have permission to delete administrator accounts.')
            return redirect('accounts:user_list')
        if not user.company_memberships.filter(
            company__in=_managed_companies(request.user)
        ).exists():
            messages.error(request, 'You can only delete users in your own company.')
            return redirect('accounts:user_list')

    if request.method == 'POST':
        if user == request.user:
            messages.error(request, 'You cannot delete your own account!')
            return redirect('accounts:user_list')

        email = user.email
        user.delete()

        UserActivityLog.objects.create(
            user=request.user,
            action='delete',
            model_name='User',
            object_id=str(pk),
            description=f'Deleted user: {email}',
            ip_address=request.META.get('REMOTE_ADDR')
        )

        messages.success(request, f'User {email} has been deleted successfully!')
        return redirect('accounts:user_list')

    return HttpResponseForbidden()

# Activity Logs - Only Admins and Auditors
@login_required
@role_required(['admin', 'auditor'])
def activity_log_view(request):
    """View all user activity (page visits, logins, creates, sales, etc.) - Admins and Auditors only"""
    from core.views import _merge_activity_logs

    action_filter = request.GET.get('action', '')
    from_date = request.GET.get('from_date', '')
    to_date = request.GET.get('to_date', '')

    # Auditors only see their own activity; admins see everything
    user = request.user if request.user.role == 'auditor' else None
    entries = _merge_activity_logs(action_filter, from_date, to_date, user=user)

    # Pagination
    paginator = Paginator(entries, 50)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    context = {
        'logs': page_obj,
        'action_filter': action_filter,
        'from_date': from_date,
        'to_date': to_date,
        'user_role': request.user.role,
    }
    return render(request, 'accounts/activity_log.html', context)


def pending_approval_view(request):
    """Show pending approval page for new Google signups."""
    pending = request.session.get('pending_google_user')
    if not pending:
        return redirect('accounts:login')
    return render(request, 'accounts/pending_approval.html', {'pending_user': pending})


def approve_user_view(request, token):
    """Approve a new user from admin email link."""
    signer = Signer()
    try:
        payload = signer.unsign(token)
    except BadSignature:
        return render(request, 'accounts/account_rejected.html', {'error': 'Invalid or expired approval link.'})

    user_id, action = payload.split(':')
    if action != 'approve':
        return render(request, 'accounts/account_rejected.html', {'error': 'Invalid approval link.'})

    try:
        user = User.objects.get(id=user_id)
    except User.DoesNotExist:
        return render(request, 'accounts/account_rejected.html', {'error': 'User not found.'})

    if user.is_active and user.email_verified:
        messages.info(request, f'User {user.email} was already approved.')
        return redirect('accounts:login')

    user.is_active = True
    user.email_verified = True
    user.save()

    try:
        send_mail(
            'Your Account Has Been Approved - SyntexFlow',
            f'Hello {user.get_full_name() or user.email},\n\n'
            f'Your account has been approved. You can now log in to SyntexFlow.\n\n'
            f'Thank you,\nSyntexFlow Team',
            settings.DEFAULT_FROM_EMAIL,
            [user.email],
        )
    except Exception:
        pass

    return redirect('accounts:login')


def reject_user_view(request, token):
    """Reject a new user from admin email link."""
    signer = Signer()
    try:
        payload = signer.unsign(token)
    except BadSignature:
        return render(request, 'accounts/account_rejected.html', {'error': 'Invalid or expired rejection link.'})

    user_id, action = payload.split(':')
    if action != 'reject':
        return render(request, 'accounts/account_rejected.html', {'error': 'Invalid rejection link.'})

    try:
        user = User.objects.get(id=user_id)
    except User.DoesNotExist:
        return render(request, 'accounts/account_rejected.html', {'error': 'User not found.'})

    user_email = user.email

    try:
        send_mail(
            'Your Account Application Was Declined - SyntexFlow',
            f'Hello {user.get_full_name() or user_email},\n\n'
            f'Unfortunately, your account application has been declined.\n'
            f'Please contact the administrator for more information.\n\n'
            f'Thank you,\nSyntexFlow Team',
            settings.DEFAULT_FROM_EMAIL,
            [user_email],
        )
    except Exception:
        pass

    user.delete()
    return render(request, 'accounts/account_rejected.html', {'rejected': True})