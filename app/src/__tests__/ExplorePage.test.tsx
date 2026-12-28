import { beforeEach, describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { exploreUrl, fetchFile } from "@/api/client";
import { ExplorePage } from "@/pages/ExplorePage";

vi.mock("@/api/client", () => ({
  exploreUrl: vi.fn().mockResolvedValue({
    root_url: "https://cdn.example.com/docs/",
    total_nodes: 2,
    truncated: false,
    tree: [
      { name: "td-01.pdf", url: "https://cdn.example.com/docs/td-01.pdf", is_dir: false, size: null, children: [] },
      { name: "td-02.pdf", url: "https://cdn.example.com/docs/td-02.pdf", is_dir: false, size: null, children: [] },
    ],
  }),
  fetchFile: vi.fn(),
}));

function renderWithQuery(ui: React.ReactElement) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

describe("ExplorePage", () => {
  it("renders the URL input", () => {
    renderWithQuery(<ExplorePage />);
    expect(screen.getByLabelText("CDN URL")).toBeDefined();
  });

  it("shows results after exploring", async () => {
    renderWithQuery(<ExplorePage />);

    const input = screen.getByLabelText("CDN URL");
    fireEvent.change(input, { target: { value: "https://cdn.example.com/docs/" } });

    const button = screen.getByRole("button", { name: /explore/i });
    fireEvent.click(button);

    // The count is split across a <strong> element, so match on the file name
    // (rendered only once results arrive) and assert the count via textContent.
    await waitFor(() => {
      expect(screen.getByText("td-01.pdf")).toBeDefined();
    });
    expect(document.body.textContent?.replace(/\s+/g, " ")).toContain("2 files in 0 folders");

    expect(screen.getByText("td-02.pdf")).toBeDefined();
  });
});

const file = (name: string, size: string | null = null) => ({
  name,
  url: `https://cdn.example.com/${name}`,
  is_dir: false,
  size,
  children: [],
});

function explored(tree: unknown[], log: string[] = []) {
  return { root_url: "https://cdn.example.com", total_nodes: 0, truncated: false, tree, log } as never;
}

async function explore() {
  renderWithQuery(<ExplorePage />);
  fireEvent.change(screen.getByLabelText("CDN URL"), { target: { value: "https://cdn.example.com/" } });
  fireEvent.click(screen.getByRole("button", { name: "Explore" }));
  await waitFor(() => expect(screen.queryByText(/Exploring the folders/)).toBeNull());
}

describe("ExplorePage results", () => {
  beforeEach(() => {
    vi.mocked(fetchFile).mockReset();
    URL.createObjectURL = vi.fn(() => "blob:demo");
    URL.revokeObjectURL = vi.fn();
    HTMLAnchorElement.prototype.click = vi.fn();
  });

  it("names folders, says whether they are open and counts files apart", async () => {
    const folder = { ...file("docs"), is_dir: true, children: [file("a.pdf", "1.3 MB")] };
    vi.mocked(exploreUrl).mockResolvedValueOnce(explored([folder, file("b.pdf")]));
    await explore();

    expect(document.body.textContent).toContain("2 files in 1 folder");
    const toggle = screen.getByRole("button", { name: /docs/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText("1.3 MB")).toBeDefined();
  });

  it("does not present an unreachable address as an empty folder", async () => {
    vi.mocked(exploreUrl).mockResolvedValueOnce(explored([], ["✗ timeout"]));
    await explore();
    expect(screen.getByText(/could not be read/)).toBeDefined();
  });

  it("offers to try again after a failure", async () => {
    vi.mocked(exploreUrl).mockRejectedValueOnce(new Error("The remote site did not answer correctly."));
    await explore();
    vi.mocked(exploreUrl).mockResolvedValueOnce(explored([file("a.pdf")]));
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("a.pdf")).toBeDefined();
  });

  it("downloads one by one, reports failures and retries only those", async () => {
    vi.mocked(exploreUrl).mockResolvedValueOnce(explored([file("a.pdf"), file("b.pdf")]));
    await explore();
    vi.mocked(fetchFile).mockResolvedValueOnce(new Blob()).mockRejectedValueOnce(new Error("too large"));
    fireEvent.click(screen.getByLabelText("Select a.pdf"));
    fireEvent.click(screen.getByLabelText("Select b.pdf"));
    fireEvent.click(screen.getByRole("button", { name: "Download 2 files" }));

    expect(await screen.findByText("1 of 2 files downloaded, 1 failed")).toBeDefined();
    expect(document.body.textContent).toContain("b.pdf: too large");

    vi.mocked(fetchFile).mockResolvedValueOnce(new Blob());
    fireEvent.click(screen.getByRole("button", { name: "Retry the failed ones" }));
    expect(await screen.findByText("1 of 1 file downloaded")).toBeDefined();
    expect(vi.mocked(fetchFile).mock.calls.map(([url]) => url.split("/").pop())).toEqual(["a.pdf", "b.pdf", "b.pdf"]);
  });

  it("keeps the page when a single download is refused", async () => {
    vi.mocked(exploreUrl).mockResolvedValueOnce(explored([file("a.pdf")]));
    await explore();
    vi.mocked(fetchFile).mockRejectedValueOnce(new Error("too large"));
    fireEvent.click(screen.getByRole("button", { name: "Download a.pdf" }));
    expect(await screen.findByText("0 of 1 file downloaded, 1 failed")).toBeDefined();
  });
});
