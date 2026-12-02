export type CertificateStatus = 'active' | 'expiring_soon' | 'expired';

export interface User {
  id: number;
  name: string;
  email: string;
  is_active: boolean;
  date_joined: string;
}

export interface Branch {
  id: number;
  name: string;
  location: string;
  certificate_count: number;
}

export interface CertificateCategory {
  id: number;
  name: string;
  description: string;
  certificate_count: number;
}

export interface Certificate {
  id: number;
  name: string;
  reference_number: string;
  category: CertificateCategory;
  branch: Branch;
  description: string;
  issue_date: string;
  /** null = lifetime certificate (never expires). */
  expiry_date: string | null;
  alert_days_before: number;
  status: CertificateStatus;
  status_display: string;
  /** Live wording from the API, e.g. "Expiring Soon in 5 Days", "Expired Today", "No Expiry (Lifetime)". */
  status_text: string;
  is_lifetime: boolean;
  /** null for lifetime certificates. */
  days_until_expiry: number | null;
  /** Next day a reminder goes out (YYYY-MM-DD); null when not alerting. */
  next_alert_date: string | null;
  /** First scheduled alert day (expiry - alert_days_before); null for lifetime. */
  alert_starts: string | null;
  /** Logged-in-only API path for the current document (e.g. /api/certificates/5/document), or null. */
  document_url: string | null;
  has_document: boolean;
  created_at: string;
  updated_at: string;
}

export interface EmailRecipient {
  id: number;
  name: string;
  email: string;
  is_active: boolean;
  created_at: string;
}

export interface NotificationCertificate {
  id: number;
  name: string;
  reference_number: string;
  expiry_date: string | null;
  status: CertificateStatus;
  /** Live wording from the API: "Expiring Soon in 5 Days", "Expired Today", "Expired 2 Days Ago"... */
  status_text: string;
  days_until_expiry: number | null;
  branch_name: string;
  category_name: string;
}

export interface Notification {
  id: number;
  certificate: NotificationCertificate;
  message: string;
  created_at: string;
  is_read: boolean;
}

export interface NotificationSummary {
  unread: number;
  expiring_soon: number;
  expired: number;
}

export interface PaginatedResponse<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export interface RenewalRecord {
  id: number;
  certificate: number;
  /** null for renewals recorded before issue dates were kept. */
  previous_issue_date: string | null;
  new_issue_date: string | null;
  previous_expiry_date: string;
  new_expiry_date: string;
  /** API path of the document the certificate had before this renewal, or null. */
  previous_document_url: string | null;
  has_previous_document: boolean;
  /** null when the user who renewed it has since been deleted. */
  renewed_by: User | null;
  renewed_at: string;
}

export interface DashboardTotals {
  total: number;
  active: number;
  expiring_soon: number;
  expired: number;
}

export interface DashboardStats {
  totals: DashboardTotals;
  status_breakdown: { status: CertificateStatus; label: string; count: number }[];
  expiry_buckets: { label: string; count: number }[];
}

export interface ReportsSummary {
  total: number;
  active: number;
  expiring_soon: number;
  expired: number;
}

export interface ExpiredListResponse {
  period: string;
  count: number;
  certificates: Certificate[];
}

export interface ExpiringByMonthResponse {
  year: number;
  months: { month: number; month_name: string; count: number }[];
}

export interface BranchOrCategoryBreakdown {
  id: number;
  name: string;
  total: number;
  active: number;
  expiring_soon: number;
  expired: number;
}

export interface SearchResults {
  certificates: { id: number; name: string; reference_number: string; status: CertificateStatus }[];
  branches: { id: number; name: string }[];
  categories: { id: number; name: string }[];
}

export interface SystemStatus {
  ok: boolean;
  warnings: string[];
  reminders_last_run: {
    run_at: string;
    run_date: string;
    certificates_alerting: number;
    sent: number;
    failed: number;
    recipients: number;
  } | null;
  active_recipients: number;
  last_backup_at: string | null;
  last_monthly_summary: string | null;
  last_monthly_summary_month: string | null;
}
