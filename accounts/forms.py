# accounts/forms.py
from django import forms
from django.contrib.auth.forms import UserCreationForm, PasswordChangeForm
from django.contrib.auth import authenticate
from .models import User, UserProfile
from core.models import Company
from accounts.models import sync_user_companies


class LoginForm(forms.Form):
    """Custom login form"""
    username = forms.CharField(widget=forms.TextInput(attrs={
        'class': 'form-control',
        'placeholder': 'Username or email'
    }))
    password = forms.CharField(widget=forms.PasswordInput(attrs={
        'class': 'form-control',
        'placeholder': 'Password'
    }))


class UserRegistrationForm(UserCreationForm):
    """Form for creating new users"""
    email = forms.EmailField(required=True, widget=forms.EmailInput(attrs={
        'class': 'form-control'
    }))
    first_name = forms.CharField(required=True, widget=forms.TextInput(attrs={
        'class': 'form-control'
    }))
    last_name = forms.CharField(required=True, widget=forms.TextInput(attrs={
        'class': 'form-control'
    }))
    role = forms.ChoiceField(choices=User.ROLE_CHOICES, widget=forms.Select(attrs={
        'class': 'form-control'
    }))
    companies = forms.ModelMultipleChoiceField(
        queryset=Company.objects.all().order_by('name'),
        required=True,
        widget=forms.CheckboxSelectMultiple(attrs={'class': 'form-check-input'}),
        label='Company accounts',
        help_text='Companies this user belongs to.',
    )

    class Meta:
        model = User
        fields = ('username', 'email', 'first_name', 'last_name', 'role', 'password1', 'password2')

    def __init__(self, *args, allowed_roles=None, allowed_companies=None, **kwargs):
        super().__init__(*args, **kwargs)
        for field in ['username', 'password1', 'password2']:
            self.fields[field].widget.attrs.update({'class': 'form-control'})

        # Managers may create staff accounts, but never administrators and
        # only for companies they belong to themselves.
        if allowed_roles is not None:
            self.fields['role'].choices = [
                (value, label)
                for value, label in self.fields['role'].choices
                if value in allowed_roles
            ]
        if allowed_companies is not None:
            self.fields['companies'].queryset = allowed_companies


class ProfileUpdateForm(forms.ModelForm):
    """Form for updating user profile"""
    class Meta:
        model = User
        fields = ('first_name', 'last_name', 'email', 'phone', 'profile_image')
        widgets = {
            'first_name': forms.TextInput(attrs={'class': 'form-control'}),
            'last_name': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
            'phone': forms.TextInput(attrs={'class': 'form-control'}),
            'profile_image': forms.FileInput(attrs={'class': 'form-control'}),
        }


class UserProfileForm(forms.ModelForm):
    """Form for updating user profile details"""
    class Meta:
        model = UserProfile
        fields = ('employee_id', 'date_of_birth', 'address', 'emergency_contact',
                  'emergency_phone', 'hire_date', 'department', 'bio', 'theme',
                  'notifications_enabled')
        widgets = {
            'employee_id': forms.TextInput(attrs={'class': 'form-control'}),
            'date_of_birth': forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
            'address': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'emergency_contact': forms.TextInput(attrs={'class': 'form-control'}),
            'emergency_phone': forms.TextInput(attrs={'class': 'form-control'}),
            'hire_date': forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
            'department': forms.TextInput(attrs={'class': 'form-control'}),
            'bio': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'theme': forms.Select(attrs={'class': 'form-control'}, choices=[('light', 'Light'), ('dark', 'Dark')]),
            'notifications_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


class CustomPasswordChangeForm(PasswordChangeForm):
    """Custom password change form"""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in ['old_password', 'new_password1', 'new_password2']:
            self.fields[field].widget.attrs.update({'class': 'form-control'})


# Add this missing class
class UserUpdateForm(ProfileUpdateForm):
    """Alias for ProfileUpdateForm for backward compatibility"""
    pass

class UserAdminUpdateForm(ProfileUpdateForm):
    """Admin edit form: profile fields + company memberships."""
    companies = forms.ModelMultipleChoiceField(
        queryset=Company.objects.all().order_by('name'),
        required=True,
        widget=forms.CheckboxSelectMultiple(attrs={'class': 'form-check-input'}),
        label='Company accounts',
        help_text='Companies this user belongs to.',
    )

    class Meta(ProfileUpdateForm.Meta):
        pass

    def __init__(self, *args, instance=None, **kwargs):
        super().__init__(*args, instance=instance, **kwargs)
        if instance is not None and instance.pk:
            self.initial['companies'] = list(
                instance.company_memberships.values_list('company_id', flat=True)
            )

    def save(self, commit=True):
        user = super().save(commit=commit)
        if commit:
            sync_user_companies(user, self.cleaned_data['companies'])
        return user
