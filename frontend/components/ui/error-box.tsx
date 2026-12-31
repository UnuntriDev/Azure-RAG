import { AlertCircle } from "lucide-react"

/** Shown in place of content that could not be loaded. */
function ErrorBox({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-2 rounded-lg border border-destructive/40 p-4 text-sm text-destructive">
      <AlertCircle className="size-4 shrink-0" />
      {children}
    </div>
  )
}

export { ErrorBox }
