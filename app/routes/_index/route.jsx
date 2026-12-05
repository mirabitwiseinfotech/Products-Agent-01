import { redirect, Form, useActionData, useLoaderData } from "react-router";
import {
  AppProvider,
  BlockStack,
  Box,
  InlineStack,
  useBreakpoints,
} from "@shopify/polaris";
import polarisStyles from "@shopify/polaris/build/esm/styles.css?url";
import enTranslations from "@shopify/polaris/locales/en.json";
import { login } from "../../shopify.server";
import { loginErrorMessage } from "./error.server";

export const links = () => [{ rel: "stylesheet", href: polarisStyles }];

export const loader = async ({ request }) => {
  const url = new URL(request.url);

  if (url.searchParams.get("shop")) {
    throw redirect(`/app?${url.searchParams.toString()}`);
  }

  return { showForm: Boolean(login) };
};

export const action = async ({ request }) => {
  const errors = loginErrorMessage(await login(request));

  return { errors };
};

const features = [0, 1, 2];

function Features() {
  const { mdUp } = useBreakpoints();
  const items = features.map((i) => (
    <Box key={i} maxWidth="320px" paddingBlockEnd={mdUp ? "0" : "400"}>
      <div style={{ textAlign: "left" }}>
        <strong>Product feature</strong>. Some detail about your feature and
        its benefit to your customer.
      </div>
    </Box>
  ));
  return (
    <Box paddingBlockStart="1200">
      {mdUp ? (
        <InlineStack gap="800" wrap={false} align="start">
          {items}
        </InlineStack>
      ) : (
        <div>{items}</div>
      )}
    </Box>
  );
}

function PageContent({ showForm, errors }) {
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        height: "100%",
        width: "100%",
        textAlign: "center",
      }}
    >
      <Box padding="400">
        <BlockStack gap="800">
          <div>
            <h1 style={{ padding: 0, margin: 0 }}>
              A short heading about [your app]
            </h1>
            <Box paddingBlockEnd="800">
              <p style={{ padding: 0, margin: 0, fontSize: "1.2rem" }}>
                A tagline about [your app] that describes your value
                proposition.
              </p>
            </Box>
          </div>
          {showForm && (
            <Form method="post">
              <InlineStack gap="400" blockAlign="center" align="start" wrap={false}>
                <label style={{ textAlign: "left", maxWidth: "20rem" }}>
                  <BlockStack gap="100">
                    <span>Shop domain</span>
                    <input type="text" name="shop" style={{ padding: "0.4rem" }} />
                    <span>{errors?.shop ?? "e.g: my-shop-domain.myshopify.com"}</span>
                  </BlockStack>
                </label>
                <button type="submit" style={{ padding: "0.4rem" }}>
                  Log in
                </button>
              </InlineStack>
            </Form>
          )}
          <Features />
        </BlockStack>
      </Box>
    </div>
  );
}

export default function App() {
  const { showForm } = useLoaderData();
  const actionData = useActionData();
  const errors = actionData?.errors;

  return (
    <AppProvider i18n={enTranslations}>
      <PageContent showForm={showForm} errors={errors} />
    </AppProvider>
  );
}