"""One-time Telegram sign-in: docker compose run --rm hub python -m hub.telegram_login"""
import sys

from . import config
from .chat import SESSION


def main():
    if not (config.TELEGRAM_API_ID and config.TELEGRAM_API_HASH):
        sys.exit("Fill in TELEGRAM_API_ID and TELEGRAM_API_HASH in .env first.")
    from telethon.sync import TelegramClient

    client = TelegramClient(str(SESSION), config.TELEGRAM_API_ID, config.TELEGRAM_API_HASH)
    client.start()  # asks for your phone number, the code Telegram sends you, and your 2FA password if set
    print(f"Signed in as {client.get_me().first_name}. Now run: docker compose restart")
    client.disconnect()


if __name__ == "__main__":
    main()
