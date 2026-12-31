"use client"

import { Dialog as DialogPrimitive } from "@base-ui/react/dialog"

import { cn } from "@/lib/utils"

const Dialog = DialogPrimitive.Root
const DialogClose = DialogPrimitive.Close
const DialogDescription = DialogPrimitive.Description
const DialogTitle = DialogPrimitive.Title

/** Backdrop and popup. Also valid inside an alert dialog, which shares these parts. */
function DialogContent({ className, ...props }: DialogPrimitive.Popup.Props) {
  return (
    <DialogPrimitive.Portal>
      {/* forceRender: a nested dialog has to dim its parent too. */}
      <DialogPrimitive.Backdrop
        forceRender
        className="fixed inset-0 z-50 bg-black/40 backdrop-blur-sm transition-opacity duration-200 data-ending-style:opacity-0 data-starting-style:opacity-0"
      />
      <DialogPrimitive.Popup
        data-slot="dialog-content"
        className={cn("fixed z-50 border-white/10 outline-none", className)}
        {...props}
      />
    </DialogPrimitive.Portal>
  )
}

export { Dialog, DialogClose, DialogContent, DialogDescription, DialogTitle }
