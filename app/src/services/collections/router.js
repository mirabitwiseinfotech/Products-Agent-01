// One place that decides which router package the Collections page uses.
// Shopify's newer template uses "react-router". If your app imports from "@remix-run/react"
// (check app/routes/app.jsx), change ONLY the line below to: from "@remix-run/react"
export { useLoaderData, useFetcher, useSearchParams, useNavigation, useRevalidator } from "react-router";
