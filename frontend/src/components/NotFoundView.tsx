import "./NotFoundView.css";

const MAX_SHOWN_PATH_LENGTH = 80;

function shownPath(pathname: string): string {
  if (pathname === "") return "/";
  if (pathname.length <= MAX_SHOWN_PATH_LENGTH) return pathname;
  return `${pathname.slice(0, MAX_SHOWN_PATH_LENGTH - 1)}…`;
}

/**
 * Shown instead of the app when the page was opened at a path that is not one
 * of the app's own paths (see APP_PATHS in navigation.ts). In production Vercel
 * answers such paths with public/404.html and status 404, so this view only
 * shows where a dev or preview server falls back to index.html (gap review S29).
 */
export function NotFoundView({ pathname }: { pathname: string }) {
  return (
    <main
      className="not-found-view"
      data-testid="not-found-view"
      aria-labelledby="not-found-title"
    >
      <p className="not-found-code" aria-hidden="true">
        404
      </p>
      <h1 id="not-found-title">Page not found</h1>
      <p>
        <code data-testid="not-found-path">{shownPath(pathname)}</code> is not
        part of QA Intelligence Hub. The app lives at the home page; its
        sections are chosen there, not by path.
      </p>
      <p>
        <a href="/" data-testid="not-found-home-link">
          Go to the home page
        </a>
      </p>
    </main>
  );
}
