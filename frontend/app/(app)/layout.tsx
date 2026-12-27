import { Suspense } from "react";
import Finance from "@/components/finance";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <>
      <Suspense fallback={null}>
        <Finance />
      </Suspense>
      {children}
    </>
  );
}
