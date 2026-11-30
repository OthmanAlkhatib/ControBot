from __future__ import annotations

import logging

from telegram import BotCommand, MenuButtonCommands, Update
from telegram.ext import AIORateLimiter, Application, ApplicationBuilder, ContextTypes

from .backup import BackupService
from .business import BusinessService
from .config import Settings
from .database import Database
from .logging_config import configure_logging
from .notifications import NotificationService
from .scheduler import SchedulerService
from .telegram_ui import TelegramUI

logger = logging.getLogger(__name__)


async def configure_bot_menu(bot, business: BusinessService) -> None:
    """Publish Telegram's command menu immediately after startup."""
    await bot.set_my_commands(
        [
            BotCommand("start", await business.render_text("command.start")),
            BotCommand("help", await business.render_text("command.help")),
            BotCommand("cancel", await business.render_text("command.cancel")),
            BotCommand("admin", await business.render_text("command.admin")),
        ]
    )
    await bot.set_chat_menu_button(menu_button=MenuButtonCommands())


def build_application(settings: Settings) -> Application:
    settings.prepare_directories()
    configure_logging(settings.log_path, settings.log_max_bytes, settings.log_backup_count)

    db = Database(settings.database_path)
    business = BusinessService(db, settings.timezone, settings.super_admin_telegram_id)

    application = (
        ApplicationBuilder()
        .token(settings.bot_token)
        .rate_limiter(AIORateLimiter(max_retries=1))
        .connect_timeout(settings.telegram_connect_timeout)
        .read_timeout(settings.telegram_read_timeout)
        .write_timeout(settings.telegram_write_timeout)
        .build()
    )
    notifications = NotificationService(
        db,
        application.bot,
        settings.super_admin_telegram_id,
        settings.notification_max_retries,
        business.render_text,
    )
    backup = BackupService(db)
    scheduler = SchedulerService(db, business, notifications)
    ui = TelegramUI(db, business, notifications, backup)
    ui.install(application)
    scheduler.install(application)

    async def post_init(app: Application) -> None:
        await db.connect()
        await db.migrate()
        await business.bootstrap()
        await scheduler.recover()
        await ui.recover_member_added_notifications()
        await configure_bot_menu(app.bot, business)
        app.bot_data.update(
            db=db,
            business=business,
            notifications=notifications,
            scheduler=scheduler,
            backup=backup,
        )
        logger.info("ControBot initialized")

    async def post_shutdown(app: Application) -> None:
        await db.close()

    async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        logger.exception("Unhandled Telegram update error", exc_info=context.error)
        if isinstance(update, Update) and update.effective_message:
            try:
                text = await business.render_text("error.generic")
                await update.effective_message.reply_text(text)
            except Exception:
                logger.exception("Failed to send the generic error message")

    application.post_init = post_init
    application.post_shutdown = post_shutdown
    application.add_error_handler(error_handler)
    return application


def main() -> None:
    settings = Settings.from_env()
    application = build_application(settings)
    application.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=False)


if __name__ == "__main__":
    main()
