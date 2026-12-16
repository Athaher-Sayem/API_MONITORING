import { Activity } from "lucide-react";

export function Logo({ size = "md", productName = "APIMon" }: { size?: "sm" | "md" | "lg"; productName?: string }) {
  const box = size === "lg" ? "h-11 w-11 rounded-xl" : size === "sm" ? "h-7 w-7 rounded-lg" : "h-9 w-9 rounded-[10px]";
  const icon = size === "lg" ? 22 : size === "sm" ? 15 : 18;
  return (
    <div className="flex items-center gap-2.5">
      <span className={`brand-gradient inline-flex items-center justify-center text-white shadow-lg shadow-indigo-500/20 ${box}`}>
        <Activity size={icon} strokeWidth={2.4} aria-hidden="true" />
      </span>
      <span className={`font-semibold tracking-tight ${size === "lg" ? "text-xl" : size === "sm" ? "text-sm" : "text-base"}`}>
        {productName}
      </span>
    </div>
  );
}
