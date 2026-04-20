import { cn } from "@/lib/utils";

export function Separator({ className }: { className?: string }) {
  return (
    <div className={cn("h-px w-full bg-surface-600", className)} />
  );
}
