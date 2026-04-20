"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";

export function Providers({ children }: { children: React.ReactNode }) {
  // Create QueryClient once per browser session.
  // useState ensures we don't recreate on each render.
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            // Don't retry on 4xx — only on network errors
            retry: (failureCount, error) => {
              if (error instanceof Error && error.message.startsWith("4")) return false;
              return failureCount < 2;
            },
            // Keep data in cache for 5 minutes after last use
            gcTime: 5 * 60_000,
          },
        },
      })
  );

  return (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
}
