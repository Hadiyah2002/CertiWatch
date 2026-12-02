'use client';

import { useEffect, useState } from 'react';
import clsx from 'clsx';
import { AlertTriangle, ShieldCheck } from 'lucide-react';
import { apiFetch } from '@/lib/api';
import { formatTimestampDMY } from '@/lib/dates';
import type { SystemStatus } from '@/lib/types';

function when(iso: string | null | undefined): string {
  if (!iso) return 'Never';
  const date = new Date(iso);
  const time = date.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
  return `${formatTimestampDMY(iso)} ${time}`;
}

function monthName(month: string | null): string {
  if (!month) return 'Never';
  const [y, m] = month.split('-').map(Number);
  return new Date(y, m - 1, 1).toLocaleDateString('en-GB', { month: 'long', year: 'numeric' });
}

/** Dashboard card: are reminders, emails and backups actually working? */
export default function AlertSystemCard() {
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    apiFetch<SystemStatus>('/system-status')
      .then(setStatus)
      .catch(() => setError(true));
  }, []);

  const ok = status?.ok ?? false;
  const run = status?.reminders_last_run;

  return (
    <div
      className={clsx(
        'rounded-lg border p-5 shadow-sm',
        !status && !error && 'border-gray-200 bg-white',
        status && ok && 'border-green-200 bg-green-50',
        (error || (status && !ok)) && 'border-red-200 bg-red-50'
      )}
    >
      <div className="flex items-center gap-2">
        {ok ? (
          <ShieldCheck className="h-5 w-5 text-green-700" />
        ) : (
          <AlertTriangle className={clsx('h-5 w-5', status || error ? 'text-red-700' : 'text-gray-400')} />
        )}
        <h2 className="text-sm font-semibold text-gray-900">Alert system</h2>
        {status && (
          <span className={clsx('ml-auto text-xs font-semibold', ok ? 'text-green-700' : 'text-red-700')}>
            {ok ? 'Working' : 'Needs attention'}
          </span>
        )}
      </div>

      {error && <p className="mt-3 text-sm text-red-700">Could not check the alert system.</p>}
      {!status && !error && <p className="mt-3 text-sm text-gray-400">Checking...</p>}

      {status && (
        <>
          {status.warnings.length > 0 && (
            <ul className="mt-3 list-disc space-y-1 pl-5 text-sm font-medium text-red-700">
              {status.warnings.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          )}
          <dl className="mt-3 grid grid-cols-1 gap-x-6 gap-y-2 text-sm sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <dt className="text-xs text-gray-500">Last reminder run</dt>
              <dd className="text-gray-900">{when(run?.run_at)}</dd>
              {run && (
                <dd className="text-xs text-gray-500">
                  {run.sent} sent{run.failed > 0 ? `, ${run.failed} failed` : ''}
                </dd>
              )}
            </div>
            <div>
              <dt className="text-xs text-gray-500">Alert recipients</dt>
              <dd className="text-gray-900">{status.active_recipients}</dd>
            </div>
            <div>
              <dt className="text-xs text-gray-500">Last backup</dt>
              <dd className="text-gray-900">{when(status.last_backup_at)}</dd>
            </div>
            <div>
              <dt className="text-xs text-gray-500">Last monthly summary</dt>
              <dd className="text-gray-900">{monthName(status.last_monthly_summary_month)}</dd>
            </div>
          </dl>
        </>
      )}
    </div>
  );
}
