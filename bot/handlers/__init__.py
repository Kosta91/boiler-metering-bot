from aiogram import Router

from . import accounting, admin, common, loads, manage, premises, schedule, stats, stock


def build_router() -> Router:
    """Root router; the order matters: common holds the catch-all fallbacks."""
    root = Router(name="root")
    root.include_routers(
        manage.menu_router,
        manage.router,
        admin.router,
        accounting.router,
        premises.router,
        stock.router,
        stats.router,
        schedule.router,
        loads.router,
        common.router,
    )
    return root
