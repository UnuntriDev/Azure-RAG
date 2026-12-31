"use client"

import { AlertDialog } from "@base-ui/react/alert-dialog"
import { Trash2 } from "lucide-react"

import { Button } from "@/components/ui/button"
import { DialogClose, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog"

interface DeleteButtonProps {
  label: string
  question: string
  onConfirm: () => void
}

/** Bin button that asks before it deletes. */
function DeleteButton({ label, question, onConfirm }: DeleteButtonProps) {
  return (
    <AlertDialog.Root>
      <AlertDialog.Trigger
        render={
          <Button
            variant="ghost"
            size="icon"
            aria-label={label}
            className="text-muted-foreground hover:text-destructive"
          />
        }
      >
        <Trash2 className="size-4" />
      </AlertDialog.Trigger>
      <DialogContent className="top-1/2 left-1/2 w-[calc(100%-2rem)] max-w-sm -translate-x-1/2 -translate-y-1/2 rounded-2xl border bg-popover p-5">
        <DialogTitle className="text-sm font-semibold break-words text-foreground">
          {question}
        </DialogTitle>
        <DialogDescription className="mt-1 text-sm text-muted-foreground">
          Tej operacji nie można cofnąć.
        </DialogDescription>
        <div className="mt-5 flex justify-end gap-2">
          <DialogClose render={<Button variant="ghost" />}>Anuluj</DialogClose>
          <DialogClose render={<Button variant="destructive" />} onClick={onConfirm}>
            Usuń
          </DialogClose>
        </div>
      </DialogContent>
    </AlertDialog.Root>
  )
}

export { DeleteButton }
