/** @type {import('next').NextConfig} */
// 127.0.0.1 rather than "localhost": avoids Node trying IPv6 (::1) first,
// where waitress isn't listening.
const API_BASE = process.env.CERTIWATCH_API_PROXY_TARGET || 'http://127.0.0.1:8000';

const nextConfig = {
  reactStrictMode: true,
  // Proxies /api/* to the Django backend so the session cookie set by
  // Django is same-origin for the browser. Used both in development and on
  // the client PC (next start on 127.0.0.1:3000 -> waitress on 127.0.0.1:8000).
  async rewrites() {
    return [
      {
        source: '/api/:path*',
        destination: `${API_BASE}/api/:path*`,
      },
    ];
  },
};

module.exports = nextConfig;
