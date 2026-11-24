"""Expense categories and tax categories."""

from __future__ import annotations

from fastapi import APIRouter

from accounting.api.common import (
    _category_error,
    _connection,
    _tax_error,
)
from accounting.api.schemas import (
    CategoryRequest,
    TaxCategoryCreate,
    TaxCategoryRename,
)
from accounting.categories import (
    CategoryError,
    add_starter_categories,
    create_category,
    deactivate_category,
    list_categories,
    rename_category,
)
from accounting.tax import (
    TaxCategoryError,
    create_tax_category,
    deactivate_tax_category,
    list_tax_categories,
    rename_tax_category,
)

router = APIRouter()


@router.get("/scopes/{scope_id}/categories")
def get_categories(scope_id: str) -> list[dict]:
    try:
        with _connection() as connection:
            return list_categories(connection, scope_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.post("/scopes/{scope_id}/categories", status_code=201)
def add_category(scope_id: str, request: CategoryRequest) -> dict:
    try:
        with _connection() as connection:
            return create_category(connection, scope_id, request.name)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.post("/scopes/{scope_id}/categories/starter")
def add_starter(scope_id: str) -> dict:
    try:
        with _connection() as connection:
            return add_starter_categories(connection, scope_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.patch("/scopes/{scope_id}/categories/{category_id}")
def edit_category(scope_id: str, category_id: str, request: CategoryRequest) -> dict:
    try:
        with _connection() as connection:
            return rename_category(connection, scope_id, category_id, request.name)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.post("/scopes/{scope_id}/categories/{category_id}/deactivate")
def retire_category(scope_id: str, category_id: str) -> dict:
    try:
        with _connection() as connection:
            return deactivate_category(connection, scope_id, category_id)
    except CategoryError as exc:
        raise _category_error(exc) from exc


@router.get("/scopes/{scope_id}/tax-categories")
def get_tax_categories(scope_id: str) -> list[dict]:
    try:
        with _connection() as connection:
            return list_tax_categories(connection, scope_id)
    except TaxCategoryError as exc:
        raise _tax_error(exc) from exc


@router.post("/scopes/{scope_id}/tax-categories", status_code=201)
def add_tax_category(scope_id: str, request: TaxCategoryCreate) -> dict:
    try:
        with _connection() as connection:
            return create_tax_category(connection, scope_id, request.name, request.treatment, request.rate_bp)
    except TaxCategoryError as exc:
        raise _tax_error(exc) from exc


@router.patch("/scopes/{scope_id}/tax-categories/{tax_id}")
def edit_tax_category(scope_id: str, tax_id: str, request: TaxCategoryRename) -> dict:
    try:
        with _connection() as connection:
            return rename_tax_category(connection, scope_id, tax_id, request.name)
    except TaxCategoryError as exc:
        raise _tax_error(exc) from exc


@router.post("/scopes/{scope_id}/tax-categories/{tax_id}/deactivate")
def retire_tax_category(scope_id: str, tax_id: str) -> dict:
    try:
        with _connection() as connection:
            return deactivate_tax_category(connection, scope_id, tax_id)
    except TaxCategoryError as exc:
        raise _tax_error(exc) from exc
