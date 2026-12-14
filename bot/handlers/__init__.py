from aiogram import Router

from . import accounting, admin, common, loads, manage, premises, stats


def build_router() -> Router:
    """Root router; the order matters: common holds the catch-all fallbacks."""
    root = Router(name="root")
    root.include_routers(
        manage.router,
        admin.router,
        accounting.router,
        premises.router,
        stats.router,
        loads.router,
        common.router,
    )
    return root
