import { cn } from "@/lib/utils";

type Variant = "success" | "warning" | "danger" | "info" | "neutral";

const variantClasses: Record<Variant, string> = {
  success: "bg-accent-green/15 text-accent-green border-accent-green/30",
  warning: "bg-accent-amber/15 text-accent-amber border-accent-amber/30",
  danger:  "bg-accent-red/15   text-accent-red   border-accent-red/30",
  info:    "bg-accent-blue/15  text-accent-blue  border-accent-blue/30",
  neutral: "bg-slate-700/40    text-slate-400    border-slate-600/40",
};

interface BadgeProps {
  children: React.ReactNode;
  variant?: Variant;
  className?: string;
}

export function Badge({ children, variant = "neutral", className }: BadgeProps) {
  return (
    <span
      className={cn(
        "inline-flex items-center rounded px-1.5 py-0.5 text-[10px] font-mono font-semibold tracking-wider uppercase border",
        variantClasses[variant],
        className
      )}
    >
      {children}
    </span>
  );
}
