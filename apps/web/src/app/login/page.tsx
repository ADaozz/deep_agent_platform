import React, { Suspense } from "react";

import { AuthScreen } from "@/features/auth/AuthScreen";

export default function LoginPage() {
  return (
    <Suspense fallback={null}>
      <AuthScreen />
    </Suspense>
  );
}
