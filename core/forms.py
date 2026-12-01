import uuid
from django import forms
from django.contrib.auth import get_user_model
from .models import Company, SystemSetting, Document, DocumentRole

User = get_user_model()


class DocumentForm(forms.ModelForm):
    """Upload form for documents"""

    document_number = forms.CharField(
        required=False,
        max_length=100,
        help_text='Leave blank to auto-generate.',
    )
    visibility = forms.ChoiceField(
        choices=Document.VISIBILITY_CHOICES,
        initial='all',
        widget=forms.Select(attrs={'class': 'form-control'}),
        help_text='Choose who may view this document.',
    )
    visible_roles = forms.MultipleChoiceField(
        choices=User.ROLE_CHOICES,
        required=False,
        widget=forms.CheckboxSelectMultiple(attrs={'class': 'doc-visibility-roles'}),
        label='Roles',
    )
    visible_users = forms.ModelMultipleChoiceField(
        queryset=User.objects.filter(is_active=True).order_by('first_name', 'last_name'),
        required=False,
        widget=forms.CheckboxSelectMultiple(attrs={'class': 'doc-visibility-users'}),
        label='Users',
    )

    class Meta:
        model = Document
        fields = ['document_type', 'document_number', 'file', 'related_model', 'related_id']
        widgets = {
            'document_type': forms.Select(attrs={'class': 'form-control select2'}),
            'file': forms.FileInput(attrs={'class': 'form-control'}),
            'related_model': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'e.g. sale, product, invoice (optional)',
            }),
            'related_id': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Record ID (optional)',
            }),
        }

    def clean_document_number(self):
        number = self.cleaned_data.get('document_number', '').strip()
        if not number:
            number = f"DOC{uuid.uuid4().hex[:8].upper()}"
        return number

    def clean_file(self):
        file = self.cleaned_data.get('file')
        if file and file.size > 25 * 1024 * 1024:
            raise forms.ValidationError('File size must be 25 MB or less.')
        return file

    def clean(self):
        cleaned = super().clean()
        visibility = cleaned.get('visibility')
        if visibility == 'roles' and not cleaned.get('visible_roles'):
            self.add_error('visible_roles', 'Select at least one role.')
        if visibility == 'users' and not cleaned.get('visible_users'):
            self.add_error('visible_users', 'Select at least one user.')
        return cleaned

    def save(self, commit=True):
        document = super().save(commit=False)
        visibility = self.cleaned_data.get('visibility')
        document.visibility = visibility
        if commit:
            document.save()
            if visibility == 'roles':
                chosen = self.cleaned_data.get('visible_roles') or []
                document.visibility_roles.all().delete()
                DocumentRole.objects.bulk_create(
                    [DocumentRole(document=document, role=role) for role in chosen]
                )
            elif visibility == 'users':
                document.visible_to_users.set(self.cleaned_data.get('visible_users') or [])
                document.visibility_roles.all().delete()
            else:
                document.visibility_roles.all().delete()
                document.visible_to_users.clear()
        return document


class CompanyForm(forms.ModelForm):
    """Company information form"""
    class Meta:
        model = Company
        fields = [
            'name', 'p_o_box', 'legal_name', 'tax_id', 'registration_no',
            'email', 'phone', 'mobile', 'website',
            'address', 'city', 'state', 'postal_code', 'country',
            'location',
            'logo', 'favicon',
            'primary_color', 'color_changes_remaining',
            'currency', 'currency_symbol',
            'invoice_prefix', 'invoice_footer_text',
            'enable_prescription', 'enable_email_notifications',
        ]
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control'}),
            'p_o_box': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. P.O.BOX 1719'}),
            'legal_name': forms.TextInput(attrs={'class': 'form-control'}),
            'tax_id': forms.TextInput(attrs={'class': 'form-control'}),
            'registration_no': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
            'phone': forms.TextInput(attrs={'class': 'form-control'}),
            'mobile': forms.TextInput(attrs={'class': 'form-control'}),
            'website': forms.URLInput(attrs={'class': 'form-control'}),
            'address': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
            'city': forms.TextInput(attrs={'class': 'form-control'}),
            'state': forms.TextInput(attrs={'class': 'form-control'}),
            'postal_code': forms.TextInput(attrs={'class': 'form-control'}),
            'country': forms.TextInput(attrs={'class': 'form-control'}),
            'location': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'e.g. Kariakoo, Dar es salaam, Tanzania'}),
            'logo': forms.FileInput(attrs={'class': 'form-control'}),
            'favicon': forms.FileInput(attrs={'class': 'form-control'}),
            'primary_color': forms.TextInput(attrs={'class': 'form-control', 'type': 'color'}),
            'color_changes_remaining': forms.NumberInput(attrs={'class': 'form-control', 'readonly': True}),
            'currency': forms.TextInput(attrs={'class': 'form-control'}),
            'currency_symbol': forms.TextInput(attrs={'class': 'form-control'}),
            'invoice_prefix': forms.TextInput(attrs={'class': 'form-control'}),
            'invoice_footer_text': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'enable_prescription': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'enable_email_notifications': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def clean_primary_color(self):
        color = self.cleaned_data.get('primary_color')
        if self.instance.pk and self.instance.color_changes_remaining <= 0:
            if color != self.instance.primary_color:
                raise forms.ValidationError(
                    'You have used all 5 allowed color changes. Cannot change color anymore.'
                )
        return color

    def save(self, commit=True):
        instance = super().save(commit=False)
        if self.instance.pk and self.instance.color_changes_remaining > 0:
            new_color = self.cleaned_data.get('primary_color')
            if new_color and new_color != self.instance.primary_color:
                instance.color_changes_remaining = self.instance.color_changes_remaining - 1
        if commit:
            instance.save()
        return instance

class SystemSettingForm(forms.ModelForm):
    """System setting form"""
    class Meta:
        model = SystemSetting
        fields = ['setting_key', 'setting_value', 'description']
        widgets = {
            'setting_key': forms.TextInput(attrs={'class': 'form-control'}),
            'setting_value': forms.TextInput(attrs={'class': 'form-control'}),
            'description': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
        }


class CompanyManageForm(forms.ModelForm):
    """Create/edit form for company accounts (multi-tenant companies list)."""
    class Meta:
        model = Company
        fields = [
            'name', 'legal_name', 'tax_id', 'email', 'phone',
            'address', 'city', 'country',
            'currency', 'currency_symbol', 'invoice_prefix',
            'is_active',
        ]
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Company name'}),
            'legal_name': forms.TextInput(attrs={'class': 'form-control'}),
            'tax_id': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
            'phone': forms.TextInput(attrs={'class': 'form-control'}),
            'address': forms.Textarea(attrs={'class': 'form-control', 'rows': 2}),
            'city': forms.TextInput(attrs={'class': 'form-control'}),
            'country': forms.TextInput(attrs={'class': 'form-control'}),
            'currency': forms.TextInput(attrs={'class': 'form-control'}),
            'currency_symbol': forms.TextInput(attrs={'class': 'form-control'}),
            'invoice_prefix': forms.TextInput(attrs={'class': 'form-control'}),
            'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }


from django.forms.models import BaseInlineFormSet


class TenantInlineFormSet(BaseInlineFormSet):
    """Inline formset that copies the parent object's company onto new rows.

    Needed because admin runs on the exempt ``/dev/`` path, so there is no
    active company for TenantModel.save() to fall back to.
    """

    def save_new(self, form, commit=True):
        obj = super().save_new(form, commit=False)
        if obj.company_id is None and getattr(self.instance, 'company_id', None):
            obj.company_id = self.instance.company_id
        if commit:
            obj.save()
        return obj
