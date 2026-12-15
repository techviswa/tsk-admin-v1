import * as React from "react"

import { cn } from "@/lib/utils"

// Copies each column heading onto its cells (data-label) so that, on a phone, rows can be shown as
// labelled cards (see .stack-on-mobile in index.css). Cells spanning several columns get no label.
export function labelCells(table) {
  if (!table) return;
  const headings = Array.from(table.querySelectorAll(':scope > thead > tr:last-child > th')).map(th => th.textContent.trim());
  table.querySelectorAll(':scope > tbody > tr').forEach(row => {
    let column = 0;
    Array.from(row.children).forEach(cell => {
      const span = Number(cell.getAttribute('colspan') || 1);
      const label = span === 1 ? headings[column] || '' : '';
      if (cell.getAttribute('data-label') !== label) cell.setAttribute('data-label', label);
      column += span;
    });
  });
}

const Table = React.forwardRef(({ className, stackOnMobile = true, ...props }, ref) => {
  const inner = React.useRef(null);
  const setRef = React.useCallback(node => {
    inner.current = node;
    if (typeof ref === 'function') ref(node); else if (ref) ref.current = node;
  }, [ref]);
  React.useEffect(() => {
    const table = inner.current;
    if (!table || !stackOnMobile || typeof MutationObserver === 'undefined') return undefined;
    labelCells(table);
    const observer = new MutationObserver(() => labelCells(table));
    observer.observe(table, { childList: true, subtree: true, characterData: true });
    return () => observer.disconnect();
  }, [stackOnMobile]);
  return (
    <div className="relative w-full overflow-auto">
      <table
        ref={setRef}
        className={cn("w-full caption-bottom text-sm", stackOnMobile && "stack-on-mobile", className)}
        {...props} />
    </div>
  );
})
Table.displayName = "Table"

const TableHeader = React.forwardRef(({ className, ...props }, ref) => (
  <thead ref={ref} className={cn("[&_tr]:border-b", className)} {...props} />
))
TableHeader.displayName = "TableHeader"

const TableBody = React.forwardRef(({ className, ...props }, ref) => (
  <tbody
    ref={ref}
    className={cn("[&_tr:last-child]:border-0", className)}
    {...props} />
))
TableBody.displayName = "TableBody"

const TableFooter = React.forwardRef(({ className, ...props }, ref) => (
  <tfoot
    ref={ref}
    className={cn("border-t bg-muted/50 font-medium [&>tr]:last:border-b-0", className)}
    {...props} />
))
TableFooter.displayName = "TableFooter"

const TableRow = React.forwardRef(({ className, ...props }, ref) => (
  <tr
    ref={ref}
    className={cn(
      "border-b transition-colors hover:bg-muted/50 data-[state=selected]:bg-muted",
      className
    )}
    {...props} />
))
TableRow.displayName = "TableRow"

const TableHead = React.forwardRef(({ className, ...props }, ref) => (
  <th
    ref={ref}
    className={cn(
      "h-10 px-2 text-left align-middle font-medium text-muted-foreground [&:has([role=checkbox])]:pr-0 [&>[role=checkbox]]:translate-y-[2px]",
      className
    )}
    {...props} />
))
TableHead.displayName = "TableHead"

const TableCell = React.forwardRef(({ className, ...props }, ref) => (
  <td
    ref={ref}
    className={cn(
      "p-2 align-middle [&:has([role=checkbox])]:pr-0 [&>[role=checkbox]]:translate-y-[2px]",
      className
    )}
    {...props} />
))
TableCell.displayName = "TableCell"

const TableCaption = React.forwardRef(({ className, ...props }, ref) => (
  <caption
    ref={ref}
    className={cn("mt-4 text-sm text-muted-foreground", className)}
    {...props} />
))
TableCaption.displayName = "TableCaption"

// Grey placeholder rows shown while a table loads, so the page keeps its shape.
function TableSkeletonRows({ columns = 4, rows = 5 }) {
  return Array.from({ length: rows }, (_, row) => (
    <tr key={row} className="border-b" aria-hidden="true" data-skeleton="">
      {Array.from({ length: columns }, (_, column) => (
        <td key={column} className="p-4"><div className="h-4 rounded bg-zinc-200/80 animate-pulse" style={{ width: `${55 + ((row * 7 + column * 13) % 40)}%` }} /></td>
      ))}
    </tr>
  ));
}

export {
  TableSkeletonRows,
  Table,
  TableHeader,
  TableBody,
  TableFooter,
  TableHead,
  TableRow,
  TableCell,
  TableCaption,
}
