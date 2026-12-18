"use client";

import { createContext, useContext, type ReactNode } from "react";

import type { Shop } from "@/api/types";

export interface ShellShop {
  /** Единственный магазин пользователя; `null`, если магазинов нет, их больше одного или список не загрузился. */
  shop: Shop | null;
  /** Список магазинов каркаса ещё не пришёл: страницы не меняют разметку по `shop`, пока он не известен. */
  pending?: boolean;
  /** Заменяет магазин каркаса свежим, только если `id` совпадает. */
  update: (shop: Shop) => void;
}

const ShellShopContext = createContext<ShellShop>({ shop: null, update: () => {} });

export function ShellShopProvider({ value, children }: { value: ShellShop; children: ReactNode }) {
  return <ShellShopContext value={value}>{children}</ShellShopContext>;
}

export const useShellShop = () => useContext(ShellShopContext);

/** Роль текущего пользователя; без провайдера — обычный пользователь (запрет безопаснее разрешения). */
const ShellUserContext = createContext(false);

export function ShellUserProvider({ isAdmin, children }: { isAdmin: boolean; children: ReactNode }) {
  return <ShellUserContext value={isAdmin}>{children}</ShellUserContext>;
}

export const useIsAdmin = () => useContext(ShellUserContext);
