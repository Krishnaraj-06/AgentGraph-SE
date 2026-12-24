import { cn } from "@/lib/utils";
import { AlertCircle, Info, CheckCircle2, AlertTriangle } from "lucide-react";

type Variant = "info" | "success" | "warning" | "error";

const config: Record<Variant, { icon: React.ElementType; classes: string }> = {
  info: { icon: Info, classes: "bg-[#1a48ba]/8 border-[#1a48ba]/25 text-[#173c99] dark:bg-[#5482f4]/12 dark:border-[#5482f4]/30 dark:text-[#c0d1fd]" },
  success: { icon: CheckCircle2, classes: "bg-[#166534]/8 border-[#166534]/25 text-[#166534] dark:bg-[#2ea86f]/12 dark:border-[#2ea86f]/30 dark:text-[#a7f3d0]" },
  warning: { icon: AlertTriangle, classes: "bg-[#b4690e]/8 border-[#b4690e]/25 text-[#92540a] dark:bg-[#e09a3e]/12 dark:border-[#e09a3e]/30 dark:text-[#fde68a]" },
  error: { icon: AlertCircle, classes: "bg-[#b8432f]/8 border-[#b8432f]/25 text-[#9a3423] dark:bg-[#e36d56]/12 dark:border-[#e36d56]/30 dark:text-[#fecaca]" },
};

interface AlertProps {
  variant?: Variant;
  title?: string;
  children: React.ReactNode;
  className?: string;
}

export function Alert({ variant = "info", title, children, className }: AlertProps) {
  const { icon: Icon, classes } = config[variant];
  return (
    <div className={cn("flex gap-3 rounded-lg border p-4 text-sm", classes, className)}>
      <Icon className="h-4 w-4 mt-0.5 shrink-0" />
      <div>
        {title && <p className="font-medium mb-1">{title}</p>}
        <div>{children}</div>
      </div>
    </div>
  );
}
