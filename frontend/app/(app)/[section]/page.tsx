export const dynamicParams = false;

export function generateStaticParams() {
  return [
    "imports",
    "insights",
    "transactions",
    "accounts",
    "categories",
    "budgets",
    "goals",
    "recurring",
    "members",
    "workspaces",
    "services",
    "assistant",
    "inbox",
    "settings",
    "ai-settings",
  ].map((section) => ({ section }));
}

export default function Page() {
  return null;
}
