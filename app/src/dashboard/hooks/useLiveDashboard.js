import { useEffect, useRef, useState } from "react";
import { openSnapshotStream } from "../api/dashboardClient";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/**
 * Keeps one live connection to the Python backend. Reconnects automatically
 * (with a fresh Shopify session token) and never needs a page refresh.
 * status: "connecting" | "live" | "reconnecting"
 */
export function useLiveDashboard({ backendUrl, getToken, range }) {
  const [snapshot, setSnapshot] = useState(null);
  const [status, setStatus] = useState("connecting");
  const [problem, setProblem] = useState(null);
  const tokenRef = useRef(getToken);
  tokenRef.current = getToken;

  useEffect(() => {
    let stopped = false;
    const controller = new AbortController();
    setStatus("connecting");

    (async () => {
      let delay = 1000;
      while (!stopped) {
        try {
          const token = await tokenRef.current();
          await openSnapshotStream({
            backendUrl,
            token,
            range,
            signal: controller.signal,
            onOpen: () => {
              setStatus("live");
              setProblem(null);
              delay = 1000;
            },
            onSnapshot: (s) => {
              setSnapshot(s);
              setProblem(null);
            },
            onProblem: setProblem,
          });
        } catch (err) {
          if (stopped) return;
          setProblem(err.message);
        }
        if (stopped) return;
        setStatus("reconnecting");
        await sleep(delay);
        delay = Math.min(delay * 2, 15000);
      }
    })();

    return () => {
      stopped = true;
      controller.abort();
    };
  }, [backendUrl, range]);

  return { snapshot, status, problem };
}
