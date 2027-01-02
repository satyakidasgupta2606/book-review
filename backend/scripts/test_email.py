"""Sends one test email with the SMTP_* settings in backend/.env.

Run from the backend folder:   python scripts/test_email.py you@example.com
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
from app.config import SMTP_FROM, SMTP_HOST, SMTP_PORT, SMTP_USER  # noqa: E402
from app.core import mailer  # noqa: E402

to = sys.argv[1] if len(sys.argv) > 1 else ""
if not to:
    sys.exit("Usage: python scripts/test_email.py you@example.com")
print(f"Server {SMTP_HOST}:{SMTP_PORT} · user {SMTP_USER or '(none)'} · from {SMTP_FROM or SMTP_USER}")
if not mailer.is_configured():
    sys.exit("SMTP_HOST / SMTP_USER are empty — check backend/.env.")
try:
    print("Connecting and signing in…")
    server = mailer.connect()
    print("Signed in. Sending…")
    mailer.send(server, to, "Book Review test email", "If you can read this, email from the app works.")
    server.quit()
    print(f"Sent to {to}. If it isn't in the inbox within a minute, look in Junk.")
except Exception as ex:
    print(f"FAILED: {type(ex).__name__}: {ex}")
    sys.exit(1)
