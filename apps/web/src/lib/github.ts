export interface GitHubRepoStats {
  owner: string;
  repo: string;
  displayUrl: string;
  href: string;
  stars: number;
  forks: number;
}

const DEFAULT_REPO_URL =
  process.env.NEXT_PUBLIC_GITHUB_REPO_URL ||
  "https://github.com/xdlolyboo/BaturTrader";

function parseGitHubRepo(url: string): {
  owner: string;
  repo: string;
  displayUrl: string;
  href: string;
} {
  try {
    const parsed = new URL(url);
    const parts = parsed.pathname.replace(/^\/+|\/+$/g, "").split("/");
    const owner = parts[0] || "xdlolyboo";
    const repo = (parts[1] || "BaturTrader").replace(/\.git$/, "");
    return {
      owner,
      repo,
      displayUrl: `github.com/${owner}/${repo}`,
      href: `https://github.com/${owner}/${repo}`,
    };
  } catch {
    return {
      owner: "xdlolyboo",
      repo: "BaturTrader",
      displayUrl: "github.com/xdlolyboo/BaturTrader",
      href: "https://github.com/xdlolyboo/BaturTrader",
    };
  }
}

export async function loadGitHubRepoStats(): Promise<GitHubRepoStats> {
  const base = parseGitHubRepo(DEFAULT_REPO_URL);

  try {
    const res = await fetch(
      `https://api.github.com/repos/${base.owner}/${base.repo}`,
      {
        headers: {
          Accept: "application/vnd.github+json",
          "User-Agent": "BaturTrader-Showcase",
        },
        next: { revalidate: 300 },
      },
    );

    if (!res.ok) {
      return { ...base, stars: 0, forks: 0 };
    }

    const json = (await res.json()) as {
      stargazers_count?: unknown;
      forks_count?: unknown;
    };

    const stars =
      typeof json.stargazers_count === "number" &&
      Number.isFinite(json.stargazers_count)
        ? json.stargazers_count
        : 0;
    const forks =
      typeof json.forks_count === "number" && Number.isFinite(json.forks_count)
        ? json.forks_count
        : 0;

    return { ...base, stars, forks };
  } catch {
    return { ...base, stars: 0, forks: 0 };
  }
}
