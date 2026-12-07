import re

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.contact.email_service import send_contact_request

router = APIRouter(prefix="/contact", tags=["contact"])

EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class ContactRequest(BaseModel):
    shop: str = ""
    name: str = ""
    email: str
    subject: str
    message: str


# A normal "def" (not async) is fine: FastAPI runs it in a thread,
# so the slow email sending does not block other requests.
@router.post("/send")
def send_contact(data: ContactRequest):
    if not EMAIL_PATTERN.match(data.email.strip()):
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    if not data.subject.strip() or not data.message.strip():
        raise HTTPException(status_code=400, detail="Subject and message are required.")
    if len(data.message) > 5000:
        raise HTTPException(status_code=400, detail="Message is too long.")

    try:
        send_contact_request(
            shop=data.shop,
            name=data.name,
            email=data.email.strip(),
            subject=data.subject,
            message=data.message.strip(),
        )
    except Exception as error:
        print("Contact email failed:", error)
        raise HTTPException(status_code=500, detail="Could not send the email. Please try again.")

    return {"ok": True}