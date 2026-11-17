
import os
import re
import json
import urllib.parse
import urllib.request
import urllib.error
from pathlib import Path

# Project .env file
ENV_FILE = Path(__file__).resolve().parent / ".env"


def read_env():
    """Read values from the project's .env file."""
    if not ENV_FILE.exists():
        raise FileNotFoundError(".env file not found in project folder.")

    values = {}

    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()

        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        values[key.strip()] = value

    return values


def update_env_token(token):
    """Save the newly generated token in .env."""
    content = ENV_FILE.read_text(encoding="utf-8")

    new_line = f"SHOPIFY_ADMIN_ACCESS_TOKEN={token}"

    pattern = r"(?m)^\s*SHOPIFY_ADMIN_ACCESS_TOKEN\s*=.*$"

    if re.search(pattern, content):
        content = re.sub(pattern, new_line, content)
    else:
        content = content.rstrip() + "\n" + new_line + "\n"

    ENV_FILE.write_text(content, encoding="utf-8")


def generate_token():
    print("\nShopify Access Token Generator")
    print("-" * 40)

    env = read_env()

    store = env.get("SHOPIFY_STORE_DOMAIN", "").strip()
    client_id = env.get("SHOPIFY_CLIENT_ID", "").strip()
    client_secret = env.get("SHOPIFY_CLIENT_SECRET", "").strip()

    if not store or not client_id or not client_secret:
        raise ValueError(
            "Missing SHOPIFY_STORE_DOMAIN, SHOPIFY_CLIENT_ID "
            "or SHOPIFY_CLIENT_SECRET in .env"
        )

    store = store.replace("https://", "").replace("http://", "").rstrip("/")

    if not store.endswith(".myshopify.com"):
        raise ValueError("Invalid Shopify store domain.")

    url = f"https://{store}/admin/oauth/access_token"

    form_data = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret,
    }).encode("utf-8")

    request = urllib.request.Request(
        url,
        data=form_data,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))

        token = result.get("access_token")
        expires_in = result.get("expires_in")
        scopes = result.get("scope", "")

        if not token:
            raise RuntimeError("Shopify did not return an access token.")

        update_env_token(token)

        print("\nSUCCESS: Shopify access token generated!")
        print("Token saved in .env successfully.")
        print(f"Token: {token[:8]}...{token[-4:]}")
        print(f"Expires in: {expires_in} seconds")
        print(f"Granted scopes: {scopes or 'Not returned'}")

    except urllib.error.HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        print(f"\nShopify returned HTTP {error.code}.")

        try:
            data = json.loads(details)
            print("Error:", data.get("error", data))
            print("Description:", data.get("error_description", ""))
        except json.JSONDecodeError:
            print(details[:1500])

        print("\nToken was not updated.")

    except urllib.error.URLError as error:
        print("\nNetwork error:", error.reason)
        print("Token was not updated.")


if __name__ == "__main__":
    try:
        generate_token()
    except Exception as error:
        print("\nERROR:", error)
