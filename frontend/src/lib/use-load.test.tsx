import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "@/api/client";
import { useLoad } from "./use-load";

describe("useLoad", () => {
  it("reload: пока идёт повторная загрузка, loading=true; после — false", async () => {
    let finish: (v: string) => void = () => {};
    const calls: Array<Promise<string>> = [Promise.resolve("a")];
    const load = () => calls.shift() ?? new Promise<string>((r) => (finish = r));
    const { result } = renderHook(() => useLoad(load));
    await waitFor(() => expect(result.current.loading).toBe(false));
    act(() => result.current.reload());
    expect(result.current.loading).toBe(true);
    finish("b");
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.data).toBe("b");
  });

  it("loadedAt: null до ответа, число после успеха, новое после reload (Т28)", async () => {
    const now = vi.spyOn(Date, "now");
    try {
      now.mockReturnValue(1_000);
      const load = () => Promise.resolve("a");
      const { result } = renderHook(() => useLoad(load));
      expect(result.current.loadedAt).toBeNull();
      await waitFor(() => expect(result.current.loadedAt).toBe(1_000));
      now.mockReturnValue(5_000);
      act(() => result.current.reload());
      await waitFor(() => expect(result.current.loadedAt).toBe(5_000));
    } finally {
      now.mockRestore();
    }
  });

  it("loadedAt: ошибка перечитывания его не меняет (Т28)", async () => {
    const now = vi.spyOn(Date, "now");
    try {
      now.mockReturnValue(1_000);
      let n = 0;
      const load = () => (++n === 1 ? Promise.resolve("a") : Promise.reject(new ApiError(500, "boom")));
      const { result } = renderHook(() => useLoad(load));
      await waitFor(() => expect(result.current.loadedAt).toBe(1_000));
      now.mockReturnValue(9_000);
      act(() => result.current.reload());
      await waitFor(() => expect(result.current.error).not.toBeNull());
      expect(result.current.loadedAt).toBe(1_000);
      expect(result.current.data).toBe("a");
    } finally {
      now.mockRestore();
    }
  });

  it("loadedAt: смена загрузчика сбрасывает в null (Т28)", async () => {
    let finish: (v: string) => void = () => {};
    const first = () => Promise.resolve("a");
    const second = () => new Promise<string>((r) => (finish = r));
    const { result, rerender } = renderHook(({ load }) => useLoad<string>(load), {
      initialProps: { load: first as () => Promise<string> },
    });
    await waitFor(() => expect(result.current.loadedAt).not.toBeNull());
    rerender({ load: second });
    expect(result.current.loadedAt).toBeNull();
    finish("b");
    await waitFor(() => expect(result.current.loadedAt).not.toBeNull());
  });

  it("устаревший ответ после setData отбрасывается: данные, loadedAt, loading (Т52)", async () => {
    const now = vi.spyOn(Date, "now");
    try {
      now.mockReturnValue(1_000);
      let finish: (v: string) => void = () => {};
      const calls: Array<Promise<string>> = [Promise.resolve("start")];
      const load = () => calls.shift() ?? new Promise<string>((r) => (finish = r));
      const { result } = renderHook(() => useLoad(load));
      await waitFor(() => expect(result.current.loadedAt).toBe(1_000));
      act(() => result.current.reload());
      expect(result.current.loading).toBe(true);
      now.mockReturnValue(2_000);
      act(() => result.current.setData("B"));
      finish("A");
      await waitFor(() => expect(result.current.loading).toBe(false));
      expect(result.current.data).toBe("B");
      expect(result.current.loadedAt).toBe(1_000);
    } finally {
      now.mockRestore();
    }
  });

  it("правка данных прежнего загрузчика не отбрасывает ответ нового (ревью, п. 1)", async () => {
    let finish: (v: string) => void = () => {};
    const first = () => Promise.resolve("a");
    const second = () => new Promise<string>((r) => (finish = r));
    const { result, rerender } = renderHook(({ load }) => useLoad<string>(load), {
      initialProps: { load: first as () => Promise<string> },
    });
    await waitFor(() => expect(result.current.data).toBe("a"));
    rerender({ load: second });
    act(() => result.current.setData("a-правка"));
    finish("b");
    await waitFor(() => expect(result.current.data).toBe("b"));
    expect(result.current.loadedAt).not.toBeNull();
  });

  it("смена загрузчика: старая ошибка и данные не показываются, идёт loading", async () => {
    const failing = () => Promise.reject(new ApiError(503, "server_busy"));
    let finish: (v: string) => void = () => {};
    const pending = () => new Promise<string>((r) => (finish = r));
    const { result, rerender } = renderHook(({ load }) => useLoad<string>(load), {
      initialProps: { load: failing as () => Promise<string> },
    });
    await waitFor(() => expect(result.current.error).not.toBeNull());
    rerender({ load: pending });
    expect(result.current.error).toBeNull();
    expect(result.current.data).toBeNull();
    expect(result.current.loading).toBe(true);
    finish("новое");
    await waitFor(() => expect(result.current.data).toBe("новое"));
  });
});
