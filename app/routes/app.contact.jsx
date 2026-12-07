import { authenticate } from "../shopify.server";

const backendUrl = () =>
    (process.env.PYTHON_BACKEND_URL || "http://127.0.0.1:8000").replace(/\/$/, "");

export const action = async ({ request }) => {
    const { session } = await authenticate.admin(request);
    const form = await request.formData();

    const payload = {
        shop: session.shop,
        name: String(form.get("name") || ""),
        email: String(form.get("email") || ""),
        subject: String(form.get("subject") || ""),
        message: String(form.get("message") || ""),
    };

    const url = `${backendUrl()}/contact/send`;

    try {
        const response = await fetch(url, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
            console.error("Contact API error:", response.status, data);
            return { ok: false, error: data.detail || "Could not send your request." };
        }
        return { ok: true };
    } catch (error) {
        console.error("Contact API not reachable:", url, error);
        return { ok: false, error: "Support service is not reachable. Please try again." };
    }
};