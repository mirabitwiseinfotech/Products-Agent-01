import { useEffect, useRef } from "react";
import { Card } from "@shopify/polaris";

const reducedMotion = () =>
  typeof window !== "undefined" &&
  window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

// Polaris Card with a fade-up entrance and a small hover lift.
// No CSS: uses the Web Animations API. Pass delay (ms) to stagger cards.
export default function AnimatedCard({ children, delay = 0, hover = true, ...cardProps }) {
  const ref = useRef(null);
  const lift = useRef(null);

  useEffect(() => {
    const el = ref.current;
    if (!el || !el.animate || reducedMotion()) return undefined;
    const a = el.animate(
      [
        { opacity: 0, transform: "translateY(8px)" },
        { opacity: 1, transform: "translateY(0)" },
      ],
      { duration: 360, delay, easing: "ease-out", fill: "backwards" },
    );
    return () => a.cancel();
  }, [delay]);

  const onEnter = () => {
    const el = ref.current;
    if (!hover || !el || !el.animate || reducedMotion()) return;
    lift.current?.cancel();
    lift.current = el.animate(
      [{ transform: "translateY(0)" }, { transform: "translateY(-3px)" }],
      { duration: 160, easing: "ease-out", fill: "forwards" },
    );
  };
  const onLeave = () => lift.current?.reverse();

  return (
    <div ref={ref} onMouseEnter={onEnter} onMouseLeave={onLeave}>
      <Card {...cardProps}>{children}</Card>
    </div>
  );
}