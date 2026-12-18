import type { Product } from "@/api/types";
import { fill, t } from "@/i18n";
import { Icon } from "./icons";

/** «Глаз» отслеживания: одна разметка для строки таблицы и карточки телефона. */
export function EyeToggle({
  product,
  busy,
  onToggle,
}: {
  product: Product;
  busy: boolean;
  onToggle: (id: number, tracked: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      className="eye-toggle"
      aria-checked={product.tracked}
      aria-label={fill(t.ui.trackToggle, { sku: product.sku })}
      title={product.tracked ? t.ui.trackedOn : t.ui.trackedOff}
      data-tone={product.tracked ? undefined : "untracked"}
      disabled={busy}
      onClick={() => onToggle(product.id, product.tracked)}
    >
      <Icon name={product.tracked ? "eye" : "eyeOff"} />
    </button>
  );
}
