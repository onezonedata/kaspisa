"use client";

import { useCallback, useEffect, useRef, useState, type Dispatch, type SetStateAction } from "react";

import { ApiError } from "@/api/client";

export interface Loaded<T> {
  data: T | null;
  error: ApiError | null;
  loading: boolean;
  /** Время последнего принятого ответа текущего загрузчика; до ответа и после смены загрузчика — null. */
  loadedAt: number | null;
  reload: () => void;
  setData: Dispatch<SetStateAction<T | null>>;
}

/**
 * Загружает данные при показе компонента. Признака «уже загружено» нет:
 * при возврате на страницу (Activity) эффект запускается снова и данные перечитываются.
 */
export function useLoad<T>(load: () => Promise<T>): Loaded<T> {
  const [data, setDataState] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [version, setVersion] = useState(0);
  // Для какого load и какой версии данные получены: расхождение — идёт загрузка.
  const [settled, setSettled] = useState<{ load: () => Promise<T>; version: number } | null>(null);

  // Когда принят последний успешный ответ текущего загрузчика (мс); ошибка и отброшенный ответ его не меняют.
  const [stamp, setStamp] = useState<{ load: () => Promise<T>; at: number } | null>(null);
  // Счётчики локальных правок через `setData` по загрузчикам: ответ чтения, начатого до правки
  // данных этого же загрузчика, устарел и отбрасывается. Правка данных прежнего загрузчика
  // (пока идёт запрос нового) на ответ нового не влияет.
  const edits = useRef(new WeakMap<object, number>());
  // Загрузчик, чей ответ сейчас лежит в `data`: правка относится к нему.
  const dataLoad = useRef<object | null>(null);
  const setData = useCallback<Dispatch<SetStateAction<T | null>>>((value) => {
    const owner = dataLoad.current;
    if (owner !== null) edits.current.set(owner, (edits.current.get(owner) ?? 0) + 1);
    setDataState(value);
  }, []);

  useEffect(() => {
    let cancelled = false;
    const editsOf = () => edits.current.get(load) ?? 0;
    const startedAt = editsOf();
    load().then(
      (result) => {
        if (cancelled) return;
        if (editsOf() === startedAt) {
          dataLoad.current = load;
          setDataState(result);
          setError(null);
          setStamp({ load, at: Date.now() });
        }
        setSettled({ load, version });
      },
      (e: unknown) => {
        if (cancelled) return;
        if (editsOf() === startedAt) {
          setError(e instanceof ApiError ? e : new ApiError(0, "unexpected_error"));
        }
        setSettled({ load, version });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [load, version]);

  const reload = useCallback(() => setVersion((v) => v + 1), []);

  const loading = settled === null || settled.load !== load || settled.version !== version;
  // После смены load старые данные и ошибка не показываются: они относятся к другому запросу.
  const sameLoad = settled !== null && settled.load === load;
  return {
    data: sameLoad ? data : null,
    error: sameLoad ? error : null,
    loading,
    loadedAt: stamp !== null && stamp.load === load ? stamp.at : null,
    reload,
    setData,
  };
}
