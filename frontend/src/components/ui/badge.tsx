import { cn } from "@/lib/utils";
import { cva, type VariantProps } from "class-variance-authority";

const badgeVariants = cva(
  "inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium transition-colors",
  {
    variants: {
      variant: {
        default: "bg-primary/10 text-primary",
        secondary: "bg-secondary text-secondary-foreground",
        success: "bg-[#166534]/12 text-[#166534] dark:bg-[#2ea86f]/15 dark:text-[#6ee7b7]",
        warning: "bg-[#b4690e]/12 text-[#b4690e] dark:bg-[#e09a3e]/15 dark:text-[#fcd34d]",
        destructive: "bg-[#b8432f]/12 text-[#b8432f] dark:bg-[#e36d56]/15 dark:text-[#fca5a5]",
        outline: "border border-border text-foreground",
      },
    },
    defaultVariants: { variant: "default" },
  }
);

interface BadgeProps
  extends React.HTMLAttributes<HTMLSpanElement>,
    VariantProps<typeof badgeVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ variant }), className)} {...props} />;
}
