"use client";

import { useEffect } from "react";

import { Button } from "@/components/ui/button";

export default function ErrorPage({ error, reset }: { error: Error; reset: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <div role="alert" className="flex min-h-[50vh] flex-col items-center justify-center gap-4">
      <h1 className="text-xl font-semibold">Coś poszło nie tak</h1>
      <p className="text-sm text-muted-foreground">
        Ten widok przestał działać. Twoje dokumenty i rozmowy są bezpieczne.
      </p>
      <Button onClick={reset}>Spróbuj ponownie</Button>
    </div>
  );
}
