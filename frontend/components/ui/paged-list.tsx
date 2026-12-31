"use client"

import { useInfiniteQuery } from "@tanstack/react-query"
import { Loader2 } from "lucide-react"

import { Button } from "@/components/ui/button"
import type { CursorPage } from "@/types/api"

interface PagedListOptions<T> {
  enabled?: boolean
  /** Refetch every 2s while any loaded item matches. */
  pollWhile?: (item: T) => boolean
}

/** Cursor-paginated list; `data` holds the items of every page loaded so far. */
function usePagedList<T>(
  queryKey: string[],
  fetchPage: (cursor: string | null) => Promise<CursorPage<T>>,
  { enabled, pollWhile }: PagedListOptions<T> = {},
) {
  return useInfiniteQuery({
    queryKey,
    queryFn: ({ pageParam }) => fetchPage(pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor,
    select: (data) => data.pages.flatMap((page) => page.items),
    enabled,
    refetchInterval: (query) =>
      pollWhile && query.state.data?.pages.some((page) => page.items.some(pollWhile))
        ? 2000
        : false,
  })
}

interface LoadMoreButtonProps {
  hasNextPage: boolean
  isFetchingNextPage: boolean
  isFetchNextPageError: boolean
  fetchNextPage: () => unknown
}

function LoadMoreButton({
  hasNextPage,
  isFetchingNextPage,
  isFetchNextPageError,
  fetchNextPage,
}: LoadMoreButtonProps) {
  if (!hasNextPage) return null
  return (
    <div className="mt-3 flex flex-col items-center gap-2">
      {isFetchNextPageError && (
        <p role="alert" className="text-sm text-destructive">
          Nie udało się wczytać kolejnych pozycji.
        </p>
      )}
      <Button
        variant="ghost"
        disabled={isFetchingNextPage}
        focusableWhenDisabled
        onClick={() => fetchNextPage()}
      >
        {isFetchingNextPage && <Loader2 className="animate-spin" />}
        Pokaż więcej
      </Button>
    </div>
  )
}

export { LoadMoreButton, usePagedList }
