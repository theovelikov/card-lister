import { cardImageSrc } from "@/lib/cardImage";
import { useState } from "react";

export function CardImage({
  src,
  alt,
  className = "h-full w-full object-contain",
  loading,
  onError: onErrorProp,
}: {
  src?: string;
  alt: string;
  className?: string;
  loading?: "lazy" | "eager";
  onError?: () => void;
}) {
  const [failed, setFailed] = useState(false);

  if (!src || failed) {
    return <div className="flex h-full items-center justify-center text-[8px] text-content-faint">?</div>;
  }

  return (
    <img
      src={cardImageSrc(src)}
      alt={alt}
      className={className}
      loading={loading}
      decoding="async"
      onError={() => {
        setFailed(true);
        onErrorProp?.();
      }}
    />
  );
}
