import os
import smtplib
from email.message import EmailMessage

from dotenv import load_dotenv

load_dotenv()

APP_NAME = "Product Growth Agent"


def _one_line(text):
    # Removes line breaks so nobody can inject extra email headers
    return " ".join(str(text).split())


def _send(msg):
    user = os.getenv("SMTP_USER")
    password = os.getenv("SMTP_APP_PASSWORD", "").replace(" ", "")
    if not user or not password:
        raise RuntimeError("SMTP_USER or SMTP_APP_PASSWORD is missing in .env")

    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as server:
        server.login(user, password)
        server.send_message(msg)


def send_contact_request(shop, name, email, subject, message):
    user = os.getenv("SMTP_USER")
    support = os.getenv("SUPPORT_EMAIL", user)

    name = _one_line(name) or "Merchant"
    email = _one_line(email)
    subject = _one_line(subject)
    shop = _one_line(shop)

    # 1) Email to YOU (support inbox)
    to_support = EmailMessage()
    to_support["From"] = f"{APP_NAME} <{user}>"
    to_support["To"] = support
    to_support["Reply-To"] = email  # pressing Reply goes to the merchant
    to_support["Subject"] = f"[{APP_NAME}] {subject} - {shop}"
    to_support.set_content(
        f"New support request\n"
        f"-------------------\n"
        f"Store   : {shop}\n"
        f"Name    : {name}\n"
        f"Email   : {email}\n"
        f"Subject : {subject}\n\n"
        f"Message:\n{message}\n"
    )
    _send(to_support)

    # 2) Confirmation email to the MERCHANT
    to_merchant = EmailMessage()
    to_merchant["From"] = f"{APP_NAME} <{user}>"
    to_merchant["To"] = email
    to_merchant["Subject"] = f"We received your request: {subject}"
    to_merchant.set_content(
        f"Hi {name},\n\n"
        f"Thanks for contacting {APP_NAME}. We received your request and will reply soon.\n\n"
        f"Your message:\n"
        f"Subject: {subject}\n{message}\n\n"
        f"Regards,\n{APP_NAME} Support\n"
    )
    _send(to_merchant)