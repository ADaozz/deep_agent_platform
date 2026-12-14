import React, { Suspense } from "react";

import { WorkspaceApp } from "@/components/chat/WorkspaceApp";

export default function WorkspaceLayout({ children }: { children: React.ReactNode }) {
  return (
    <Suspense fallback={null}>
      <WorkspaceApp />
      {children}
    </Suspense>
  );
}
