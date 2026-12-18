import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Activity, StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { t } from "@/i18n";
import { makeShop } from "@/test/fixtures";
import { jsonResponse, stubFetch } from "@/test/http";
import { ShopsPage } from "./ShopsPage";

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => router }));

let fetchMock: ReturnType<typeof stubFetch>;
beforeEach(() => {
  router.push.mockReset();
  router.replace.mockReset();
  fetchMock = stubFetch();
});
afterEach(() => vi.unstubAllGlobals());

describe("ShopsPage (Т15–Т18)", () => {
  it("Т15: пустой список — форма добавления видна", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, []));
    render(<ShopsPage />);
    expect(await screen.findByLabelText(t.ui.kaspiPassword)).toHaveAttribute("type", "password");
    expect(fetchMock.mock.calls[0][0]).toBe("/api/shops");
  });

  it("Т19: один магазин — replace на товары один раз; ни ссылки, ни формы ни в один момент", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, [makeShop({ id: "S", merchant_uid: "30000001" })]));
    let sawContent = false;
    const watch = new MutationObserver(() => {
      if (
        screen.queryByRole("link", { name: "30000001" }) ||
        screen.queryByLabelText(t.ui.kaspiPassword)
      ) {
        sawContent = true;
      }
    });
    render(<ShopsPage />);
    watch.observe(document.body, { childList: true, subtree: true });
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/shops/S/products"));
    await new Promise((resolve) => setTimeout(resolve, 20));
    watch.disconnect();
    expect(router.replace).toHaveBeenCalledTimes(1);
    expect(sawContent).toBe(false);
    expect(screen.queryByRole("link", { name: "30000001" })).toBeNull();
    expect(screen.queryByLabelText(t.ui.kaspiPassword)).toBeNull();
    expect(screen.getByText(t.ui.loading)).toBeInTheDocument();
  });

  it("возврат на страницу (Activity): пока новый ответ не пришёл, список прежних данных не рисуется (ревью, п. 7)", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse(200, [makeShop({ id: "S", merchant_uid: "30000001" })]));
    fetchMock.mockReturnValueOnce(new Promise<Response>(() => {}));
    const page = (mode: "visible" | "hidden") => (
      <Activity mode={mode}>
        <ShopsPage />
      </Activity>
    );
    const { rerender } = render(page("visible"));
    await waitFor(() => expect(router.replace).toHaveBeenCalledTimes(1));
    rerender(page("hidden"));
    rerender(page("visible"));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(screen.queryByRole("link", { name: "30000001" })).toBeNull();
    expect(screen.getByText(t.ui.loading)).toBeInTheDocument();
  });

  it("Т19: ноль магазинов — форма, replace не вызван", async () => {
    fetchMock.mockResolvedValue(jsonResponse(200, []));
    render(<ShopsPage />);
    await screen.findByLabelText(t.ui.kaspiPassword);
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("Т19: ошибка загрузки — текст ошибки, replace не вызван", async () => {
    fetchMock.mockResolvedValue(jsonResponse(500, { code: "internal_error" }));
    render(<ShopsPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent(t.errors.internal_error);
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("Т19: 0 магазинов, добавление — перенаправляет форма (push), а не страница (replace)", async () => {
    const added = makeShop({ id: "S", merchant_uid: "30000001" });
    let listCalls = 0;
    fetchMock.mockImplementation(async (_url: string, init?: RequestInit) => {
      if (init?.method === "POST") return jsonResponse(201, added);
      listCalls += 1;
      return jsonResponse(200, listCalls === 1 ? [] : [added]);
    });
    render(<ShopsPage />);
    fireEvent.change(await screen.findByLabelText(t.ui.kaspiLogin), {
      target: { value: "seller@example.com" },
    });
    fireEvent.change(screen.getByLabelText(t.ui.kaspiPassword), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: t.ui.addShop }));
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/shops/S"));
    await waitFor(() => expect(listCalls).toBe(2));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("Т50: возврат из Activity — первый показ два магазина, потом один → replace на товары", async () => {
    const two = [makeShop({ id: "a", merchant_uid: "30000001" }), makeShop({ id: "b", merchant_uid: "30000002" })];
    const one = [makeShop({ id: "S", merchant_uid: "30000001" })];
    let list = two;
    fetchMock.mockImplementation(async () => jsonResponse(200, list));
    const view = render(
      <Activity mode="visible">
        <ShopsPage />
      </Activity>,
    );
    expect(await screen.findByRole("link", { name: "30000002" })).toBeInTheDocument();
    expect(router.replace).not.toHaveBeenCalled();

    view.rerender(
      <Activity mode="hidden">
        <ShopsPage />
      </Activity>,
    );
    list = one;
    view.rerender(
      <Activity mode="visible">
        <ShopsPage />
      </Activity>,
    );
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/shops/S/products"));
    expect(router.replace).toHaveBeenCalledTimes(1);
  });

  it("скрытая до ответа страница не перенаправляет; при показе перенаправляет один раз", async () => {
    const one = [makeShop({ id: "S", merchant_uid: "30000001" })];
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    let calls = 0;
    fetchMock.mockImplementation(async () => {
      calls += 1;
      if (calls === 1) await gate;
      return jsonResponse(200, one);
    });
    const view = render(
      <Activity mode="visible">
        <ShopsPage />
      </Activity>,
    );
    await waitFor(() => expect(calls).toBe(1));
    view.rerender(
      <Activity mode="hidden">
        <ShopsPage />
      </Activity>,
    );
    release();
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(router.replace).not.toHaveBeenCalled();
    view.rerender(
      <Activity mode="visible">
        <ShopsPage />
      </Activity>,
    );
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/shops/S/products"));
    expect(router.replace).toHaveBeenCalledTimes(1);
  });

  it("Т17: пока список грузится и при ошибке загрузки — формы нет", async () => {
    fetchMock.mockReturnValue(new Promise(() => {}));
    const first = render(<ShopsPage />);
    expect(screen.queryByLabelText(t.ui.kaspiPassword)).not.toBeInTheDocument();
    first.unmount();

    fetchMock.mockReset();
    fetchMock.mockResolvedValue(jsonResponse(500, { code: "internal_error" }));
    render(<ShopsPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent(t.errors.internal_error);
    expect(screen.queryByLabelText(t.ui.kaspiPassword)).not.toBeInTheDocument();
  });

  it("Т18: два магазина — оба в списке, формы нет", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(200, [
        makeShop({ id: "a", merchant_uid: "30000001" }),
        makeShop({ id: "b", merchant_uid: "30000002" }),
      ]),
    );
    render(<ShopsPage />);
    expect(await screen.findByRole("link", { name: "30000001" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "30000002" })).toBeInTheDocument();
    expect(screen.queryByLabelText(t.ui.kaspiPassword)).not.toBeInTheDocument();
  });

  it("409 при двух магазинах: форма исчезла, ошибка лимита остаётся над списком", async () => {
    const two = [
      makeShop({ id: "a", merchant_uid: "30000001" }),
      makeShop({ id: "b", merchant_uid: "30000002" }),
    ];
    let listCalls = 0;
    fetchMock.mockImplementation(async (_url: string, init?: RequestInit) => {
      if (init?.method === "POST") return jsonResponse(409, { code: "shop_limit_reached" });
      listCalls += 1;
      return jsonResponse(200, listCalls === 1 ? [] : two);
    });
    render(<ShopsPage />);
    const login = await screen.findByLabelText(t.ui.kaspiLogin);
    fireEvent.change(login, { target: { value: "seller@example.com" } });
    fireEvent.change(screen.getByLabelText(t.ui.kaspiPassword), { target: { value: "pw" } });
    fireEvent.click(screen.getByRole("button", { name: t.ui.addShop }));
    expect(await screen.findByRole("link", { name: "30000002" })).toBeInTheDocument();
    expect(screen.queryByLabelText(t.ui.kaspiPassword)).not.toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(t.errors.shop_limit_reached);
  });
});

describe("ShopsPage: ответ чужого показа не ставит checked", () => {
  const two = [
    makeShop({ id: "a", merchant_uid: "30000001" }),
    makeShop({ id: "b", merchant_uid: "30000002" }),
  ];

  /** Запросы списка по порядку: первый отвечает сразу, остальные ждут `release[n]`. */
  function holdAfterFirst() {
    const release: Array<() => void> = [];
    let calls = 0;
    fetchMock.mockImplementation(async () => {
      calls += 1;
      if (calls > 1) await new Promise<void>((resolve) => release.push(resolve));
      return jsonResponse(200, two);
    });
    return { release, calls: () => calls };
  }
  const page = (mode: "visible" | "hidden") => (
    <Activity mode={mode}>
      <ShopsPage />
    </Activity>
  );
  const settle = () => new Promise((resolve) => setTimeout(resolve, 30));

  it("ответ, пришедший пока страница скрыта, не ставит checked", async () => {
    const hold = holdAfterFirst();
    const view = render(page("visible"));
    expect(await screen.findByRole("link", { name: "30000002" })).toBeInTheDocument();

    view.rerender(page("hidden"));
    view.rerender(page("visible"));
    await waitFor(() => expect(hold.calls()).toBe(2));
    view.rerender(page("hidden"));
    hold.release[0]();
    await settle();
    view.rerender(page("visible"));
    await waitFor(() => expect(hold.calls()).toBe(3));

    expect(screen.queryByRole("link", { name: "30000002" })).not.toBeInTheDocument();
    expect(screen.getByText(t.ui.loading)).toBeInTheDocument();
  });

  it("ответ прошлого показа, пришедший после возврата, не ставит checked", async () => {
    const hold = holdAfterFirst();
    const view = render(page("visible"));
    expect(await screen.findByRole("link", { name: "30000002" })).toBeInTheDocument();

    view.rerender(page("hidden"));
    view.rerender(page("visible"));
    await waitFor(() => expect(hold.calls()).toBe(2));
    view.rerender(page("hidden"));
    view.rerender(page("visible"));
    await waitFor(() => expect(hold.calls()).toBe(3));

    hold.release[0]();
    await settle();
    expect(screen.queryByRole("link", { name: "30000002" })).not.toBeInTheDocument();
    expect(screen.getByText(t.ui.loading)).toBeInTheDocument();

    hold.release[1]();
    expect(await screen.findByRole("link", { name: "30000002" })).toBeInTheDocument();
  });

  it("в StrictMode список двух магазинов виден после ответа", async () => {
    // Эффекты в StrictMode срабатывают дважды: на каждый запрос нужен свой Response.
    fetchMock.mockImplementation(async () => jsonResponse(200, two));
    render(
      <StrictMode>
        <ShopsPage />
      </StrictMode>,
    );
    expect(await screen.findByRole("link", { name: "30000001" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "30000002" })).toBeInTheDocument();
    expect(screen.queryByText(t.ui.loading)).not.toBeInTheDocument();
  });
});
