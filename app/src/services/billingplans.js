// SINGLE place to change plans. Edit prices, credits and limits here only.
export const PLANS = [
    { id: "free", name: "Free", price: 0, credits: 200, support: null, features: ["200 credits / month", "About 25 normal answers"] },
    { id: "starter", name: "Starter", price: 40, credits: 10000, support: "Email support", features: ["10,000 credits / month", "About 1,250 normal answers", "Email support"] },
    { id: "growth", name: "Growth", price: 60, credits: 18000, popular: true, support: "Priority support", features: ["18,000 credits / month", "About 2,250 normal answers", "Priority support"] },
    { id: "pro", name: "Pro", price: 90, credits: 30000, support: "Priority support", features: ["30,000 credits / month", "About 3,750 normal answers", "Priority support"] },
];

// Demo credit costs: 1 credit = $0.001 of AI cost
export const CREDITS = { answer: 8, search: 14 };

export const getPlan = (id) => PLANS.find((p) => p.id === id);

// Plans where the merchant can use their own Gemini API key
export const BYO_GEMINI_PLAN_KEYS = ["pro"];
