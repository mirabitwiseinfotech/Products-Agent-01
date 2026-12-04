import crypto from "node:crypto";
import { getBillingState } from "./billing.server";
import { BYO_GEMINI_PLAN_KEYS } from "./billingplans";

const READ = `#graphql
  query GeminiKeyRead {
    currentAppInstallation {
      id
      metafield(namespace: "$app", key: "gemini_key") { value }
    }
  }`;

const SET = `#graphql
  mutation SetGeminiKey($metafields: [MetafieldsSetInput!]!) {
    metafieldsSet(metafields: $metafields) {
      userErrors { field message }
    }
  }`;

const DELETE = `#graphql
  mutation DeleteGeminiKey($metafields: [MetafieldIdentifierInput!]!) {
    metafieldsDelete(metafields: $metafields) {
      userErrors { field message }
    }
  }`;

function secretKey() {
  const secret = process.env.GEMINI_KEY_SECRET;
  if (!secret) throw new Error("GEMINI_KEY_SECRET is missing in .env");
  return crypto.createHash("sha256").update(secret).digest();
}

function encrypt(text) {
  const iv = crypto.randomBytes(12);
  const cipher = crypto.createCipheriv("aes-256-gcm", secretKey(), iv);
  const enc = Buffer.concat([cipher.update(text, "utf8"), cipher.final()]);
  const tag = cipher.getAuthTag();
  return [iv, tag, enc].map((b) => b.toString("base64")).join(".");
}

function decrypt(payload) {
  const [iv, tag, enc] = payload.split(".").map((p) => Buffer.from(p, "base64"));
  const decipher = crypto.createDecipheriv("aes-256-gcm", secretKey(), iv);
  decipher.setAuthTag(tag);
  return Buffer.concat([decipher.update(enc), decipher.final()]).toString("utf8");
}

async function readState(admin) {
  const billing = await getBillingState(admin);
  const res = await admin.graphql(READ);
  const { data } = await res.json();
  const inst = data.currentAppInstallation;

  let record = null;
  try {
    record = inst.metafield?.value ? JSON.parse(inst.metafield.value) : null;
  } catch {
    record = null;
  }
  return {
    installationId: inst.id,
    record,
    planKey: billing.plan.key,
    allowed: BYO_GEMINI_PLAN_KEYS.includes(billing.plan.key),
  };
}

export async function validateGeminiKey(key) {
  try {
    const res = await fetch(
      "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1",
      { headers: { "x-goog-api-key": key } },
    );
    if (res.ok) return { ok: true };
    if ([400, 401, 403].includes(res.status)) {
      return { ok: false, error: "Google rejected this key. Check it and try again." };
    }
    return { ok: false, error: `Google returned status ${res.status}. Try again.` };
  } catch {
    return { ok: false, error: "Could not reach Google to check the key." };
  }
}

export async function getGeminiKeyStatus(admin) {
  const s = await readState(admin);
  return {
    allowed: s.allowed,
    planKey: s.planKey,
    hasKey: Boolean(s.record?.enc),
    last4: s.record?.last4 ?? null,
    savedAt: s.record?.savedAt ?? null,
  };
}

export async function saveGeminiKey(admin, rawKey) {
  const key = String(rawKey || "").trim();
  if (key.length < 20 || /\s/.test(key)) return { error: "Enter a valid Gemini API key." };

  const s = await readState(admin);
  if (!s.allowed) return { error: "Using your own Gemini key is available on the Pro plan." };

  const check = await validateGeminiKey(key);
  if (!check.ok) return { error: check.error };

  const value = JSON.stringify({
    enc: encrypt(key),
    last4: key.slice(-4),
    savedAt: new Date().toISOString(),
  });
  const res = await admin.graphql(SET, {
    variables: {
      metafields: [{
        ownerId: s.installationId,
        namespace: "$app",
        key: "gemini_key",
        type: "json",
        value,
      }],
    },
  });
  const { data } = await res.json();
  const errors = data?.metafieldsSet?.userErrors || [];
  if (errors.length) return { error: errors[0].message };
  return { ok: true };
}

export async function removeGeminiKey(admin) {
  const s = await readState(admin);
  const res = await admin.graphql(DELETE, {
    variables: {
      metafields: [{ ownerId: s.installationId, namespace: "$app", key: "gemini_key" }],
    },
  });
  const { data } = await res.json();
  const errors = data?.metafieldsDelete?.userErrors || [];
  if (errors.length) return { error: errors[0].message };
  return { ok: true };
}

// Headers to send to the Python agent. Empty unless the shop is on a plan that
// allows its own key AND has saved one. Empty means the agent uses the built-in key.
export async function getAgentGeminiHeaders(admin) {
  try {
    const s = await readState(admin);
    if (!s.allowed || !s.record?.enc) return {};
    return { "X-Gemini-Api-Key": decrypt(s.record.enc) };
  } catch (err) {
    console.error("[gemini-key] could not load merchant key, using built-in key:", err.message);
    return {};
  }
}