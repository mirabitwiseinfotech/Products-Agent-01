import { redirect } from "react-router";

// App entry: send everyone straight to the live dashboard (keeps shop/host params).
export const loader = async ({ request }) => {
  const url = new URL(request.url);
  throw redirect(`/app/dashboard${url.search}`);
};

export default function Index() {
  return null;
}
