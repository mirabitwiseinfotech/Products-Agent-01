import { useState, useCallback, useEffect } from "react";
import { useFetcher } from "react-router";
import {
    Box,
    Banner,
    BlockStack,
    Divider,
    FormLayout,
    InlineStack,
    Link,
    Modal,
    Text,
    TextField,
} from "@shopify/polaris";

// ---- Change these values if needed -------------------------------------
const APP_NAME = "Product Growth Agent";
const DEVELOPER_NAME = "Bitwise Infotech";
const DEVELOPER_LOCATION = "Rajkot, Gujarat, India";
const SUPPORT_EMAIL = "mira.bitwiseinfotech@gmail.com";
const YEAR = 2026;
// -------------------------------------------------------------------------

const PRIVACY_SECTIONS = [
    {
        title: "1. Introduction",
        paragraphs: [
            `Welcome to ${APP_NAME} ("we", "our", "us"). ${APP_NAME} is a Shopify application that gives merchants an AI agent to improve product titles, descriptions, tags, SEO, collections and product images, and to manage AI usage credits and billing.`,
            "This Privacy Policy explains how we collect, use, store and protect information when you install and use the app with your Shopify store.",
        ],
    },
    {
        title: "2. Information We Collect",
        paragraphs: ["When you install and use the app, we access and process the following through Shopify APIs:"],
        bullets: [
            "Store details: store domain (myshopify.com), shop name, contact email, currency and country.",
            "Authentication data: access tokens issued by Shopify during installation, used only to call Shopify APIs on your behalf.",
            "Catalog data: products, variants, collections, images, tags and SEO fields (title, description, handle) that you ask the agent to read or improve.",
            "Chat and request data: the messages you send to the agent, the proposals it generates, your approvals, and the history/undo records of changes.",
            "Billing and usage data: your selected plan, credits used, number of AI requests, token counts and image generations.",
            "Optional Gemini API key: if you are on the Pro plan and add your own key, it is stored for your store only, shown masked, and can be removed at any time.",
        ],
    },
    {
        title: "3. How We Use Information",
        bullets: [
            "To read and update your products and collections only when you request or approve a change.",
            "To generate AI suggestions (text, SEO, keyword research and images) for your catalog.",
            "To track credits, enforce plan limits and display usage and billing information.",
            "To provide support, fix bugs and improve the reliability of the app.",
            "To comply with Shopify requirements and applicable law.",
        ],
    },
    {
        title: "4. Third-Party Services",
        paragraphs: ["To provide the service, the content needed for a request is sent to the following providers:"],
        bullets: [
            "Shopify (Admin GraphQL/REST APIs and the Billing API) for store data and subscription charges.",
            "Google Gemini for AI text generation (using our key, or your own key on the Pro plan).",
            "Cloudflare (FLUX) for AI product image generation.",
            "Google Ads API / Google autocomplete for SEO keyword research.",
            "MongoDB (including GridFS) for storing app data and generated images before you approve them.",
        ],
    },
    {
        title: "5. Generated Images and Approval",
        paragraphs: [
            "AI-generated images are stored in our database and are not uploaded to your Shopify store until you approve them. No product change is applied to your store without your approval.",
        ],
    },
    {
        title: "6. Data Sharing",
        paragraphs: [
            "We do not sell your data or your customers' data. Data is shared only with the service providers listed above, strictly to deliver the features you use, or when required by law.",
        ],
    },
    {
        title: "7. Data Retention and Deletion",
        paragraphs: [
            "We keep your data while the app is installed. When you uninstall the app, we stop accessing your store, and Shopify's mandatory compliance webhooks (customer data request, customer redact and shop redact) are used to delete or return data as required. You can also email us to request deletion at any time.",
        ],
    },
    {
        title: "8. Security",
        paragraphs: [
            "We use reasonable technical and organizational measures to protect your data, including limiting access tokens and API keys to server-side use. No method of transmission or storage is completely secure, so we cannot guarantee absolute security.",
        ],
    },
    {
        title: "9. Your Rights",
        paragraphs: [
            "Depending on your location (for example GDPR or CCPA), you may have the right to access, correct, export or delete your data. To exercise these rights, contact us using the details below.",
        ],
    },
    {
        title: "10. Changes to This Policy",
        paragraphs: [
            "We may update this policy from time to time. The latest version is always available inside the app.",
        ],
    },
    {
        title: "11. Contact",
        paragraphs: [
            `${DEVELOPER_NAME}, ${DEVELOPER_LOCATION}. Email: ${SUPPORT_EMAIL}`,
        ],
    },
];

