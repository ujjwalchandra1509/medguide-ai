"""Request scoped dependencies for authenticated data access."""

from __future__ import annotations

from fastapi import Request


def get_user_database(request: Request):
    from app.supabase_database import SupabaseDatabase

    return SupabaseDatabase(request.state.user)
