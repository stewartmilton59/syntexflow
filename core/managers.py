"""Tenant-aware model base class and managers.

CompanyManager attaches CompanyQuery/CompanyQuerySet to a model.  The
company filter is *not* applied when the queryset is built - it is injected
when the SQL is compiled (CompanyQuery.get_compiler).  This means querysets
captured at import time (e.g. ModelForm choice fields) are still correctly
scoped per request, while management commands, backups and migrations that
run without an active company keep working unscoped.
"""
from django.core.exceptions import FieldDoesNotExist
from django.db import models
from django.db.models import Q
from django.db.models.query import QuerySet
from django.db.models.sql import Query
from django.db.models.sql.subqueries import DeleteQuery, UpdateQuery

from core.company_context import get_active_company_id


def _model_has_company_field(model):
    if model is None:
        return False
    try:
        model._meta.get_field('company')
    except FieldDoesNotExist:
        return False
    return True


class CompanyQuery(Query):
    """Query that adds ``company_id = <active company>`` at compile time."""

    def get_compiler(self, using=None, connection=None, elide_empty=True):
        company_id = get_active_company_id()
        if company_id is not None and _model_has_company_field(self.model):
            # Build the compiler from a filtered *clone* so the query object
            # itself is never mutated (querysets may be shared across
            # requests/companies).  Calling Query.get_compiler explicitly
            # avoids recursing back into this override.
            query = self.clone()
            query.add_q(Q(company_id=company_id))
            return Query.get_compiler(query, using, connection, elide_empty)
        return super().get_compiler(using, connection, elide_empty)

    def chain(self, klass=None):
        # QuerySet.update() rebinds the query class to UpdateQuery; keep the
        # late-binding behaviour by chaining to our specialised subclass.
        if klass is UpdateQuery:
            klass = CompanyUpdateQuery
        elif klass is DeleteQuery:
            klass = CompanyDeleteQuery
        return super().chain(klass)


class CompanyUpdateQuery(UpdateQuery, CompanyQuery):
    pass


class CompanyDeleteQuery(DeleteQuery, CompanyQuery):
    pass


class CompanyQuerySet(QuerySet):
    """QuerySet that starts from a CompanyQuery.

    Django 6.x no longer honours a ``query_class`` attribute, so the query
    must be injected directly in __init__.
    """

    def __init__(self, model=None, query=None, using=None, hints=None):
        if query is None:
            query = CompanyQuery(model)
        super().__init__(model=model, query=query, using=using, hints=hints)


class CompanyManager(models.Manager):
    """Manager whose querysets are auto-scoped to the active company."""

    def get_queryset(self):
        return CompanyQuerySet(self.model, using=self._db)


class TenantModel(models.Model):
    """Abstract base for models that belong to a company.

    Subclasses inherit the ``company`` foreign key, the scoped default
    manager and automatic company assignment on save/full_clean.
    """

    company = models.ForeignKey(
        'core.Company',
        on_delete=models.CASCADE,
        related_name='+',
    )
    objects = CompanyManager()

    class Meta:
        abstract = True

    # Models whose rows may legitimately have no company (e.g. logs written
    # outside a request) set this to True to skip the save() guard.
    allow_missing_company = False

    def _assign_company(self):
        if self.company_id is None:
            company_id = get_active_company_id()
            if company_id is not None:
                self.company_id = company_id
        return self.company_id

    def full_clean(self, *args, **kwargs):
        self._assign_company()
        return super().full_clean(*args, **kwargs)

    def save(self, *args, **kwargs):
        was_unassigned = self.company_id is None
        company_id = self._assign_company()
        if company_id is None and not self.allow_missing_company:
            raise ValueError(
                f"Cannot save {self.__class__.__name__} without a company. "
                "Ensure the CompanyMiddleware is active (the request has no "
                "active company) or pass company= explicitly."
            )
        if was_unassigned and company_id is not None:
            update_fields = kwargs.get('update_fields')
            if update_fields is not None and 'company' not in update_fields:
                kwargs['update_fields'] = [*update_fields, 'company']
        super().save(*args, **kwargs)