const TERMS_SECTIONS = [
    {
        title: "1. Acceptance of Terms",
        paragraphs: [
            `These Terms & Conditions ("Terms") govern your installation and use of ${APP_NAME} (the "App"), developed and operated by ${DEVELOPER_NAME}. By installing or using the App, you ("Merchant") agree to these Terms. If you do not agree, do not install or use the App and uninstall it from your Shopify store.`,
        ],
    },
    {
        title: "2. Description of the Service",
        paragraphs: [`${APP_NAME} is an AI agent for Shopify merchants. The App allows you to:`],
        bullets: [
            "Chat with an AI agent to improve product titles, descriptions, tags and SEO.",
            "Update collection SEO and the products inside collections in bulk, with before/after review, history and undo.",
            "Generate AI product images and review them before they are sent to Shopify.",
            "Use SEO keyword research suggestions and SEO scores.",
            "Choose a monthly plan with AI credits and track credit usage.",
            "On the Pro plan, use your own Gemini API key.",
        ],
    },
    {
        title: "3. Merchant Responsibilities",
        bullets: [
            "You are responsible for reviewing and approving every AI proposal before it is applied to your store.",
            "You must keep your Shopify account and any API key you add secure.",
            "You must have the right to use the products, images and content you process with the App.",
            "You must follow Shopify's terms, applicable laws and the terms of our third-party AI providers.",
        ],
    },
    {
        title: "4. AI-Generated Content",
        paragraphs: [
            "AI output may be inaccurate, incomplete or similar to other content. We do not guarantee any particular SEO ranking, traffic or sales result. You are responsible for checking AI-generated text and images before approving them.",
        ],
    },
    {
        title: "5. Plans, Credits and Billing",
        bullets: [
            "The App offers Free, Starter, Growth and Pro plans, each with a monthly credit allowance.",
            "Paid plans are charged through the Shopify Billing API as recurring monthly subscriptions, and charges appear on your Shopify invoice.",
            "AI requests, searches and image generations consume credits. Credits reset monthly and unused credits do not roll over.",
            "When credits are used up, AI features pause until the next reset or until you upgrade your plan.",
            "Usage with your own Gemini API key (Pro plan) does not consume app credits, but you pay Google directly for that usage.",
            "You can change or cancel your plan at any time from the Billing page. Refunds follow Shopify's billing policies.",
            "A Demo mode may use Shopify test billing, in which case no real payment is made.",
        ],
    },
    {
        title: "6. Acceptable Use",
        paragraphs: [
            "You agree not to misuse the App, including attempting to bypass credit limits, reverse engineer it, overload our systems, or generate unlawful, infringing or harmful content.",
        ],
    },
    {
        title: "7. Intellectual Property",
        paragraphs: [
            `${DEVELOPER_NAME} owns the App, its code and branding. You keep ownership of your store data and the content you approve for your store.`,
        ],
    },
    {
        title: "8. Availability and Changes",
        paragraphs: [
            "We aim for reliable service but do not guarantee uninterrupted availability. The App depends on third-party services (Shopify, Google, Cloudflare), and we may change features, plans or pricing with reasonable notice.",
        ],
    },
    {
        title: "9. Limitation of Liability",
        paragraphs: [
            `The App is provided "as is". To the maximum extent permitted by law, ${DEVELOPER_NAME} is not liable for indirect or consequential losses, lost profits or lost data arising from use of the App, and total liability is limited to the amount you paid in the three months before the claim.`,
        ],
    },
    {
        title: "10. Termination",
        paragraphs: [
            "You may stop using the App at any time by uninstalling it. We may suspend or end access if these Terms are violated.",
        ],
    },
    {
        title: "11. Governing Law",
        paragraphs: [
            `These Terms are governed by the laws of India, with courts at ${DEVELOPER_LOCATION} having jurisdiction.`,
        ],
    },
    {
        title: "12. Contact",
        paragraphs: [`Questions about these Terms: ${SUPPORT_EMAIL}`],
    },
];

