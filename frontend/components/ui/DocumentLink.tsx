'use client';

import { MouseEvent, ReactNode, useState } from 'react';

export const MISSING_DOCUMENT_MESSAGE =
  'The document file is missing on the server. Please upload it again via Edit.';

/** Adds ?v=<version> so a replaced document is never served from the browser cache. */
export function documentHref(url: string, version?: string | null): string {
  if (!version) return url;
  return `${url}${url.includes('?') ? '&' : '?'}v=${encodeURIComponent(version)}`;
}

interface DocumentLinkProps {
  /** document_url / previous_document_url from the API (e.g. /api/certificates/5/document). */
  url: string;
  /** Changes whenever the file may have changed (updated_at / renewed_at). */
  version?: string | null;
  className?: string;
  children: ReactNode;
}

/**
 * Opens a logged-in-only document in a new tab. Before navigating the new
 * tab, a HEAD request checks the file exists, so a missing file shows the
 * friendly message here instead of a raw error page.
 */
export default function DocumentLink({ url, version, className, children }: DocumentLinkProps) {
  const [error, setError] = useState<string | null>(null);
  const href = documentHref(url, version);

  async function handleClick(e: MouseEvent<HTMLAnchorElement>) {
    e.preventDefault();
    setError(null);
    // Open the tab synchronously (inside the click) so popup blockers allow it.
    const tab = window.open('', '_blank');
    try {
      const res = await fetch(href, { method: 'HEAD', credentials: 'include', cache: 'no-store' });
      if (res.ok) {
        if (tab) {
          tab.opener = null;
          tab.location.href = href;
        } else {
          window.location.href = href;
        }
        return;
      }
      tab?.close();
      if (res.status === 404) setError(MISSING_DOCUMENT_MESSAGE);
      else if (res.status === 401 || res.status === 403) setError('Your session has expired. Please sign in again.');
      else setError(`Could not open the document (error ${res.status}).`);
    } catch {
      tab?.close();
      setError('Could not reach the server to open the document.');
    }
  }

  return (
    <>
      <a href={href} target="_blank" rel="noreferrer" onClick={handleClick} className={className}>
        {children}
      </a>
      {error && (
        <p role="alert" className="mt-2 text-sm text-red-600">
          {error}
        </p>
      )}
    </>
  );
}
