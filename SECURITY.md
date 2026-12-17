# Security

Never commit `.env`, bot tokens, queue keys, wake databases, or message logs.
Rotate Discord bot token and queue key if host or `.env` is exposed.
Expose `/queue` only over HTTPS/private network with queue key. `/wake` leaks only boolean/count/version.