function LegalContent({ heading, intro, sections }) {
    return (
        <BlockStack gap="400">
            <BlockStack gap="100">
                <Text as="h2" variant="headingLg">
                    {heading}
                </Text>
                <Text as="p" tone="subdued">
                    {intro}
                </Text>
                <Text as="p" tone="subdued">
                    Last updated: December 2026
                </Text>
            </BlockStack>

            {sections.map((section) => (
                <BlockStack gap="200" key={section.title}>
                    <Text as="h3" variant="headingMd">
                        {section.title}
                    </Text>
                    {(section.paragraphs || []).map((text) => (
                        <Text as="p" key={text}>
                            {text}
                        </Text>
                    ))}
                    {section.bullets ? (
                        <BlockStack gap="100">
                            {section.bullets.map((item) => (
                                <Text as="p" key={item}>
                                    • {item}
                                </Text>
                            ))}
                        </BlockStack>
                    ) : null}
                </BlockStack>
            ))}
        </BlockStack>
    );
}

export default function LegalFooter() {
    const fetcher = useFetcher();
    const [activeModal, setActiveModal] = useState(null); // "privacy" | "terms" | "contact" | null
    const [name, setName] = useState("");
    const [email, setEmail] = useState("");
    const [subject, setSubject] = useState("");
    const [message, setMessage] = useState("");
    const [hideResult, setHideResult] = useState(false);

    const sending = fetcher.state !== "idle";
    const sent = fetcher.data?.ok === true && !hideResult;
    const sendError =
        fetcher.data?.ok === false && !hideResult ? fetcher.data.error : null;

    const closeModal = useCallback(() => setActiveModal(null), []);
    const openPrivacy = useCallback(() => setActiveModal("privacy"), []);
    const openTerms = useCallback(() => setActiveModal("terms"), []);
    const openContact = useCallback(() => {
        setHideResult(true); // hide the old success/error message when reopening
        setActiveModal("contact");
    }, []);

    const emailValid = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim());
    const formValid =
        emailValid && subject.trim().length > 0 && message.trim().length > 0;

    // Clear subject and message after a successful send
    useEffect(() => {
        if (fetcher.data?.ok === true) {
            setSubject("");
            setMessage("");
        }
    }, [fetcher.data]);

    const handleSend = useCallback(() => {
        if (!formValid || sending) return;
        setHideResult(false);
        fetcher.submit(
            { name, email, subject, message },
            { method: "post", action: "/app/contact" },
        );
    }, [formValid, sending, fetcher, name, email, subject, message]);

    return (
        <>
            <Box paddingBlockStart="600" paddingBlockEnd="600">
                <BlockStack gap="300">
                    <Divider />
                    <InlineStack align="center" blockAlign="center" gap="300" wrap>
                        <Text as="span" variant="bodySm" tone="subdued">
                            © {YEAR} {APP_NAME}
                        </Text>
                        <Text as="span" variant="bodySm" tone="subdued">
                            |
                        </Text>
                        <Link onClick={openPrivacy}>Privacy Policy</Link>
                        <Text as="span" variant="bodySm" tone="subdued">
                            |
                        </Text>
                        <Link onClick={openTerms}>Terms &amp; Conditions</Link>
                        <Text as="span" variant="bodySm" tone="subdued">
                            |
                        </Text>
                        <Link onClick={openContact}>Contact</Link>
                    </InlineStack>
                </BlockStack>
            </Box>

            {/* Privacy Policy popup */}
            <Modal
                open={activeModal === "privacy"}
                onClose={closeModal}
                title={`Privacy Policy for ${APP_NAME}`}
                size="large"
                primaryAction={{ content: "Close Policy", onAction: closeModal }}
                secondaryActions={[{ content: "Contact Support", onAction: openContact }]}
            >
                <Modal.Section>
                    <LegalContent
                        heading="Privacy Policy"
                        intro={`How ${APP_NAME} collects, uses, stores and protects merchant data.`}
                        sections={PRIVACY_SECTIONS}
                    />
                </Modal.Section>
            </Modal>

            {/* Terms & Conditions popup */}
            <Modal
                open={activeModal === "terms"}
                onClose={closeModal}
                title={`Terms and Conditions for ${APP_NAME}`}
                size="large"
                primaryAction={{ content: "Close Terms", onAction: closeModal }}
                secondaryActions={[{ content: "Contact Support", onAction: openContact }]}
            >
                <Modal.Section>
                    <LegalContent
                        heading="Terms & Conditions"
                        intro={`Terms governing installation, access to, and use of the ${APP_NAME} Shopify application.`}
                        sections={TERMS_SECTIONS}
                    />
                </Modal.Section>
            </Modal>

            {/* Contact Support popup */}
            <Modal
                open={activeModal === "contact"}
                onClose={closeModal}
                title={`Contact Support — ${APP_NAME}`}
                primaryAction={{
                    content: "Send Support Request",
                    onAction: handleSend,
                    disabled: !formValid,
                    loading: sending,
                }}
                secondaryActions={[{ content: "Close", onAction: closeModal }]}
            >
                <Modal.Section>
                    <BlockStack gap="400">
                        <Text as="p" tone="subdued">
                            We are here to help you with the agent, SEO, collections, images
                            and billing questions.
                        </Text>

                        <Banner tone="info">
                            <BlockStack gap="100">
                                <Text as="p">
                                    <Text as="span" fontWeight="semibold">App:</Text> {APP_NAME}
                                </Text>
                                <Text as="p">
                                    <Text as="span" fontWeight="semibold">Developer:</Text>{" "}
                                    {DEVELOPER_NAME}, {DEVELOPER_LOCATION}
                                </Text>
                                <Text as="p">
                                    <Text as="span" fontWeight="semibold">Support Email:</Text>{" "}
                                    {SUPPORT_EMAIL}
                                </Text>
                            </BlockStack>
                        </Banner>

                        {sent ? (
                            <Banner tone="success" title="Request sent">
                                <p>
                                    Thank you! We received your request and sent a confirmation
                                    to your email. We will reply soon.
                                </p>
                            </Banner>
                        ) : null}

                        {sendError ? (
                            <Banner tone="critical" title="Could not send">
                                <p>{sendError}</p>
                            </Banner>
                        ) : null}

                        <FormLayout>
                            <TextField
                                label="Your Name"
                                value={name}
                                onChange={setName}
                                autoComplete="name"
                            />
                            <TextField
                                label="Contact Email"
                                type="email"
                                value={email}
                                onChange={setEmail}
                                autoComplete="email"
                                requiredIndicator
                                error={
                                    email.length > 0 && !emailValid
                                        ? "Enter a valid email address"
                                        : undefined
                                }
                            />
                            <TextField
                                label="Subject"
                                value={subject}
                                onChange={setSubject}
                                autoComplete="off"
                                placeholder="e.g. Question about billing or credits"
                                requiredIndicator
                            />
                            <TextField
                                label="Message / Issue Description"
                                value={message}
                                onChange={setMessage}
                                multiline={5}
                                autoComplete="off"
                                placeholder="Describe what you need help with in detail..."
                                requiredIndicator
                            />
                        </FormLayout>
                    </BlockStack>
                </Modal.Section>
            </Modal>
        </>
    );
}