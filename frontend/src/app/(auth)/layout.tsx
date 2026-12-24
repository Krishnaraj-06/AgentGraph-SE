import { ThemeToggle } from "@/components/landing/theme-toggle";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="min-h-screen bg-background relative flex items-center justify-center p-4">
      <div className="fixed top-4 right-4 z-20">
        <ThemeToggle compact />
      </div>
      <div
        className="pointer-events-none fixed inset-0 -z-10 opacity-60 dark:opacity-35"
        style={{
          background:
            "radial-gradient(ellipse 65% 45% at 50% 0%, hsl(var(--primary) / 0.12), transparent 72%)",
        }}
      />
      {children}
    </div>
  );
}
