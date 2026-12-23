interface Props {
  vegType: string;
  size?: "sm" | "md";
}

/** Authentic Indian FSSAI square-with-dot dietary indicator. */
export default function DietDot({ vegType, size = "sm" }: Props) {
  const normalized = vegType.toLowerCase();
  const isVeg = normalized === "veg";
  const isEgg = normalized === "egg" || normalized === "eggetarian";
  const borderClass = isVeg
    ? "border-[#1F7A4C]"
    : isEgg
      ? "border-[#B45309]"
      : "border-[#C83232]";
  const dotClass = isVeg ? "bg-[#1F7A4C]" : isEgg ? "bg-[#B45309]" : "bg-[#C83232]";
  const box = size === "sm" ? "w-3.5 h-3.5" : "w-4 h-4";
  const dot = size === "sm" ? "w-1.5 h-1.5" : "w-2 h-2";

  return (
    <span
      className={`inline-flex items-center justify-center ${box} border rounded-[3px] ${borderClass} bg-white shrink-0`}
      title={isVeg ? "Vegetarian" : isEgg ? "Contains egg" : "Non-vegetarian"}
      aria-label={isVeg ? "Vegetarian" : isEgg ? "Contains egg" : "Non-vegetarian"}
    >
      <span className={`${dot} rounded-full ${dotClass}`} />
    </span>
  );
}
